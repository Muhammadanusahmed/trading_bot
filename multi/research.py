"""
Research all coins in the universe, rank them, and pick which ones each
style (day / swing) may trade. Run it by hand; nothing trades until it has
written data/multi/selection.json.

    python -m multi.research            # full run (downloads history the first time)
    python -m multi.research --offline  # no live spread/volume check (uses history only)

Steps
 1. Safety filter: meme/hype tokens are refused (config.MEME_BLOCKLIST); the
    coin must be listed on Binance spot, have >= MIN_HISTORY_DAYS of
    history, enough 24h volume and a tight bid/ask spread.
 2. Risk: daily volatility, worst day, max drawdown (last 2 years), and the
    correlation of every pair of coins (last 365 days).
 3. Cost: Binance fee + half the live spread + slippage, per buy and per sell.
 4. Parameters: each style's small parameter grid is tested on ALL eligible
    coins together on the in-sample years only; the best one is used for
    every coin (no per-coin tuning).
 5. Backtest each coin with those parameters, separately on in-sample and
    out-of-sample (later, unseen) data. A coin/style PASSES only if it was
    profitable after costs in both, with enough trades, a profit factor of
    at least MIN_PROFIT_FACTOR and a drawdown within MAX_DRAWDOWN_PERCENT.
 6. Score the coins that passed (profit 35%, profit chance 20%, risk 25%,
    cost/liquidity 20%) and pick, best first, up to MAX_COINS_PER_STYLE
    coins per style, skipping a coin that moves almost the same as one
    already picked (correlation above MAX_CORRELATION). Fewer coins than
    the maximum is fine; no coin is forced in.

Outputs (data/multi/research/):
  coin_report.csv      every coin, every number, pass/fail and why
  param_search.csv     the parameter grid results (in-sample, pooled)
  correlation.csv      daily-return correlation matrix
  REPORT.md            short readable summary
  ../selection.json    what the live decision agent trades
"""

import argparse
import json
import math
import os
import time

import numpy as np
import pandas as pd

from multi import config, history
from multi.backtest import buy_and_hold_pct, simulate
from multi.strategies import PARAM_GRID, TIMEFRAME

MIN_TRADES = {"day": {"is": int(os.environ.get("MULTI_DAY_MIN_TRADES_IS", 60)), "oos": int(os.environ.get("MULTI_DAY_MIN_TRADES_OOS", 40))},
              "swing": {"is": int(os.environ.get("MULTI_SWING_MIN_TRADES_IS", 8)), "oos": int(os.environ.get("MULTI_SWING_MIN_TRADES_OOS", 5))}}
MIN_PROFIT_FACTOR = float(os.environ.get("MULTI_MIN_PROFIT_FACTOR", 1.15))
MAX_DRAWDOWN_PERCENT = float(os.environ.get("MULTI_MAX_DRAWDOWN_PERCENT", 20))
WEIGHTS = {"profit": 0.35, "chance": 0.20, "risk": 0.25, "cost": 0.20}
DEFAULT_SPREAD_PERCENT = 0.05   # used only with --offline, and flagged in the report


def live_market_data(symbols):
    """Spread, 24h volume and order-book depth from Binance public data (no keys)."""
    import ccxt
    ex = getattr(ccxt, config.EXCHANGE)({"options": {"fetchMarkets": ["spot"]}, "enableRateLimit": True})
    markets = ex.load_markets()
    tickers = ex.fetch_tickers([s for s in symbols if s in markets])
    out = {}
    for s in symbols:
        m = markets.get(s)
        if not m or not m.get("active", True) or not m.get("spot", True):
            out[s] = {"listed": False}
            continue
        t = tickers.get(s, {})
        row = {"listed": True, "quote_volume_24h": t.get("quoteVolume") or 0.0}
        try:
            ob = ex.fetch_order_book(s, limit=50)
            bid, ask = ob["bids"][0][0], ob["asks"][0][0]
            mid = (bid + ask) / 2
            row["spread_pct"] = (ask - bid) / mid * 100
            # USDT available within 0.5% of the mid price, the smaller side
            bid_depth = sum(p * q for p, q in ob["bids"] if p >= mid * 0.995)
            ask_depth = sum(p * q for p, q in ob["asks"] if p <= mid * 1.005)
            row["depth_0_5pct_usdt"] = min(bid_depth, ask_depth)
        except Exception as e:
            print(f"  order book {s} failed: {e}")
        out[s] = row
        time.sleep(0.1)
    return out


def risk_metrics(daily):
    last_year = daily[daily.index >= daily.index[-1] - pd.Timedelta(days=365)]
    rets = last_year["close"].pct_change().dropna()
    two_years = daily[daily.index >= daily.index[-1] - pd.Timedelta(days=730)]["close"]
    dd = (two_years / two_years.cummax() - 1).min()
    return {
        "daily_vol_pct": round(float(rets.std() * 100), 2),
        "annual_vol_pct": round(float(rets.std() * math.sqrt(365) * 100), 1),
        "worst_day_pct": round(float(rets.min() * 100), 1),
        "max_drawdown_2y_pct": round(float(dd * 100), 1),
        "avg_quote_volume_30d": float(daily["quote_volume"].iloc[-30:].mean()),
    }


def pick_params(style, data, costs):
    """Best parameter set on in-sample data, pooled over all eligible coins."""
    rows = []
    for k, params in enumerate(PARAM_GRID[style]):
        nets, n_coins_pos = [], 0
        for sym, df in data.items():
            trades, st = simulate(df, style, params, costs[sym], end=config.OUT_OF_SAMPLE_START)
            nets += [t["net_pct"] for t in trades]
            n_coins_pos += st["avg_net_pct"] > 0
        nets = np.array(nets)
        gains, losses = nets[nets > 0].sum(), -nets[nets < 0].sum()
        rows.append({"style": style, "set": k, **{p: params[p] for p in ("breakout_bars", "stop_atr", "target_atr", "vol_mult", "trail_atr")},
                     "trades": len(nets), "avg_net_pct": round(float(nets.mean()), 4) if len(nets) else 0.0,
                     "profit_factor": round(float(gains / losses), 3) if losses > 0 else 0.0,
                     "coins_profitable": n_coins_pos})
        print(f"  {style} set {k + 1}/{len(PARAM_GRID[style])}: trades={len(nets)} avg={rows[-1]['avg_net_pct']}% PF={rows[-1]['profit_factor']}")
    grid = pd.DataFrame(rows)
    # most coins profitable first, then the best average trade
    best = grid.sort_values(["coins_profitable", "avg_net_pct"], ascending=False).iloc[0]
    return PARAM_GRID[style][int(best["set"])], grid


def pct_rank(series, higher_is_better=True):
    if len(series) <= 1:
        return pd.Series(1.0, index=series.index)
    r = series.rank(pct=True, ascending=higher_is_better)
    return (r - r.min()) / (r.max() - r.min()) if r.max() > r.min() else r * 0 + 1.0


def score_and_select(report, style, corr):
    ok = report[(report["style"] == style) & report["passed"]].copy()
    if ok.empty:
        return ok, []
    ok["s_profit"] = pct_rank(ok["oos_monthly_return_pct"])
    ok["s_chance"] = (pct_rank(ok["oos_win_rate"]) + pct_rank(ok["oos_profit_factor"])) / 2
    ok["s_risk"] = (pct_rank(ok["oos_max_drawdown_pct"]) + pct_rank(ok["daily_vol_pct"], higher_is_better=False)) / 2
    ok["s_cost"] = (pct_rank(ok["cost_per_side_pct"], higher_is_better=False) + pct_rank(np.log10(ok["quote_volume_24h"] + 1))) / 2
    ok["score"] = (WEIGHTS["profit"] * ok["s_profit"] + WEIGHTS["chance"] * ok["s_chance"]
                   + WEIGHTS["risk"] * ok["s_risk"] + WEIGHTS["cost"] * ok["s_cost"]).round(3)
    ok = ok.sort_values("score", ascending=False)
    chosen = []
    for _, row in ok.iterrows():
        if len(chosen) >= config.MAX_COINS_PER_STYLE:
            break
        too_close = [c for c in chosen if row["symbol"] in corr.index and c in corr.columns
                     and corr.loc[row["symbol"], c] > config.MAX_CORRELATION]
        if too_close:
            ok.loc[row.name, "note"] = f"skipped: moves like {too_close[0]} (corr {corr.loc[row['symbol'], too_close[0]]:.2f})"
            continue
        chosen.append(row["symbol"])
    return ok, chosen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="skip the live spread/volume check")
    ap.add_argument("--styles", default="day,swing")
    args = ap.parse_args()
    styles = [s for s in args.styles.split(",") if s in config.BUCKETS]
    config.RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
    symbols = list(config.UNIVERSE)
    print(f"Universe: {len(symbols)} coins (meme/hype tokens excluded): {', '.join(config.base_asset(s) for s in symbols)}")

    live = {}
    if not args.offline:
        print("Checking live spread / volume on Binance ...")
        live = live_market_data(symbols)

    print("Loading daily history ...")
    daily = {s: history.load(s, "1d", config.SWING_RESEARCH_START) for s in symbols}
    rows, eligible = {}, []
    now = pd.Timestamp.now(tz="UTC")
    for s in symbols:
        info = {"symbol": s, "coin": config.base_asset(s)}
        reasons = []
        d = daily.get(s)
        lv = live.get(s, {})
        if lv.get("listed") is False:
            reasons.append("not listed / not active on Binance spot")
        if d is None or len(d) < 60:
            reasons.append("no history on Binance")
        else:
            info["first_candle"] = str(d.index[0].date())
            info["history_days"] = int((now - d.index[0]).days)
            info.update(risk_metrics(d))
            if info["history_days"] < config.MIN_HISTORY_DAYS:
                reasons.append(f"too new ({info['history_days']} days listed, need {config.MIN_HISTORY_DAYS})")
        info["quote_volume_24h"] = lv.get("quote_volume_24h") or info.get("avg_quote_volume_30d") or 0.0
        info["spread_pct"] = lv.get("spread_pct", DEFAULT_SPREAD_PERCENT)
        info["spread_source"] = "live" if "spread_pct" in lv else "assumed"
        info["depth_0_5pct_usdt"] = lv.get("depth_0_5pct_usdt")
        info["cost_per_side_pct"] = round(config.FEE_PERCENT + info["spread_pct"] / 2 + config.SLIPPAGE_PERCENT, 4)
        info["round_trip_cost_pct"] = round(2 * info["cost_per_side_pct"], 4)
        if info["quote_volume_24h"] < config.MIN_QUOTE_VOLUME_USDT:
            reasons.append(f"low liquidity (24h volume {info['quote_volume_24h'] / 1e6:.1f}M USDT)")
        if info["spread_pct"] > config.MAX_SPREAD_PERCENT:
            reasons.append(f"wide spread {info['spread_pct']:.3f}%")
        info["safety_reasons"] = "; ".join(reasons)
        rows[s] = info
        if not reasons:
            eligible.append(s)
    print(f"{len(eligible)} of {len(symbols)} coins pass the safety/liquidity filter.")

    # correlation of daily returns, last 365 days
    closes = pd.DataFrame({s: daily[s]["close"] for s in symbols if daily.get(s) is not None})
    closes = closes[closes.index >= closes.index[-1] - pd.Timedelta(days=365)]
    corr = closes.pct_change(fill_method=None).corr().round(3)
    corr.to_csv(config.RESEARCH_DIR / "correlation.csv")

    costs = {s: rows[s]["cost_per_side_pct"] - config.FEE_PERCENT for s in symbols}  # simulate() adds the fee itself
    report_rows, grids, chosen_params = [], [], {}
    for style in styles:
        print(f"\n== {style.upper()} ({TIMEFRAME[style]} candles) ==")
        if style == "swing":
            data = {s: daily[s] for s in eligible}
        else:
            data = {}
            for s in eligible:
                df = history.load(s, TIMEFRAME[style], config.RESEARCH_START)
                if df is not None:
                    data[s] = df
        if not data:
            print("  no eligible coin has data")
            continue
        params, grid = pick_params(style, data, costs)
        grids.append(grid)
        chosen_params[style] = params
        print(f"  chosen parameters: {params}")
        for s in symbols:
            r = {"style": style, **rows[s]}
            fail = [rows[s]["safety_reasons"]] if rows[s]["safety_reasons"] else []
            if s in data:
                df = data[s]
                _, ins = simulate(df, style, params, costs[s], end=config.OUT_OF_SAMPLE_START)
                _, oos = simulate(df, style, params, costs[s], start=config.OUT_OF_SAMPLE_START)
                for tag, st in (("is", ins), ("oos", oos)):
                    for k, v in st.items():
                        if k != "exits":
                            r[f"{tag}_{k}"] = v
                r["oos_exits"] = json.dumps(oos["exits"])
                r["oos_buy_hold_pct"] = buy_and_hold_pct(df, start=config.OUT_OF_SAMPLE_START)
                if ins["trades"] < MIN_TRADES[style]["is"] or oos["trades"] < MIN_TRADES[style]["oos"]:
                    fail.append(f"too few trades (in-sample {ins['trades']}, out-of-sample {oos['trades']})")
                if ins["avg_net_pct"] <= 0:
                    fail.append(f"lost money in-sample ({ins['avg_net_pct']:.3f}%/trade)")
                if oos["avg_net_pct"] <= 0:
                    fail.append(f"lost money out-of-sample ({oos['avg_net_pct']:.3f}%/trade)")
                if oos["profit_factor"] < MIN_PROFIT_FACTOR:
                    fail.append(f"profit factor {oos['profit_factor']} < {MIN_PROFIT_FACTOR}")
                if oos["max_drawdown_pct"] < -MAX_DRAWDOWN_PERCENT:
                    fail.append(f"drawdown {oos['max_drawdown_pct']}% worse than -{MAX_DRAWDOWN_PERCENT}%")
            elif not fail:
                fail.append("no candle data for this timeframe")
            r["passed"] = not fail
            r["fail_reasons"] = "; ".join(fail)
            report_rows.append(r)

    report = pd.DataFrame(report_rows)
    selection = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
                 "out_of_sample_start": config.OUT_OF_SAMPLE_START, "params": chosen_params, "styles": {}}
    scored = []
    for style in styles:
        if report.empty or style not in chosen_params:
            selection["styles"][style] = []
            continue
        ok, chosen = score_and_select(report, style, corr)
        scored.append(ok)
        selection["styles"][style] = [
            {"symbol": s, "score": float(ok.loc[ok["symbol"] == s, "score"].iloc[0]),
             "oos_monthly_return_pct": float(ok.loc[ok["symbol"] == s, "oos_monthly_return_pct"].iloc[0]),
             "oos_win_rate": float(ok.loc[ok["symbol"] == s, "oos_win_rate"].iloc[0]),
             "oos_profit_factor": float(ok.loc[ok["symbol"] == s, "oos_profit_factor"].iloc[0]),
             "cost_per_side_pct": float(ok.loc[ok["symbol"] == s, "cost_per_side_pct"].iloc[0])}
            for s in chosen]
    if scored:
        sc = pd.concat(scored)[["style", "symbol", "score", "s_profit", "s_chance", "s_risk", "s_cost"] + (["note"] if "note" in pd.concat(scored) else [])]
        report = report.merge(sc, on=["style", "symbol"], how="left")
    report.to_csv(config.RESEARCH_DIR / "coin_report.csv", index=False)
    if grids:
        pd.concat(grids).to_csv(config.RESEARCH_DIR / "param_search.csv", index=False)
    config.SELECTION_FILE.write_text(json.dumps(selection, indent=2))
    write_markdown(report, selection, styles)

    print("\n================ RESULT ================")
    for style in styles:
        picks = selection["styles"].get(style, [])
        print(f"{style.upper()}: {len(picks)} coin(s) selected -> " + (", ".join(p["symbol"] for p in picks) or "NONE (this style stays off)"))
    print(f"Full report: {config.RESEARCH_DIR / 'REPORT.md'}")
    print(f"Selection:   {config.SELECTION_FILE}")


def write_markdown(report, selection, styles):
    lines = [f"# Multi-coin research - {selection['generated_at']} UTC", "",
             f"Out-of-sample (unseen) period starts {selection['out_of_sample_start']}. "
             "Numbers are after Binance fees, spread and slippage. Past results do not guarantee future profit.", ""]
    for style in styles:
        picks = selection["styles"].get(style, [])
        lines += [f"## {style.upper()} - {len(picks)} selected", "",
                  f"Parameters: `{json.dumps(selection['params'].get(style))}`", ""]
        if picks:
            lines += ["| Coin | Score | Monthly % (OOS) | Win rate | Profit factor | Cost/side % |", "|---|---|---|---|---|---|"]
            lines += [f"| {p['symbol']} | {p['score']} | {p['oos_monthly_return_pct']} | {p['oos_win_rate']} | {p['oos_profit_factor']} | {p['cost_per_side_pct']} |" for p in picks]
        else:
            lines.append("No coin passed - this style will NOT trade.")
        if not report.empty and "note" in report:
            skipped = report[(report["style"] == style) & report["passed"] & report["note"].notna()]
            if len(skipped):
                lines += ["", "Passed the backtest but not picked (diversification):", ""]
                lines += [f"- {r.symbol} (score {r.score}): {r.note}" for r in skipped.itertuples()]
        if not report.empty and "oos_trades" in report:
            tested = report[(report["style"] == style) & report["oos_trades"].notna()]
            if len(tested):
                lines += ["", "Backtest detail, unseen period (size as the live bot would trade):", "",
                          "| Coin | Pass | Trades | Avg/trade % | Win % | PF | Bot total % | Bot max DD % | Buy&hold % |",
                          "|---|---|---|---|---|---|---|---|---|"]
                lines += [f"| {r.symbol} | {'yes' if r.passed else 'no'} | {int(r.oos_trades)} | {r.oos_avg_net_pct} | {r.oos_win_rate} | "
                          f"{r.oos_profit_factor} | {r.oos_total_return_pct} | {r.oos_max_drawdown_pct} | {r.oos_buy_hold_pct} |"
                          for r in tested.itertuples()]
        if not report.empty:
            sub = report[(report["style"] == style) & ~report["passed"]]
            if len(sub):
                lines += ["", "Rejected:", ""] + [f"- {r.symbol}: {r.fail_reasons}" for r in sub.itertuples()]
        lines.append("")
    (config.RESEARCH_DIR / "REPORT.md").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
