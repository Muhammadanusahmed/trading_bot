"""
Historical candles for research/backtests, from Binance's free public data
files (data.binance.vision, no API key). Cached in data/binance_klines/ (same
folder and file names as long_backtest.py), so a second run is instant.

Monthly files appear a few days after the month ends, so the newest few
weeks are not included - fine for backtesting.
"""

import io
import time
import urllib.error
import urllib.request
import zipfile

import pandas as pd

from multi.config import KLINES_DIR

URL = "https://data.binance.vision/data/spot/monthly/klines/{s}/{i}/{s}-{i}-{y}-{m:02d}.zip"


def _months(start):
    y, m = (int(x) for x in start.split("-")[:2])
    now = time.gmtime()
    while (y, m) < (now.tm_year, now.tm_mon):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _download(pair, interval, y, m):
    """Cached CSV path, or None if Binance has no file (coin not listed yet)."""
    path = KLINES_DIR / f"{pair}-{interval}-{y}-{m:02d}.csv"
    missing = path.with_suffix(".missing")
    if path.exists():
        return path
    now = time.gmtime()
    if missing.exists() and y * 12 + m < now.tm_year * 12 + now.tm_mon - 1:
        return None   # known gap before listing; don't ask again
    url = URL.format(s=pair, i=interval, y=y, m=m)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                data = resp.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                missing.touch()
                return None
            if attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(2 * (attempt + 1))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        path.write_bytes(z.read(z.namelist()[0]))
    return path


def load(symbol, interval, start="2022-01", progress=True):
    """All closed candles of `symbol` ("SOL/USDT") at `interval` since `start`.
    Returns a DataFrame (UTC index; open, high, low, close, volume, quote_volume)
    or None if Binance has no data for it."""
    KLINES_DIR.mkdir(parents=True, exist_ok=True)
    pair = symbol.replace("/", "")
    frames = []
    for y, m in _months(start):
        path = _download(pair, interval, y, m)
        if path is None:
            continue
        df = pd.read_csv(path, header=None, usecols=[0, 1, 2, 3, 4, 5, 7])
        if not str(df.iloc[0, 0]).isdigit():  # some files have a header row
            df = df.iloc[1:]
        frames.append(df)
        if progress:
            print(f"\r  {symbol} {interval} {y}-{m:02d}", end="", flush=True)
    if progress:
        print()
    if not frames:
        return None
    df = pd.concat(frames, ignore_index=True)
    df.columns = ["open_time", "open", "high", "low", "close", "volume", "quote_volume"]
    df = df.astype(float)
    # Binance switched spot timestamps from milliseconds to microseconds on 2025-01-01
    df["open_time"] = df["open_time"].where(df["open_time"] < 1e14, df["open_time"] / 1000)
    df.index = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df = df[~df.index.duplicated()].sort_index()
    return df[["open", "high", "low", "close", "volume", "quote_volume"]]
