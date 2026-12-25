"""
History for the Picks bot backtest, from OKX (free, no key). OKX is not
reachable from the laptop in Pakistan, so run this on the server:
  python3 research/picks_data.py --out DIR
Writes DIR/daily/{COIN}.csv (all OKX USDT spot coins with >= 1M$ 24h volume,
daily candles since 2023-01-01) and DIR/hourly/{COIN}.csv (meme coins, 1h since 2024-07-01).
Only coins still listed today are available -> survivorship bias (coins that
died and were delisted are missing; real results would be a bit worse).
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from picks.universe import MEME, is_excluded  # noqa: E402

UA = {"User-Agent": "crypto-research/1.0"}


def get(url):
    for i in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                d = json.loads(r.read())
            if d.get("code") == "0":
                return d["data"]
            if d.get("code") == "50011":   # rate limit
                time.sleep(1.5)
                continue
            return []
        except Exception:  # noqa: BLE001
            time.sleep(2 * (i + 1))
    return []


def candles(inst, bar, since_ms):
    rows, after = [], ""
    while True:
        data = get(f"https://www.okx.com/api/v5/market/history-candles?instId={inst}&bar={bar}&limit=100{after}")
        if not data:
            break
        rows += data
        oldest = int(data[-1][0])
        if oldest < since_ms:
            break
        after = f"&after={oldest}"
        time.sleep(0.25)
    out = {}
    for k in rows:
        t = int(k[0])
        if t >= since_ms and k[8] == "1":       # confirmed candles only
            out[t] = [t, *k[1:5], k[5], k[7]]     # ts, o, h, l, c, base vol, quote vol
    return [out[t] for t in sorted(out)]


def save(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts_ms", "open", "high", "low", "close", "volume", "quote_volume"])
        w.writerows(rows)


def get_binance(url):
    for i in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read())
        except Exception:  # noqa: BLE001
            time.sleep(2 * (i + 1))
    return []


def binance_candles(sym, interval, since_ms):
    rows, start = [], since_ms
    while True:
        data = get_binance(f"https://api.binance.com/api/v3/klines?symbol={sym}&interval={interval}&startTime={start}&limit=1000")
        if not data:
            break
        rows += [[int(k[0]), k[1], k[2], k[3], k[4], k[5], k[7]] for k in data]
        start = int(data[-1][0]) + 1
        if len(data) < 1000:
            break
        time.sleep(0.15)
    now = time.time() * 1000
    return [r for r in rows if r[0] + (86400000 if interval == "1d" else 3600000) <= now]   # closed only


def main_binance(a):
    """Binance has many more coins with real volume; same files under daily_binance/ hourly_binance/."""
    for sub in ("daily_binance", "hourly_binance"):
        os.makedirs(os.path.join(a.out, sub), exist_ok=True)
    tick = get_binance("https://api.binance.com/api/v3/ticker/24hr")
    coins = sorted(t["symbol"][:-4] for t in tick if t["symbol"].endswith("USDT")
                   and not is_excluded(t["symbol"][:-4]) and float(t["quoteVolume"]) >= a.min_vol)
    print(f"binance: {len(coins)} coins with >= {a.min_vol:,.0f}$ 24h volume", flush=True)
    d0 = int(datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    h0 = int(datetime(2024, 7, 1, tzinfo=timezone.utc).timestamp() * 1000)
    for c in coins:
        save(os.path.join(a.out, "daily_binance", f"{c}.csv"), binance_candles(f"{c}USDT", "1d", d0))
    memes = [c for c in coins if c in MEME]
    print("binance memes:", memes, flush=True)
    for c in memes:
        save(os.path.join(a.out, "hourly_binance", f"{c}.csv"), binance_candles(f"{c}USDT", "1h", h0))
    print("done", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-vol", type=float, default=1e6)
    ap.add_argument("--binance", action="store_true")
    a = ap.parse_args()
    if a.binance:
        return main_binance(a)
    for sub in ("daily", "hourly"):
        os.makedirs(os.path.join(a.out, sub), exist_ok=True)
    tickers = get("https://www.okx.com/api/v5/market/tickers?instType=SPOT")
    coins = []
    for t in tickers:
        base, _, quote = t["instId"].partition("-")
        if quote != "USDT" or is_excluded(base):
            continue
        if float(t.get("volCcy24h") or 0) >= a.min_vol:
            coins.append(base)
    print(f"{len(coins)} coins with >= {a.min_vol:,.0f}$ 24h volume")
    d0 = int(datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    h0 = int(datetime(2024, 7, 1, tzinfo=timezone.utc).timestamp() * 1000)

    def daily(c):
        save(os.path.join(a.out, "daily", f"{c}.csv"), candles(f"{c}-USDT", "1Dutc", d0))

    with ThreadPoolExecutor(2) as ex:
        list(ex.map(daily, coins))
    memes = [c for c in coins if c in MEME]
    print("memes:", memes)
    for c in memes:
        save(os.path.join(a.out, "hourly", f"{c}.csv"), candles(f"{c}-USDT", "1H", h0))
    print("done")


if __name__ == "__main__":
    main()
