"""
Picks bot settings (all from /etc/crypto-bot.env, PICKS_* names).

PAPER ONLY. There is no live order code in picks/ at all: it never uses
exchange keys and never sends an order, whatever the settings say.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data" / "picks"
SCAN_FILE = DATA_DIR / "scan.json"
SCAN_LOG = DATA_DIR / "scan_log.jsonl"
STATE_FILE = DATA_DIR / "state.json"
TRADE_LOG = DATA_DIR / "trade_log.jsonl"
PAUSE_FILE = DATA_DIR / "PAUSE"


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def _i(name, default):
    return int(_f(name, default))


def _b(name, default):
    v = os.environ.get(name)
    return default if v is None or v.strip() == "" else v.strip().lower() == "true"


ENABLED = _b("PICKS_ENABLED", False)
CAPITAL_USDT = _f("PICKS_CAPITAL_USDT", 1000)
# Paper leverage (1 = none). >1 multiplies profit AND loss; a fall of about
# 1/leverage from the entry wipes the trade's margin (liquidation, simulated).
LEVERAGE = min(max(_f("PICKS_LEVERAGE", 1), 1.0), 5.0)
MAINTENANCE_PERCENT = _f("PICKS_MAINTENANCE_PERCENT", 0.5)

FEE_PERCENT = _f("FEE_PERCENT", 0.1)                   # per side
SLIPPAGE_PERCENT = _f("PICKS_SLIPPAGE_PERCENT", 0.1)   # per side, spread + slippage

# ---- universe ----
MIN_QUOTE_VOLUME = _f("PICKS_MIN_QUOTE_VOLUME", 2_000_000)   # 24h USDT volume

# ---- "top coins" (non-meme): daily candles ----
RATING_MIN = _f("PICKS_RATING_MIN", 0.7)          # TradingView-style "Strong Buy" is >0.5; 0.7 did better in both backtest periods
VOLUME_X = _f("PICKS_VOLUME_X", 1.5)              # day volume vs its 20-day average
STOP_ATR = _f("PICKS_STOP_ATR", 2.0)
MAX_HOLD_DAYS = _i("PICKS_MAX_HOLD_DAYS", 10)
PER_COIN_PERCENT = _f("PICKS_PER_COIN_PERCENT", 20)          # of equity, per coin
USE_BTC_FILTER = _b("PICKS_BTC_FILTER", True)                # only buy top coins when BTC > its 50-day average

# ---- meme coins: only with hype, only short same-day trades ----
MEME_ENABLED = _b("PICKS_MEME_ENABLED", True)
MEME_NEED_HYPE_LIST = _b("PICKS_MEME_NEED_TRENDING", True)  # in CoinGecko trending or top gainers
MEME_VOLUME_X = _f("PICKS_MEME_VOLUME_X", 3.0)              # 1h volume vs its 24h average
MEME_MIN_RISE_4H = _f("PICKS_MEME_MIN_RISE_4H", 2.0)        # percent
MEME_RATING_MIN = _f("PICKS_MEME_RATING_MIN", 0.5)          # on 1h candles
MEME_STOP_ATR = _f("PICKS_MEME_STOP_ATR", 1.5)
MEME_TARGET_ATR = _f("PICKS_MEME_TARGET_ATR", 3.0)
MEME_MAX_HOURS = _f("PICKS_MEME_MAX_HOURS", 6)
MEME_PER_TRADE_PERCENT = _f("PICKS_MEME_PER_TRADE_PERCENT", 10)
MEME_MAX_OPEN = _i("PICKS_MEME_MAX_OPEN", 5)
DAY_END_HOUR_UTC = _i("PICKS_DAY_END_HOUR_UTC", 19)          # memes are sold before this (00:00 PKT)

# ---- risk ----
DAILY_LOSS_LIMIT_PERCENT = _f("PICKS_DAILY_LOSS_LIMIT_PERCENT", 3.0)   # no new buys for the rest of the UTC day
SCAN_MAX_AGE_MINUTES = _i("PICKS_SCAN_MAX_AGE_MINUTES", 120)

# ---- loops ----
SCAN_INTERVAL_SECONDS = _i("PICKS_SCAN_INTERVAL_SECONDS", 3600)
TRADER_INTERVAL_SECONDS = _i("PICKS_TRADER_INTERVAL_SECONDS", 60)
