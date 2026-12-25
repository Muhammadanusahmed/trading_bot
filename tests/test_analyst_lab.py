"""Offline tests for the market analyst, strategy selector, risk manager and paper lab.
No network: a fake HTTP getter serves made-up candles.  Run: python -m pytest tests -q"""
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from multi import analyst, config, decision, factors, lab, risk_manager, selector  # noqa: E402

DAY_MS = 86_400_000
# a Monday 00:30 UTC, so the latest closed daily candle is a Sunday
NOW = pd.Timestamp("2026-12-21 00:30", tz="UTC").timestamp()


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "MARKET_VIEW_FILE", tmp_path / "market_view.json")
    monkeypatch.setattr(config, "ATTENTION_LOG", tmp_path / "attention_log.jsonl")
    monkeypatch.setattr(config, "COIN_NEWS_LOG", tmp_path / "coin_news.jsonl")
    monkeypatch.setattr(config, "LAB_DIR", tmp_path / "lab")
    monkeypatch.setattr(config, "PAUSE_FILE", tmp_path / "PAUSE")
    monkeypatch.setattr(config, "UNIVERSE", {s: [s] for s in [f"C{i}/USDT" for i in range(8)] + ["BTC/USDT"]})
    return tmp_path


def make_series(n, drift, vol, seed):
    rng = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(drift + vol * rng.standard_normal(n)))


class FakeGet:
    """Serves Binance-shaped klines; futures and sentiment calls fail (factors must cope)."""

    def __init__(self, btc_drift=0.004, now=NOW, days=200):
        self.now, self.days, self.series = now, days, {}
        self.series["BTCUSDT"] = make_series(days, btc_drift, 0.01, 1)
        for i in range(8):   # C0 calm + rising ... C7 wild + falling
            self.series[f"C{i}USDT"] = make_series(days, 0.006 - 0.0015 * i, 0.01 + 0.01 * i, 10 + i)

    def __call__(self, url):
        if "/api/v3/klines" in url:
            sym = url.split("symbol=")[1].split("&")[0]
            closes = self.series[sym]
            last_open = (int(self.now * 1000) // DAY_MS) * DAY_MS   # today's (still open) candle
            rows = []
            for k, c in enumerate(closes):
                t = last_open - (len(closes) - k) * DAY_MS   # all closed, newest = yesterday
                rows.append([t, c, c * 1.01, c * 0.99, c, 1, t + DAY_MS - 1, 1e6, 10, 1, 5e5, 0])
            return rows
        raise OSError("offline")


def test_score_prefers_calm_coins():
    m = {f"C{i}": {"vol30": 0.01 * (i + 1), "taker_trend": 0.0} for i in range(6)}
    s = factors.score(m, factors.ROBUST_WEIGHTS)
    assert max(s, key=s.get) == "C0" and min(s, key=s.get) == "C5"


def test_score_skips_factor_with_too_few_values():
    m = {f"C{i}": {"vol30": 0.01 * (i + 1), "fund7": (0.5 if i == 0 else None)} for i in range(6)}
    s = factors.score(m, factors.ROBUST_WEIGHTS)
    assert max(s, key=s.get) == "C0"   # funding (1 value) ignored, not a crash


def test_coin_regime():
    assert factors.coin_regime({"ma50": 0.10, "ema_up": True}) == "up"
    assert factors.coin_regime({"ma50": -0.10, "ema_up": False}) == "down"
    assert factors.coin_regime({"ma50": 0.01, "ema_up": True}) == "sideways"


def test_selector_blocks_alts_when_risk_off():
    ok, why = selector.entry_allowed("swing_breakout", {"risk_on": False, "btc_vs_sma50_pct": -22}, "up")
    assert not ok and "risk-off" in why
    ok, why = selector.entry_allowed("swing_breakout", {"risk_on": True}, "down")
    assert not ok and "down" in why
    assert selector.entry_allowed("swing_breakout", {"risk_on": True}, "up") == (True, None)


def test_selector_pauses_strategy_with_lab_evidence():
    weeks = [{"regime": "risk_on", "returns": {"swing_breakout": -0.02, "btc_hold": 0.01}}] * config.MIN_WEEKS_FOR_EVIDENCE
    ok, why = selector.entry_allowed("swing_breakout", {"risk_on": True}, "up", weeks)
    assert not ok and "paper lab" in why
    ok, _ = selector.entry_allowed("swing_breakout", {"risk_on": True}, "up", weeks[:-1])
    assert ok   # one week short of the evidence threshold


def test_risk_plan_risk_off_is_all_usdt():
    view = {"market": {"risk_on": False}, "coins": {}, "scores": {}}
    w, notes = risk_manager.plan(view)
    assert w == {} and len(notes) == 2


def test_risk_plan_risk_on_caps():
    coins = {f"C{i}/USDT": {"ma50": 0.1} for i in range(8)}
    coins["BTC/USDT"] = {"ma50": 0.1}
    view = {"market": {"risk_on": True}, "coins": coins, "scores": {s: -i for i, s in enumerate(coins) if s != "BTC/USDT"}}
    w, _ = risk_manager.plan(view)
    assert w["BTC/USDT"] == pytest.approx(0.70)
    alts = {s: v for s, v in w.items() if s != "BTC/USDT"}
    assert len(alts) == 5 and all(v <= config.MAX_COIN_PERCENT / 100 for v in alts.values())
    assert sum(alts.values()) <= config.ALT_SLEEVE + 1e-9


def test_analyst_writes_view_and_lab_rebalances_once(tmp_data):
    get = FakeGet()
    view = analyst.run_once(get=get, now=NOW)
    assert config.MARKET_VIEW_FILE.exists() and view["as_of_weekday"] == 6
    assert view["market"]["risk_on"] is True
    assert view["coins"]["C0/USDT"]["fund7"] is None   # futures offline -> skipped, not fatal
    st = lab.load_state()
    assert st["portfolios"]["btc_hold"]["qty"].keys() == {"BTC/USDT"}
    assert st["portfolios"]["btc_trend"]["qty"].keys() == {"BTC/USDT"}
    eq0 = lab.equity(st["portfolios"]["btc_hold"], st["last_prices"])
    assert eq0 == pytest.approx(config.LAB_CAPITAL_USDT * (1 - config.LAB_COST_PERCENT / 100))
    assert lab.update(view) is None   # same day again: nothing happens
    assert (tmp_data / "attention_log.jsonl").exists()


def test_lab_holds_when_halted(tmp_data):
    (tmp_data / "PAUSE").write_text("stop")
    analyst.run_once(get=FakeGet(), now=NOW)
    st = lab.load_state()
    assert all(not pf["qty"] for pf in st["portfolios"].values())   # kill switch: no buys


def test_risk_off_market_keeps_btc_trend_in_usdt(tmp_data):
    view = analyst.run_once(get=FakeGet(btc_drift=-0.006), now=NOW)
    assert view["market"]["risk_on"] is False
    st = lab.load_state()
    assert st["portfolios"]["btc_trend"]["qty"] == {} and st["portfolios"]["smart_mix"]["qty"] == {}
    assert st["portfolios"]["btc_hold"]["qty"]   # benchmark still holds BTC


def test_decision_selector_block(tmp_data, monkeypatch):
    analyst.run_once(get=FakeGet(btc_drift=-0.006), now=NOW)
    view = decision.load_market_view(now=NOW + 60)
    assert view is not None
    assert decision.selector_block("swing", "C0/USDT", view, []).startswith("selector: market risk-off")
    monkeypatch.setattr(config, "USE_SELECTOR", False)
    assert decision.selector_block("swing", "C0/USDT", view, []) is None
    assert decision.load_market_view(now=NOW + 40 * 3600) is None   # stale view is ignored


def test_daily_btc_trend_follows_market_every_day(tmp_data):
    analyst.run_once(get=FakeGet(), now=NOW)                      # Sunday candle: everyone rebalances
    st = lab.load_state()
    assert st["portfolios"]["btc_trend_daily"]["qty"].keys() == {"BTC/USDT"}
    analyst.run_once(get=FakeGet(btc_drift=-0.006, now=NOW + 86400), now=NOW + 86400)   # Monday, risk off
    st = lab.load_state()
    assert st["portfolios"]["btc_trend_daily"]["qty"] == {}       # daily one sold
    assert st["portfolios"]["btc_trend"]["qty"].keys() == {"BTC/USDT"}   # weekly one waits for Sunday


def test_lab_report_runs(tmp_data, capsys):
    analyst.run_once(get=FakeGet(), now=NOW)
    lab.report()
    out = capsys.readouterr().out
    assert "btc_trend_daily" in out and "weeks recorded" in out


SEL = {"params": {"day": {"breakout_bars": 16}, "swing": {"breakout_bars": 10}},
       "styles": {"day": [], "swing": [{"symbol": "C1/USDT", "score": 0.5}]}}


def test_day_force_coins_fill_day_list_in_paper(monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(config, "DAY_FORCE_COINS", ["C0/USDT", "C2/USDT", "DOGE/USDT", "NOPE/USDT"])
    out = config.apply_day_override(SEL)
    assert [p["symbol"] for p in out["styles"]["day"]] == ["C0/USDT", "C2/USDT"]   # meme/unknown dropped
    assert out["styles"]["swing"] == SEL["styles"]["swing"] and out["day_forced"]
    assert SEL["styles"]["day"] == []   # original not mutated


def test_day_force_coins_ignored_unless_dry_run(monkeypatch):
    monkeypatch.setattr(config, "DAY_FORCE_COINS", ["C0/USDT"])
    monkeypatch.setattr(config, "DRY_RUN", False)
    assert config.apply_day_override(SEL) is SEL
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(config, "DAY_FORCE_COINS", [])
    assert config.apply_day_override(SEL) is SEL
