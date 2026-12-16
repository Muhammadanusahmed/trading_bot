"""
Backtest one coin + one style, with the exact rules in multi/strategies.py.

Honest-by-default modelling:
- signals use CLOSED candles only; the trade is filled at the NEXT candle's open
- costs on every buy and sell: Binance fee (FEE_PERCENT) + half the coin's
  measured bid/ask spread + MULTI_SLIPPAGE_PERCENT
- if a candle touches both the stop and the target, the STOP is assumed
  first (worst case); a gap below the stop fills at the (worse) open
- day trades are force-closed at the last candle before the day end
- position size mirrors the live engine: risk RISK_PER_TRADE_PERCENT of the
  bucket to the stop, capped at MAX_POSITION_PERCENT of the bucket
"""

import math

import numpy as np

from multi import config
from multi.strategies import BAR_SECONDS, atr, entry_signals, make_plan, trading_day_id, trailing_stop


def simulate(df, style, params, extra_cost_percent=0.0, start=None, end=None,
             fee_percent=None, risk_percent=None, max_position_percent=None):
    """Returns (trades list, stats dict). extra_cost_percent = per-side cost
    on top of the fee (half spread + slippage)."""
    fee = (config.FEE_PERCENT if fee_percent is None else fee_percent) / 100
    slip = extra_cost_percent / 100
    risk = (config.RISK_PER_TRADE_PERCENT[style] if risk_percent is None else risk_percent) / 100
    max_frac = (config.MAX_POSITION_PERCENT[style] if max_position_percent is None else max_position_percent) / 100

    n = len(df)
    sig = entry_signals(df, style, params)
    atr_v = atr(df).to_numpy()
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    ts = df.index.as_unit("s").asi8  # bar open time, seconds (pandas may store ns or us)
    bar_s = BAR_SECONDS[style]

    in_range = np.ones(n, dtype=bool)
    if start is not None:
        in_range &= df.index >= _ts(start, df)
    if end is not None:
        in_range &= df.index < _ts(end, df)

    last_of_day = np.zeros(n, dtype=bool)
    if style == "day":
        day_id = trading_day_id(ts, config.DAY_END_HOUR_UTC)
        last_of_day[:-1] = day_id[1:] != day_id[:-1]
        last_of_day[-1] = True
        # no new day trade in the last DAY_LAST_ENTRY_MINUTES of the trading day
        close_t = ts + bar_s
        to_end = 86400 - ((close_t - config.DAY_END_HOUR_UTC * 3600) % 86400)
        in_range &= to_end > config.DAY_LAST_ENTRY_MINUTES * 60

    trades = []
    next_free = 0
    for i in np.flatnonzero(sig & in_range):
        if i < next_free or i + 1 >= n or not atr_v[i] > 0:
            continue
        e = i + 1
        plan = make_plan(o[e], atr_v[i], params)
        if plan["stop_price"] <= 0:
            continue
        highest_close = None
        last = min(e + plan["max_hold_bars"] - 1, n - 1)
        exit_price, reason, j = None, None, e
        for j in range(e, last + 1):
            stop = trailing_stop(plan, highest_close)
            if j > e and o[j] <= stop:
                exit_price, reason = o[j], "stop (gap)" if stop == plan["stop_price"] else "trailing"
            elif l[j] <= stop:
                exit_price, reason = stop, "stop" if stop == plan["stop_price"] else "trailing"
            elif h[j] >= plan["target_price"]:
                exit_price, reason = max(plan["target_price"], o[j]) if j > e else plan["target_price"], "target"
            elif j == last and j == e + plan["max_hold_bars"] - 1:
                exit_price, reason = c[j], "time"
            elif last_of_day[j]:
                exit_price, reason = c[j], "day end"
            if exit_price is not None:
                break
            highest_close = c[j] if highest_close is None else max(highest_close, c[j])
        if exit_price is None:   # ran out of data: close at the last close
            exit_price, reason = c[j], "end of data"

        buy = o[e] * (1 + slip)
        sell = exit_price * (1 - slip)
        net = sell * (1 - fee) / (buy * (1 + fee)) - 1
        stop_frac = (o[e] - plan["stop_price"]) / o[e]
        frac = min(risk / stop_frac, max_frac) if stop_frac > 0 else 0.0
        trades.append({
            "entry_time": df.index[e], "exit_time": df.index[j], "bars": j - e + 1,
            "entry": buy, "exit": sell, "net_pct": net * 100, "reason": reason,
            "size_frac": frac, "r_multiple": net / stop_frac if stop_frac > 0 else 0.0,
        })
        next_free = j  # a new signal on the exit candle can enter on the next one

    return trades, summarize(trades, df, start, end)


def summarize(trades, df, start=None, end=None):
    first = df.index[0] if start is None else max(df.index[0], _ts(start, df))
    last = df.index[-1] if end is None else min(df.index[-1], _ts(end, df))
    months = max((last - first).days / 30.44, 1e-9)
    if not trades:
        return {"trades": 0, "months": round(months, 1), "win_rate": 0.0, "avg_net_pct": 0.0,
                "profit_factor": 0.0, "total_return_pct": 0.0, "monthly_return_pct": 0.0,
                "max_drawdown_pct": 0.0, "avg_bars": 0.0, "avg_r": 0.0, "trades_per_month": 0.0, "exits": {}}
    nets = np.array([t["net_pct"] for t in trades]) / 100
    fracs = np.array([t["size_frac"] for t in trades])
    equity = np.cumprod(1 + fracs * nets)
    peak = np.maximum.accumulate(np.concatenate([[1.0], equity]))[1:]
    dd = (equity / peak - 1).min()
    gains, losses = nets[nets > 0].sum(), -nets[nets < 0].sum()
    exits = {}
    for t in trades:
        exits[t["reason"]] = exits.get(t["reason"], 0) + 1
    total = equity[-1] - 1
    return {
        "trades": len(trades),
        "months": round(months, 1),
        "win_rate": round(float((nets > 0).mean() * 100), 1),
        "avg_net_pct": round(float(nets.mean() * 100), 3),
        "profit_factor": round(float(gains / losses), 2) if losses > 0 else (99.0 if gains > 0 else 0.0),
        "total_return_pct": round(float(total * 100), 2),
        "monthly_return_pct": round(float(((1 + total) ** (1 / months) - 1) * 100), 3) if total > -1 else -100.0,
        "max_drawdown_pct": round(float(dd * 100), 2),
        "avg_bars": round(float(np.mean([t["bars"] for t in trades])), 1),
        "avg_r": round(float(np.mean([t["r_multiple"] for t in trades])), 3),
        "trades_per_month": round(len(trades) / months, 2),
        "exits": exits,
    }


def _ts(value, df):
    import pandas as pd
    t = pd.Timestamp(value)
    return t.tz_localize("UTC") if t.tzinfo is None and df.index.tz is not None else t


def buy_and_hold_pct(df, start=None, end=None):
    sub = df
    if start is not None:
        sub = sub[sub.index >= _ts(start, df)]
    if end is not None:
        sub = sub[sub.index < _ts(end, df)]
    if len(sub) < 2:
        return math.nan
    return round(float((sub["close"].iloc[-1] / sub["open"].iloc[0] - 1) * 100), 2)
