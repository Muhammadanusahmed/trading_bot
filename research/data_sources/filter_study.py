"""
Do futures data (funding, open interest, long/short ratios, taker buy/sell)
help as ENTRY FILTERS for the two live strategies? (2026-12-26, research only)

  python3 research/data_sources/filter_study.py   (needs pandas; run from the repo root)

Strategies (same rules as live):
  BTC 4h: SMA10 > SMA50 on closed candles -> buy next open, 2% stop, after a
          stop wait for the signal to go flat (long_backtest.py logic).
  DAY 15m: multi/strategies.py "day" with the live set (16-candle breakout,
          volume 1.5x, 1.5 ATR stop + target, max 16 bars, out by day end),
          simulated by multi/backtest.py on ETH, SOL, XRP, BNB, NEAR.
Costs: 0.1% fee per side + 0.05% per side (half spread + slippage).
A filter only BLOCKS entries; exits never change. Thresholds are fixed from the
in-sample period only (2022-2024) and then applied unchanged to 2025-2026.
A filter counts as useful only if it beats "no filter" in BOTH periods.
"""

import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
from multi import backtest as mbt  # noqa: E402
from multi import history  # noqa: E402

D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
FEE, EXTRA = 0.001, 0.0005
IS = ("2022-01-01", "2025-01-01")
OOS = ("2025-01-01", "2027-01-01")
DAY_PARAMS = {"breakout_bars": 16, "trend_ema": 96, "fast_ema": 20, "slow_ema": 50, "vol_mult": 1.5,
              "stop_atr": 1.5, "target_atr": 1.5, "trail_atr": None, "max_hold_bars": 16}


def metrics_at(coin, close_times):
    """Futures metrics known at each candle close (last snapshot at or before it)."""
    p = os.path.join(D, f"metrics_{coin}_15m.csv")
    m = pd.read_csv(p).dropna()
    m["t"] = pd.to_datetime(m.time_s, unit="s", utc=True)
    m = m.sort_values("t")
    f = pd.read_csv(os.path.join(D, f"binance_funding_{coin}.csv"))
    f["t"] = pd.to_datetime(f.time_ms, unit="ms", utc=True)
    left = pd.DataFrame({"t": close_times}).sort_values("t")
    out = pd.merge_asof(left, m, on="t", direction="backward", tolerance=pd.Timedelta("2h"))
    out = pd.merge_asof(out, f[["t", "funding_rate"]].sort_values("t"), on="t", direction="backward")
    return out.set_index("t")


def features(coin, close_times, oi_lookback):
    m = metrics_at(coin, close_times)
    return pd.DataFrame({
        "funding": m.funding_rate,
        "crowd_ls": m.count_long_short_ratio,             # all accounts long/short
        "top_ls": m.sum_toptrader_long_short_ratio,        # top traders, by position
        "taker": m.sum_taker_long_short_vol_ratio,         # taker buy vol / sell vol (5 min)
        "oi_chg": m.sum_open_interest.pct_change(oi_lookback, fill_method=None),
    }, index=m.index)


def make_filters(feat, is_mask):
    """name -> boolean 'allowed' array. Thresholds from in-sample rows only."""
    q = lambda col, p: feat[col][is_mask].quantile(p)  # noqa: E731
    f = {"no filter": np.ones(len(feat), dtype=bool)}
    f["funding not extreme (<IS p90)"] = ~(feat.funding > q("funding", 0.9)).to_numpy()
    f["crowd not very long (<IS p90)"] = ~(feat.crowd_ls > q("crowd_ls", 0.9)).to_numpy()
    f["crowd not long (<IS median)"] = ~(feat.crowd_ls > q("crowd_ls", 0.5)).to_numpy()
    f["top traders not very long (<p90)"] = ~(feat.top_ls > q("top_ls", 0.9)).to_numpy()
    f["no OI spike (<IS p90)"] = ~(feat.oi_chg > q("oi_chg", 0.9)).to_numpy()
    f["OI rising (>0)"] = (feat.oi_chg > 0).to_numpy()
    f["takers buying (ratio>1)"] = (feat.taker > 1).to_numpy()
    f["funding+crowd both ok"] = f["funding not extreme (<IS p90)"] & f["crowd not very long (<IS p90)"]
    # missing data -> allow (same as no filter)
    nan = feat.isna().any(axis=1).to_numpy()
    return {k: (v | nan) for k, v in f.items()}


# ---------- BTC 4h ----------

def btc_sim(df, allowed, lo, hi, fast=10, slow=50, stop_pct=2.0):
    sig = (df.close.rolling(fast).mean() > df.close.rolling(slow).mean()).astype(int)
    allow = pd.Series(allowed, index=df.index)
    want = sig.shift(1).fillna(0).astype(int).to_numpy()      # decided on the closed candle
    ok = allow.shift(1).fillna(True).to_numpy()
    m = ((df.index >= lo) & (df.index < hi))
    o, l, c = df.open.to_numpy(), df.low.to_numpy(), df.close.to_numpy()
    cash, coin, stop, entry_val, blocked = 1.0, 0.0, None, 0.0, False
    eq, trades, wins = [], 0, 0
    for i in np.flatnonzero(m):
        if want[i] == 0:
            blocked = False
        if want[i] == 1 and coin == 0 and not blocked and ok[i]:
            px = o[i] * (1 + EXTRA)
            coin, entry_val, cash = cash * (1 - FEE) / px, cash, 0.0
            stop, trades = o[i] * (1 - stop_pct / 100), trades + 1
        elif want[i] == 0 and coin > 0:
            cash, coin = coin * o[i] * (1 - EXTRA) * (1 - FEE), 0.0
            wins += cash > entry_val
        if coin > 0 and l[i] <= stop:
            cash, coin = coin * min(stop, o[i]) * (1 - EXTRA) * (1 - FEE), 0.0
            wins += cash > entry_val
            blocked = True
        eq.append(cash + coin * c[i])
    eq = np.array(eq)
    closed = trades - (1 if coin > 0 else 0)
    return {"trades": trades, "return": (eq[-1] - 1) * 100,
            "dd": (eq / np.maximum.accumulate(eq) - 1).min() * 100,
            "win": wins / closed * 100 if closed else 0.0}


# ---------- day 15m ----------

def day_sim(df, allowed, lo, hi):
    orig = mbt.entry_signals
    mbt.entry_signals = lambda d, s, p: orig(d, s, p) & allowed
    try:
        trades, st = mbt.simulate(df, "day", DAY_PARAMS, extra_cost_percent=EXTRA * 100, start=lo, end=hi,
                                  fee_percent=FEE * 100)
    finally:
        mbt.entry_signals = orig
    return trades


def pooled(trades):
    if not trades:
        return {"trades": 0, "avg": 0.0, "pf": 0.0, "win": 0.0, "sum": 0.0}
    n = np.array([t["net_pct"] for t in trades])
    g, l = n[n > 0].sum(), -n[n < 0].sum()
    return {"trades": len(n), "avg": n.mean(), "pf": g / l if l else 99.0, "win": (n > 0).mean() * 100, "sum": n.sum()}


def main():
    print("BTC 4h  (SMA 10/50, 2% stop, wait for flat)  -- return / max drawdown / win rate")
    b = pd.read_csv(os.path.join(D, "binance_BTC_4h.csv"))
    b.index = pd.to_datetime(b.open_time_ms, unit="ms", utc=True)
    b = b[b.index >= "2021-10-01"]
    feat = features("BTC", b.index + pd.Timedelta(hours=4), oi_lookback=6)   # OI change over 1 day (6 x 4h)
    feat.index = b.index
    is_mask = (b.index >= IS[0]) & (b.index < IS[1])
    flt = make_filters(feat, is_mask)
    base = {}
    print(f"  {'filter':34} | {'2022-2024 (in-sample)':^38} | {'2025-2026 (unseen)':^38}")
    for name, allowed in flt.items():
        r = [btc_sim(b, allowed, *p) for p in (IS, OOS)]
        if name == "no filter":
            base = r
        better = all(x["return"] > y["return"] and x["dd"] >= y["dd"] - 2 for x, y in zip(r, base)) and name != "no filter"
        cells = " | ".join(f"{x['trades']:4} tr {x['return']:+7.1f}% DD {x['dd']:6.1f}% win {x['win']:4.0f}%" for x in r)
        print(f"  {name:34} | {cells}  {'<- better in BOTH' if better else ''}")
    bh = [(b.close[(b.index >= lo) & (b.index < hi)].iloc[-1] / b.open[(b.index >= lo) & (b.index < hi)].iloc[0] - 1) * 100 for lo, hi in (IS, OOS)]
    print(f"  buy & hold BTC: 2022-2024 {bh[0]:+.1f}%, 2025-2026 {bh[1]:+.1f}%")

    print("\nDAY 15m breakout (live set) on ETH SOL XRP BNB NEAR, pooled trades -- avg net per trade / profit factor / win rate")
    rows = {}
    for coin in ["ETH", "SOL", "XRP", "BNB", "NEAR"]:
        df = history.load(f"{coin}/USDT", "15m", start="2022-01", progress=False)
        feat = features(coin, df.index + pd.Timedelta(minutes=15), oi_lookback=96)
        feat.index = df.index
        is_mask = (df.index >= IS[0]) & (df.index < IS[1])
        for name, allowed in make_filters(feat, is_mask).items():
            for k, p in (("is", IS), ("oos", OOS)):
                rows.setdefault(name, {}).setdefault(k, []).extend(day_sim(df, allowed, *p))
    base = None
    print(f"  {'filter':34} | {'2022-2024 (in-sample)':^36} | {'2025-2026 (unseen)':^36}")
    for name, r in rows.items():
        s = [pooled(r["is"]), pooled(r["oos"])]
        if name == "no filter":
            base = s
        better = name != "no filter" and all(x["avg"] > y["avg"] for x, y in zip(s, base))
        profit = all(x["avg"] > 0 for x in s)
        cells = " | ".join(f"{x['trades']:5} tr {x['avg']:+6.3f}%/tr PF {x['pf']:4.2f} win {x['win']:4.0f}%" for x in s)
        tag = "<- PROFIT in both" if profit else ("<- less bad in both" if better else "")
        print(f"  {name:34} | {cells}  {tag}")


if __name__ == "__main__":
    main()
