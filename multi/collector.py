"""
Multi-coin Layer 1 - Research/Data Collector.

Records raw history for all coins in the research universe (not only the
selected ones), so a later research run and the dashboard have it:
- every COLLECT_INTERVAL_SECONDS: last price, 24h volume, high, low and the
  bid/ask spread of every coin -> data/multi/price_history.csv (one API call)
- every NEWS_INTERVAL_SECONDS: every new RSS headline that names one of the
  coins (ticker or name, whole words) -> data/multi/coin_news.jsonl, with the
  coins it names and any risk keywords. (data_collector.py still logs ALL
  headlines to data/news_log.jsonl for the BTC bot.)

It judges nothing; multi/anomaly.py raises alerts.

Run: python -m multi.collector
"""

import csv
import json
import time

import ccxt
from news_sources import parse as parse_feed

from agent_status import append_jsonl, heartbeat
from email_utils import alert_error
from multi import config
from news_filter import build_coin_matchers, match_keywords, mentioned_coins

SEEN_FILE = config.DATA_DIR / "seen_coin_news_links.json"
FIELDS = ["timestamp", "symbol", "price", "bid", "ask", "spread_pct", "volume_24h_usdt", "high_24h", "low_24h", "change_24h_pct"]


def log_prices(exchange):
    tickers = exchange.fetch_tickers(list(config.UNIVERSE))
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    new_file = not config.PRICE_LOG.exists()
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.PRICE_LOG, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        for sym in config.UNIVERSE:
            t = tickers.get(sym)
            if not t:
                continue
            bid, ask = t.get("bid"), t.get("ask")
            spread = (ask - bid) / ((ask + bid) / 2) * 100 if bid and ask else None
            w.writerow({"timestamp": now, "symbol": sym, "price": t.get("last"), "bid": bid, "ask": ask,
                        "spread_pct": round(spread, 4) if spread is not None else None,
                        "volume_24h_usdt": t.get("quoteVolume"), "high_24h": t.get("high"), "low_24h": t.get("low"),
                        "change_24h_pct": t.get("percentage")})


def load_seen():
    if SEEN_FILE.exists():
        return dict.fromkeys(json.loads(SEEN_FILE.read_text()))   # ordered: trimming drops the oldest
    return {}


def log_news(seen, matchers):
    for url in config.NEWS_FEEDS:
        try:
            feed = parse_feed(url)
        except Exception as e:
            print(f"News feed failed: {url}: {e}")
            continue
        source = feed.feed.get("title", url)
        for entry in feed.entries:
            link = entry.get("link", "")
            if not link or link in seen:
                continue
            seen[link] = None
            title = entry.get("title", "")
            coins = mentioned_coins(title, matchers)
            if not coins:
                continue
            append_jsonl(config.COIN_NEWS_LOG, {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "epoch": time.time(),
                "source": source, "title": title, "link": link, "published": entry.get("published", ""),
                "coins": coins, "risk_keywords": match_keywords(title),
            })
    SEEN_FILE.write_text(json.dumps(list(seen)[-8000:]))
    return seen


if __name__ == "__main__":
    exchange = getattr(ccxt, config.EXCHANGE)({"options": {"fetchMarkets": ["spot"]}, "enableRateLimit": True})
    matchers = build_coin_matchers(config.UNIVERSE)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    seen = load_seen()
    last_news = 0
    print(f"Collecting {len(config.UNIVERSE)} coins every {config.COLLECT_INTERVAL_SECONDS}s, news every {config.NEWS_INTERVAL_SECONDS}s")
    while True:
        try:
            log_prices(exchange)
            if time.time() - last_news >= config.NEWS_INTERVAL_SECONDS:
                seen = log_news(seen, matchers)
                last_news = time.time()
            heartbeat("multi_collector")
        except Exception as e:
            print(f"Error: {e}")
            heartbeat("multi_collector", "error", e)
            alert_error("multi_collector", e)
        time.sleep(config.COLLECT_INTERVAL_SECONDS)
