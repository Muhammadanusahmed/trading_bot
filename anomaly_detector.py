"""
Layer 2 - Event/Anomaly Detector.

Runs continuously and watches for trouble the strategy layer would
otherwise only notice a day too late:

1. Price shock  - price moves too far, too fast (hard-coded, instant check,
                   no AI reasoning involved - this is the actual crash
                   protection).
2. Volume spike - unusually high trading volume, often the first sign
                   something (news, a whale, an exchange event) is happening.
                   Email only by default (at most once per
                   VOLUME_ALERT_COOLDOWN_MINUTES): one busy minute is noise
                   for the 4h strategy, and forcing flat on it wasn't in the
                   backtest. VOLUME_SPIKE_FORCES_FLAT=true restores the old
                   behaviour.
3. News keyword match - fresh headlines containing words that historically
                   coincide with sudden moves (regulation, bans, hacks,
                   government action, interest rates, etc). Whole words
                   only (news_filter.py): "sec" no longer hits "security".

This layer does NOT place trades. It only raises alerts (email) and writes
`anomaly_flag.json`, which a future decision/execution layer should check
before opening or continuing a trade.
"""

import ccxt
import json
import os
import time
from collections import deque
from pathlib import Path
from dotenv import load_dotenv

from agent_status import heartbeat, append_jsonl
from email_utils import send_email, alert_error, flag_on
from news_filter import match_keywords, RISK_KEYWORDS

load_dotenv()

EXCHANGE = os.environ.get("EXCHANGE", "binance")
SYMBOL = os.environ.get("SYMBOL", "BTC/USDT")

# price shock settings
PRICE_CHECK_INTERVAL_SECONDS = int(os.environ.get("PRICE_CHECK_INTERVAL_SECONDS", 60))
PRICE_WINDOW_MINUTES = int(os.environ.get("PRICE_WINDOW_MINUTES", 5))
PRICE_SHOCK_PERCENT = float(os.environ.get("PRICE_SHOCK_PERCENT", 3.0))

# volume shock settings
VOLUME_LOOKBACK_CANDLES = int(os.environ.get("VOLUME_LOOKBACK_CANDLES", 20))
VOLUME_SPIKE_MULTIPLIER = float(os.environ.get("VOLUME_SPIKE_MULTIPLIER", 3.0))
VOLUME_SPIKE_FORCES_FLAT = os.environ.get("VOLUME_SPIKE_FORCES_FLAT", "false").strip().lower() == "true"
VOLUME_ALERT_COOLDOWN_MINUTES = int(os.environ.get("VOLUME_ALERT_COOLDOWN_MINUTES", 60))
# 2026-12-25 (user): no emails for volume spikes or news words (still logged/shown on the dashboard)
VOLUME_SPIKE_EMAIL = flag_on("VOLUME_SPIKE_EMAIL", False)
NEWS_EMAIL = flag_on("NEWS_EMAIL", False)
# News (2026-12-21, user's choice): a keyword headline only emails and blocks NEW
# buys for ANOMALY_FLAG_MAX_AGE_MINUTES; it no longer forces a sale. Harmless
# headlines ("SEC nominees confirmed", "AI helps hackers") were forcing the bot
# out 3 times a day. NEWS_FORCES_FLAT=true restores the old behaviour.
NEWS_FORCES_FLAT = os.environ.get("NEWS_FORCES_FLAT", "false").strip().lower() == "true"

# news shock settings (free RSS feeds, no API key needed)
NEWS_CHECK_INTERVAL_SECONDS = int(os.environ.get("NEWS_CHECK_INTERVAL_SECONDS", 900))
from news_sources import NEWS_FEEDS, is_fresh, parse as parse_feed  # noqa: E402  (15 feeds, see news_sources.py)
# keyword list and whole-word matching live in news_filter.py (shared with
# the multi-coin detector). Plain substring matching caused ~64% false alerts
# ("sec" in "security", "ban" in "bank") - fixed 2026-12-15.
NEWS_KEYWORDS = list(RISK_KEYWORDS)  # labels only; learning_agent.py reads this name

STATE_FILE = Path(__file__).parent / "anomaly_state.json"
FLAG_FILE = Path(__file__).parent / "anomaly_flag.json"
NEWS_CAUTION_FILE = Path(__file__).parent / "news_caution.json"   # blocks new buys only
ALERT_LOG = Path(__file__).parent / "data" / "anomaly_log.jsonl"


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"seen_news_links": []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state))


def raise_alert(reason, details, force_flat=True, email=True):
    print(f"[ALERT] {reason}: {details}")
    append_jsonl(ALERT_LOG, {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "reason": reason, "details": details, "forced_flat": force_flat})
    try:
        if email:
            send_email(f"Crypto bot alert: {reason}", details)
    except Exception as e:
        # a failed email must not stop the force-flat flag below from being written
        print(f"Alert email failed: {e}")
    if not force_flat:
        return
    FLAG_FILE.write_text(json.dumps({
        "reason": reason,
        "details": details,
        "timestamp": time.time(),
    }))


def check_price_shock(exchange, price_history):
    price = exchange.fetch_ticker(SYMBOL)["last"]
    now = time.time()
    price_history.append((now, price))

    cutoff = now - PRICE_WINDOW_MINUTES * 60
    while price_history and price_history[0][0] < cutoff:
        price_history.popleft()

    if len(price_history) >= 2:
        oldest_price = price_history[0][1]
        change_percent = (price - oldest_price) / oldest_price * 100
        if abs(change_percent) >= PRICE_SHOCK_PERCENT:
            # one rule for every coin (user, 2026-12-25): a sudden DROP sells and
            # blocks new buys for an hour (+ email); a sudden JUMP never sells, it
            # only blocks new buys for an hour (no email, shown in the nightly report)
            text = (f"{SYMBOL} {'dropped' if change_percent < 0 else 'jumped'} {abs(change_percent):.1f}% in the last "
                    f"{PRICE_WINDOW_MINUTES} minutes (now {price:.2f}).")
            if change_percent < 0:
                raise_alert("Price shock", text)
            else:
                raise_alert("Price jump", text, force_flat=False, email=False)
                NEWS_CAUTION_FILE.write_text(json.dumps({"reason": "Price jump", "details": text, "timestamp": time.time()}))
            price_history.clear()
            price_history.append((now, price))


_last_volume_alert = 0.0


def check_volume_shock(exchange):
    global _last_volume_alert
    candles = exchange.fetch_ohlcv(SYMBOL, timeframe="1m", limit=VOLUME_LOOKBACK_CANDLES + 1)
    volumes = [c[5] for c in candles]
    latest_volume = volumes[-1]
    baseline = sum(volumes[:-1]) / len(volumes[:-1])

    if baseline > 0 and latest_volume >= baseline * VOLUME_SPIKE_MULTIPLIER:
        if time.time() - _last_volume_alert < VOLUME_ALERT_COOLDOWN_MINUTES * 60:
            return
        _last_volume_alert = time.time()
        raise_alert(
            "Volume spike",
            f"{SYMBOL} 1m volume is {latest_volume:.2f}, "
            f"{latest_volume / baseline:.1f}x the last {VOLUME_LOOKBACK_CANDLES}-candle average."
            + ("" if VOLUME_SPIKE_FORCES_FLAT else "\nFor information only - the bot keeps its position."),
            force_flat=VOLUME_SPIKE_FORCES_FLAT,
            email=VOLUME_SPIKE_EMAIL,
        )


def check_news(state):
    for feed_url in NEWS_FEEDS:
        try:
            feed = parse_feed(feed_url)
        except Exception as e:      # one dead feed must not stop the others
            print(f"News feed failed: {feed_url}: {e}")
            continue
        for entry in feed.entries:
            link = entry.get("link", "")
            if not link or link in state["seen_news_links"]:
                continue
            if not is_fresh(entry):      # old headline (e.g. backlog of a newly added feed): not news
                state["seen_news_links"].append(link)
                continue

            matched = match_keywords(entry.get("title", ""))
            if matched:
                details = f'"{entry.get("title")}" matched: {", ".join(matched)}\n{link}'
                if not NEWS_FORCES_FLAT:
                    details += "\nNo forced sale: new buys are paused for a while, open trades keep their stop-loss."
                raise_alert("News keyword match", details, force_flat=NEWS_FORCES_FLAT, email=NEWS_EMAIL)
                if not NEWS_FORCES_FLAT:
                    NEWS_CAUTION_FILE.write_text(json.dumps({"reason": "News keyword match", "details": details, "timestamp": time.time()}))

            state["seen_news_links"].append(link)

    state["seen_news_links"] = state["seen_news_links"][-8000:]  # don't grow forever (15 feeds x ~30 items)
    return state


if __name__ == "__main__":
    exchange = getattr(ccxt, EXCHANGE)({"options": {"fetchMarkets": ["spot"]}})
    price_history = deque()
    state = load_state()
    last_news_check = 0

    print(f"Watching {SYMBOL} on {EXCHANGE} for price/volume/news anomalies...")
    print(f"Emails: volume spike={VOLUME_SPIKE_EMAIL}, news keyword={NEWS_EMAIL}, price drop=True, price jump=False")
    print(f"Price rule: drop >= {PRICE_SHOCK_PERCENT}% in {PRICE_WINDOW_MINUTES} min sells; jump only blocks new buys")

    while True:
        try:
            check_price_shock(exchange, price_history)
            check_volume_shock(exchange)

            if time.time() - last_news_check >= NEWS_CHECK_INTERVAL_SECONDS:
                state = check_news(state)
                save_state(state)
                last_news_check = time.time()
            heartbeat("anomaly_detector")

        except Exception as e:
            print(f"Error: {e}")
            heartbeat("anomaly_detector", "error", e)
            alert_error("anomaly_detector", e)

        time.sleep(PRICE_CHECK_INTERVAL_SECONDS)
