"""
Download free public history for research (2026-12-26). Standard library only.
Writes CSV files into research/data_sources/data/ (gitignored).

  python3 research/data_sources/fetch.py [--out DIR] [--only binance,okx,...]

Sources (all public, no key):
  binance   spot candles 1d + 4h, since listing            api.binance.com
  okx       spot candles 1d + 4h (as far back as served)    www.okx.com
  bybit     spot candles 1d + 4h (spot history from ~2021)  api.bybit.com
  coinbase  USD candles 1d + 6h (Coinbase has no 4h, no BNB) api.exchange.coinbase.com
  funding   Binance USDT-M funding rate, all history        fapi.binance.com
  fng       Crypto Fear & Greed, full history since 2018    api.alternative.me
  farside   parse a saved copy of farside.co.uk/bitcoin-etf-flow-all-data/
            (fetch that page by hand, once: --farside-html FILE)
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser

COINS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
UA = {"User-Agent": "crypto-research/1.0"}
START_MS = int(datetime(2017, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)


def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            print(f"  retry {url[:80]}: {e}")
            time.sleep(2 * (i + 1))


def save(path, header, rows):
    rows = sorted({r[0]: r for r in rows}.values())
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    first = datetime.fromtimestamp(rows[0][0] / 1000, timezone.utc).date() if rows else None
    print(f"  {os.path.basename(path)}: {len(rows)} rows from {first}")


HDR = ["open_time_ms", "open", "high", "low", "close", "volume"]


def binance(out):
    for c in COINS:
        for tf in ("1d", "4h"):
            rows, start = [], START_MS
            while True:
                data = get(f"https://api.binance.com/api/v3/klines?symbol={c}USDT&interval={tf}&startTime={start}&limit=1000")
                if not data:
                    break
                rows += [[int(k[0]), *map(float, k[1:6])] for k in data]
                start = int(data[-1][0]) + 1
                if len(data) < 1000:
                    break
                time.sleep(0.2)
            save(f"{out}/binance_{c}_{tf}.csv", HDR, rows)


def okx(out):
    bars = {"1d": "1Dutc", "4h": "4H"}
    for c in COINS:
        for tf, bar in bars.items():
            rows, after = [], ""
            while True:
                data = get(f"https://www.okx.com/api/v5/market/history-candles?instId={c}-USDT&bar={bar}&limit=100{after}")["data"]
                if not data:
                    break
                rows += [[int(k[0]), *map(float, k[1:6])] for k in data]
                after = f"&after={data[-1][0]}"
                time.sleep(0.12)   # public limit 20 req / 2 s
            save(f"{out}/okx_{c}_{tf}.csv", HDR, rows)


def bybit(out):
    for c in COINS:
        for tf, iv in (("1d", "D"), ("4h", "240")):
            rows, end = [], None
            while True:
                url = f"https://api.bybit.com/v5/market/kline?category=spot&symbol={c}USDT&interval={iv}&limit=1000"
                data = get(url + (f"&end={end}" if end else ""))["result"]["list"]
                if not data:
                    break
                rows += [[int(k[0]), *map(float, k[1:6])] for k in data]
                oldest = min(int(k[0]) for k in data)
                if end is not None and oldest >= end:
                    break
                end = oldest - 1
                if len(data) < 1000:
                    break
                time.sleep(0.15)
            save(f"{out}/bybit_{c}_{tf}.csv", HDR, rows)


def coinbase(out):
    for c in COINS:
        if c == "BNB":
            continue   # not listed on Coinbase
        for tf, g in (("1d", 86400), ("6h", 21600)):
            rows, end = [], int(time.time())
            while True:
                start = end - g * 300
                iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                try:
                    data = get(f"https://api.exchange.coinbase.com/products/{c}-USD/candles?granularity={g}&start={iso(start)}&end={iso(end)}")
                except Exception as e:  # noqa: BLE001
                    print(f"  coinbase {c} stop: {e}")
                    break
                if not data:
                    break
                # [time, low, high, open, close, volume]
                rows += [[int(k[0]) * 1000, float(k[3]), float(k[2]), float(k[1]), float(k[4]), float(k[5])] for k in data]
                end = start
                if start < START_MS // 1000 - g * 300 * 4:
                    break
                time.sleep(0.35)
            save(f"{out}/coinbase_{c}_{tf}.csv", HDR, rows)


def funding(out):
    for c in COINS:
        rows, start = [], START_MS
        while True:
            data = get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={c}USDT&startTime={start}&limit=1000")
            if not data:
                break
            rows += [[int(d["fundingTime"]), float(d["fundingRate"])] for d in data]
            start = int(data[-1]["fundingTime"]) + 1
            if len(data) < 1000:
                break
            time.sleep(0.3)
        save(f"{out}/binance_funding_{c}.csv", ["time_ms", "funding_rate"], rows)


def fng(out):
    data = get("https://api.alternative.me/fng/?limit=0&format=json")["data"]
    rows = [[int(d["timestamp"]) * 1000, int(d["value"]), d["value_classification"]] for d in data]
    save(f"{out}/fear_greed.csv", ["time_ms", "value", "label"], rows)


class _Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cur, self.cell, self.on = [], None, None, False

    def handle_starttag(self, tag, attrs):
        if tag == "table" and ("class", "etf") in attrs:
            self.on = True
        if self.on and tag == "tr":
            self.cur = []
        if self.on and tag in ("td", "th"):
            self.cell = ""

    def handle_endtag(self, tag):
        if tag == "table":
            self.on = False
        if self.on and tag in ("td", "th") and self.cur is not None:
            self.cur.append(self.cell.strip())
            self.cell = None
        if self.on and tag == "tr" and self.cur:
            self.rows.append(self.cur)
            self.cur = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data


def _num(s):
    s = s.replace(",", "").strip()
    if s in ("", "-"):
        return ""
    neg = s.startswith("(")
    v = float(s.strip("()"))
    return -v if neg else v


def farside(out, html_path):
    p = _Table()
    p.feed(open(html_path, encoding="utf-8", errors="replace").read())
    funds = next(r for r in p.rows if len(r) > 3 and r[1] == "IBIT")[1:-1]
    rows = []
    for r in p.rows:
        try:
            d = datetime.strptime(r[0], "%d %b %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        rows.append([int(d.timestamp() * 1000), r[0], *[_num(x) for x in r[1:]]])
    save(f"{out}/farside_btc_etf_flows.csv", ["time_ms", "date", *funds, "total_musd"], rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    ap.add_argument("--only", default="binance,okx,bybit,coinbase,funding,fng")
    ap.add_argument("--farside-html")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for name in a.only.split(","):
        if name:
            print(name)
            try:
                globals()[name](a.out)
            except Exception as e:  # noqa: BLE001
                print(f"  FAILED {name}: {e}", file=sys.stderr)
    if a.farside_html:
        print("farside")
        farside(a.out, a.farside_html)


if __name__ == "__main__":
    main()
