"""Offline tests for the multi-coin system: fake exchange, fake clock, no network.
Run from the bot folder:  python -m pytest tests -q"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ccxt  # noqa: E402

from multi import config  # noqa: E402
from multi import execution as ex_mod  # noqa: E402
from multi.backtest import simulate  # noqa: E402
from multi.strategies import DEFAULT_PARAMS, make_plan, trailing_stop  # noqa: E402

DAY = dict(DEFAULT_PARAMS["day"])
SWING = dict(DEFAULT_PARAMS["swing"])
T0 = 1_797_000_000 - (1_797_000_000 % 86400) + 6 * 3600   # 06:00 UTC, far from the 19:00 day end


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class FakeExchange:
    """Just enough of ccxt for the engine. Prices set per symbol."""

    def __init__(self, prices):
        self.prices = dict(prices)
        self.balance = {"USDT": 10_000.0}
        self.orders = {}
        self.n = 0
        self.fail_stop = False
        self.fail_buy_after_fill = False
        self.cancel_fail = False

    def fetch_tickers(self, symbols):
        return {s: {"last": self.prices[s]} for s in symbols if s in self.prices}

    def fetch_balance(self):
        return {"free": dict(self.balance)}

    def market(self, s):
        return {"limits": {"amount": {"min": 0.0001}}}

    def amount_to_precision(self, s, q):
        return f"{int(float(q) * 10_000) / 10_000:.4f}"   # ccxt truncates

    def price_to_precision(self, s, p):
        return f"{float(p):.6f}"

    def _id(self):
        self.n += 1
        return str(self.n)

    def create_market_buy_order(self, s, qty, params=None):
        qty = float(qty)
        price = self.prices[s]
        base = s.split("/")[0]
        self.balance["USDT"] -= qty * price
        self.balance[base] = self.balance.get(base, 0) + qty * 0.999   # 0.1% fee taken in the coin
        o = {"id": self._id(), "status": "closed", "filled": qty, "average": price, "clientOrderId": (params or {}).get("clientOrderId"),
             "fees": [{"currency": base, "cost": qty * 0.001}]}
        self.orders[o["id"]] = o
        if self.fail_buy_after_fill:
            self.fail_buy_after_fill = False
            raise ccxt.NetworkError("timeout")
        return o

    def create_order(self, s, typ, side, qty, price=None, params=None):
        if self.fail_stop:
            raise ccxt.ExchangeError("stop rejected")
        o = {"id": self._id(), "status": "open", "type": typ, "symbol": s, "amount": float(qty), "stopPrice": float(params["stopPrice"])}
        self.orders[o["id"]] = o
        base = s.split("/")[0]
        self.balance[base] -= float(qty)   # locked by the stop
        return o

    def cancel_order(self, oid, s):
        if self.cancel_fail:
            raise ccxt.NetworkError("cancel failed")
        o = self.orders[oid]
        o["status"] = "canceled"
        self.balance[s.split("/")[0]] += o["amount"]

    def fetch_order(self, oid, s, params=None):
        if oid is None:
            cid = params["origClientOrderId"]
            for o in self.orders.values():
                if o.get("clientOrderId") == cid:
                    return o
            raise ccxt.OrderNotFound(cid)
        return self.orders[oid]

    def create_market_sell_order(self, s, qty):
        base = s.split("/")[0]
        self.balance[base] -= float(qty)
        self.balance["USDT"] += float(qty) * self.prices[s]
        o = {"id": self._id(), "status": "closed", "filled": float(qty), "average": self.prices[s]}
        self.orders[o["id"]] = o
        return o

    def fill_stop(self, oid):
        o = self.orders[oid]
        o.update(status="closed", filled=o["amount"], average=o["stopPrice"] * 0.999)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DECISIONS_FILE", tmp_path / "decisions.json")
    monkeypatch.setattr(config, "TRADE_LOG", tmp_path / "trade_log.jsonl")
    monkeypatch.setattr(config, "PAUSE_FILE", tmp_path / "PAUSE")
    monkeypatch.setattr(ex_mod, "send_email", lambda *a, **k: None)
    return tmp_path


def write_decisions(clock, items):
    config.DECISIONS_FILE.write_text(json.dumps({"timestamp": clock(), "items": items}))


def item(style, symbol, bar_time, close, atr, signal=True, **extra):
    return {"style": style, "symbol": symbol, "signal": signal, "signal_bar_time": bar_time, "bar_close": close,
            "atr": atr, "params": DAY if style == "day" else SWING, "blocked": None, "exit_now": None, **extra}


def engine(prices, dry_run=True, t=T0):
    clock = Clock(t)
    fx = FakeExchange(prices)
    return ex_mod.Engine(fx, dry_run=dry_run, clock=clock, sleep=lambda s: None), fx, clock


def actions(env):
    return [json.loads(line)["action"] for line in open(env / "trade_log.jsonl")]


# ---------------- paper trading ----------------

def test_paper_entry_size_and_target_exit(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0})
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", T0 - 30, 100.0, 1.0)})
    eng.run_once()
    pos = eng.states["day"]["positions"]["SOL/USDT"]
    # risk 0.5% of 500 = 2.5 USDT over a 1.5 ATR (1.5%) stop = 166 USDT, capped at 25% of 500 = 125
    assert pos["cost_usdt"] == pytest.approx(125 * 1.001, rel=1e-3)
    assert pos["stop_price"] < 100 < pos["target_price"]
    fx.prices["SOL/USDT"] = pos["target_price"] + 0.01
    clock.t += 600
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", T0 - 30, 100.0, 1.0)})
    eng.run_once()
    assert "SOL/USDT" not in eng.states["day"]["positions"]
    assert eng.states["day"]["realized_pnl_usdt"] > 0
    # the same signal candle is never traded twice
    fx.prices["SOL/USDT"] = 100.0
    eng.run_once()
    assert not eng.states["day"]["positions"]


def test_paper_stop_loss(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0})
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 60, 100.0, 2.0)})
    eng.run_once()
    pos = eng.states["swing"]["positions"]["SOL/USDT"]
    fx.prices["SOL/USDT"] = pos["stop_price"] - 0.5
    clock.t += 60
    eng.run_once()
    assert not eng.states["swing"]["positions"]
    assert "DRY_RUN stop-loss filled" in actions(env)
    assert eng.states["swing"]["realized_pnl_usdt"] < 0


def test_day_trade_closed_before_day_end(env):
    end = T0 - 6 * 3600 + 19 * 3600       # 19:00 UTC same day
    eng, fx, clock = engine({"ETH/USDT": 100.0}, t=end - 3 * 3600)
    write_decisions(clock, {"day:ETH/USDT": item("day", "ETH/USDT", clock.t - 30, 100.0, 1.0)})
    eng.run_once()
    assert eng.states["day"]["positions"]
    clock.t = end - 60                     # one minute before the day ends
    eng.run_once()                         # decisions stale by now: plan exits still run
    assert not eng.states["day"]["positions"]
    assert "day ends" in [json.loads(x) for x in open(env / "trade_log.jsonl")][-1]["reason"]


def test_no_day_entry_in_last_hour(env):
    end = T0 - 6 * 3600 + 19 * 3600
    eng, fx, clock = engine({"ETH/USDT": 100.0}, t=end - 30 * 60)
    write_decisions(clock, {"day:ETH/USDT": item("day", "ETH/USDT", clock.t - 30, 100.0, 1.0)})
    eng.run_once()
    assert not eng.states["day"]["positions"]


def test_time_limit_exit(env):
    eng, fx, clock = engine({"ADA/USDT": 1.0})
    write_decisions(clock, {"day:ADA/USDT": item("day", "ADA/USDT", T0 - 30, 1.0, 0.01)})
    eng.run_once()
    clock.t += 4 * 3600 + 1
    eng.run_once()
    assert not eng.states["day"]["positions"]


def test_news_exit_waits_for_fresh_signal(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0})
    bar = T0 - 30
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", bar, 100.0, 1.0)})
    eng.run_once()
    clock.t += 60
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", bar, 100.0, 1.0, blocked="News", exit_now="News risk")})
    eng.run_once()
    assert not eng.states["day"]["positions"]
    clock.t += 60   # flag gone, old signal candle again -> no buy
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", bar, 100.0, 1.0)})
    eng.run_once()
    assert not eng.states["day"]["positions"]
    new_bar = clock.t + 900
    clock.t = new_bar + 30                  # a NEW signal candle after the exit -> buy
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", new_bar, 100.0, 1.0)})
    eng.run_once()
    assert eng.states["day"]["positions"]


def test_caps_one_bucket_per_coin_and_max_open(env):
    coins = ["A/USDT", "B/USDT", "C/USDT", "D/USDT"]
    eng, fx, clock = engine({c: 10.0 for c in coins})
    items = {f"day:{c}": item("day", c, T0 - 30, 10.0, 0.1) for c in coins}
    items["swing:A/USDT"] = item("swing", "A/USDT", T0 - 30, 10.0, 0.3)
    write_decisions(clock, items)
    eng.run_once()
    assert len(eng.states["day"]["positions"]) == config.MAX_OPEN_POSITIONS["day"] == 3
    held = set(eng.states["day"]["positions"]) & set(eng.states["swing"]["positions"])
    assert not held


def test_daily_loss_limit_and_pause(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0})
    eng.roll_day("day")
    eng.states["day"]["day"]["realized_usdt"] = -11.0   # > 2% of 500
    write_decisions(clock, {"day:SOL/USDT": item("day", "SOL/USDT", T0 - 30, 100.0, 1.0)})
    eng.run_once()
    assert not eng.states["day"]["positions"]
    (env / "PAUSE").write_text("")
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 30, 100.0, 1.0)})
    eng.run_once()
    assert not eng.states["swing"]["positions"]


def test_trailing_stop_raises_only(env):
    plan = make_plan(100, 2, SWING)          # stop 96, trail 6
    assert trailing_stop(plan, None) == 96
    assert trailing_stop(plan, 101) == 96
    assert trailing_stop(plan, 110) == 104


# ---------------- live path (fake exchange) ----------------

def test_live_entry_places_stop_and_exit_cancels_it(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0}, dry_run=False)
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 30, 100.0, 2.0)})
    eng.run_once()
    pos = eng.states["swing"]["positions"]["SOL/USDT"]
    stop = fx.orders[pos["stop_order_id"]]
    assert stop["status"] == "open" and stop["stopPrice"] == pytest.approx(pos["stop_price"], rel=1e-6)
    assert pos["quantity"] <= fx.balance.get("SOL", 0) + stop["amount"]
    fx.prices["SOL/USDT"] = pos["target_price"] + 1
    clock.t += 60
    eng.run_once()
    assert not eng.states["swing"]["positions"]
    assert stop["status"] == "canceled"
    assert "LIVE sell" in actions(env)


def test_live_stop_failure_sells_back(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0}, dry_run=False)
    fx.fail_stop = True
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 30, 100.0, 2.0)})
    eng.run_once()
    assert not eng.states["swing"]["positions"]
    assert "LIVE emergency sell" in actions(env)


def test_live_buy_timeout_is_adopted_not_rebought(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0}, dry_run=False)
    fx.fail_buy_after_fill = True
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 30, 100.0, 2.0)})
    eng.run_once()
    buys = [o for o in fx.orders.values() if o.get("clientOrderId")]
    assert len(buys) == 1
    assert "SOL/USDT" in eng.states["swing"]["positions"]
    assert eng.states["swing"]["positions"]["SOL/USDT"]["stop_order_id"]


def test_live_reconcile_stop_filled(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0}, dry_run=False)
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 30, 100.0, 2.0)})
    eng.run_once()
    fx.fill_stop(eng.states["swing"]["positions"]["SOL/USDT"]["stop_order_id"])
    clock.t += 60
    eng.run_once()
    assert not eng.states["swing"]["positions"]
    assert "LIVE stop-loss filled" in actions(env)


def test_live_cancelled_stop_is_replaced(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0}, dry_run=False)
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 30, 100.0, 2.0)})
    eng.run_once()
    old = eng.states["swing"]["positions"]["SOL/USDT"]["stop_order_id"]
    fx.cancel_order(old, "SOL/USDT")   # someone cancels it on the exchange
    clock.t += 60
    eng.run_once()
    new = eng.states["swing"]["positions"]["SOL/USDT"]["stop_order_id"]
    assert new != old and fx.orders[new]["status"] == "open"


def test_live_exit_refuses_while_stop_cannot_be_cancelled(env):
    eng, fx, clock = engine({"SOL/USDT": 100.0}, dry_run=False)
    write_decisions(clock, {"swing:SOL/USDT": item("swing", "SOL/USDT", T0 - 30, 100.0, 2.0)})
    eng.run_once()
    fx.cancel_fail = True
    fx.prices["SOL/USDT"] = 200.0
    clock.t += 60
    with pytest.raises(RuntimeError):
        eng.run_once()
    assert "SOL/USDT" in eng.states["swing"]["positions"]   # not sold while the stop is live


# ---------------- backtest ----------------

def _frame(prices, freq="15min", start="2024-01-02 00:00"):
    idx = pd.date_range(start, periods=len(prices), freq=freq, tz="UTC")
    p = np.asarray(prices, dtype=float)
    return pd.DataFrame({"open": p, "high": p * 1.001, "low": p * 0.999, "close": p, "volume": 1.0, "quote_volume": 1.0}, index=idx)


def test_backtest_costs_make_flat_market_lose():
    rng = np.random.default_rng(0)
    p = 100 * np.exp(np.cumsum(rng.normal(0, 0.003, 20000)))
    df = _frame(p)
    df["high"] = df[["open", "close"]].max(axis=1) * 1.002
    df["low"] = df[["open", "close"]].min(axis=1) * 0.998
    df["volume"] = rng.lognormal(0, 0.6, len(df))
    trades, st = simulate(df, "day", DAY, extra_cost_percent=0.05)
    assert st["trades"] > 50
    assert st["avg_net_pct"] < 0          # a random walk has no edge after costs
    assert all(t["bars"] <= DAY["max_hold_bars"] for t in trades)
    # day trades never cross the trading-day end
    for t in trades:
        d = lambda ts: int((ts.timestamp() - config.DAY_END_HOUR_UTC * 3600) // 86400)  # noqa: E731
        assert d(t["entry_time"]) == d(t["exit_time"])


def test_backtest_trend_with_target():
    # steady uptrend: breakouts should hit their targets and make money before costs
    p = 100 * np.exp(np.linspace(0, 1.0, 3000)) * (1 + 0.002 * np.sin(np.arange(3000)))
    df = _frame(p, freq="1D", start="2015-01-01")
    df["high"] = df["close"] * 1.03
    df["low"] = df["close"] * 0.97
    trades, st = simulate(df, "swing", SWING, extra_cost_percent=0.0, fee_percent=0.0)
    assert st["trades"] > 0 and st["avg_net_pct"] > 0


def test_anomaly_news_flags(env, monkeypatch):
    from types import SimpleNamespace
    from multi import anomaly
    from news_filter import build_coin_matchers
    monkeypatch.setattr(anomaly, "send_email", lambda *a, **k: None)
    monkeypatch.setattr(config, "ANOMALY_LOG", env / "anomaly_log.jsonl")
    monkeypatch.setattr(config, "NEWS_FEEDS", ["feed"])
    titles = []
    monkeypatch.setattr(anomaly.feedparser, "parse", lambda url: SimpleNamespace(entries=[{"link": t, "title": t} for t in titles]))
    m = build_coin_matchers({"SOL/USDT": ["SOL", "Solana"], "BTC/USDT": ["BTC", "Bitcoin"]})
    flags = {"coins": {}, "market": None}
    titles[:] = ["Solana exploit drains $5M"]
    seen = anomaly.check_news(flags, [], m)          # first run: only remembers old headlines
    assert not flags["coins"]
    titles[:] = ["Solana exploit drains $5M", "Solana network hacked again", "New security features for Solana wallets",
                 "Bank adds crypto custody", "SEC sues big exchange"]
    anomaly.check_news(flags, seen, m)
    assert flags["coins"]["SOL/USDT"]["force_exit"] is True
    assert flags["market"]["reason"] == "Severe market news"
