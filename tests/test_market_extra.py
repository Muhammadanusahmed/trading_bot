"""Data recorder: futures from 3 exchanges, liquidations, ETF parser, source status, news feeds."""
import json
import time
from types import SimpleNamespace

import pytest

from market_extra import futures, liquidations, recorder, status


@pytest.fixture(autouse=True)
def tmp_status(tmp_path, monkeypatch):
    monkeypatch.setattr(status, "STATUS_DIR", tmp_path / "status")
    monkeypatch.setattr(recorder, "DATA_DIR", tmp_path)
    monkeypatch.setattr(recorder, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(recorder, "LATEST", tmp_path / "latest.json")
    return tmp_path


def fake_get(url):
    if "fapi.binance.com" in url:
        if "DEAD" in url:
            raise OSError("no such symbol")
        if "premiumIndex" in url:
            return {"markPrice": "100", "lastFundingRate": "0.0001"}
        if "openInterest" in url:
            return {"openInterest": "1000"}                    # coins -> 100k USD
        if "globalLongShort" in url or "topLongShort" in url:
            return [{"longShortRatio": "1.5"}]
        if "takerlongshort" in url:
            return [{"buyVol": "10", "sellVol": "5"}]
    if "okx.com" in url:
        if "funding-rate" in url:
            return {"data": [{"fundingRate": "0.0003"}]}
        if "open-interest" in url:
            return {"data": [{"oiUsd": "300000"}]}
        if "long-short" in url:
            return {"data": [["1", "2.0"]]}
        if "taker-volume" in url:
            return {"data": [["2", "1", "1"], ["1", "400", "600"]]}
    if "bybit.com" in url:
        if "tickers" in url:
            return {"result": {"list": [{"fundingRate": "-0.0001", "openInterestValue": "100000", "markPrice": "100"}]}}
        if "account-ratio" in url:
            return {"result": {"list": [{"buyRatio": "0.6", "sellRatio": "0.4"}]}}
    raise AssertionError(url)


def test_futures_snapshot_and_aggregate():
    snap, worked, errors = futures.snapshot(["BTC", "DEAD"], get=fake_get, pause=0)
    b = snap["BTC"]
    assert b["binance"]["oi_usd"] == 100_000 and b["binance"]["taker_buy_usd"] == 1000
    assert b["okx"]["taker_buy_usd"] == 600 and b["okx"]["taker_sell_usd"] == 400   # closed hour, not the forming one
    assert abs(b["bybit"]["long_short"] - 1.5) < 1e-9
    a = b["all"]
    assert a["oi_usd"] == 500_000
    assert abs(a["funding_oi_weighted"] - (100e3 * 1e-4 + 300e3 * 3e-4 - 100e3 * 1e-4) / 500e3) < 1e-12
    assert snap["DEAD"]["binance"] is None and worked == {"binance": 1, "okx": 2, "bybit": 2}


def test_record_futures_writes_file_status_latest(tmp_status, monkeypatch):
    monkeypatch.setattr(recorder, "COINS", ["BTC", "ETH"])
    monkeypatch.setattr(futures, "snapshot", lambda coins, get=None: snapshot_real(coins))
    recorder.record_futures(now=time.mktime((2026, 12, 25, 22, 0, 0, 0, 0, 0)))
    files = list((tmp_status / "futures").glob("*.jsonl"))
    rec = json.loads(files[0].read_text())
    assert set(rec["coins"]) == {"BTC", "ETH"}
    assert status.read("futures_okx")["state"] == "ok"
    assert json.loads((tmp_status / "latest.json").read_text())["total_oi_usd"] == 1_000_000


def snapshot_real(coins):
    import market_extra.futures as f
    out, worked, errors = {}, {e: 0 for e in f.EXCHANGES}, {e: None for e in f.EXCHANGES}
    for c in coins:
        row = {ex: fn(c, fake_get) for ex, fn in f.FETCHERS.items()}
        for ex in f.EXCHANGES:
            worked[ex] += 1
        row["all"] = f.aggregate({e: row[e] for e in f.EXCHANGES})
        out[c] = row
    return out, worked, errors


def test_liquidation_parsers():
    b = liquidations.parse_binance({"o": {"s": "BTCUSDT", "S": "SELL", "z": "0.5", "ap": "50000", "T": 1}})
    assert b == [{"t": 1, "ex": "binance", "coin": "BTC", "side": "long", "usd": 25000.0, "px": 50000.0}]
    assert liquidations.parse_binance({"o": {"s": "BTCUSDC"}}) == []
    o = liquidations.parse_okx({"arg": {"channel": "liquidation-orders"}, "data": [
        {"instId": "ETH-USDT-SWAP", "details": [{"side": "buy", "posSide": "short", "sz": "10", "bkPx": "3000", "ts": "2"}]}]},
        {"ETH-USDT-SWAP": 0.1})
    assert o[0]["side"] == "short" and o[0]["usd"] == 3000.0 and o[0]["coin"] == "ETH"
    y = liquidations.parse_bybit({"topic": "allLiquidation.SOLUSDT", "data": [{"T": 3, "s": "SOLUSDT", "S": "Buy", "v": "2", "p": "60"}]})
    assert y[0]["side"] == "long" and y[0]["usd"] == 120.0


def test_liquidation_hourly_totals(tmp_path):
    r = liquidations.Recorder(liq_dir=tmp_path / "liq", hourly=tmp_path / "h.jsonl")
    t0 = 1798236000                      # an exact hour
    r.add([{"t": 1, "ex": "binance", "coin": "BTC", "side": "long", "usd": 100.0, "px": 1}], now=t0 + 10)
    r.add([{"t": 2, "ex": "okx", "coin": "BTC", "side": "short", "usd": 40.0, "px": 1}], now=t0 + 20)
    r.add([], now=t0 + 3600 + 5)         # next hour: the last one is written
    h = json.loads((tmp_path / "h.jsonl").read_text())
    assert h["total_long_usd"] == 100 and h["total_short_usd"] == 40
    assert h["coins"]["BTC"] == {"long": 100, "short": 40} and h["by_exchange"]["okx"]["events"] == 1
    assert len(list((tmp_path / "liq").glob("*.jsonl"))) == 1


def test_status_failing_rule():
    now = time.time()
    status.ok("x", "futures", 3600)
    assert not status.failing(status.read("x"), now)
    for _ in range(3):
        status.fail("x", "futures", 3600, "boom")
    assert not status.failing(status.read("x"), now)                   # broken, but not 2 intervals yet
    assert status.failing(status.read("x"), now + 3 * 3600)
    status.fail("etf", "etf", 86400, "403", state="blocked")
    assert not status.failing(status.read("etf"), now + 10 * 86400)   # known block, not an outage


def test_farside_parser():
    html = """<table class="etf"><tr><th></th><th>IBIT</th><th>Total</th></tr>
      <tr><td>23 Dec 2026</td><td>10.5</td><td>(120.4)</td></tr>
      <tr><td>24 Dec 2026</td><td>1,200.0</td><td>1,250.0</td></tr>
      <tr><td>25 Dec 2026</td><td>-</td><td>-</td></tr>
      <tr><td>Total</td><td>1</td><td>2</td></tr></table>"""
    assert recorder.parse_farside(html) == {"2026-12-23": -120.4, "2026-12-24": 1250.0}


def test_etf_blocked_is_not_an_outage(monkeypatch):
    monkeypatch.delenv("SOSOVALUE_API_KEY", raising=False)
    monkeypatch.setattr(recorder, "_farside", lambda a: (_ for _ in ()).throw(PermissionError("Cloudflare 403")))
    assert recorder.record_etf() is None
    assert status.read("etf_flows")["state"] == "blocked"


def test_fear_greed_once_per_day(tmp_status):
    get = lambda url: {"data": [{"value": "30", "value_classification": "Fear", "timestamp": "1798156800"},
                                {"value": "25", "value_classification": "Extreme Fear", "timestamp": "1798070400"}]}
    assert recorder.record_fear_greed(get)["value"] == 30
    recorder.record_fear_greed(get)
    lines = (tmp_status / "fear_greed.jsonl").read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[-1])["value"] == 30


def test_news_freshness_and_feed_list():
    from news_sources import NEWS_FEEDS, is_fresh
    assert len(NEWS_FEEDS) >= 10 and len(set(NEWS_FEEDS)) == len(NEWS_FEEDS)
    old = time.gmtime(time.time() - 3 * 86400)
    assert not is_fresh({"published_parsed": old})
    assert is_fresh({"published_parsed": time.gmtime()}) and is_fresh({})


def test_multi_anomaly_ignores_old_headlines(monkeypatch, tmp_path):
    from multi import anomaly, config
    from news_filter import build_coin_matchers
    monkeypatch.setattr(anomaly, "send_email", lambda *a, **k: None)
    monkeypatch.setattr(config, "ANOMALY_LOG", tmp_path / "a.jsonl")
    monkeypatch.setattr(config, "NEWS_FEEDS", ["feed"])
    old = time.gmtime(time.time() - 2 * 86400)
    monkeypatch.setattr(anomaly, "parse_feed", lambda url: SimpleNamespace(entries=[
        {"link": "a", "title": "Solana exploit drains $5M", "published_parsed": old}]))
    flags = {"coins": {}, "market": None}
    anomaly.check_news(flags, ["something seen before"], build_coin_matchers({"SOL/USDT": ["SOL", "Solana"]}))
    assert not flags["coins"]          # a backlog headline from a newly added feed must not sell SOL


def test_data_collector_records_coins_and_status(monkeypatch, tmp_path):
    import data_collector as dc
    monkeypatch.setattr(dc, "NEWS_LOG", tmp_path / "news.jsonl")
    monkeypatch.setattr(dc, "NEWS_FEEDS", ["https://good.example/feed", "https://bad.example/feed"])

    def fetch(url):
        if "bad" in url:
            raise OSError("timeout")
        return SimpleNamespace(feed={"title": "Good"}, entries=[{"link": "l1", "title": "Solana and Bitcoin rally"}])
    seen = dc.log_news({}, fetch=fetch)
    rec = json.loads((tmp_path / "news.jsonl").read_text())
    assert set(rec["coins"]) == {"SOL", "BTC"} and rec["feed"] == "good"
    assert "l1" in seen
    assert status.read("news_good")["state"] == "ok" and status.read("news_bad")["state"] == "error"
