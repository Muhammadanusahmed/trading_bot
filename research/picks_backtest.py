"""
Backtest of the Picks bot rules on OKX history (research/picks_data.py).
  python3 research/picks_backtest.py --hist DIR     (needs pandas)

A) "Top coins" (non-meme), daily candles, whole market:
   at a daily close pick EVERY coin with rating >= RATING (TradingView-style,
   picks/rating.py), 24h volume >= MIN_QV and volume >= VOL_X x its 20-day
   average. Buy next open. Exit: stop 2 x ATR below entry (checked on the low),
   or next open after a close below EMA20, or after MAX_HOLD days.
   Size: 20% of equity per coin (less if cash is short), best rating first.
B) Meme hype trades, 1h candles, meme coins only:
   1h volume >= 3x its 24h average, +2% over 4h, 1h rating >= 0.5.
   Buy next open, stop 1.5 ATR, target 3 ATR, max 6 hours, out by day end
   (19:00 UTC). 10% of equity per trade, max 5 at once.
   CoinGecko "trending" has no history, so it is NOT in this backtest.
Costs: 0.1% fee per side + extra per side (spread/slippage): 0.1% coins, 0.15% memes.
Only coins listed on OKX today -> survivorship bias: real results would be worse.
"""

import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from picks.rules import daily_features, hourly_features  # noqa: E402
from picks.universe import MEME  # noqa: E402

FEE = 0.001


def load(path):
    df = pd.read_csv(path)
    df.index = pd.to_datetime(df.ts_ms, unit="ms", utc=True)
    return df[["open", "high", "low", "close", "volume", "quote_volume"]].astype(float)


def prep_daily(hist, sub="daily"):
    out = {}
    for p in glob.glob(os.path.join(hist, sub, "*.csv")):
        coin = os.path.basename(p)[:-4]
        df = load(p)
        if len(df) < 60:
            continue
        out[coin] = daily_features(df)
    return out


def sim_daily(data, start, end, rating_min=0.5, vol_x=1.5, min_qv=2e6, max_hold=10,
              stop_atr=2.0, per_coin=0.2, extra=0.001, btc_filter=False, include_meme=False):
    days = pd.date_range(start, end, freq="D", tz="UTC")
    btc = data.get("BTC")
    btc_ok = (btc.close > btc.close.rolling(50).mean()) if btc is not None else None
    cash, pos, trades, eq_curve, picks_per_day = 1.0, {}, [], [], []
    cost_in, cost_out = (1 + FEE) * (1 + extra), (1 - FEE) * (1 - extra)
    for d in days:
        # 1) exits at today's open (decided at yesterday's close), then stops during today
        for coin in list(pos):
            df, p = data[coin], pos[coin]
            if d not in df.index:
                continue
            row = df.loc[d]
            if p["exit_next"]:
                cash += p["qty"] * row.open * cost_out
                trades.append((p["entry_px"], row.open, p["held"], "exit signal"))
                del pos[coin]
                continue
            if row.low <= p["stop"]:
                fill = min(p["stop"], row.open)
                cash += p["qty"] * fill * cost_out
                trades.append((p["entry_px"], fill, p["held"] + 1, "stop"))
                del pos[coin]
        # 2) entries at today's open, from yesterday's close
        prev = d - pd.Timedelta(days=1)
        market_ok = True
        if btc_filter and btc_ok is not None:
            market_ok = bool(btc_ok.get(prev, False))
        cands = []
        for coin, df in data.items():
            if coin in pos or prev not in df.index or d not in df.index:
                continue
            if coin in MEME and not include_meme:
                continue
            r = df.loc[prev]
            if r.rating >= rating_min and r.quote_volume >= min_qv and (vol_x <= 0 or r.vol_x >= vol_x) and r.atr > 0:
                cands.append((r.rating, r.vol_x, coin))
        picks_per_day.append(len(cands))
        equity = cash + sum(p["qty"] * data[c].loc[prev].close for c, p in pos.items() if prev in data[c].index)
        if market_ok:
            for _, _, coin in sorted(cands, reverse=True):
                df = data[coin]
                px = df.loc[d].open
                spend = min(per_coin * equity, cash)
                if spend < 0.01 * equity:
                    break
                cash -= spend
                atr_v = df.loc[prev].atr
                pos[coin] = {"qty": spend / (px * cost_in), "entry_px": px, "stop": px - stop_atr * atr_v,
                             "held": 0, "exit_next": False}
                if df.loc[d].low <= pos[coin]["stop"]:       # stopped the same day
                    fill = pos[coin]["stop"]
                    cash += pos[coin]["qty"] * fill * cost_out
                    trades.append((px, fill, 1, "stop"))
                    del pos[coin]
        # 3) end of day: mark, decide exits for tomorrow
        value = cash
        for coin, p in pos.items():
            df = data[coin]
            if d in df.index:
                row = df.loc[d]
                p["held"] += 1
                p["last"] = row.close
                p["exit_next"] = row.close < row.ema20 or p["held"] >= max_hold
            value += p["qty"] * p.get("last", p["entry_px"])
        eq_curve.append(value)
    eq = pd.Series(eq_curve, index=days)
    nets = np.array([(b * (1 - FEE) * (1 - extra)) / (a * (1 + FEE) * (1 + extra)) - 1 for a, b, _, _ in trades]) if trades else np.array([])
    return {
        "return": (eq.iloc[-1] - 1) * 100,
        "dd": (eq / eq.cummax() - 1).min() * 100,
        "trades": len(trades),
        "win": (nets > 0).mean() * 100 if len(nets) else 0,
        "avg": nets.mean() * 100 if len(nets) else 0,
        "picks_avg": np.mean(picks_per_day),
        "zero_days": np.mean(np.array(picks_per_day) == 0) * 100,
        "max_picks": int(np.max(picks_per_day)),
    }


def bh(df, start, end):
    s = df[(df.index >= start) & (df.index <= end)]
    eq = s.close / s.open.iloc[0]
    return (eq.iloc[-1] - 1) * 100, (eq / eq.cummax() - 1).min() * 100


def sim_meme(hist, start, end, extra=0.0015, size=0.10, max_open=5, day_end_utc=19, sub="hourly"):
    rows = []
    for p in glob.glob(os.path.join(hist, sub, "*.csv")):
        coin = os.path.basename(p)[:-4]
        df = load(p)
        if len(df) < 300:
            continue
        df = hourly_features(df)
        sig = (df.vol_x >= 3) & (df.rise4 >= 2) & (df.rating >= 0.5) & (df.atr > 0)
        hours = df.index.hour
        sig &= (hours != (day_end_utc - 2) % 24)        # no entry in the last hour before day end
        o, h, l, c, a = (df[k].to_numpy() for k in ("open", "high", "low", "close", "atr"))
        idx = df.index
        i, n = 0, len(df)
        sig_a = sig.to_numpy()
        while i < n - 1:
            if not sig_a[i] or idx[i + 1] < pd.Timestamp(start, tz="UTC") or idx[i + 1] > pd.Timestamp(end, tz="UTC"):
                i += 1
                continue
            e = i + 1
            entry, stop, target = o[e], o[e] - 1.5 * a[i], o[e] + 3 * a[i]
            exit_px, j = None, e
            for j in range(e, min(e + 6, n)):
                if l[j] <= stop:
                    exit_px = min(stop, o[j]) if j > e else stop
                    break
                if h[j] >= target:
                    exit_px = max(target, o[j]) if j > e else target
                    break
                if idx[j].hour == (day_end_utc - 1) % 24:
                    exit_px = c[j]
                    break
            if exit_px is None:
                exit_px = c[j]
            net = exit_px * (1 - FEE) * (1 - extra) / (entry * (1 + FEE) * (1 + extra)) - 1
            rows.append((idx[e], idx[j], coin, net))
            i = j + 1
    if not rows:
        return {"trades": 0}
    t = pd.DataFrame(rows, columns=["entry", "exit", "coin", "net"]).sort_values("entry")
    # portfolio: size% of equity per trade, at most max_open at the same time
    eq, open_until, taken = 1.0, [], []
    for r in t.itertuples():
        open_until = [x for x in open_until if x > r.entry]
        if len(open_until) >= max_open:
            continue
        open_until.append(r.exit)
        eq *= 1 + size * r.net
        taken.append((r.entry, eq, r.net))
    curve = pd.Series([x[1] for x in taken])
    nets = np.array([x[2] for x in taken])
    g, l_ = nets[nets > 0].sum(), -nets[nets < 0].sum()
    return {"trades": len(nets), "return": (eq - 1) * 100, "dd": (curve / curve.cummax() - 1).min() * 100,
            "win": (nets > 0).mean() * 100, "avg": nets.mean() * 100, "pf": g / l_ if l_ else 99,
            "coins": t.coin.nunique()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hist", required=True)
    ap.add_argument("--source", default="binance", choices=["binance", "okx"])
    a = ap.parse_args()
    dsub, hsub = ("daily_binance", "hourly_binance") if a.source == "binance" else ("daily", "hourly")
    data = prep_daily(a.hist, dsub)
    print(f"{len(data)} coins (daily, {a.source}, listed today)\n")
    periods = [("Sep 2023 - Dec 2024", "2023-09-01", "2024-12-31"), ("Jan 2025 - Dec 2026", "2025-01-01", "2026-12-24")]
    variants = [
        ("A1 rating>=0.5 only", dict(vol_x=0)),
        ("A2 rating>=0.5 + volume 1.5x (main)", dict()),
        ("A3 A2 + only when BTC > 50-day avg", dict(btc_filter=True)),
        ("A4 A2 incl. memes (daily)", dict(include_meme=True)),
        ("A5 A2 but rating>=0.7", dict(rating_min=0.7)),
    ]
    for pname, s, e in periods:
        r_bh, dd_bh = bh(data["BTC"], s, e)
        print(f"=== {pname} ===   BTC buy&hold {r_bh:+.1f}% (max drop {dd_bh:.1f}%)")
        for vname, kw in variants:
            r = sim_daily(data, s, e, **kw)
            print(f"  {vname:40} {r['return']:+8.1f}%  max drop {r['dd']:6.1f}%  trades {r['trades']:4}  win {r['win']:3.0f}%"
                  f"  avg/trade {r['avg']:+5.2f}%  picks/day {r['picks_avg']:.1f} (0 picks on {r['zero_days']:.0f}% of days, max {r['max_picks']})")
        print()
    print("=== B) Meme hype trades (1h, no 'trending' data) ===")
    for pname, s, e in (("Jul 2024 - Jun 2025", "2024-07-01", "2025-06-30"), ("Jul 2025 - Dec 2026", "2025-07-01", "2026-12-24")):
        r = sim_meme(a.hist, s, e, sub=hsub)
        if not r["trades"]:
            print(f"  {pname}: no trades")
            continue
        print(f"  {pname:22} {r['return']:+7.1f}%  max drop {r['dd']:6.1f}%  trades {r['trades']:4}  win {r['win']:3.0f}%"
              f"  avg/trade {r['avg']:+5.2f}%  PF {r['pf']:.2f}  ({r['coins']} coins)")


if __name__ == "__main__":
    main()
