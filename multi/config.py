"""
Settings for the multi-coin system. Every value can be overridden in .env /
/etc/crypto-bot.env with the MULTI_ name shown. Safety guards fail safe: only
an exact "false" turns MULTI_DRY_RUN or MULTI_USE_TESTNET off.

The multi-coin system has its OWN guards (MULTI_DRY_RUN, MULTI_USE_TESTNET),
separate from the BTC bot's DRY_RUN/USE_TESTNET, so switching the old BTC bot
to live can never switch this one to live by accident.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _f(name, default):
    return float(os.environ.get(name, default))


def _i(name, default):
    return int(os.environ.get(name, default))


def guard_on(name):
    return os.environ.get(name, "true").strip().lower() != "false"


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data" / "multi"
RESEARCH_DIR = DATA_DIR / "research"
KLINES_DIR = BASE_DIR / "data" / "binance_klines"   # shared cache with long_backtest.py
SELECTION_FILE = DATA_DIR / "selection.json"
DECISIONS_FILE = DATA_DIR / "decisions.json"
DECISION_HISTORY = DATA_DIR / "decision_history.jsonl"
FLAGS_FILE = DATA_DIR / "anomaly_flags.json"
ANOMALY_LOG = DATA_DIR / "anomaly_log.jsonl"
PRICE_LOG = DATA_DIR / "price_history.csv"
COIN_NEWS_LOG = DATA_DIR / "coin_news.jsonl"
TRADE_LOG = DATA_DIR / "trade_log.jsonl"
MARKET_VIEW_FILE = DATA_DIR / "market_view.json"     # written daily by multi/analyst.py
ATTENTION_LOG = DATA_DIR / "attention_log.jsonl"   # daily news counts + trending, kept for future tests
LAB_DIR = DATA_DIR / "lab"                          # paper lab state and history
PAUSE_FILE = DATA_DIR / "PAUSE"        # kill switch: if this file exists, no NEW entries (exits still run)


def state_file(bucket):
    return DATA_DIR / f"state_{bucket}.json"


EXCHANGE = os.environ.get("EXCHANGE", "binance")

# ---------------------------------------------------------------------------
# The 30-coin research universe.
#
# User rule (2026-12-15): only established coins with real use/network;
# NO meme / hype tokens that only move on trends (DOGE, SHIB, PEPE, TRUMP,
# BONK, WIF, FLOKI ...). They are in MEME_BLOCKLIST below and can never be
# selected, even if someone adds them to MULTI_EXTRA_COINS.
#
# symbol -> news aliases (ticker in CAPS is matched case-sensitively, names
# in any case; see news_filter.py)
# ---------------------------------------------------------------------------
UNIVERSE = {
    "BTC/USDT": ["BTC", "Bitcoin"],
    "ETH/USDT": ["ETH", "Ethereum", "Ether"],
    "BNB/USDT": ["BNB", "BNB Chain"],
    "SOL/USDT": ["SOL", "Solana"],
    "XRP/USDT": ["XRP", "Ripple"],
    "ADA/USDT": ["ADA", "Cardano"],
    "TRX/USDT": ["TRX", "Tron"],
    "AVAX/USDT": ["AVAX", "Avalanche"],
    "LINK/USDT": ["LINK", "Chainlink"],
    "DOT/USDT": ["DOT", "Polkadot"],
    "TON/USDT": ["TON", "Toncoin"],
    "LTC/USDT": ["LTC", "Litecoin"],
    "BCH/USDT": ["BCH", "Bitcoin Cash"],
    "NEAR/USDT": ["NEAR", "NEAR Protocol"],
    "UNI/USDT": ["UNI", "Uniswap"],
    "ATOM/USDT": ["ATOM", "Cosmos"],
    "XLM/USDT": ["XLM", "Stellar network", "Stellar Lumens"],
    "ETC/USDT": ["ETC", "Ethereum Classic"],
    "APT/USDT": ["APT", "Aptos"],
    "FIL/USDT": ["FIL", "Filecoin"],
    "ARB/USDT": ["ARB", "Arbitrum"],
    "OP/USDT": ["OP", "Optimism"],
    "SUI/USDT": ["SUI", "Sui network", "Sui blockchain"],
    "ICP/USDT": ["ICP", "Internet Computer"],
    "HBAR/USDT": ["HBAR", "Hedera"],
    "INJ/USDT": ["INJ", "Injective"],
    "AAVE/USDT": ["AAVE", "Aave"],
    "POL/USDT": ["POL", "Polygon"],
    "ALGO/USDT": ["ALGO", "Algorand"],
    "VET/USDT": ["VET", "VeChain"],
}

MEME_BLOCKLIST = {
    "DOGE", "SHIB", "PEPE", "TRUMP", "MELANIA", "BONK", "WIF", "FLOKI", "BOME", "MEME",
    "NEIRO", "PNUT", "ACT", "TURBO", "BRETT", "POPCAT", "MOG", "PENGU", "FARTCOIN",
    "1000SATS", "PEOPLE", "BABYDOGE", "DOGS", "HMSTR", "NOT", "CAT", "MEW", "SPX",
}

# optional extra coins: MULTI_EXTRA_COINS="ALGO/USDT:ALGO|Algorand,..." (memes still refused)
for _item in filter(None, os.environ.get("MULTI_EXTRA_COINS", "").split(",")):
    _sym, _, _aliases = _item.strip().partition(":")
    UNIVERSE.setdefault(_sym.strip(), [a for a in _aliases.split("|") if a] or [_sym.split("/")[0]])
UNIVERSE = {s: a for s, a in UNIVERSE.items() if s.split("/")[0] not in MEME_BLOCKLIST}


def base_asset(symbol):
    return symbol.split("/")[0]


# ---------------------------------------------------------------------------
# Safety guards (separate from the BTC bot's)
# ---------------------------------------------------------------------------
DRY_RUN = guard_on("MULTI_DRY_RUN")
USE_TESTNET = guard_on("MULTI_USE_TESTNET")
API_KEY = os.environ.get("EXCHANGE_API_KEY", "")
API_SECRET = os.environ.get("EXCHANGE_API_SECRET", "")

FEE_PERCENT = _f("FEE_PERCENT", 0.1)           # Binance spot, per side
SLIPPAGE_PERCENT = _f("MULTI_SLIPPAGE_PERCENT", 0.02)  # extra cost per side on top of half the spread

# ---------------------------------------------------------------------------
# Capital buckets: day trading and weekly (swing) have separate money and state
# ---------------------------------------------------------------------------
BUCKETS = ("day", "swing")
CAPITAL_USDT = {"day": _f("MULTI_DAY_CAPITAL_USDT", 500), "swing": _f("MULTI_SWING_CAPITAL_USDT", 500)}
# % of the bucket's equity lost if the stop-loss is hit (sizing = risk / stop distance)
RISK_PER_TRADE_PERCENT = {"day": _f("MULTI_DAY_RISK_PER_TRADE_PERCENT", 0.5),
                          "swing": _f("MULTI_SWING_RISK_PER_TRADE_PERCENT", 1.0)}
# no single position bigger than this % of its bucket
MAX_POSITION_PERCENT = {"day": _f("MULTI_DAY_MAX_POSITION_PERCENT", 25),
                        "swing": _f("MULTI_SWING_MAX_POSITION_PERCENT", 25)}
MAX_OPEN_POSITIONS = {"day": _i("MULTI_DAY_MAX_OPEN", 3), "swing": _i("MULTI_SWING_MAX_OPEN", 4)}
# stop new entries for the rest of the trading day after this realized loss (% of bucket)
DAILY_LOSS_LIMIT_PERCENT = {"day": _f("MULTI_DAY_DAILY_LOSS_LIMIT_PERCENT", 2.0),
                            "swing": _f("MULTI_SWING_DAILY_LOSS_LIMIT_PERCENT", 3.0)}
# all open positions together (both buckets) at most this % of total capital
MAX_TOTAL_EXPOSURE_PERCENT = _f("MULTI_MAX_TOTAL_EXPOSURE_PERCENT", 80)
MIN_ORDER_USDT = _f("MULTI_MIN_ORDER_USDT", 10)

# trading day ends at this UTC hour (19 = midnight in Pakistan). Day trades are
# always closed before it; no new day trade in the last DAY_LAST_ENTRY_MINUTES.
DAY_END_HOUR_UTC = _i("MULTI_DAY_END_HOUR_UTC", 19)
DAY_LAST_ENTRY_MINUTES = _i("MULTI_DAY_LAST_ENTRY_MINUTES", 60)

# ---------------------------------------------------------------------------
# Loops
# ---------------------------------------------------------------------------
DECISION_INTERVAL_SECONDS = _i("MULTI_DECISION_INTERVAL_SECONDS", 60)
EXECUTION_INTERVAL_SECONDS = _i("MULTI_EXECUTION_INTERVAL_SECONDS", 60)
DECISION_MAX_AGE_MINUTES = _i("MULTI_DECISION_MAX_AGE_MINUTES", 5)
COLLECT_INTERVAL_SECONDS = _i("MULTI_COLLECT_INTERVAL_SECONDS", 300)
NEWS_INTERVAL_SECONDS = _i("MULTI_NEWS_INTERVAL_SECONDS", 900)
ANOMALY_INTERVAL_SECONDS = _i("MULTI_ANOMALY_INTERVAL_SECONDS", 60)

# anomaly settings (alts move more than BTC, so the default shock is wider)
# one rule for every coin (user, 2026-12-25): shared with the BTC bot's anomaly_detector.py
PRICE_WINDOW_MINUTES = _i("PRICE_WINDOW_MINUTES", 5)
PRICE_SHOCK_PERCENT = _f("PRICE_SHOCK_PERCENT", 3.0)
BTC_SHOCK_PERCENT = PRICE_SHOCK_PERCENT
FLAG_MAX_AGE_MINUTES = _i("MULTI_FLAG_MAX_AGE_MINUTES", 60)
# market-wide news (no coin named) only blocks new entries for these severe words
SEVERE_MARKET_WORDS = {"SEC", "ban", "sanction", "collapse", "insolvency", "seize", "halt", "crash", "hack", "exploit"}
STOP_WARNING_FRACTION = _f("MULTI_STOP_WARNING_FRACTION", 0.75)  # email when 75% of the way to the stop

NEWS_FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
]

# ---------------------------------------------------------------------------
# Research / selection
# ---------------------------------------------------------------------------
RESEARCH_START = os.environ.get("MULTI_RESEARCH_START", "2022-01")       # first month of 15m history (day style)
SWING_RESEARCH_START = os.environ.get("MULTI_SWING_RESEARCH_START", "2021-01")  # first month of daily history
OUT_OF_SAMPLE_START = os.environ.get("MULTI_OOS_START", "2024-07-01")    # params picked before, checked after
MIN_HISTORY_DAYS = _i("MULTI_MIN_HISTORY_DAYS", 540)   # coin must be listed ~1.5 years (no brand-new tokens)
# 24h volume floor. Our orders are <= ~125 USDT, so 3M USDT/day is thousands of
# times our size; the spread itself is charged in every backtest trade anyway.
# (20M + 0.08% in the first run on 2026-12-15 dropped 21 of 30 coins untested.)
MIN_QUOTE_VOLUME_USDT = _f("MULTI_MIN_QUOTE_VOLUME_USDT", 3_000_000)
MAX_SPREAD_PERCENT = _f("MULTI_MAX_SPREAD_PERCENT", 0.15)
MAX_COINS_PER_STYLE = _i("MULTI_MAX_COINS_PER_STYLE", 7)
MAX_CORRELATION = _f("MULTI_MAX_CORRELATION", 0.85)   # don't pick two coins that move almost the same

# ---------------------------------------------------------------------------
# Market analyst, strategy selector, risk manager, paper lab (2026-12-20)
# ---------------------------------------------------------------------------
ANALYST_CHECK_SECONDS = _i("MULTI_ANALYST_CHECK_SECONDS", 900)   # looks every 15 min; works once per new daily candle
MARKET_VIEW_MAX_AGE_HOURS = _f("MULTI_MARKET_VIEW_MAX_AGE_HOURS", 36)
USE_SELECTOR = guard_on("MULTI_USE_SELECTOR")       # decision agent obeys the selector (MULTI_USE_SELECTOR=false turns it off)
# PAPER-ONLY experiment (2026-12-25, user choice): trade day style on these coins even
# though none passed research (uses selection.json's day params). Ignored unless
# MULTI_DRY_RUN is on. Empty = off.
DAY_FORCE_COINS = [s.strip().upper() for s in os.environ.get("MULTI_DAY_FORCE_COINS", "").split(",") if s.strip()]


def apply_day_override(selection):
    """Paper-only experiment: MULTI_DAY_FORCE_COINS fills the day list even though no coin
    passed research. Never applies outside MULTI_DRY_RUN, never adds meme/unknown coins."""
    coins = DAY_FORCE_COINS
    if not coins or not DRY_RUN:
        return selection
    if not (selection.get("params") or {}).get("day"):
        return selection
    picks = [{"symbol": s, "score": 0.0, "forced": True} for s in coins
             if s in UNIVERSE and s.split("/")[0] not in MEME_BLOCKLIST]
    selection = dict(selection)
    selection["styles"] = dict(selection.get("styles") or {})
    selection["styles"]["day"] = picks
    selection["day_forced"] = True
    return selection


BTC_SLEEVE = _f("MULTI_BTC_SLEEVE", 0.70)          # smart_mix: share of capital for the BTC trend part
ALT_SLEEVE = _f("MULTI_ALT_SLEEVE", 0.30)          # smart_mix: share for altcoins (never more)
ALT_COUNT = _i("MULTI_ALT_COUNT", 5)
MAX_COIN_PERCENT = _f("MULTI_MAX_COIN_PERCENT", 10) # no single altcoin above this % of capital
MIN_WEEKS_FOR_EVIDENCE = _i("MULTI_MIN_WEEKS_FOR_EVIDENCE", 8)
LAB_CAPITAL_USDT = _f("MULTI_LAB_CAPITAL_USDT", 1000)
LAB_COST_PERCENT = _f("MULTI_LAB_COST_PERCENT", 0.15)   # fee + slippage per side, same as the backtest
