"""Data recorder service (crypto-data_recorder). Records only, never trades.

- every hour: futures data for the liquid coins from Binance, OKX and Bybit -> futures/YYYY-MM.jsonl
- always: live liquidations (websockets, thread)                         -> liquidations/, liq_hourly.jsonl
- once a day: Fear & Greed                                                -> fear_greed.jsonl
- once a day after the US close: BTC and ETH spot ETF net flows           -> etf_flows.jsonl
  (Farside; it is behind Cloudflare and blocks servers, so SOSOVALUE_API_KEY is used when set)
- every data source keeps a status file in data/market_extra/status/ (dashboard + nightly report)
"""
import json
import os
import threading
import time
from datetime import datetime, timezone
from html.parser import HTMLParser

import requests

from agent_status import heartbeat
from market_extra import futures, liquidations, status
from market_extra.status import DATA_DIR
from multi.config import UNIVERSE

FUTURES_INTERVAL = int(os.environ.get("RECORDER_FUTURES_INTERVAL_SECONDS", 3600))
DAILY = 86400
ETF_HOUR_UTC = int(os.environ.get("RECORDER_ETF_HOUR_UTC", 23))     # US close is 21:00 UTC; Farside fills in later
COINS = [s.split("/")[0] for s in UNIVERSE]
STATE = DATA_DIR / "recorder_state.json"
LATEST = DATA_DIR / "latest.json"
UA = {"User-Agent": "crypto-bot/1.0 (daily, one request)"}


def _append(path, rec):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(rec, separators=(",", ":"), default=str) + "\n")


def _round(d):
    if isinstance(d, dict):
        return {k: _round(v) for k, v in d.items()}
    if isinstance(d, float):
        return float(f"{d:.6g}")
    return d


def _state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save_state(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st))


def _update_latest(**kw):
    try:
        cur = json.loads(LATEST.read_text())
    except (OSError, ValueError):
        cur = {}
    cur.update(kw)
    LATEST.write_text(json.dumps(cur, default=str))


# ---------- futures ----------

def record_futures(get=futures.http_json, now=None):
    now = now or time.time()
    snap, worked, errors = futures.snapshot(COINS, get=get)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now))
    _append(DATA_DIR / "futures" / f"{stamp[:7]}.jsonl", {"time": stamp, "coins": _round(snap)})
    for ex in futures.EXCHANGES:
        if worked[ex]:
            status.ok(f"futures_{ex}", "futures", FUTURES_INTERVAL, coins=worked[ex])
        else:
            status.fail(f"futures_{ex}", "futures", FUTURES_INTERVAL, errors[ex] or "no data")
    total_oi = sum((r["all"]["oi_usd"] or 0) for r in snap.values())
    btc = snap.get("BTC", {}).get("all", {})
    _update_latest(futures_time=stamp, total_oi_usd=total_oi, btc_oi_usd=btc.get("oi_usd"),
                   btc_funding=btc.get("funding_oi_weighted"), btc_long_short=btc.get("long_short_avg"),
                   eth_funding=snap.get("ETH", {}).get("all", {}).get("funding_oi_weighted"),
                   futures_exchanges={ex: worked[ex] for ex in futures.EXCHANGES})
    return snap


# ---------- Fear & Greed ----------

def record_fear_greed(get=futures.http_json):
    try:
        data = get("https://api.alternative.me/fng/?limit=2")["data"]
    except Exception as e:
        status.fail("fear_greed", "sentiment", DAILY, e)
        return None
    st = _state()
    done = set(st.get("fng_days", []))
    for d in reversed(data):
        day = time.strftime("%Y-%m-%d", time.gmtime(int(d["timestamp"])))
        if day not in done:
            _append(DATA_DIR / "fear_greed.jsonl", {"date": day, "value": int(d["value"]), "label": d["value_classification"]})
            done.add(day)
    st["fng_days"] = sorted(done)[-60:]
    _save_state(st)
    v = {"value": int(data[0]["value"]), "label": data[0]["value_classification"]}
    status.ok("fear_greed", "sentiment", DAILY, **v)
    _update_latest(fear_greed=v)
    return v


# ---------- ETF flows ----------

class _Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cur, self.cell, self.on = [], None, None, False

    def handle_starttag(self, tag, attrs):
        if tag == "table" and any(k == "class" and "etf" in (v or "") for k, v in attrs):
            self.on = True
        if self.on and tag == "tr":
            self.cur = []
        if self.on and tag in ("td", "th"):
            self.cell = ""

    def handle_endtag(self, tag):
        if tag == "table":
            self.on = False
        if self.on and tag in ("td", "th") and self.cur is not None:
            self.cur.append((self.cell or "").strip())
            self.cell = None
        if self.on and tag == "tr" and self.cur:
            self.rows.append(self.cur)
            self.cur = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data


def parse_farside(html):
    """{ 'YYYY-MM-DD': total net flow in million USD } from a Farside all-data page."""
    p = _Table()
    p.feed(html)
    out = {}
    for r in p.rows:
        try:
            d = datetime.strptime(r[0], "%d %b %Y").strftime("%Y-%m-%d")
        except (ValueError, IndexError):
            continue
        s = r[-1].replace(",", "").strip()
        if s in ("", "-"):
            continue
        out[d] = -float(s.strip("()")) if s.startswith("(") else float(s)
    return out


def _farside(asset):
    url = {"btc": "https://farside.co.uk/bitcoin-etf-flow-all-data/", "eth": "https://farside.co.uk/ethereum-etf-flow-all-data/"}[asset]
    r = requests.get(url, headers=UA, timeout=30)
    if r.status_code == 403 or "Just a moment" in r.text[:2000]:
        raise PermissionError("Farside blocks automated requests (Cloudflare 403)")
    r.raise_for_status()
    return parse_farside(r.text)


def _sosovalue(asset, key):
    r = requests.post("https://api.sosovalue.xyz/openapi/v2/etf/historicalInflowChart",
                      headers={"x-soso-api-key": key, "Content-Type": "application/json"},
                      json={"type": f"us-{asset}-spot"}, timeout=30)
    r.raise_for_status()
    data = r.json().get("data") or []
    return {d["date"]: float(d["totalNetInflow"]) / 1e6 for d in data if d.get("date") and d.get("totalNetInflow") is not None}


def record_etf():
    key = os.environ.get("SOSOVALUE_API_KEY", "").strip()
    source = "sosovalue" if key else "farside"
    flows = {}
    try:
        for asset in ("btc", "eth"):
            flows[asset] = _sosovalue(asset, key) if key else _farside(asset)
    except PermissionError as e:
        status.fail("etf_flows", "etf", DAILY, f"{e}. Free fix: SOSOVALUE_API_KEY", state="blocked")
        return None
    except Exception as e:
        status.fail("etf_flows", "etf", DAILY, e)
        return None
    st = _state()
    done = set(st.get("etf_days", []))
    days = sorted(set(flows["btc"]) | set(flows["eth"]))
    for d in days[-10:]:
        if d not in done:
            _append(DATA_DIR / "etf_flows.jsonl", {"date": d, "btc_musd": flows["btc"].get(d), "eth_musd": flows["eth"].get(d), "source": source})
            done.add(d)
    st["etf_days"] = sorted(done)[-60:]
    _save_state(st)
    last = days[-1] if days else None
    v = {"date": last, "btc_musd": flows["btc"].get(last), "eth_musd": flows["eth"].get(last), "source": source}
    status.ok("etf_flows", "etf", DAILY, **v)
    _update_latest(etf=v)
    return v


# ---------- loop ----------

def due_daily(st, name, now, hour_utc=0):
    """True once per UTC day, at or after hour_utc."""
    t = time.gmtime(now)
    today = time.strftime("%Y-%m-%d", t)
    return st.get(f"last_{name}") != today and t.tm_hour >= hour_utc


def main():
    print(f"Data recorder: futures for {len(COINS)} coins every {FUTURES_INTERVAL}s (Binance, OKX, Bybit), "
          f"live liquidations, Fear & Greed daily, ETF flows daily after {ETF_HOUR_UTC}:00 UTC. Records only.")
    stop = threading.Event()
    threading.Thread(target=liquidations.run_forever, args=(COINS, stop), daemon=True, name="liquidations").start()
    last_futures = 0
    while True:
        try:
            now = time.time()
            if now - last_futures >= FUTURES_INTERVAL:
                last_futures = now
                record_futures()
            st = _state()
            if due_daily(st, "fng", now) and now - st.get("try_fng", 0) >= 3600:   # retry at most hourly
                st["try_fng"] = now
                _save_state(st)
                if record_fear_greed():
                    st = _state()
                    st["last_fng"] = time.strftime("%Y-%m-%d", time.gmtime(now))
                    _save_state(st)
            if due_daily(st, "etf", now, ETF_HOUR_UTC):
                record_etf()                      # one try a day, success or not (polite)
                st = _state()
                st["last_etf"] = time.strftime("%Y-%m-%d", time.gmtime(now))
                _save_state(st)
            heartbeat("data_recorder", note=f"{len(COINS)} coins, 3 exchanges")
        except Exception as e:
            print(f"Error: {e}")
            heartbeat("data_recorder", "error", e)
        time.sleep(60)


if __name__ == "__main__":
    main()
