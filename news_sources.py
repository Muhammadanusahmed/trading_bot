"""Crypto news RSS feeds, shared by data_collector.py, anomaly_detector.py and multi/.
Every feed here was checked from the server on 25 Dec 2026 (HTTP 200 with items).
Left out: bitcoinist.com and newsbtc.com (403 to bots), blockworks.co and
cryptobriefing.com (empty feed), farside (not news)."""
import calendar
import time

import feedparser
import requests

NEWS_FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
    "https://www.theblock.co/rss.xml",
    "https://bitcoinmagazine.com/feed",
    "https://cryptoslate.com/feed/",
    "https://beincrypto.com/feed/",
    "https://cryptopotato.com/feed/",
    "https://u.today/rss.php",
    "https://coingape.com/feed/",
    "https://crypto.news/feed/",
    "https://dailyhodl.com/feed/",
    "https://ambcrypto.com/feed/",
    "https://thedefiant.io/feed",
    "https://www.coinspeaker.com/feed/",
]

# a headline older than this is not "news" for the alert layers (stops a newly added
# feed from firing alerts on its whole backlog)
ALERT_MAX_AGE_HOURS = 6


def parse(url, timeout=20):
    """feedparser with a timeout (feedparser.parse(url) can hang forever)."""
    r = requests.get(url, timeout=timeout, headers={"User-Agent": "crypto-bot/1.0 (+rss reader)"})
    r.raise_for_status()
    return feedparser.parse(r.content)


def entry_epoch(entry):
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    return calendar.timegm(t) if t else None


def is_fresh(entry, max_age_hours=ALERT_MAX_AGE_HOURS, now=None):
    t = entry_epoch(entry)
    return t is None or (now or time.time()) - t <= max_age_hours * 3600


def short_name(url):
    host = url.split("/")[2]
    return host.removeprefix("www.").split(".")[0]
