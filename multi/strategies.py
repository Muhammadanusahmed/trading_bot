"""
The two trading styles. This file is the ONLY place the entry rule and the
exit plan are defined; multi/backtest.py and multi/decision.py both import
it, so the live bot trades exactly what was backtested.

Both are long-only spot strategies (buy, then sell; no shorting).

DAY (15m candles) - "trend breakout, out the same day"
  Enter when a closed 15m candle closes above the highest high of the last
  `breakout_bars` candles, the price is above its 1-day EMA (uptrend), the
  short EMA is above the long EMA, and volume is above its recent average.
  Exit at whichever comes first:
    - stop-loss   = entry - stop_atr  x ATR(14)
    - take-profit = entry + target_atr x ATR(14)
    - time limit  = max_hold_bars candles (16 x 15m = 4 hours)
    - day end     = always closed before MULTI_DAY_END_HOUR_UTC (midnight PKT)

WEEKLY / SWING (1d candles) - "multi-day breakout with trailing stop"
  Enter when a closed daily candle closes above the highest close of the last
  `breakout_bars` days, above its 50-day EMA, and the 20-day EMA is above the
  50-day EMA.
  Exit at whichever comes first:
    - stop-loss   = entry - stop_atr x ATR(14)
    - take-profit = entry + target_atr x ATR(14)
    - trailing    = highest daily close since entry - trail_atr x ATR(14),
                    only once it is above the stop (locks in profit)
    - time limit  = max_hold_bars days (14 = two weeks)

Parameters are chosen ONCE per style for all coins together (pooled
in-sample test in multi/research.py), not per coin: tuning each coin
separately on its own history mostly fits noise.
"""

import numpy as np
import pandas as pd

TIMEFRAME = {"day": "15m", "swing": "1d"}
BAR_SECONDS = {"day": 15 * 60, "swing": 24 * 3600}

DEFAULT_PARAMS = {
    "day": {"breakout_bars": 16, "trend_ema": 96, "fast_ema": 20, "slow_ema": 50, "vol_mult": 1.5,
            "stop_atr": 1.5, "target_atr": 2.5, "trail_atr": None, "max_hold_bars": 16},
    "swing": {"breakout_bars": 20, "trend_ema": 50, "fast_ema": 20, "slow_ema": 50, "vol_mult": 0.0,
              "stop_atr": 2.0, "target_atr": 5.0, "trail_atr": 3.0, "max_hold_bars": 14},
}

# small grids on purpose: fewer combinations = less chance of a lucky fit
PARAM_GRID = {
    "day": [dict(DEFAULT_PARAMS["day"], breakout_bars=b, stop_atr=s, target_atr=t, vol_mult=v)
            for b in (16, 32) for s in (1.0, 1.5) for t in (1.5, 2.5) for v in (1.0, 1.5)],
    "swing": [dict(DEFAULT_PARAMS["swing"], breakout_bars=b, stop_atr=s, target_atr=t)
              for b in (10, 20) for s in (1.5, 2.5) for t in (3.0, 5.0)],
}


def bars_needed(style, params):
    return max(params["trend_ema"], params["slow_ema"], params["breakout_bars"], 20) * 3 + 5


def ema(series, span):
    return series.ewm(span=span, adjust=False).mean()


def atr(df, period=14):
    prev_close = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()  # Wilder smoothing


def entry_signals(df, style, params):
    """Boolean array: True where candle i (already CLOSED) gives a buy signal.
    The trade is entered at the next candle's open (backtest) or at the
    current price right after the candle closes (live)."""
    close = df["close"]
    trend = ema(close, params["trend_ema"])
    fast, slow = ema(close, params["fast_ema"]), ema(close, params["slow_ema"])
    n = params["breakout_bars"]
    if style == "day":
        level = df["high"].rolling(n).max().shift(1)
    else:
        level = close.rolling(n).max().shift(1)
    sig = (close > level) & (close > trend) & (fast > slow)
    if params.get("vol_mult"):
        sig &= df["volume"] > params["vol_mult"] * df["volume"].rolling(20).mean().shift(1)
    sig.iloc[: bars_needed(style, params) // 3] = False   # indicators not warmed up yet
    return sig.fillna(False).to_numpy()


def make_plan(entry_price, atr_value, params):
    """Stop, target and trailing distance for one trade, fixed at entry."""
    plan = {
        "entry_price": float(entry_price),
        "atr": float(atr_value),
        "stop_price": float(entry_price - params["stop_atr"] * atr_value),
        "target_price": float(entry_price + params["target_atr"] * atr_value),
        "trail_distance": float(params["trail_atr"] * atr_value) if params.get("trail_atr") else None,
        "max_hold_bars": int(params["max_hold_bars"]),
    }
    return plan


def trailing_stop(plan, highest_close):
    """Effective stop: the initial stop, raised to highest_close - trail
    distance once that is higher (never lowered)."""
    stop = plan["stop_price"]
    if plan.get("trail_distance") and highest_close is not None:
        stop = max(stop, highest_close - plan["trail_distance"])
    return stop


def trading_day_id(ts_seconds, day_end_hour_utc):
    """Which trading day a UTC timestamp belongs to (days end at day_end_hour_utc)."""
    return np.floor((np.asarray(ts_seconds, dtype="float64") - day_end_hour_utc * 3600) / 86400).astype("int64")


def seconds_to_day_end(ts_seconds, day_end_hour_utc):
    shifted = (float(ts_seconds) - day_end_hour_utc * 3600) % 86400
    return 86400 - shifted
