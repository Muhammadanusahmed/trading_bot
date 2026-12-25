import json
import time

import pytest

import daily_report as dr

NOW = 1798218000.0   # 2026-12-25 18:00 UTC = 23:00 PKT


def ts(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(epoch))


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(dr, "BASE", tmp_path)
    monkeypatch.setattr(dr, "DATA", tmp_path / "data")
    monkeypatch.setattr(dr, "MULTI", tmp_path / "data" / "multi")
    monkeypatch.setattr(dr, "STATE_FILE", tmp_path / "data" / "daily_report_state.json")
    monkeypatch.setattr(dr, "DAILY_REPORT_EMAIL", True)
    (tmp_path / "data" / "multi").mkdir(parents=True)
    return tmp_path / "data"


def write(path, rows):
    with open(path, "a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_no_activity_no_email(data, sent_emails):
    write(data / "trade_log.jsonl", [{"timestamp": ts(NOW - 3 * 86400), "action": "DRY_RUN buy", "price": 1}])
    write(data / "anomaly_log.jsonl", [{"timestamp": ts(NOW - 3600), "reason": "Volume spike", "details": "x"}])
    assert dr.run(now=NOW) == "quiet"
    assert sent_emails == []


def test_trade_day_sends_once(data, sent_emails):
    write(data / "trade_log.jsonl", [
        {"timestamp": ts(NOW - 5000), "action": "DRY_RUN sell", "symbol": "BTC/USDT", "price": 50100, "entry_price": 47068.86,
         "entry_time": ts(NOW - 90000), "net_pnl_usdt": 16.4, "pnl_percent": 6.5, "fees_total_usdt": 0.5,
         "paper_balance_usdt": 1011.2, "reason": "MA turned down"}])
    write(data / "multi" / "trade_log.jsonl", [
        {"timestamp": ts(NOW - 4000), "action": "DRY_RUN buy", "bucket": "day", "symbol": "SOL/USDT", "price": 61.2,
         "quantity": 2, "value_usdt": 122.4, "stop_price": 60.1, "target_price": 62.3}])
    assert dr.run(now=NOW) == "sent"
    subject, body = sent_emails[0]
    assert "2 trades" in subject and "+16.40" in subject
    assert "BECHA" in body and "KHAREEDA" in body and "SOL/USDT" in body and "MA turned down" in body
    assert dr.run(now=NOW + 600) == "already"           # same day: never twice
    assert len(sent_emails) == 1
    assert dr.run(now=NOW + 86400) == "quiet"           # next day: old trades are not reported again


def test_important_event_alone_sends(data, sent_emails):
    write(data / "multi" / "anomaly_log.jsonl", [
        {"timestamp": ts(NOW - 100), "scope": "XRP/USDT", "reason": "Price shock (drop)", "details": "-6%", "force_exit": True},
        {"timestamp": ts(NOW - 50), "scope": "market", "reason": "Severe market news", "details": "SEC", "force_exit": False},
        {"timestamp": ts(NOW - 40), "scope": "BTC/USDT", "reason": "News risk for this coin", "details": "ban", "force_exit": True}])
    assert dr.run(now=NOW) == "sent"
    body = sent_emails[0][1]
    assert "KHAAS BAATEIN" in body and "Price shock (drop)" in body and "Severe market news" not in body and "News risk" not in body
    assert sent_emails[0][0].endswith(": 1 khaas baat")


def test_switch_off(data, sent_emails, monkeypatch):
    monkeypatch.setattr(dr, "DAILY_REPORT_EMAIL", False)
    write(data / "trade_log.jsonl", [{"timestamp": ts(NOW - 10), "action": "DRY_RUN buy", "symbol": "BTC/USDT", "price": 1}])
    assert dr.run(now=NOW) == "off" and sent_emails == []
