"""News filter + "no re-entry after a news exit" (BTC bot). Offline, no exchange.
Run from the bot folder:  python -m pytest tests -q"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DRY_RUN"] = "true"

from news_filter import match_keywords, build_coin_matchers, mentioned_coins  # noqa: E402


def test_whole_words_only():
    assert match_keywords("New security update for wallets") == []
    assert match_keywords("Bank of America adds BTC") == []
    assert match_keywords("Binance lists a new coin") == []
    assert match_keywords("OpenAI makes progress on a second problem") == []
    assert match_keywords("SEC sues exchange") == ["SEC"]
    assert match_keywords("chart every 30 sec") == []
    assert match_keywords("US bans crypto mining") == ["ban"]
    assert match_keywords("Hackers drain $10M from bridge") == ["hack"]
    assert match_keywords("Fed holds interest rates") == ["interest rate"]


def test_coin_mentions():
    m = build_coin_matchers({"SOL/USDT": ["SOL", "Solana"], "NEAR/USDT": ["NEAR", "NEAR Protocol"], "OP/USDT": ["OP", "Optimism"]})
    assert mentioned_coins("Solana network halted for 2 hours", m) == ["SOL/USDT"]
    assert mentioned_coins("$SOL jumps", m) == ["SOL/USDT"]
    assert mentioned_coins("Bitcoin near record high", m) == []      # lowercase 'near' is a word, not the coin
    assert mentioned_coins("Top op-ed on crypto", m) == []
    assert mentioned_coins("OP token unlock", m) == ["OP/USDT"]


class FakeExchange:
    def __init__(self, price):
        self.price = price

    def fetch_ticker(self, symbol):
        return {"last": self.price}


def test_no_rebuy_after_news_exit(tmp_path, monkeypatch):
    import execution_engine as ee
    monkeypatch.setattr(ee, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(ee, "TRADE_LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(ee, "DECISION_FILE", tmp_path / "decision.json")
    monkeypatch.setattr(ee, "DRY_RUN", True)
    ex = FakeExchange(100.0)

    def decide(position, ma_position, anomaly=None):
        ee.DECISION_FILE.write_text(json.dumps({"timestamp": time.time(), "position": position, "ma_position": ma_position,
                                                "reason": "test", "anomaly": anomaly}))

    state = dict(ee.FLAT_STATE)
    decide(1, 1)
    state = ee.run_once(ex, state)
    assert state["in_position"]

    decide(0, 1, anomaly={"reason": "News keyword match"})   # news forces flat, trend still up
    state = ee.run_once(ex, state)
    assert not state["in_position"] and state["wait_for_flat"]

    decide(1, 1)                       # flag expired, trend still up: must NOT re-buy
    state = ee.run_once(ex, state)
    assert not state["in_position"]

    decide(0, 0)                       # trend goes flat...
    state = ee.run_once(ex, state)
    assert not state.get("wait_for_flat")
    decide(1, 1)                       # ...and a fresh long signal: buy again
    state = ee.run_once(ex, state)
    assert state["in_position"]


def test_normal_trend_exit_does_not_block(tmp_path, monkeypatch):
    import execution_engine as ee
    monkeypatch.setattr(ee, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(ee, "TRADE_LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(ee, "DECISION_FILE", tmp_path / "decision.json")
    monkeypatch.setattr(ee, "DRY_RUN", True)
    ex = FakeExchange(100.0)
    ee.DECISION_FILE.write_text(json.dumps({"timestamp": time.time(), "position": 1, "ma_position": 1, "reason": "t", "anomaly": None}))
    state = ee.run_once(ex, dict(ee.FLAT_STATE))
    ee.DECISION_FILE.write_text(json.dumps({"timestamp": time.time(), "position": 0, "ma_position": 0, "reason": "t", "anomaly": None}))
    state = ee.run_once(ex, state)
    assert not state["in_position"] and not state.get("wait_for_flat")


def test_news_caution_blocks_new_buy_but_keeps_open_trade(tmp_path, monkeypatch):
    import execution_engine as ee
    monkeypatch.setattr(ee, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(ee, "TRADE_LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(ee, "DECISION_FILE", tmp_path / "decision.json")
    monkeypatch.setattr(ee, "DRY_RUN", True)
    ex = FakeExchange(100.0)

    def decide(block):
        ee.DECISION_FILE.write_text(json.dumps({"timestamp": time.time(), "position": 1, "ma_position": 1,
                                                "reason": "test", "anomaly": None, "block_new_entry": block}))

    state = dict(ee.FLAT_STATE)
    decide("news caution: SEC nominees")
    state = ee.run_once(ex, state)
    assert not state["in_position"]          # no new buy during news caution
    decide(None)
    state = ee.run_once(ex, state)
    assert state["in_position"]              # caution over: buys on the trend signal
    decide("news caution: hack")
    state = ee.run_once(ex, state)
    assert state["in_position"]              # an open trade is NOT sold on news


def test_news_caution_file_read_by_decision_agent(tmp_path, monkeypatch):
    import decision_agent as da
    monkeypatch.setattr(da, "NEWS_CAUTION_FILE", tmp_path / "news_caution.json")
    assert da.news_caution() is None
    da.NEWS_CAUTION_FILE.write_text(json.dumps({"reason": "News keyword match", "details": "x", "timestamp": time.time()}))
    assert da.news_caution()["details"] == "x"
    da.NEWS_CAUTION_FILE.write_text(json.dumps({"reason": "News keyword match", "details": "x", "timestamp": time.time() - 7200}))
    assert da.news_caution() is None
