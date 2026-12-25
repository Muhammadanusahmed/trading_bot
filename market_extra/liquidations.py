"""Live liquidations from Binance, OKX and Bybit (free public websockets, no key).

Every event goes to data/market_extra/liquidations/YYYY-MM-DD.jsonl:
  {"t": ms, "ex": "binance", "coin": "BTC", "side": "long"|"short", "usd": 1234.5, "px": 50000.0}
side = the position that was closed by force ("long" = a long was liquidated, price fell).
Each full hour, totals per coin (long vs short USD) go to liq_hourly.jsonl.

Note: Binance sends at most one liquidation per coin per second (the latest), so its
numbers are a floor, not the full amount. OKX and Bybit send every event.
"""
import asyncio
import json
import time
from collections import defaultdict

import aiohttp

from market_extra import status
from market_extra.status import DATA_DIR

LIQ_DIR = DATA_DIR / "liquidations"
HOURLY = DATA_DIR / "liq_hourly.jsonl"
STATUS_INTERVAL = 900

BINANCE_WS = "wss://fstream.binance.com/ws/!forceOrder@arr"
OKX_WS = "wss://ws.okx.com:8443/ws/v5/public"
BYBIT_WS = "wss://stream.bybit.com/v5/public/linear"


class Blocked(Exception):
    """The stream connects but sends nothing (seen: Binance futures streams from the server)."""


SILENT_LIMIT = 600   # seconds connected without one message -> Blocked
CONNECT_TIMEOUT = 30


async def _connect(session, url, **kw):
    """ws_connect with a timeout (the handshake can hang forever, seen with Binance futures)."""
    return await asyncio.wait_for(session.ws_connect(url, **kw), CONNECT_TIMEOUT)


# ---------- parsers (pure, tested) ----------

def parse_binance(msg):
    o = msg.get("o") or {}
    s = o.get("s", "")
    if not s.endswith("USDT"):
        return []
    qty = float(o.get("z") or o.get("q") or 0)
    px = float(o.get("ap") or o.get("p") or 0)
    return [{"t": int(o.get("T") or time.time() * 1000), "ex": "binance", "coin": s[:-4],
             "side": "long" if o.get("S") == "SELL" else "short", "usd": qty * px, "px": px}]


def parse_okx(msg, ct_val):
    out = []
    if (msg.get("arg") or {}).get("channel") != "liquidation-orders":
        return out
    for d in msg.get("data") or []:
        inst = d.get("instId", "")
        if not inst.endswith("-USDT-SWAP"):
            continue
        coin = inst.split("-")[0]
        for x in d.get("details") or []:
            px = float(x.get("bkPx") or 0)
            pos = x.get("posSide")
            side = pos if pos in ("long", "short") else ("long" if x.get("side") == "sell" else "short")
            out.append({"t": int(x.get("ts") or time.time() * 1000), "ex": "okx", "coin": coin, "side": side,
                        "usd": float(x.get("sz") or 0) * ct_val.get(inst, 1.0) * px, "px": px})
    return out


def parse_bybit(msg):
    if not str(msg.get("topic", "")).startswith("allLiquidation."):
        return []
    out = []
    for x in msg.get("data") or []:
        s = x.get("s", "")
        if not s.endswith("USDT"):
            continue
        px = float(x.get("p") or 0)
        # Bybit: "Buy" means a long position was liquidated
        out.append({"t": int(x.get("T") or time.time() * 1000), "ex": "bybit", "coin": s[:-4],
                    "side": "long" if x.get("S") == "Buy" else "short", "usd": float(x.get("v") or 0) * px, "px": px})
    return out


# ---------- recorder ----------

class Recorder:
    def __init__(self, liq_dir=LIQ_DIR, hourly=HOURLY):
        self.liq_dir, self.hourly = liq_dir, hourly
        self.hour = None
        self.totals = defaultdict(lambda: {"long": 0.0, "short": 0.0})
        self.by_ex = defaultdict(lambda: {"long": 0.0, "short": 0.0, "events": 0})
        self.count = defaultdict(int)
        self.last_status = {}
        self.silent_since = {}

    def add(self, events, now=None):
        now = now or time.time()
        self.roll(now)
        if not events:
            return
        self.liq_dir.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        with open(self.liq_dir / f"{day}.jsonl", "a") as f:
            for e in events:
                e["usd"] = round(e["usd"], 2)
                f.write(json.dumps(e, separators=(",", ":")) + "\n")
                self.totals[e["coin"]][e["side"]] += e["usd"]
                self.by_ex[e["ex"]][e["side"]] += e["usd"]
                self.by_ex[e["ex"]]["events"] += 1
                self.count[e["ex"]] += 1

    def roll(self, now):
        hour = time.strftime("%Y-%m-%d %H:00", time.gmtime(now))
        if self.hour is None:
            self.hour = hour
        if hour == self.hour:
            return
        rec = {"hour": self.hour,
               "total_long_usd": round(sum(v["long"] for v in self.totals.values()), 2),
               "total_short_usd": round(sum(v["short"] for v in self.totals.values()), 2),
               "by_exchange": {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in self.by_ex.items()},
               "coins": {c: {k: round(v, 2) for k, v in d.items()} for c, d in sorted(self.totals.items())}}
        self.hourly.parent.mkdir(parents=True, exist_ok=True)
        with open(self.hourly, "a") as f:
            f.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self.hour = hour
        self.totals.clear()
        self.by_ex.clear()

    def alive(self, ex, now=None, force=False):
        now = now or time.time()
        if force or now - self.last_status.get(ex, 0) >= 300:
            self.last_status[ex] = now
            status.ok(f"liquidations_{ex}", "liquidations", STATUS_INTERVAL, events_since_start=self.count[ex])


async def _okx_ct_values(session):
    async with session.get("https://www.okx.com/api/v5/public/instruments?instType=SWAP", timeout=aiohttp.ClientTimeout(total=30)) as r:
        data = (await r.json())["data"]
    return {d["instId"]: float(d["ctVal"]) for d in data if d.get("ctVal")}


async def _run(name, rec, connect, stop):
    backoff = 5
    while not stop.is_set():
        try:
            await connect(rec)
            backoff = 5
        except Blocked as e:
            print(f"liquidations {name}: {e}")
            status.fail(f"liquidations_{name}", "liquidations", STATUS_INTERVAL, e, state="blocked")
            backoff = 1800          # try again every 30 min
        except Exception as e:
            print(f"liquidations {name}: {e}")
            src = f"liquidations_{name}"
            was_blocked = status.read(src).get("state") == "blocked"     # stays "blocked" until data arrives again
            status.fail(src, "liquidations", STATUS_INTERVAL, status.read(src).get("last_error") if was_blocked else e,
                        state="blocked" if was_blocked else "error")
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 300)


def _make(session, bybit_symbols):
    async def binance(rec):
        # silence is counted across reconnects: the server closes and reopens a silent stream
        rec.silent_since.setdefault("binance", time.time())

        def check_silent():
            if time.time() - rec.silent_since["binance"] > SILENT_LIMIT:
                rec.silent_since.pop("binance", None)
                raise Blocked("Binance futures websocket connects but sends nothing to this server "
                              "(spot streams work). OKX + Bybit still record liquidations.")
        try:
            ws = await _connect(session, BINANCE_WS)          # no aiohttp heartbeat: its ping timeout could leave receive() hanging
        except asyncio.TimeoutError:
            check_silent()
            raise TimeoutError("connect timed out")
        async with ws:
            while True:
                try:
                    m = await ws.receive(timeout=120)     # quiet market: no liquidation for a while is normal
                except asyncio.TimeoutError:
                    if "binance" in rec.silent_since:
                        check_silent()
                    else:
                        rec.alive("binance")
                    continue
                if m.type != aiohttp.WSMsgType.TEXT:
                    if "binance" in rec.silent_since:
                        check_silent()
                    break
                rec.silent_since.pop("binance", None)
                rec.add(parse_binance(json.loads(m.data)))
                rec.alive("binance")

    async def okx(rec):
        ct = await _okx_ct_values(session)
        async with await _connect(session, OKX_WS) as ws:
            rec.alive("okx", force=True)
            await ws.send_json({"op": "subscribe", "args": [{"channel": "liquidation-orders", "instType": "SWAP"}]})
            while True:
                try:
                    m = await ws.receive(timeout=25)
                except asyncio.TimeoutError:
                    await ws.send_str("ping")
                    rec.alive("okx")
                    continue
                if m.type != aiohttp.WSMsgType.TEXT:
                    break
                if m.data != "pong":
                    msg = json.loads(m.data)
                    if msg.get("event") == "error":
                        raise RuntimeError(msg)
                    rec.add(parse_okx(msg, ct))
                rec.alive("okx")

    async def bybit(rec):
        async with await _connect(session, BYBIT_WS) as ws:
            rec.alive("bybit", force=True)
            topics = [f"allLiquidation.{s}" for s in bybit_symbols]
            for i in range(0, len(topics), 10):
                await ws.send_json({"op": "subscribe", "args": topics[i:i + 10]})
            while True:
                try:
                    m = await ws.receive(timeout=20)
                except asyncio.TimeoutError:
                    await ws.send_json({"op": "ping"})
                    rec.alive("bybit")
                    continue
                if m.type != aiohttp.WSMsgType.TEXT:
                    break
                msg = json.loads(m.data)
                if msg.get("op") == "subscribe" and not msg.get("success", True):
                    print(f"liquidations bybit subscribe: {msg.get('ret_msg')}")
                rec.add(parse_bybit(msg))
                rec.alive("bybit")

    return {"binance": binance, "okx": okx, "bybit": bybit}


async def main_async(coins, stop):
    rec = Recorder()
    async with aiohttp.ClientSession(headers={"User-Agent": "crypto-bot/1.0"}) as session:
        conns = _make(session, [f"{c}USDT" for c in coins])
        tasks = [asyncio.create_task(_run(n, rec, fn, stop)) for n, fn in conns.items()]

        async def roller():
            while not stop.is_set():
                rec.roll(time.time())
                await asyncio.sleep(30)
        tasks.append(asyncio.create_task(roller()))
        await asyncio.gather(*tasks)


def run_forever(coins, stop):
    """Blocking; call in a daemon thread. stop: threading.Event."""
    asyncio.run(main_async(coins, stop))
