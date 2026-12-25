"""
Picks bot - paper trader (service crypto-picks_trader). Every
PICKS_TRADER_INTERVAL_SECONDS (60 s):

- prices: OKX tickers (Binance for coins OKX does not list)
- exits first, for every open position:
    stop hit (price <= stop)                        -> "DRY_RUN stop-loss filled"
    paper leverage > 1 and price at liquidation     -> margin lost ("liquidated")
    top coin: a daily close after the entry below EMA20, or MAX_HOLD_DAYS -> sell
    meme: target hit, MEME_MAX_HOURS passed, or the trading day ends -> sell
- then entries, only from a fresh scan (data/picks/scan.json):
    top coins picked on the last closed day, best rating first,
    PER_COIN_PERCENT of equity each; memes MEME_PER_TRADE_PERCENT each, at most
    MEME_MAX_OPEN; one entry per coin per signal; none while the daily loss
    limit is hit or data/picks/PAUSE exists.
PAPER ONLY: this file has no order code and uses no keys.
State: data/picks/state.json. Every buy/sell: data/picks/trade_log.jsonl.
"""

import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from agent_status import append_jsonl, heartbeat  # noqa: E402
from picks import config as C  # noqa: E402
from picks import market  # noqa: E402


def ts(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_date(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")


def trading_day(t):
    """Day id that changes at DAY_END_HOUR_UTC (memes must be out before it)."""
    return int((t - C.DAY_END_HOUR_UTC * 3600) // 86400)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


class Trader:
    def __init__(self, clock=time.time, state_file=None, trade_log=None, scan_file=None, pause_file=None):
        self.clock = clock
        self.state_file = state_file or C.STATE_FILE
        self.trade_log = trade_log or C.TRADE_LOG
        self.scan_file = scan_file or C.SCAN_FILE
        self.pause_file = pause_file or C.PAUSE_FILE
        self.fee = C.FEE_PERCENT / 100
        self.slip = C.SLIPPAGE_PERCENT / 100
        self.state = read_json(self.state_file) or self.new_state()

    def new_state(self):
        now = self.clock()
        st = {"cash": C.CAPITAL_USDT, "capital": C.CAPITAL_USDT, "realized_pnl": 0.0, "fees": 0.0,
              "positions": {}, "used_signals": {}, "day": None, "started": ts(now), "trades": 0, "wins": 0}
        return st

    # ---------- money ----------

    def position_value(self, p, price):
        """What the position gives back if sold now (margin +/- profit, before the exit fee)."""
        return p["margin"] + p["qty"] * price * (1 - self.slip) - p["notional"]

    def equity(self, prices):
        eq = self.state["cash"]
        for coin, p in self.state["positions"].items():
            px = prices.get(coin, p.get("last_price", p["entry_price"]))
            eq += max(self.position_value(p, px), 0.0)
        return eq

    def log(self, rec):
        append_jsonl(self.trade_log, {"timestamp": ts(self.clock()), **rec})

    # ---------- entries / exits ----------

    def buy(self, coin, price, style, stop, target, budget, reason, signal_key):
        lev = C.LEVERAGE
        # margin + entry fee on the whole (leveraged) size must fit in the budget
        margin = budget / (1 + lev * self.fee)
        if margin < 5 or price <= 0:
            return False
        notional = margin * lev
        fill = price * (1 + self.slip)
        qty = notional / fill
        fee_in = notional * self.fee
        self.state["cash"] -= margin + fee_in
        self.state["fees"] += fee_in
        liq = (notional * (1 + C.MAINTENANCE_PERCENT / 100) - margin) / qty if lev > 1 else None
        now = self.clock()
        self.state["positions"][coin] = {
            "style": style, "entry_price": fill, "qty": qty, "margin": margin, "notional": notional,
            "fee_in": fee_in, "stop": stop, "target": target, "entry_time": now, "entry_date": utc_date(now),
            "trading_day": trading_day(now), "leverage": lev, "liquidation": liq, "last_price": price,
            "reason": reason,
        }
        self.state["used_signals"][coin] = signal_key
        self.log({"action": "DRY_RUN buy", "symbol": f"{coin}/USDT", "style": style, "price": fill,
                  "quantity": qty, "value_usdt": notional, "margin_usdt": margin, "leverage": lev,
                  "stop_price": stop, "target_price": target, "fee_usdt": fee_in, "reason": reason,
                  "cash_usdt": self.state["cash"]})
        return True

    def sell(self, coin, price, reason, stop_fill=False, liquidated=False):
        p = self.state["positions"].pop(coin)
        if liquidated:
            gross, fee_out, back = 0.0, 0.0, 0.0
        else:
            gross = p["qty"] * price * (1 - self.slip)
            fee_out = gross * self.fee
            back = max(p["margin"] + gross - p["notional"] - fee_out, 0.0)
        self.state["cash"] += back
        pnl = back - p["margin"] - p["fee_in"]
        self.state["fees"] += fee_out
        self.state["realized_pnl"] += pnl
        self.state["trades"] += 1
        self.state["wins"] += pnl > 0
        action = "DRY_RUN stop-loss filled" if stop_fill else "DRY_RUN sell"
        self.log({"action": action, "symbol": f"{coin}/USDT", "style": p["style"], "price": price,
                  "quantity": p["qty"], "entry_price": p["entry_price"], "entry_time": ts(p["entry_time"]),
                  "net_pnl_usdt": pnl, "pnl_percent": pnl / p["margin"] * 100 if p["margin"] else None,
                  "fees_total_usdt": p["fee_in"] + fee_out, "leverage": p["leverage"], "reason": reason,
                  "held_hours": round((self.clock() - p["entry_time"]) / 3600, 2), "cash_usdt": self.state["cash"]})
        return pnl

    def check_exits(self, prices, scan):
        now = self.clock()
        daily = (scan or {}).get("daily", {})
        for coin in list(self.state["positions"]):
            p = self.state["positions"][coin]
            px = prices.get(coin)
            if not px:
                continue
            p["last_price"] = px
            if p.get("liquidation") and px <= p["liquidation"]:
                self.sell(coin, px, f"Liquidated: price {px:.6g} reached {p['liquidation']:.6g} ({p['leverage']}x paper leverage)", liquidated=True)
            elif px <= p["stop"]:
                self.sell(coin, px, f"Stop-loss: price {px:.6g} <= stop {p['stop']:.6g}", stop_fill=True)
            elif p["style"] == "meme":
                if p.get("target") and px >= p["target"]:
                    self.sell(coin, px, f"Target hit: {px:.6g} >= {p['target']:.6g}")
                elif now - p["entry_time"] >= C.MEME_MAX_HOURS * 3600:
                    self.sell(coin, px, f"Meme max {C.MEME_MAX_HOURS:g}h held")
                elif trading_day(now) != p["trading_day"] or trading_day(now + 300) != p["trading_day"]:
                    self.sell(coin, px, "Day end: meme trades are closed the same day")
            else:
                d = daily.get(coin)
                if d and d.get("day", "") >= p["entry_date"] and d.get("ema20") and d["close"] < d["ema20"]:
                    self.sell(coin, px, f"Daily close {d['close']:.6g} below EMA20 {d['ema20']:.6g} ({d['day']})")
                elif now - p["entry_time"] >= C.MAX_HOLD_DAYS * 86400:
                    self.sell(coin, px, f"Max {C.MAX_HOLD_DAYS} days held")

    def entries_blocked(self, prices, scan):
        now = self.clock()
        if self.pause_file.exists():
            return "PAUSE file"
        if not scan or now - scan.get("timestamp", 0) > C.SCAN_MAX_AGE_MINUTES * 60:
            return "scan is old or missing"
        day = self.state.get("day") or {}
        eq = self.equity(prices)
        if day.get("date") != utc_date(now):
            self.state["day"] = day = {"date": utc_date(now), "start_equity": eq}
        if eq < day["start_equity"] * (1 - C.DAILY_LOSS_LIMIT_PERCENT / 100):
            return f"daily loss limit ({C.DAILY_LOSS_LIMIT_PERCENT:g}%) hit"
        return None

    def check_entries(self, prices, scan):
        blocked = self.entries_blocked(prices, scan)
        if blocked:
            return blocked
        now = self.clock()
        used = self.state["used_signals"]
        eq = self.equity(prices)
        yesterday = utc_date(now - 86400)
        btc_ok = scan.get("btc_above_50d") is not False if C.USE_BTC_FILTER else True
        for pick in scan.get("trend_picks", []) if btc_ok else []:
            coin, key = pick["coin"], f"trend:{pick['day']}"
            if coin in self.state["positions"] or used.get(coin) == key or pick["day"] != yesterday:
                continue
            px = prices.get(coin)
            if not px or not pick.get("atr"):
                continue
            budget = min(eq * C.PER_COIN_PERCENT / 100, self.state["cash"])
            stop = px - C.STOP_ATR * pick["atr"]
            if stop <= 0:
                continue
            why = f"Top coin: rating {pick['rating']:.2f} ({pick.get('label')}), volume {pick.get('vol_x') or 0:.1f}x normal"
            if not self.buy(coin, px, "trend", stop, None, budget, why, key):
                break
        memes_open = sum(1 for p in self.state["positions"].values() if p["style"] == "meme")
        for pick in scan.get("meme_picks", []):
            if memes_open >= C.MEME_MAX_OPEN:
                break
            coin, key = pick["coin"], f"meme:{pick['hour']}"
            hour_t = datetime.strptime(pick["hour"], "%Y-%m-%d %H:00").replace(tzinfo=timezone.utc).timestamp()
            if coin in self.state["positions"] or used.get(coin) == key or now - hour_t > 2 * 3600:
                continue
            if trading_day(now + 3600) != trading_day(now):      # less than 1h to day end
                continue
            px = prices.get(coin)
            if not px or not pick.get("atr"):
                continue
            budget = min(eq * C.MEME_PER_TRADE_PERCENT / 100, self.state["cash"])
            stop, target = px - C.MEME_STOP_ATR * pick["atr"], px + C.MEME_TARGET_ATR * pick["atr"]
            if stop <= 0:
                continue
            why = (f"Meme hype: volume {pick['vol_x']:.1f}x, +{pick['rise4']:.1f}% in 4h, rating {pick['rating']:.2f}"
                   + (", in CoinGecko trending/gainers" if pick.get("in_hype_list") else ""))
            if self.buy(coin, px, "meme", stop, target, budget, why, key):
                memes_open += 1
        return None

    def run_once(self, prices):
        scan = read_json(self.scan_file)
        self.check_exits(prices, scan)
        blocked = self.check_entries(prices, scan)
        eq = self.equity(prices)
        self.state.update({"equity": eq, "updated": ts(self.clock()), "blocked": blocked,
                           "leverage": C.LEVERAGE, "prices": {c: prices.get(c) for c in self.state["positions"]}})
        write_json(self.state_file, self.state)
        return eq, blocked


def get_prices():
    return {c: t["price"] for c, t in market.all_tickers().items() if t["price"] > 0}


def main():
    print(f"Picks trader - PAPER ONLY (no keys, no orders). Leverage {C.LEVERAGE:g}x, capital {C.CAPITAL_USDT:g} USDT")
    trader = None
    while True:
        if not C.ENABLED:
            heartbeat("picks_trader", note="PICKS_ENABLED=false - idle")
            time.sleep(300)
            continue
        try:
            if trader is None:
                trader = Trader()
                if not C.TRADE_LOG.exists():
                    append_jsonl(C.TRADE_LOG, {"timestamp": ts(time.time()), "action": "engine start", "mode": "DRY_RUN",
                                               "capital_usdt": C.CAPITAL_USDT, "leverage": C.LEVERAGE})
            prices = get_prices()
            if not prices:
                raise RuntimeError("no prices from OKX or Binance")
            eq, blocked = trader.run_once(prices)
            heartbeat("picks_trader", note=f"equity {eq:.2f} USDT, open {len(trader.state['positions'])}"
                      + (f", new buys blocked: {blocked}" if blocked else ""))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            heartbeat("picks_trader", "error", e)
        time.sleep(C.TRADER_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
