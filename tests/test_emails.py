import json

import pytest

import email_utils
from multi import execution as ex_mod
from tests.test_multi import T0, engine, item, write_decisions, env  # noqa: F401


def test_paper_buy_and_sell_emails_multi(env, sent_emails, monkeypatch):
    monkeypatch.setattr(email_utils, "PAPER_TRADE_EMAIL", True)
    eng, fx, clock = engine({"SOL/USDT": 100.0})
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", T0 - 30, 100.0, 1.0)})
    eng.run_once()
    pos = eng.states["day"]["positions"]["SOL/USDT"]
    fx.prices["SOL/USDT"] = pos["target_price"] + 0.01
    clock.t += 600
    eng.run_once()
    subjects = [s for s, _ in sent_emails]
    assert subjects[0].startswith("[PAPER] BUY SOL/USDT (day trading)")
    assert subjects[1].startswith("[PAPER] SELL SOL/USDT (day trading)") and "PROFIT" in subjects[1]
    body = sent_emails[1][1]
    for word in ("Buy price", "Sell price", "Reason", "Profit/loss", "Fees", "Paper balance"):
        assert word in body
    assert "Stop-loss" in sent_emails[0][1] and "Target" in sent_emails[0][1]


def test_paper_email_off_and_failure_never_breaks_trading(env, monkeypatch):
    monkeypatch.setattr(email_utils, "PAPER_TRADE_EMAIL", True)

    def boom(*a, **k):
        raise OSError("smtp down")
    monkeypatch.setattr(email_utils, "send_email", boom)
    eng, fx, clock = engine({"SOL/USDT": 100.0})
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", T0 - 30, 100.0, 1.0)})
    eng.run_once()   # must not raise
    assert "SOL/USDT" in eng.states["day"]["positions"]


def test_paper_email_switch_off(sent_emails, monkeypatch):
    monkeypatch.setattr(email_utils, "PAPER_TRADE_EMAIL", False)
    email_utils.paper_trade_email("buy", "BTC/USDT", "BTC bot, 4h", {"price": 1})
    assert sent_emails == []


def test_btc_paper_sell_email(sent_emails, monkeypatch, tmp_path):
    import execution_engine as ee
    monkeypatch.setattr(email_utils, "PAPER_TRADE_EMAIL", True)
    monkeypatch.setattr(ee, "TRADE_LOG", tmp_path / "trade_log.jsonl")
    ee.log_trade("DRY_RUN stop-loss filled", {"symbol": "BTC/USDT", "price": 45920.6, "quantity": 0.001,
                                              "entry_price": 46904.67, "net_pnl_usdt": -1.15, "pnl_percent": -2.3,
                                              "fees_total_usdt": 0.099, "paper_balance_usdt": 994.79, "reason": "stop"})
    s, body = sent_emails[0]
    assert s.startswith("[PAPER] SELL BTC/USDT (BTC bot, 4h)") and "LOSS -1.15 USDT" in s
    assert "994.79" in body


def test_flag_on():
    import os
    os.environ["X_TEST_FLAG"] = "false"
    assert email_utils.flag_on("X_TEST_FLAG", True) is False
    os.environ["X_TEST_FLAG"] = "maybe"
    assert email_utils.flag_on("X_TEST_FLAG", True) is True
    del os.environ["X_TEST_FLAG"]


def test_volume_and_news_alerts_logged_without_email(monkeypatch, tmp_path):
    import anomaly_detector as ad
    calls = []
    monkeypatch.setattr(ad, "send_email", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(ad, "ALERT_LOG", tmp_path / "anomaly_log.jsonl")
    monkeypatch.setattr(ad, "FLAG_FILE", tmp_path / "anomaly_flag.json")
    assert ad.VOLUME_SPIKE_EMAIL is False and ad.NEWS_EMAIL is False   # defaults (user, 2026-12-25)
    ad.raise_alert("Volume spike", "x", force_flat=False, email=ad.VOLUME_SPIKE_EMAIL)
    ad.raise_alert("Price shock", "y", force_flat=True)
    assert len(calls) == 1 and "Price shock" in calls[0][0]
    assert len(open(tmp_path / "anomaly_log.jsonl").readlines()) == 2
    assert (tmp_path / "anomaly_flag.json").exists()


def test_multi_market_news_email_off_by_default():
    from multi import anomaly
    assert anomaly.MARKET_NEWS_EMAIL is False
