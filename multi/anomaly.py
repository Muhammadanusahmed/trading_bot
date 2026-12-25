"""
Multi-coin Layer 2 - Event/Anomaly Detector.

Watches the selected coins (data/multi/selection.json) plus BTC and writes
data/multi/anomaly_flags.json for multi/decision.py:

  {"coins": {"SOL/USDT": {"reason", "details", "timestamp", "force_exit"}},
   "market": {"reason", "details", "timestamp"} or null}

What raises a flag (each lasts MULTI_FLAG_MAX_AGE_MINUTES, default 60):
- a coin DROPS >= PRICE_SHOCK_PERCENT (3) in PRICE_WINDOW_MINUTES (5), same for every coin
    -> that coin: close any position + no new entry (force_exit)
- a coin JUMPS that much -> that coin: no new entry (don't chase a pump)
- BTC drops >= PRICE_SHOCK_PERCENT -> market caution: no new entries
  on any coin (open positions keep their stop-losses)
- a headline with a risk keyword (whole words, news_filter.py) that NAMES
  a coin -> that coin: close + no new entry
- a headline with a SEVERE risk keyword that names no tracked coin (or
  names BTC) -> market caution: no new entries

After a news/anomaly exit the execution engine will not buy that coin again
until a NEW signal candle appears after the exit (no instant re-buy when the
flag expires).

Run: python -m multi.anomaly
"""

import json
import time
from collections import deque

import ccxt
from news_sources import is_fresh, parse as parse_feed

from agent_status import append_jsonl, heartbeat
from email_utils import alert_error, flag_on, send_email
from multi import config
from news_filter import build_coin_matchers, match_keywords, mentioned_coins

STATE_FILE = config.DATA_DIR / "anomaly_state.json"
EMAIL_COOLDOWN_SECONDS = 3600
_last_email = {}
# 2026-12-25 (user): market-wide news still blocks new buys, but sends no email
MARKET_NEWS_EMAIL = flag_on("MULTI_MARKET_NEWS_EMAIL", False)


def watched_symbols():
    syms = {"BTC/USDT"}
    if config.SELECTION_FILE.exists():
        sel = config.apply_day_override(json.loads(config.SELECTION_FILE.read_text()))
        for picks in (sel.get("styles") or {}).values():
            syms.update(p["symbol"] for p in picks)
    return sorted(syms)


def load_flags():
    if config.FLAGS_FILE.exists():
        try:
            return json.loads(config.FLAGS_FILE.read_text())
        except ValueError:
            pass
    return {"coins": {}, "market": None}


def save_flags(flags):
    now = time.time()
    max_age = config.FLAG_MAX_AGE_MINUTES * 60
    flags["coins"] = {s: f for s, f in flags.get("coins", {}).items() if now - f["timestamp"] <= max_age}
    if flags.get("market") and now - flags["market"]["timestamp"] > max_age:
        flags["market"] = None
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.FLAGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(flags, indent=2))
    tmp.replace(config.FLAGS_FILE)


def raise_flag(flags, scope, reason, details, force_exit=False, email=True):
    """scope: a symbol, or "market"."""
    rec = {"reason": reason, "details": details, "timestamp": time.time(), "force_exit": force_exit}
    if scope == "market":
        flags["market"] = rec
    else:
        old = flags.setdefault("coins", {}).get(scope)
        # never downgrade an active force_exit flag to a block-only one
        if old and old.get("force_exit") and not force_exit and time.time() - old["timestamp"] < config.FLAG_MAX_AGE_MINUTES * 60:
            rec["force_exit"] = True
        flags["coins"][scope] = rec
    print(f"[FLAG {scope}] {reason}: {details}")
    append_jsonl(config.ANOMALY_LOG, {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
                                      "scope": scope, "reason": reason, "details": details, "force_exit": force_exit})
    key = (scope, reason)
    if email and time.time() - _last_email.get(key, 0) >= EMAIL_COOLDOWN_SECONDS:
        _last_email[key] = time.time()
        action = ("close the position and no new buys" if force_exit else
                  "no new buys on any coin for now" if scope == "market" else "no new buys of this coin for now")
        try:
            send_email(f"Multi-coin bot alert [{scope}]: {reason}", f"{details}\n\nBot action: {action} (flag lasts {config.FLAG_MAX_AGE_MINUTES} min).")
        except Exception as e:
            print(f"Alert email failed: {e}")


def check_prices(exchange, flags, windows, symbols):
    tickers = exchange.fetch_tickers(symbols)
    now = time.time()
    for sym in symbols:
        price = (tickers.get(sym) or {}).get("last")
        if not price:
            continue
        w = windows.setdefault(sym, deque())
        w.append((now, price))
        while w and w[0][0] < now - config.PRICE_WINDOW_MINUTES * 60:
            w.popleft()
        if len(w) < 2:
            continue
        change = (price - w[0][1]) / w[0][1] * 100
        limit = config.BTC_SHOCK_PERCENT if sym == "BTC/USDT" else config.PRICE_SHOCK_PERCENT
        if abs(change) < limit:
            continue
        text = f"{sym} {'dropped' if change < 0 else 'jumped'} {abs(change):.1f}% in {config.PRICE_WINDOW_MINUTES} min (now {price})."
        if change < 0:
            raise_flag(flags, sym, "Price shock (drop)", text, force_exit=True)
            if sym == "BTC/USDT":
                raise_flag(flags, "market", "BTC price shock", text)
        else:
            raise_flag(flags, sym, "Price spike (jump)", text, force_exit=False, email=False)   # never sells; nightly report only
        w.clear()
        w.append((now, price))


def check_news(flags, seen, matchers):
    # very first run: old headlines already in the feeds are not news any more
    prime = not seen
    for url in config.NEWS_FEEDS:
        try:
            feed = parse_feed(url)
        except Exception as e:      # one dead feed must not stop the others
            print(f"News feed failed: {url}: {e}")
            continue
        for entry in feed.entries:
            link = entry.get("link", "")
            if not link or link in seen:
                continue
            seen.append(link)
            if not is_fresh(entry):      # old headline (e.g. backlog of a newly added feed): not news
                continue
            title = entry.get("title", "")
            words = match_keywords(title)
            if not words or prime:
                continue
            coins = mentioned_coins(title, matchers)
            details = f'"{title}" matched: {", ".join(words)}\n{link}'
            for sym in coins:
                raise_flag(flags, sym, "News risk for this coin", details, force_exit=True)
            if (not coins or "BTC/USDT" in coins) and set(words) & config.SEVERE_MARKET_WORDS:
                raise_flag(flags, "market", "Severe market news", details, email=MARKET_NEWS_EMAIL)
            elif not coins:
                # mild market-wide word: logged for the record only
                append_jsonl(config.ANOMALY_LOG, {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
                                                  "scope": "info", "reason": "Market news (no action)", "details": details})
    return seen[-8000:]


if __name__ == "__main__":
    exchange = getattr(ccxt, config.EXCHANGE)({"options": {"fetchMarkets": ["spot"]}, "enableRateLimit": True})
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    seen = json.loads(STATE_FILE.read_text()).get("seen", []) if STATE_FILE.exists() else []
    windows, last_news = {}, 0
    print("Multi-coin anomaly detector starting")
    print(f"Emails: market-wide news={MARKET_NEWS_EMAIL}, coin news / price drop=True, price jump=False")
    print(f"Price rule (all coins): drop >= {config.PRICE_SHOCK_PERCENT}% in {config.PRICE_WINDOW_MINUTES} min sells; jump only blocks new buys; BTC drop blocks the whole market")
    while True:
        try:
            symbols = watched_symbols()
            matchers = build_coin_matchers({s: config.UNIVERSE.get(s, [config.base_asset(s)]) for s in symbols})
            flags = load_flags()
            check_prices(exchange, flags, windows, symbols)
            if time.time() - last_news >= config.NEWS_INTERVAL_SECONDS:
                seen = check_news(flags, seen, matchers)
                STATE_FILE.write_text(json.dumps({"seen": seen}))
                last_news = time.time()
            save_flags(flags)
            heartbeat("multi_anomaly", watching=len(symbols))
        except Exception as e:
            print(f"Error: {e}")
            heartbeat("multi_anomaly", "error", e)
            alert_error("multi_anomaly", e)
        time.sleep(config.ANOMALY_INTERVAL_SECONDS)
