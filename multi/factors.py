"""
Coin and market measurements for the market analyst, the strategy selector
and the paper lab. Pure functions on DataFrames: no network, so the backtest
(strategy-data/analysis/*.py, 2026-12-20) and the live bot use the same math.

Backtest evidence behind these choices (74 coins incl. dead ones, weekly, 2020-07..2026-12):
- worked in BOTH 2020-22 and 2023-26: low 30-day volatility (strongest), low
  funding, crowd (all-accounts long/short ratio) not too long, rising share of
  taker-buy volume.  -> ROBUST_WEIGHTS
- did NOT hold up: 3-week momentum, 1-year record, volume growth, open
  interest growth. Momentum is kept only as a comparison strategy in the lab.
- BTC above its 50-day average = "risk on". Alts bought only when risk on:
  70% BTC-trend / 30% alts scored +1,336% (max drop -42%) vs +1,221% (-45%) ungated.
"""

import numpy as np
import pandas as pd

ROBUST_WEIGHTS = {"low_vol": 0.4, "low_funding": 0.2, "low_crowd": 0.2, "taker_trend": 0.2}
MOMENTUM_WEIGHTS = {"rs21": 1.0}


def coin_measures(daily, btc_close=None):
    """daily: DataFrame indexed by UTC date with close, quote_volume, taker_buy_quote
    (closed candles only). Returns a dict of the latest values."""
    c = daily["close"].astype(float)
    out = {"close": float(c.iloc[-1]), "bars": int(len(c))}
    ret = c.pct_change()
    out["vol30"] = float(ret.tail(30).std()) if len(c) >= 31 else None
    sma50 = c.rolling(50).mean().iloc[-1] if len(c) >= 50 else np.nan
    out["sma50"] = None if np.isnan(sma50) else float(sma50)
    out["ma50"] = None if np.isnan(sma50) else float(c.iloc[-1] / sma50 - 1)
    ema20, ema50 = c.ewm(span=20, adjust=False).mean().iloc[-1], c.ewm(span=50, adjust=False).mean().iloc[-1]
    out["ema_up"] = bool(ema20 > ema50) if len(c) >= 50 else None
    for n in (21, 90):
        out[f"ret{n}"] = float(c.iloc[-1] / c.iloc[-1 - n] - 1) if len(c) > n else None
    if btc_close is not None:
        b = btc_close.astype(float).reindex(c.index).ffill()
        for n in (21, 90):
            if out[f"ret{n}"] is not None and len(b) > n and b.iloc[-1 - n] > 0:
                out[f"rs{n}"] = out[f"ret{n}"] - float(b.iloc[-1] / b.iloc[-1 - n] - 1)
            else:
                out[f"rs{n}"] = None
    if "taker_buy_quote" in daily and "quote_volume" in daily:
        share = (daily["taker_buy_quote"].astype(float) / daily["quote_volume"].astype(float)).replace([np.inf, -np.inf], np.nan)
        out["taker_trend"] = float(share.tail(7).mean() - share.tail(30).mean()) if len(share) >= 30 else None
        out["qv30"] = float(daily["quote_volume"].astype(float).tail(30).median())
    out["regime"] = coin_regime(out)
    return out


def coin_regime(m):
    """'up' / 'down' / 'sideways' from today's data (never from old backtests)."""
    if m.get("ma50") is None:
        return "unknown"
    if m["ma50"] > 0.02 and m.get("ema_up"):
        return "up"
    if m["ma50"] < -0.02 and m.get("ema_up") is False:
        return "down"
    return "sideways"


def market_regime(btc_measures, altseason_pct=None, fear_greed=None):
    """risk_on when BTC closes above its 50-day average. Fear & Greed and the
    altseason index are reported for context only (not tested as rules)."""
    ma = btc_measures.get("ma50")
    return {
        "risk_on": bool(ma is not None and ma > 0),
        "btc_vs_sma50_pct": None if ma is None else round(ma * 100, 2),
        "altseason_pct": altseason_pct,
        "fear_greed": fear_greed,
    }


def altseason_index(measures):
    """% of alts (not BTC) that beat BTC over 90 days."""
    vals = [m["rs90"] for s, m in measures.items() if not s.startswith("BTC") and m.get("rs90") is not None]
    return round(100 * sum(v > 0 for v in vals) / len(vals), 1) if vals else None


def _z_of_rank(values):
    s = pd.Series(values, dtype="float64")
    r = s.rank()
    return ((r - r.mean()) / r.std()).fillna(0) if r.std() > 0 else r * 0


def score(measures, weights):
    """Rank-based score across coins, same as the backtest: each factor is
    ranked across coins, turned into a z-score, weighted and summed. A factor
    with fewer than 5 known values is skipped; a coin missing one factor gets 0 for it.
    measures: {symbol: dict}; returns {symbol: score}."""
    syms = list(measures)
    total = pd.Series(0.0, index=syms)
    sign = {"low_vol": ("vol30", -1), "low_funding": ("fund7", -1), "low_crowd": ("crowd", -1),
            "taker_trend": ("taker_trend", 1), "rs21": ("rs21", 1)}
    for name, w in weights.items():
        key, sg = sign[name]
        vals = pd.Series({s: measures[s].get(key) for s in syms}, dtype="float64") * sg
        if vals.notna().sum() < 5:
            continue
        total += w * _z_of_rank(vals).reindex(syms).fillna(0)
    return {s: round(float(v), 4) for s, v in total.items()}


def top_coins(measures, scores, n, need_trend=True, exclude=("BTC/USDT",)):
    """Best n by score; with need_trend only coins above their 50-day average."""
    ok = [s for s in scores if s not in exclude and (not need_trend or (measures[s].get("ma50") or -1) > 0)]
    return sorted(ok, key=lambda s: scores[s], reverse=True)[:n]
