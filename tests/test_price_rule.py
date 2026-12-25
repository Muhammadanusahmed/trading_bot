"""One sudden-move rule for every coin (user, 2026-12-25): a 3% drop in 5 min sells,
a 3% jump never sells (only blocks new buys), a BTC drop blocks the whole market."""
import json
import time
from collections import deque

import pytest

import anomaly_detector as ad
from multi import anomaly, config


class Ticker:
    def __init__(self, prices):
        self.prices = prices

    def fetch_ticker(self, sym):
        return {"last": self.prices[sym]}

    def fetch_tickers(self, syms):
        return {s: {"last": self.prices[s]} for s in syms}


@pytest.fixture
def btc(tmp_path, monkeypatch):
    mails = []
    monkeypatch.setattr(ad, "send_email", lambda s, b, **k: mails.append(s))
    for name in ("ALERT_LOG", "FLAG_FILE", "NEWS_CAUTION_FILE"):
        monkeypatch.setattr(ad, name, tmp_path / name.lower())
    return tmp_path, mails


def test_shared_threshold():
    assert ad.PRICE_SHOCK_PERCENT == config.PRICE_SHOCK_PERCENT == config.BTC_SHOCK_PERCENT == 3.0
    assert ad.PRICE_WINDOW_MINUTES == config.PRICE_WINDOW_MINUTES == 5


def test_btc_bot_drop_sells_and_emails(btc):
    tmp, mails = btc
    hist = deque([(time.time() - 60, 100.0)])
    ad.check_price_shock(Ticker({ad.SYMBOL: 96.9}), hist)
    assert (tmp / "flag_file").exists() and mails and "Price shock" in mails[0]


def test_btc_bot_jump_does_not_sell_or_email(btc):
    tmp, mails = btc
    hist = deque([(time.time() - 60, 100.0)])
    ad.check_price_shock(Ticker({ad.SYMBOL: 103.1}), hist)
    assert not (tmp / "flag_file").exists()            # no forced sale
    assert json.loads((tmp / "news_caution_file").read_text())["reason"] == "Price jump"   # new buys blocked
    assert mails == []


@pytest.fixture
def multi(tmp_path, monkeypatch):
    mails = []
    monkeypatch.setattr(anomaly, "send_email", lambda s, b, **k: mails.append(s))
    monkeypatch.setattr(config, "ANOMALY_LOG", tmp_path / "anomaly_log.jsonl")
    anomaly._last_email.clear()
    return mails


def run_multi(prices_then, prices_now):
    flags, windows = {}, {}
    now = time.time()
    for s, p in prices_then.items():
        windows[s] = deque([(now - 60, p)])
    anomaly.check_prices(Ticker(prices_now), flags, windows, list(prices_now))
    return flags


def test_multi_alt_drop_3pct_sells(multi):
    flags = run_multi({"XRP/USDT": 1.0}, {"XRP/USDT": 0.969})
    assert flags["coins"]["XRP/USDT"]["force_exit"] is True and multi


def test_multi_jump_does_not_sell_or_email(multi):
    flags = run_multi({"XRP/USDT": 1.0}, {"XRP/USDT": 1.031})
    assert flags["coins"]["XRP/USDT"].get("force_exit") is not True
    assert multi == []


def test_multi_btc_drop_blocks_market(multi):
    flags = run_multi({"BTC/USDT": 100.0}, {"BTC/USDT": 96.9})
    assert flags["market"]["reason"] == "BTC price shock"
    assert flags["coins"]["BTC/USDT"]["force_exit"] is True
