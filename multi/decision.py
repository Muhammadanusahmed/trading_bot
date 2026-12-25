"""
Multi-coin Layer 3 - Decision Agent.

For every coin that multi/research.py selected (data/multi/selection.json),
for each style (day / swing), it checks the latest CLOSED candle with the
entry rule in multi/strategies.py and writes data/multi/decisions.json:

  {"timestamp": ..., "items": {"day:SOL/USDT": {
       "signal": true/false,          # breakout on the latest closed candle
       "signal_bar_time": epoch,      # close time of that candle (each signal is used once)
       "bar_close": ..., "atr": ..., "params": {...},
       "blocked": "reason" or null,   # anomaly / market caution: no NEW entry
       "exit_now": "reason" or null,  # coin-specific anomaly: close the position
       "headlines": [...]}}}          # recent news naming this coin, for context

Like the BTC bot, deciding and executing are separate processes: this file
never places orders, multi/execution.py never computes signals.

Run: python -m multi.decision
"""

import calendar
import json
import time

import ccxt

from agent_status import append_jsonl, heartbeat
from email_utils import alert_error
from multi import config, selector
from multi.lab import load_weeks
from multi.strategies import BAR_SECONDS, TIMEFRAME, atr, bars_needed, entry_signals

import pandas as pd

NEWS_LOOKBACK_HOURS = 6


def load_selection():
    if not config.SELECTION_FILE.exists():
        return None
    return config.apply_day_override(json.loads(config.SELECTION_FILE.read_text()))



def active_flags(now=None):
    """Anomaly flags younger than FLAG_MAX_AGE_MINUTES: (coin flags, market flag)."""
    now = now or time.time()
    if not config.FLAGS_FILE.exists():
        return {}, None
    try:
        flags = json.loads(config.FLAGS_FILE.read_text())
    except ValueError:
        return {}, None
    max_age = config.FLAG_MAX_AGE_MINUTES * 60
    coins = {s: f for s, f in (flags.get("coins") or {}).items() if now - f.get("timestamp", 0) <= max_age}
    market = flags.get("market")
    if market and now - market.get("timestamp", 0) > max_age:
        market = None
    return coins, market


def load_market_view(now=None):
    """market_view.json from multi/analyst.py if it is fresh, else None (selector then stays out of the way)."""
    now = now or time.time()
    try:
        view = json.loads(config.MARKET_VIEW_FILE.read_text())
    except (OSError, ValueError):
        return None
    try:
        made = calendar.timegm(time.strptime(view["generated_at"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, ValueError):
        return None
    return view if now - made <= config.MARKET_VIEW_MAX_AGE_HOURS * 3600 else None


def selector_block(style, symbol, view, lab_weeks):
    """Reason the strategy selector refuses a NEW entry for this coin/style, or None."""
    if not config.USE_SELECTOR:
        return None
    if view is None:
        return None   # no fresh market view: old behaviour (logged in decisions.json as selector: "no market view")
    coin = (view.get("coins") or {}).get(symbol) or {}
    ok, why = selector.entry_allowed(f"{style}_breakout", view.get("market") or {}, coin.get("regime"), lab_weeks)
    return None if ok else f"selector: {why}"


def coin_headlines(now=None):
    """symbol -> recent headlines that name it (written by multi/collector.py)."""
    now = now or time.time()
    out = {}
    if not config.COIN_NEWS_LOG.exists():
        return out
    cutoff = now - NEWS_LOOKBACK_HOURS * 3600
    with open(config.COIN_NEWS_LOG) as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("epoch", 0) < cutoff:
                continue
            for s in rec.get("coins", []):
                out.setdefault(s, []).append(rec.get("title", ""))
    return {s: h[-5:] for s, h in out.items()}


def closed_candles(exchange, symbol, style, params):
    tf = TIMEFRAME[style]
    rows = exchange.fetch_ohlcv(symbol, timeframe=tf, limit=min(bars_needed(style, params), 1000))
    bar_ms = BAR_SECONDS[style] * 1000
    now_ms = exchange.milliseconds()
    rows = [r for r in rows if r[0] + bar_ms <= now_ms]   # drop the still-forming candle
    df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"])
    df.index = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df[["open", "high", "low", "close", "volume"]]


_cache = {}   # (style, symbol) -> (next fetch time, item without flags)


def evaluate(exchange, style, symbol, params, now):
    key = (style, symbol)
    cached = _cache.get(key)
    if cached and now < cached[0]:
        return dict(cached[1])
    df = closed_candles(exchange, symbol, style, params)
    if len(df) < bars_needed(style, params) // 3 + 2:
        raise ValueError(f"{symbol} {style}: only {len(df)} closed candles")
    sig = entry_signals(df, style, params)
    atr_v = float(atr(df).iloc[-1])
    bar_close_time = int(df.index[-1].timestamp()) + BAR_SECONDS[style]
    item = {
        "style": style, "symbol": symbol, "signal": bool(sig[-1]),
        "signal_bar_time": bar_close_time, "bar_close": float(df["close"].iloc[-1]),
        "atr": atr_v, "params": params,
    }
    # next candle closes at bar_close_time + BAR_SECONDS; fetch again a few seconds after that
    _cache[key] = (bar_close_time + BAR_SECONDS[style] + 5, item)
    return dict(item)


def decide(exchange, now=None):
    now = now or time.time()
    selection = load_selection()
    if selection is None:
        print("No data/multi/selection.json yet - run: python -m multi.research")
        return None
    coin_flags, market_flag = active_flags(now)
    news = coin_headlines(now)
    view = load_market_view(now)
    lab_weeks = load_weeks()
    items, errors = {}, []
    for style, picks in (selection.get("styles") or {}).items():
        params = (selection.get("params") or {}).get(style)
        if not params:
            continue
        for pick in picks:
            symbol = pick["symbol"]
            try:
                item = evaluate(exchange, style, symbol, params, now)
            except Exception as e:
                errors.append(f"{style}:{symbol}: {e}")
                continue
            flag = coin_flags.get(symbol)
            item["blocked"] = None
            item["exit_now"] = None
            if flag:
                item["blocked"] = f"{flag.get('reason')}: {flag.get('details', '')[:200]}"
                if flag.get("force_exit"):
                    item["exit_now"] = item["blocked"]
            elif market_flag:
                item["blocked"] = f"market caution - {market_flag.get('reason')}: {market_flag.get('details', '')[:200]}"
            else:
                item["blocked"] = selector_block(style, symbol, view, lab_weeks)
            item["coin_regime"] = ((view or {}).get("coins") or {}).get(symbol, {}).get("regime")
            item["headlines"] = news.get(symbol, [])
            item["score"] = pick.get("score", 0)   # execution tries the best-ranked coin first
            items[f"{style}:{symbol}"] = item
            if item["signal"] or item["exit_now"]:
                append_jsonl(config.DECISION_HISTORY, {
                    "time": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now)),
                    **{k: v for k, v in item.items() if k not in ("params", "headlines")},
                })
    decision = {"timestamp": now, "selection_generated_at": selection.get("generated_at"),
                "market_flag": market_flag, "items": items, "errors": errors,
                "experiment": ("paper: filters off (day coins forced"
                               + (", selector off" if not config.USE_SELECTOR else "") + ")")
                              if selection.get("day_forced") else
                              ("paper: selector off" if not config.USE_SELECTOR else None),
                "selector": (("on, market " + ("risk-on" if view["market"].get("risk_on") else "risk-off") + f" as of {view.get('as_of')}")
                             if view and config.USE_SELECTOR else ("off" if not config.USE_SELECTOR else "no market view"))}
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.DECISIONS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(decision, indent=2))
    tmp.replace(config.DECISIONS_FILE)
    signals = [k for k, v in items.items() if v["signal"]]
    print(f"Decisions: {len(items)} coin/style checked, signals: {signals or 'none'}" + (f", errors: {errors}" if errors else ""))
    if errors and not items:
        raise RuntimeError("; ".join(errors[:3]))
    return decision


if __name__ == "__main__":
    exchange = getattr(ccxt, config.EXCHANGE)({"options": {"fetchMarkets": ["spot"]}, "enableRateLimit": True})
    print(f"Multi-coin decision agent, every {config.DECISION_INTERVAL_SECONDS}s")
    if config.DAY_FORCE_COINS and config.DRY_RUN:
        print(f"PAPER EXPERIMENT: day coins forced (research gate off): {config.DAY_FORCE_COINS}")
    elif config.DAY_FORCE_COINS:
        print("MULTI_DAY_FORCE_COINS ignored: only allowed with MULTI_DRY_RUN on")
    if not config.USE_SELECTOR:
        print("Selector OFF (MULTI_USE_SELECTOR=false): risk-off / coin regime do not block entries")
    while True:
        try:
            d = decide(exchange)
            heartbeat("multi_decision", signals=[k for k, v in (d or {}).get("items", {}).items() if v["signal"]])
        except Exception as e:
            print(f"Error: {e}")
            heartbeat("multi_decision", "error", e)
            alert_error("multi_decision", e)
        time.sleep(config.DECISION_INTERVAL_SECONDS)
