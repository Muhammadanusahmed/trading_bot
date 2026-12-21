"""
Public market data for the market analyst. No API keys. Every source is
optional except the spot candles: if futures or sentiment data fail, that
factor is simply skipped in the score (factors.score handles missing values).

Sources (all free):
- Binance spot daily candles incl. taker-buy volume   api.binance.com/api/v3/klines
- Binance futures funding rate history                 fapi.binance.com/fapi/v1/fundingRate
- Binance futures all-accounts long/short ratio        fapi.binance.com/futures/data/globalLongShortAccountRatio
- Fear & Greed index                                   api.alternative.me/fng/
- CoinGecko trending searches (recorded for later tests) api.coingecko.com/api/v3/search/trending
"""

import json
import time
import urllib.request

import pandas as pd

SPOT = "https://api.binance.com"
FUT = "https://fapi.binance.com"
TIMEOUT = 20


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "crypto-bot/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode())


def pair(symbol):
    return symbol.replace("/", "")


def daily_candles(symbol, days=400, get=http_json, now=None):
    """Closed daily candles only (the still-forming day is dropped)."""
    rows = get(f"{SPOT}/api/v3/klines?symbol={pair(symbol)}&interval=1d&limit={min(days, 1000)}")
    now_ms = (now or time.time()) * 1000
    rows = [r for r in rows if int(r[6]) < now_ms]
    df = pd.DataFrame([{
        "date": pd.to_datetime(int(r[0]), unit="ms", utc=True).normalize(),
        "open": float(r[1]), "high": float(r[2]), "low": float(r[3]), "close": float(r[4]),
        "quote_volume": float(r[7]), "taker_buy_quote": float(r[10]),
    } for r in rows])
    return df.set_index("date") if len(df) else df


def funding_7d(symbol, get=http_json):
    """Average DAILY funding (sum of the day's payments) over the last 7 days, or None."""
    try:
        rows = get(f"{FUT}/fapi/v1/fundingRate?symbol={pair(symbol)}&limit=40")
    except Exception:
        return None
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df["day"] = pd.to_datetime(df["fundingTime"].astype("int64"), unit="ms", utc=True).dt.normalize()
    daily = df.groupby("day")["fundingRate"].apply(lambda x: x.astype(float).sum())
    daily = daily.iloc[:-1] if len(daily) > 7 else daily   # last day is usually incomplete
    return float(daily.tail(7).mean()) if len(daily) >= 5 else None


def crowd_7d(symbol, get=http_json):
    """7-day average of all-accounts long/short ratio (above 1 = more accounts long), or None."""
    try:
        rows = get(f"{FUT}/futures/data/globalLongShortAccountRatio?symbol={pair(symbol)}&period=1d&limit=7")
    except Exception:
        return None
    vals = [float(r["longShortRatio"]) for r in rows or []]
    return sum(vals) / len(vals) if len(vals) >= 5 else None


def fear_greed(get=http_json):
    try:
        d = get("https://api.alternative.me/fng/?limit=1")["data"][0]
        return {"value": int(d["value"]), "label": d["value_classification"]}
    except Exception:
        return None


def trending(get=http_json):
    try:
        coins = get("https://api.coingecko.com/api/v3/search/trending")["coins"]
        return [c["item"]["symbol"].upper() for c in coins]
    except Exception:
        return []
