"""
Layer 1 - Research/Data Collector.

Runs continuously and builds a growing history of price data and news -
raw material for Layer 3 (the decision agent) to reason over later.

Unlike Layer 2 (anomaly_detector.py), this layer does not judge or alert on
anything - it just records everything, so nothing is missed even if it
turns out to matter only in hindsight.
"""

import ccxt
import csv
import json
import os
import time
from pathlib import Path
from dotenv import load_dotenv

from agent_status import heartbeat
from email_utils import alert_error
from market_extra import status as source_status
from multi.config import UNIVERSE
from news_filter import build_coin_matchers, mentioned_coins
from news_sources import NEWS_FEEDS, entry_epoch, parse, short_name

load_dotenv()

EXCHANGE = os.environ.get("EXCHANGE", "binance")
SYMBOL = os.environ.get("SYMBOL", "BTC/USDT")
PRICE_LOG_INTERVAL_SECONDS = int(os.environ.get("PRICE_LOG_INTERVAL_SECONDS", 300))
NEWS_LOG_INTERVAL_SECONDS = int(os.environ.get("NEWS_LOG_INTERVAL_SECONDS", 900))

COIN_MATCHERS = build_coin_matchers(UNIVERSE)

DATA_DIR = Path(__file__).parent / "data"
DATA_DIR.mkdir(exist_ok=True)
PRICE_LOG = DATA_DIR / "price_history.csv"
NEWS_LOG = DATA_DIR / "news_log.jsonl"
SEEN_NEWS_FILE = DATA_DIR / "seen_news_links.json"


def log_price(exchange):
    ticker = exchange.fetch_ticker(SYMBOL)
    row = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
        "symbol": SYMBOL,
        "price": ticker["last"],
        "volume_24h": ticker.get("quoteVolume"),
        "high_24h": ticker.get("high"),
        "low_24h": ticker.get("low"),
    }
    is_new_file = not PRICE_LOG.exists()
    with open(PRICE_LOG, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if is_new_file:
            writer.writeheader()
        writer.writerow(row)


def load_seen_links():
    # a dict keeps insertion order, so trimming drops the OLDEST links (a set trimmed at random)
    if SEEN_NEWS_FILE.exists():
        return dict.fromkeys(json.loads(SEEN_NEWS_FILE.read_text()))
    return {}


def save_seen_links(seen_links):
    SEEN_NEWS_FILE.write_text(json.dumps(list(seen_links)[-8000:]))


def log_news(seen_links, fetch=parse):
    with open(NEWS_LOG, "a") as f:
        for feed_url in NEWS_FEEDS:
            name = "news_" + short_name(feed_url)
            try:
                feed = fetch(feed_url)
                if not feed.entries:
                    raise ValueError("feed has no items")
            except Exception as e:
                print(f"News feed failed: {feed_url}: {e}")
                source_status.fail(name, "news", NEWS_LOG_INTERVAL_SECONDS, e)
                continue
            source = feed.feed.get("title", feed_url)
            new = 0
            for entry in feed.entries:
                link = entry.get("link", "")
                if not link or link in seen_links:
                    continue
                title = entry.get("title", "")
                record = {
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
                    "source": source,
                    "feed": short_name(feed_url),
                    "title": title,
                    "link": link,
                    "published": entry.get("published", ""),
                    "published_epoch": entry_epoch(entry),
                    "coins": [s.split("/")[0] for s in mentioned_coins(title, COIN_MATCHERS)],
                }
                f.write(json.dumps(record) + "\n")
                seen_links[link] = None
                new += 1
            source_status.ok(name, "news", NEWS_LOG_INTERVAL_SECONDS, items=len(feed.entries), new=new)
    return seen_links


if __name__ == "__main__":
    exchange = getattr(ccxt, EXCHANGE)({"options": {"fetchMarkets": ["spot"]}})
    seen_links = load_seen_links()
    last_news_log = 0

    print(
        f"Collecting {SYMBOL} price every {PRICE_LOG_INTERVAL_SECONDS}s "
        f"and news every {NEWS_LOG_INTERVAL_SECONDS}s -> {DATA_DIR}/"
    )

    while True:
        try:
            log_price(exchange)

            if time.time() - last_news_log >= NEWS_LOG_INTERVAL_SECONDS:
                seen_links = log_news(seen_links)
                save_seen_links(seen_links)
                last_news_log = time.time()
            heartbeat("data_collector")

        except Exception as e:
            print(f"Error: {e}")
            heartbeat("data_collector", "error", e)
            alert_error("data_collector", e)

        time.sleep(PRICE_LOG_INTERVAL_SECONDS)
