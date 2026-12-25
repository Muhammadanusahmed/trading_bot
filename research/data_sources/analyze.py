"""
First checks on the downloaded free data (2026-12-26). Needs pandas.
  python3 research/data_sources/analyze.py [--data DIR]
Prints three things:
 1. how far OKX / Bybit / Coinbase daily closes are from Binance
 2. do Bitcoin ETF flows (Farside) help predict BTC's next day / next week?
 3. do Fear & Greed extremes help?
All tests: signal only from data known BEFORE the trade, 0.1% fee per side,
two separate periods (an idea must work in both).
"""

import argparse
import os

import numpy as np
import pandas as pd

FEE = 0.001


def candles(d, name):
    p = os.path.join(d, name)
    if not os.path.exists(p):
        return None
    df = pd.read_csv(p)
    df.index = pd.to_datetime(df.open_time_ms, unit="ms", utc=True).dt.normalize()
    return df[~df.index.duplicated()].sort_index()


def price_gaps(d):
    print("\n1) Daily close difference vs Binance (BTC/ETH/SOL/XRP/BNB)")
    print(f"{'coin':5} {'exchange':9} {'days':>5} {'avg diff %':>10} {'days >0.5%':>10} {'max %':>7}  from")
    for c in ["BTC", "ETH", "SOL", "XRP", "BNB"]:
        b = candles(d, f"binance_{c}_1d.csv")
        for ex in ("okx", "bybit", "coinbase"):
            o = candles(d, f"{ex}_{c}_1d.csv")
            if b is None or o is None:
                continue
            j = pd.concat([b.close, o.close], axis=1, keys=["b", "o"]).dropna()
            j = j[j.index < j.index.max()]          # skip today's unfinished candle
            gap = (j.o / j.b - 1).abs() * 100
            recent = gap[gap.index >= "2024-01-01"]
            print(f"{c:5} {ex:9} {len(gap):5} {gap.mean():10.3f} {(gap > 0.5).mean() * 100:9.1f}% {gap.max():7.2f}  {j.index[0].date()}"
                  f"   | since 2024: avg {recent.mean():.3f}%, >0.5% on {(recent > 0.5).mean() * 100:.1f}% of days")


def run(pos, ret):
    """pos: 0/1 per day (decided before the day), ret: that day's open->close... we use close->close."""
    pos = pos.reindex(ret.index).fillna(0)
    trades = pos.diff().abs().fillna(pos.iloc[0])
    eq = (1 + pos * ret - trades * FEE).cumprod()
    dd = (eq / eq.cummax() - 1).min()
    return eq.iloc[-1] - 1, dd, int(trades.sum()), pos.mean()


def show(label, pos, ret):
    tot, dd, n, expo = run(pos, ret)
    bh = (1 + ret).prod() - 1
    bh_dd = ((1 + ret).cumprod() / (1 + ret).cumprod().cummax() - 1).min()
    print(f"   {label:34} bot {tot * 100:+7.1f}% (DD {dd * 100:6.1f}%, {n:3} trades, in market {expo * 100:3.0f}%)"
          f" | buy&hold {bh * 100:+7.1f}% (DD {bh_dd * 100:6.1f}%)")


def etf(d):
    p = os.path.join(d, "farside_btc_etf_flows.csv")
    b = candles(d, "binance_BTC_1d.csv")
    if not os.path.exists(p) or b is None:
        print("\n2) ETF: data missing")
        return
    f = pd.read_csv(p)
    f.index = pd.to_datetime(f.time_ms, unit="ms", utc=True)
    flow = pd.to_numeric(f.total_musd, errors="coerce").dropna()
    ret = b.close.pct_change()
    # A US trading day's flow is published that night (after 00:00 UTC some days),
    # so it is used from the SECOND UTC day after it (lag 2) - safe. Weekends keep
    # the last known flow.
    daily = flow.reindex(ret.index).ffill()
    known = daily.shift(2)
    fwd1 = ret
    fwd7 = (b.close.shift(-6) / b.close.shift(1) - 1)       # day t .. t+6
    print("\n2) Bitcoin ETF net flow (Farside, million $) -> BTC return")
    for name, lo, hi in (("2024", "2024-01-13", "2024-12-31"), ("2025-now", "2025-01-01", "2026-12-31")):
        m = (ret.index >= lo) & (ret.index <= hi)
        k, r1, r7 = known[m], fwd1[m], fwd7[m]
        q = pd.qcut(k, 5, labels=["big outflow", "outflow", "small", "inflow", "big inflow"], duplicates="drop")
        print(f" {name}: avg BTC return after each flow group (flow known 2 days before)")
        t = pd.DataFrame({"g": q, "next day %": r1 * 100, "next 7 days %": r7 * 100}).groupby("g", observed=True).agg(["mean", "count"])
        for g, row in t.iterrows():
            print(f"   {g:12} next day {row[('next day %', 'mean')]:+6.2f}%   next 7 days {row[('next 7 days %', 'mean')]:+6.2f}%   ({int(row[('next day %', 'count')])} days)")
        show("hold BTC only if last flow > 0", (k > 0).astype(float), ret[m])
        show("hold if 5-day flow sum > 0", (daily.rolling(5).sum().shift(2)[m] > 0).astype(float), ret[m])


def fear_greed(d):
    p = os.path.join(d, "fear_greed.csv")
    b = candles(d, "binance_BTC_1d.csv")
    if not os.path.exists(p) or b is None:
        print("\n3) F&G: data missing")
        return
    g = pd.read_csv(p)
    g.index = pd.to_datetime(g.time_ms, unit="ms", utc=True).dt.normalize()
    v = g.value[~g.index.duplicated()].sort_index()
    ret = b.close.pct_change()
    known = v.reindex(ret.index).shift(1)      # yesterday's index value, known at the start of today
    fwd7 = (b.close.shift(-6) / b.close.shift(1) - 1)
    print("\n3) Fear & Greed (alternative.me) -> BTC return")
    for name, lo, hi in (("2018-2022", "2018-02-02", "2022-12-31"), ("2023-now", "2023-01-01", "2026-12-31")):
        m = (ret.index >= lo) & (ret.index <= hi)
        k = known[m]
        grp = pd.cut(k, [-1, 20, 40, 60, 80, 101], labels=["extreme fear <=20", "fear 21-40", "neutral 41-60", "greed 61-80", "extreme greed >80"])
        t = pd.DataFrame({"g": grp, "r7": fwd7[m] * 100}).groupby("g", observed=True).r7.agg(["mean", "count"])
        print(f" {name}: avg BTC return over the next 7 days")
        for gname, row in t.iterrows():
            print(f"   {gname:18} {row['mean']:+6.2f}%  ({int(row['count'])} days)")
        hold_fear = pd.Series(np.nan, index=k.index)
        hold_fear[k <= 20] = 1
        hold_fear[k >= 50] = 0
        show("buy at <=20, sell back at >=50", hold_fear.ffill().fillna(0), ret[m])
        show("stay out when greed >80", (k <= 80).astype(float), ret[m])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    a = ap.parse_args()
    price_gaps(a.data)
    etf(a.data)
    fear_greed(a.data)


if __name__ == "__main__":
    main()
