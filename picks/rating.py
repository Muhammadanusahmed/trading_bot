"""
A TradingView-style "Technical rating", computed by us from candles
(TradingView's own method is described in its help pages; we do not read
TradingView). Used by both the backtest and the live Picks bot.

Every indicator votes +1 (buy), 0 (neutral) or -1 (sell):
- Moving averages: SMA and EMA 10/20/30/50/100/200, VWMA 20, Hull MA 9,
  Ichimoku base line 26 -> +1 if the close is above it, -1 if below.
- Oscillators: RSI 14, Stochastic 14/3/3, CCI 20, ADX 14 (+DI/-DI),
  Awesome Oscillator, Momentum 10, MACD 12/26/9, Stochastic RSI 3/3/14/14,
  Williams %R 14, Bull Bear Power 13, Ultimate Oscillator 7/14/28.
rating = (average MA vote + average oscillator vote) / 2, from -1 to +1.
  > 0.5 Strong Buy, 0.1..0.5 Buy, -0.1..0.1 Neutral, -0.5..-0.1 Sell, < -0.5 Strong Sell.
A vote needs enough candles; until then it is left out of the average.
"""

import numpy as np
import pandas as pd


def _sma(s, n):
    return s.rolling(n).mean()


def _ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def _wma(s, n):
    w = np.arange(1, n + 1, dtype=float)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)


def _rma(s, n):
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def _vote(buy, sell, valid):
    v = np.where(buy, 1.0, np.where(sell, -1.0, 0.0))
    return pd.Series(np.where(valid, v, np.nan), index=buy.index)


def ma_votes(df):
    c = df["close"]
    out = {}
    for n in (10, 20, 30, 50, 100, 200):
        for name, ma in (("sma", _sma(c, n)), ("ema", _ema(c, n))):
            out[f"{name}{n}"] = _vote(c > ma, c < ma, ma.notna())
    vwma = (c * df["volume"]).rolling(20).sum() / df["volume"].rolling(20).sum()
    out["vwma20"] = _vote(c > vwma, c < vwma, vwma.notna())
    hma = _wma(2 * _wma(c, 4) - _wma(c, 9), 3)
    out["hma9"] = _vote(c > hma, c < hma, hma.notna())
    base = (df["high"].rolling(26).max() + df["low"].rolling(26).min()) / 2
    out["ichimoku_base"] = _vote(c > base, c < base, base.notna())
    return pd.DataFrame(out)


def osc_votes(df):
    h, l, c = df["high"], df["low"], df["close"]
    out = {}
    # RSI
    d = c.diff()
    rs = _rma(d.clip(lower=0), 14) / _rma(-d.clip(upper=0), 14)
    rsi = 100 - 100 / (1 + rs)
    out["rsi"] = _vote((rsi < 30) & (rsi > rsi.shift()), (rsi > 70) & (rsi < rsi.shift()), rsi.notna())
    # Stochastic 14/3/3
    k = _sma(100 * (c - l.rolling(14).min()) / (h.rolling(14).max() - l.rolling(14).min()), 3)
    dd = _sma(k, 3)
    out["stoch"] = _vote((k < 20) & (k > dd), (k > 80) & (k < dd), dd.notna())
    # CCI 20
    tp = (h + l + c) / 3
    md = tp.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    cci = (tp - _sma(tp, 20)) / (0.015 * md)
    out["cci"] = _vote((cci < -100) & (cci > cci.shift()), (cci > 100) & (cci < cci.shift()), cci.notna())
    # ADX 14
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=c.index)
    ndm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=c.index)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = _rma(tr, 14)
    pdi, ndi = 100 * _rma(pdm, 14) / atr, 100 * _rma(ndm, 14) / atr
    adx = _rma(100 * (pdi - ndi).abs() / (pdi + ndi), 14)
    rising = adx > adx.shift()
    out["adx"] = _vote((adx > 20) & (pdi > ndi) & rising, (adx > 20) & (ndi > pdi) & rising, adx.notna())
    # Awesome oscillator
    mid = (h + l) / 2
    ao = _sma(mid, 5) - _sma(mid, 34)
    out["ao"] = _vote((ao > 0) & (ao > ao.shift()), (ao < 0) & (ao < ao.shift()), ao.notna())
    # Momentum 10
    mom = c - c.shift(10)
    out["mom"] = _vote(mom > mom.shift(), mom < mom.shift(), mom.shift().notna())
    # MACD 12/26/9
    macd = _ema(c, 12) - _ema(c, 26)
    sig = _ema(macd, 9)
    out["macd"] = _vote(macd > sig, macd < sig, sig.notna())
    # Stochastic RSI 3/3/14/14
    srsi = 100 * (rsi - rsi.rolling(14).min()) / (rsi.rolling(14).max() - rsi.rolling(14).min())
    sk = _sma(srsi, 3)
    sd = _sma(sk, 3)
    out["stoch_rsi"] = _vote((sk < 20) & (sk > sd), (sk > 80) & (sk < sd), sd.notna())
    # Williams %R 14
    wr = -100 * (h.rolling(14).max() - c) / (h.rolling(14).max() - l.rolling(14).min())
    out["williams"] = _vote((wr < -80) & (wr > wr.shift()), (wr > -20) & (wr < wr.shift()), wr.notna())
    # Bull Bear Power 13
    e13 = _ema(c, 13)
    bbp = (h - e13) + (l - e13)
    out["bbp"] = _vote((c > e13) & (bbp < 0) & (bbp > bbp.shift()), (c < e13) & (bbp > 0) & (bbp < bbp.shift()), e13.notna())
    # Ultimate oscillator 7/14/28
    bp = c - pd.concat([l, c.shift()], axis=1).min(axis=1)
    avg = lambda n: bp.rolling(n).sum() / tr.rolling(n).sum()  # noqa: E731
    uo = 100 * (4 * avg(7) + 2 * avg(14) + avg(28)) / 7
    out["uo"] = _vote(uo > 70, uo < 30, uo.notna())
    return pd.DataFrame(out)


def rating(df):
    """DataFrame with columns ma, osc, rating (one row per candle)."""
    ma = ma_votes(df).mean(axis=1)
    osc = osc_votes(df).mean(axis=1)
    return pd.DataFrame({"ma": ma, "osc": osc, "rating": (ma + osc) / 2})


def label(value):
    if value is None or pd.isna(value):
        return "–"
    if value > 0.5:
        return "Strong Buy"
    if value > 0.1:
        return "Buy"
    if value >= -0.1:
        return "Neutral"
    if value >= -0.5:
        return "Sell"
    return "Strong Sell"


def atr(df, n=14):
    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return _rma(tr, n)
