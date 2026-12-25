"""
The Picks bot rules, shared by the backtest (research/picks_backtest.py) and
the live scanner/trader. Change the rules here only.

TOP COINS (non-meme), on CLOSED daily candles:
  pick if rating >= RATING_MIN (TradingView-style Strong Buy), the day's USDT
  volume >= MIN_QUOTE_VOLUME and >= VOLUME_X x its 20-day average.
  Buy at the next open. Stop STOP_ATR x ATR(14) below the entry. Sell at the
  next open after a daily close below EMA20, or after MAX_HOLD_DAYS.
MEME COINS, on CLOSED 1h candles, only with hype:
  1h volume >= MEME_VOLUME_X x its 24h average, price up >= MEME_MIN_RISE_4H %
  over 4h, 1h rating >= MEME_RATING_MIN, and (live only) in CoinGecko trending
  or top gainers. Stop MEME_STOP_ATR x ATR(1h), target MEME_TARGET_ATR x ATR,
  sold after MEME_MAX_HOURS or before DAY_END_HOUR_UTC, whichever is first.
"""

import pandas as pd

from picks import config as C
from picks.rating import atr, rating


def to_frame(rows):
    df = pd.DataFrame(rows, columns=["ts_ms", "open", "high", "low", "close", "volume", "quote_volume"])
    df.index = pd.to_datetime(df.ts_ms, unit="ms", utc=True)
    return df.drop(columns="ts_ms").astype(float)


def daily_features(df):
    """Adds rating, atr, ema20, vol_x columns (per closed daily candle)."""
    df = df.copy()
    df["rating"] = rating(df).rating
    df["atr"] = atr(df)
    df["ema20"] = df.close.ewm(span=20, adjust=False).mean()
    df["vol_x"] = df.quote_volume / df.quote_volume.rolling(20).mean().shift(1)
    return df


def is_trend_pick(row, rating_min=None, vol_x=None, min_qv=None):
    rating_min = C.RATING_MIN if rating_min is None else rating_min
    vol_x = C.VOLUME_X if vol_x is None else vol_x
    min_qv = C.MIN_QUOTE_VOLUME if min_qv is None else min_qv
    try:
        return bool(row["rating"] >= rating_min and row["quote_volume"] >= min_qv
                    and (vol_x <= 0 or row["vol_x"] >= vol_x) and row["atr"] > 0)
    except (TypeError, KeyError):
        return False


def trend_exit_signal(row):
    """Sell at the next open if this closed day finished below EMA20."""
    return bool(row["close"] < row["ema20"])


def hourly_features(df):
    df = df.copy()
    df["rating"] = rating(df).rating
    df["atr"] = atr(df)
    df["vol_x"] = df.volume / df.volume.rolling(24).mean().shift(1)
    df["rise4"] = (df.close / df.close.shift(4) - 1) * 100
    return df


def is_meme_pick(row, hype=True):
    try:
        return bool(hype and row["vol_x"] >= C.MEME_VOLUME_X and row["rise4"] >= C.MEME_MIN_RISE_4H
                    and row["rating"] >= C.MEME_RATING_MIN and row["atr"] > 0)
    except (TypeError, KeyError):
        return False
