"""Picks bot: rating, rules, scanner (fake market) and paper trader accounting."""
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from picks import config as C
from picks import market, scanner
from picks.rating import label, rating
from picks.rules import is_meme_pick, is_trend_pick
from picks.trader import Trader

DAY = 86400


def candles(n, start=100.0, step=0.01, vol=1000.0, interval_ms=DAY * 1000, end_ms=None, noise=0.002, seed=1):
    rng = np.random.default_rng(seed)
    end_ms = end_ms or int(datetime(2026, 12, 25, tzinfo=timezone.utc).timestamp() * 1000)
    rows, px = [], start
    for i in range(n):
        o = px
        c = o * (1 + step + rng.normal(0, noise))
        h, l = max(o, c) * 1.003, min(o, c) * 0.997
        t = end_ms - (n - i) * interval_ms
        rows.append([t, o, h, l, c, vol, vol * c])
        px = c
    return rows


def frame(rows):
    df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume", "quote_volume"])
    return df.drop(columns="t")


def test_rating_up_and_down():
    up = rating(frame(candles(260, step=0.01))).rating.iloc[-1]
    down = rating(frame(candles(260, step=-0.01))).rating.iloc[-1]
    assert up > 0.5 and label(up) == "Strong Buy"
    assert down < -0.3
    assert label(None) == "–"


def test_rules():
    row = {"rating": 0.8, "quote_volume": 5e6, "vol_x": 2.0, "atr": 1.0}
    assert is_trend_pick(row, rating_min=0.7, vol_x=1.5, min_qv=2e6)
    assert not is_trend_pick({**row, "vol_x": 1.0}, rating_min=0.7, vol_x=1.5, min_qv=2e6)
    assert not is_trend_pick({**row, "quote_volume": 1e5}, rating_min=0.7, vol_x=1.5, min_qv=2e6)
    meme = {"rating": 0.7, "vol_x": 5, "rise4": 4, "atr": 0.1}
    assert is_meme_pick(meme, hype=True)
    assert not is_meme_pick(meme, hype=False)


def test_scan_with_fake_market(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(C, "RATING_MIN", 0.5)
    tick = {
        "UPCOIN": {"price": 150.0, "quote_volume": 9e6, "okx": True, "binance": True, "source": "okx"},
        "FLAT": {"price": 1.0, "quote_volume": 9e6, "okx": True, "binance": False, "source": "okx"},
        "TINY": {"price": 1.0, "quote_volume": 1e4, "okx": True, "binance": False, "source": "okx"},
        "USDC": {"price": 1.0, "quote_volume": 9e8, "okx": True, "binance": True, "source": "okx"},
        "PEPE": {"price": 0.001, "quote_volume": 9e6, "okx": True, "binance": True, "source": "okx"},
    }

    def fake_candles(coin, interval, source="okx", limit=250, get=None):
        if interval == "1h":
            rows = candles(100, start=0.001, step=0.0, interval_ms=3600 * 1000, vol=100)
            # last 4 hours: strong rise on a big volume surge
            for k in range(4, 0, -1):
                o = rows[-k - 1][4]
                c = o * 1.02
                rows[-k] = [rows[-k][0], o, c * 1.001, o * 0.999, c, 2000.0, 2000.0 * c]
            return rows, source
        if coin == "UPCOIN":
            rows = candles(250, step=0.01)
            rows[-1][5] *= 3
            rows[-1][6] *= 3
            return rows, source
        return candles(250, step=0.0, noise=0.0005), source

    monkeypatch.setattr(market, "all_tickers", lambda get=None: tick)
    monkeypatch.setattr(market, "candles", fake_candles)
    monkeypatch.setattr(market, "coingecko_trending", lambda get=None: ["PEPE"])
    monkeypatch.setattr(market, "coingecko_top_gainers", lambda n=30, get=None: [])
    out = scanner.scan(pause=0)
    assert out["universe_size"] == 3          # TINY (volume) and USDC (stablecoin) left out
    assert [p["coin"] for p in out["trend_picks"]] == ["UPCOIN"]
    assert [p["coin"] for p in out["meme_picks"]] == ["PEPE"]
    assert "FLAT" in out["daily"] and "PEPE" not in [p["coin"] for p in out["trend_picks"]]
    json.dumps(out)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def make_trader(tmp_path, t, scan):
    (tmp_path / "scan.json").write_text(json.dumps(scan))
    return Trader(clock=Clock(t), state_file=tmp_path / "state.json", trade_log=tmp_path / "log.jsonl",
                  scan_file=tmp_path / "scan.json", pause_file=tmp_path / "PAUSE")


def noon(y=2026, m=12, d=20, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc).timestamp()


def trend_scan(t, coin="AAA", atr=5.0, day="2026-12-19", daily=None):
    return {"timestamp": t, "btc_above_50d": True, "daily": daily or {},
            "trend_picks": [{"coin": coin, "day": day, "atr": atr, "rating": 0.8, "label": "Strong Buy", "vol_x": 2.0}],
            "meme_picks": []}


def logs(tmp_path):
    return [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines()]


def test_trader_buy_then_ema_exit(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "LEVERAGE", 1.0)
    t = noon()
    tr = make_trader(tmp_path, t, trend_scan(t))
    tr.run_once({"AAA": 100.0})
    p = tr.state["positions"]["AAA"]
    assert p["style"] == "trend" and abs(p["stop"] - 90.0) < 1e-9
    assert abs(p["margin"] - 1000 * 0.2 / (1 + 0.001)) < 1e-6
    # same signal again: no second buy
    tr.run_once({"AAA": 100.0})
    assert len([r for r in logs(tmp_path) if r["action"] == "DRY_RUN buy"]) == 1
    # next day: the 20 Dec candle closed below EMA20 -> sell
    tr.clock.t = noon(d=21)
    daily = {"AAA": {"day": "2026-12-20", "close": 99.0, "ema20": 101.0}}
    (tmp_path / "scan.json").write_text(json.dumps({**trend_scan(tr.clock.t, day="2026-12-20"), "trend_picks": [], "daily": daily}))
    tr.run_once({"AAA": 99.0})
    assert "AAA" not in tr.state["positions"]
    sell = logs(tmp_path)[-1]
    assert sell["action"] == "DRY_RUN sell" and "EMA20" in sell["reason"]
    assert sell["net_pnl_usdt"] < 0 and abs(tr.state["cash"] + 0 - (1000 + sell["net_pnl_usdt"])) < 1e-6


def test_trader_stop_and_flat_costs(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "LEVERAGE", 1.0)
    t = noon()
    tr = make_trader(tmp_path, t, trend_scan(t))
    tr.run_once({"AAA": 100.0})
    tr.run_once({"AAA": 89.0})
    last = logs(tmp_path)[-1]
    assert last["action"] == "DRY_RUN stop-loss filled"
    assert -0.13 * 200 < last["net_pnl_usdt"] < -0.10 * 200      # ~11% loss + costs on ~200 USDT
    assert tr.state["trades"] == 1 and tr.state["wins"] == 0


def test_trader_leverage_liquidation(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "LEVERAGE", 3.0)
    t = noon()
    tr = make_trader(tmp_path, t, trend_scan(t, atr=20.0))      # stop at 60, far below the liquidation price
    tr.run_once({"AAA": 100.0})
    p = tr.state["positions"]["AAA"]
    assert 66 < p["liquidation"] < 68
    tr.run_once({"AAA": 66.0})
    last = logs(tmp_path)[-1]
    assert "Liquidated" in last["reason"]
    assert abs(last["net_pnl_usdt"] + p["margin"] + p["fee_in"]) < 1e-6   # lost margin + entry fee


def test_trader_meme_day_end_and_target(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "LEVERAGE", 1.0)
    t = noon(h=12)
    scan = {"timestamp": t, "daily": {}, "trend_picks": [],
            "meme_picks": [{"coin": "PEPE", "hour": "2026-12-20 11:00", "atr": 0.0001, "rating": 0.7,
                            "vol_x": 4.0, "rise4": 3.0, "in_hype_list": True}]}
    tr = make_trader(tmp_path, t, scan)
    tr.run_once({"PEPE": 0.001})
    p = tr.state["positions"]["PEPE"]
    assert p["style"] == "meme" and abs(p["target"] - 0.0013) < 1e-12
    tr.clock.t = noon(h=14)
    tr.run_once({"PEPE": 0.0014})
    assert logs(tmp_path)[-1]["reason"].startswith("Target hit")
    # a new signal later, then the day ends (19:00 UTC) before stop/target
    tr.clock.t = noon(h=15)
    scan["meme_picks"][0]["hour"] = "2026-12-20 14:00"
    scan["timestamp"] = tr.clock.t
    (tmp_path / "scan.json").write_text(json.dumps(scan))
    tr.run_once({"PEPE": 0.001})
    assert "PEPE" in tr.state["positions"]
    tr.clock.t = noon(h=18) + 57 * 60
    tr.run_once({"PEPE": 0.00101})
    assert logs(tmp_path)[-1]["reason"].startswith("Day end")


def test_trader_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "LEVERAGE", 1.0)
    t = noon()
    tr = make_trader(tmp_path, t, trend_scan(t - 5 * 3600))      # old scan
    tr.run_once({"AAA": 100.0})
    assert not tr.state["positions"] and "old" in tr.state["blocked"]
    (tmp_path / "PAUSE").write_text("")
    (tmp_path / "scan.json").write_text(json.dumps(trend_scan(t)))
    tr.run_once({"AAA": 100.0})
    assert not tr.state["positions"] and tr.state["blocked"] == "PAUSE file"
    (tmp_path / "PAUSE").unlink()
    (tmp_path / "scan.json").write_text(json.dumps({**trend_scan(t), "btc_above_50d": False}))
    monkeypatch.setattr(C, "USE_BTC_FILTER", True)
    tr.run_once({"AAA": 100.0})
    assert not tr.state["positions"]                               # BTC below its 50-day average


def test_trader_daily_loss_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "LEVERAGE", 1.0)
    t = noon()
    tr = make_trader(tmp_path, t, trend_scan(t))
    tr.state["day"] = {"date": "2026-12-20", "start_equity": 1100.0}   # already down > 3% today
    tr.run_once({"AAA": 100.0})
    assert not tr.state["positions"] and "loss limit" in tr.state["blocked"]
