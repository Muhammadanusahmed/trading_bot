"""
Multi-coin market analyst (service: crypto-multi_analyst).

Once per new daily candle (shortly after 00:00 UTC) it:
 1. downloads ~400 closed daily candles for every coin in config.UNIVERSE,
    plus futures funding and the all-accounts long/short ratio (public, no key)
 2. measures each coin (multi/factors.py): volatility, trend vs its 50-day
    average, coin regime up/down/sideways, strength vs BTC, taker-buy trend
 3. decides the market regime: risk_on when BTC closes above its 50-day average
 4. scores coins with the robust score and asks the selector and risk manager
    for the smart_mix plan
 5. writes data/multi/market_view.json (the decision agent reads it)
 6. records news counts per coin, CoinGecko trending and Fear & Greed in
    data/multi/attention_log.jsonl (no free history exists; this builds one)
 7. updates the paper lab (multi/lab.py)

It never places orders.   Run: python -m multi.analyst   (--once for one run)
"""

import json
import sys
import time

from agent_status import append_jsonl, heartbeat
from email_utils import alert_error
from multi import config, factors, lab, marketdata, risk_manager, selector


def news_counts(now):
    counts = {}
    if not config.COIN_NEWS_LOG.exists():
        return counts
    cutoff = now - 86400
    with open(config.COIN_NEWS_LOG) as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("epoch", 0) >= cutoff:
                for s in rec.get("coins", []):
                    counts[s] = counts.get(s, 0) + 1
    return counts


def build_view(get=marketdata.http_json, now=None):
    now = now or time.time()
    candles, errors = {}, []
    for s in config.UNIVERSE:
        try:
            df = marketdata.daily_candles(s, get=get, now=now)
            if len(df) >= 60:
                candles[s] = df
        except Exception as e:
            errors.append(f"{s}: {e}")
    if "BTC/USDT" not in candles:
        raise RuntimeError(f"no BTC candles: {errors[:3]}")
    btc = candles["BTC/USDT"]["close"]
    as_of = btc.index[-1]
    measures = {}
    for s, df in candles.items():
        if df.index[-1] != as_of:
            errors.append(f"{s}: last candle {df.index[-1].date()} != {as_of.date()}")
            continue
        m = factors.coin_measures(df, btc_close=btc)
        m["fund7"] = marketdata.funding_7d(s, get=get)
        m["crowd"] = marketdata.crowd_7d(s, get=get)
        measures[s] = m
    alts = {s: m for s, m in measures.items() if s != "BTC/USDT"}
    scores = factors.score(alts, factors.ROBUST_WEIGHTS)
    mom = factors.score(alts, factors.MOMENTUM_WEIGHTS)
    fg = marketdata.fear_greed(get=get)
    market = factors.market_regime(measures["BTC/USDT"], factors.altseason_index(measures), fg)
    view = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now)),
            "as_of": str(as_of.date()), "as_of_weekday": int(as_of.weekday()),
            "as_of_week": f"{as_of.isocalendar()[0]}-W{as_of.isocalendar()[1]:02d}",
            "market": market, "coins": measures, "scores": scores, "momentum_scores": mom, "errors": errors}
    weeks = lab.load_weeks()
    view["smart_mix_plan"], view["plan_notes"] = risk_manager.plan(view, weeks)
    view["allowed"] = {}
    for strat in ("swing_breakout", "day_breakout"):
        view["allowed"][strat] = {s: selector.entry_allowed(strat, market, m["regime"], weeks)[0] for s, m in measures.items()}
    view["halts"] = risk_manager.halts()
    return view, fg


def write_view(view):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.MARKET_VIEW_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(view, indent=1, default=str))
    tmp.replace(config.MARKET_VIEW_FILE)


def run_once(get=marketdata.http_json, now=None):
    now = now or time.time()
    view, fg = build_view(get=get, now=now)
    write_view(view)
    append_jsonl(config.ATTENTION_LOG, {"date": view["as_of"], "news_24h": news_counts(now),
                                        "trending": marketdata.trending(get=get), "fear_greed": fg})
    summary = lab.update(view, halted=bool(view["halts"]))
    mk = view["market"]
    top = factors.top_coins(view["coins"], view["scores"], config.ALT_COUNT)
    print(f"{view['as_of']}: {'RISK ON' if mk['risk_on'] else 'RISK OFF'} (BTC {mk['btc_vs_sma50_pct']}% vs 50d avg), "
          f"altseason {mk['altseason_pct']}%, top alts above trend: {top or 'none'}, plan {view['smart_mix_plan'] or 'all USDT'}"
          + (f", lab rebalanced" if summary and summary.get('rebalanced') else ""))
    return view


def latest_closed_day(now):
    return time.strftime("%Y-%m-%d", time.gmtime(now - 86400))


def current_view_day():
    try:
        return json.loads(config.MARKET_VIEW_FILE.read_text()).get("as_of")
    except (OSError, ValueError):
        return None


if __name__ == "__main__":
    if "--once" in sys.argv:
        run_once()
        sys.exit(0)
    print(f"Multi-coin market analyst, checking every {config.ANALYST_CHECK_SECONDS}s for a new daily candle")
    while True:
        try:
            now = time.time()
            if current_view_day() != latest_closed_day(now):
                run_once(now=now)
            heartbeat("multi_analyst", as_of=current_view_day())
        except Exception as e:
            print(f"Error: {e}")
            heartbeat("multi_analyst", "error", e)
            alert_error("multi_analyst", e)
        time.sleep(config.ANALYST_CHECK_SECONDS)
