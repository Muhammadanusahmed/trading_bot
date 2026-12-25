"""
Binance USDT-M futures "metrics" history (free, data.binance.vision): every 5 min
open interest, top-trader long/short (accounts + positions), all-account
long/short, taker buy/sell volume ratio. One zip per coin per day; this
downloads them (8 at a time, cached) and writes one 15-minute CSV per coin:
  data/metrics_{COIN}_15m.csv   (last 5-min snapshot in each 15 min)

  python3 research/data_sources/fetch_metrics.py [--start 2021-12-01] [--coins BTC,ETH]
"""

import argparse
import csv
import io
import os
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

URL = "https://data.binance.vision/data/futures/um/daily/metrics/{p}/{p}-metrics-{d}.zip"
COLS = ["sum_open_interest", "sum_open_interest_value", "count_toptrader_long_short_ratio",
        "sum_toptrader_long_short_ratio", "count_long_short_ratio", "sum_taker_long_short_vol_ratio"]


def fetch_day(pair, d, cache):
    path = os.path.join(cache, f"{pair}-{d}.csv")
    if os.path.exists(path) or os.path.exists(path + ".missing"):
        return path
    for i in range(4):
        try:
            req = urllib.request.Request(URL.format(p=pair, d=d), headers={"User-Agent": "crypto-research/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                z = zipfile.ZipFile(io.BytesIO(r.read()))
                with open(path, "wb") as f:
                    f.write(z.read(z.namelist()[0]))
                return path
        except urllib.error.HTTPError as e:
            if e.code == 404:
                open(path + ".missing", "w").close()
                return None
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2 * (i + 1))
    return None


def main():
    ap = argparse.ArgumentParser()
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--out", default=os.path.join(here, "data"))
    ap.add_argument("--start", default="2021-12-01")
    ap.add_argument("--coins", default="BTC,ETH,SOL,XRP,BNB,NEAR")
    a = ap.parse_args()
    cache = os.path.join(a.out, "metrics_daily")
    os.makedirs(cache, exist_ok=True)
    start = date.fromisoformat(a.start)
    days = [(start + timedelta(n)).isoformat() for n in range((date.today() - start).days)]
    for coin in a.coins.split(","):
        pair = f"{coin}USDT"
        with ThreadPoolExecutor(8) as ex:
            paths = list(ex.map(lambda d: fetch_day(pair, d, cache), days))
        buckets = {}
        for p in paths:
            if not p or not os.path.exists(p):
                continue
            with open(p) as f:
                for row in csv.DictReader(f):
                    try:
                        t = datetime.strptime(row["create_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                    except (KeyError, ValueError):
                        continue
                    key = int(t.timestamp()) // 900 * 900
                    buckets[key] = (int(t.timestamp()), [row.get(c, "") for c in COLS])
        out = os.path.join(a.out, f"metrics_{coin}_15m.csv")
        with open(out, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_s", *COLS])   # time_s = snapshot time (known from then on)
            for k in sorted(buckets):
                w.writerow([buckets[k][0], *buckets[k][1]])
        got = sum(1 for p in paths if p and os.path.exists(p))
        print(f"{coin}: {got}/{len(days)} days, {len(buckets)} rows -> {os.path.basename(out)}")


if __name__ == "__main__":
    main()
