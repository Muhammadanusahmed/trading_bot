"""
Multi-coin Layer 4 - Execution Engine (day + swing buckets).

Reads data/multi/decisions.json (multi/decision.py) and trades it. It never
computes a signal itself. Two capital buckets, each with its own state file
(data/multi/state_day.json, state_swing.json) and its own money:

  day   - MULTI_DAY_CAPITAL_USDT,   positions closed the same trading day
  swing - MULTI_SWING_CAPITAL_USDT, positions held up to 14 days

The safety controls of the BTC execution_engine.py are kept, per coin:
1. MULTI_DRY_RUN=true (default): paper trading on real public prices, no
   keys, no orders. MULTI_USE_TESTNET=true (default): even with dry-run off,
   orders go to the testnet. Only an exact "false" turns a guard off. These
   are separate from the BTC bot's DRY_RUN/USE_TESTNET.
2. Every live entry gets an exchange-side stop-loss immediately; if it can't
   be placed after 3 tries, the position is sold straight back out.
3. Stale decisions (> MULTI_DECISION_MAX_AGE_MINUTES) -> no NEW entries.
   Exits that come from the trade plan (stop, target, time, day end) still
   run, because they don't need a fresh signal.
4. Reconciliation every live cycle: stop filled -> recorded and closed;
   stop missing -> re-placed. Sells are capped at what the bot bought and
   the free balance.
5. No double-buy on a timeout: client order id saved before the buy is sent,
   looked up after any error/restart (pending_buys in the state file).
6. No instant re-buy: after ANY exit of a coin (stop, news/anomaly, target,
   time) it only buys that coin again on a signal candle that closed after
   the exit. Each signal candle is used at most once.
7. Early warning email when a position is 75% of the way to its stop.

Risk caps (multi/config.py):
- size = RISK_PER_TRADE_PERCENT of the bucket lost if the stop is hit,
  capped at MAX_POSITION_PERCENT of the bucket and the bucket's free cash
- at most MAX_OPEN_POSITIONS per bucket; one coin is never held in both
  buckets at once (diversification)
- all positions together at most MAX_TOTAL_EXPOSURE_PERCENT of total capital
- DAILY_LOSS_LIMIT_PERCENT per bucket: no new entries for the rest of the
  trading day after that realized loss
- kill switch: if data/multi/PAUSE exists, no new entries (exits still run)
- a style with no selected coins (failed its backtest) never trades

Run: python -m multi.execution
"""

import json
import time

import ccxt

from agent_status import heartbeat
from email_utils import PAPER_TRADE_EMAIL, alert_error, paper_trade_email, send_email
from multi import config
from multi.strategies import BAR_SECONDS, make_plan, seconds_to_day_end, trading_day_id, trailing_stop

STOP_PLACE_ATTEMPTS = 3
STOP_RETRY_DELAY_SECONDS = 2
PENDING_BUY_GRACE_SECONDS = 60
# a signal is only traded right after its candle closes; later the price has moved
ENTRY_MAX_DELAY_SECONDS = {"day": 5 * 60, "swing": 3 * 3600}
# don't buy if the price already ran more than this many ATRs above the signal close
CHASE_LIMIT_ATR = 0.5
DAY_EXIT_SECONDS_BEFORE_END = 120


def utc(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))


def new_state():
    return {"positions": {}, "pending_buys": {}, "realized_pnl_usdt": 0.0,
            "day": {"id": None, "realized_usdt": 0.0}, "last_signal_bar": {}, "no_reentry_before": {}}


def make_exchange():
    ex = getattr(ccxt, config.EXCHANGE)({
        "apiKey": "" if config.DRY_RUN else config.API_KEY,
        "secret": "" if config.DRY_RUN else config.API_SECRET,
        "enableRateLimit": True,
        "options": {"fetchMarkets": ["spot"], "adjustForTimeDifference": True},
    })
    if config.USE_TESTNET and not config.DRY_RUN:
        ex.set_sandbox_mode(True)
    if not config.DRY_RUN:
        ex.load_markets()
    return ex


class Engine:
    def __init__(self, exchange, dry_run=None, clock=time.time, sleep=time.sleep):
        self.ex = exchange
        self.dry_run = config.DRY_RUN if dry_run is None else dry_run
        self.clock = clock
        self.sleep = sleep
        self.states = {b: self.load_state(b) for b in config.BUCKETS}
        self.skip_logged = set()

    # ---------------- state / logging ----------------
    def load_state(self, bucket):
        path = config.state_file(bucket)
        state = new_state()
        if path.exists():
            state.update(json.loads(path.read_text()))
        return state

    def save(self, bucket):
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        path = config.state_file(bucket)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.states[bucket], indent=2))
        tmp.replace(path)

    def log(self, action, bucket, symbol, **details):
        config.TRADE_LOG.parent.mkdir(parents=True, exist_ok=True)
        rec = {"timestamp": utc(self.clock()), "action": action, "bucket": bucket, "symbol": symbol, **details}
        with open(config.TRADE_LOG, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        print(f"[{rec['timestamp']}] {bucket} {symbol} {action}: {details}")
        if action.startswith("LIVE"):
            self.urgent(f"Multi-coin bot: {action} {symbol} ({bucket})", "\n".join(f"{k}: {v}" for k, v in rec.items()))
        elif action.startswith("DRY_RUN"):
            style = {"day": "day trading", "swing": "weekly"}.get(bucket, bucket)
            kind = "buy" if action == "DRY_RUN buy" else "sell"
            paper_trade_email(kind, symbol, style, {**details, "balance_usdt": details.get("bucket_equity_usdt")},
                              agent="multi_execution")

    @staticmethod
    def urgent(subject, body):
        try:
            send_email(subject, body)
        except Exception as e:  # a failed email must never abort a trade mid-way
            print(f"Urgent email failed: {subject}: {e}")

    # ---------------- money ----------------
    def equity(self, bucket):
        return config.CAPITAL_USDT[bucket] + self.states[bucket]["realized_pnl_usdt"]

    def open_cost(self, bucket):
        return sum(p["cost_usdt"] for p in self.states[bucket]["positions"].values())

    def roll_day(self, bucket):
        day = int(trading_day_id(self.clock(), config.DAY_END_HOUR_UTC))
        st = self.states[bucket]
        if st["day"].get("id") != day:
            st["day"] = {"id": day, "realized_usdt": 0.0}
            self.save(bucket)

    def daily_loss_hit(self, bucket):
        limit = config.CAPITAL_USDT[bucket] * config.DAILY_LOSS_LIMIT_PERCENT[bucket] / 100
        return self.states[bucket]["day"]["realized_usdt"] <= -limit

    def held_anywhere(self, symbol):
        return any(symbol in s["positions"] or symbol in s["pending_buys"] for s in self.states.values())

    # ---------------- exchange helpers (live) ----------------
    def sellable_quantity(self, symbol, wanted):
        free = float(self.ex.fetch_balance()["free"].get(config.base_asset(symbol)) or 0)
        qty = min(float(wanted), free)
        min_amount = self.ex.market(symbol)["limits"]["amount"]["min"] or 0
        if qty <= 0 or qty < min_amount:
            return 0.0
        return float(self.ex.amount_to_precision(symbol, qty))

    @staticmethod
    def net_bought(order, symbol, fallback):
        filled = order.get("filled")
        if not filled:
            return float(fallback)
        fees = order.get("fees") or ([order["fee"]] if order.get("fee") else [])
        base_fee = sum(float(f.get("cost") or 0) for f in fees if f and f.get("currency") == config.base_asset(symbol))
        return float(filled) - base_fee

    # ---------------- closing ----------------
    def record_close(self, bucket, symbol, exit_price, reason, action, quantity=None, order_id=None):
        st = self.states[bucket]
        pos = st["positions"].pop(symbol)
        qty = float(quantity if quantity is not None else pos["quantity"])
        proceeds = exit_price * qty * (1 - config.FEE_PERCENT / 100)
        # cost of the part actually sold (normally all of it)
        cost = pos["cost_usdt"] * min(qty / pos["quantity"], 1.0) if pos["quantity"] else pos["cost_usdt"]
        pnl = proceeds - cost
        st["realized_pnl_usdt"] += pnl
        st["day"]["realized_usdt"] = st["day"].get("realized_usdt", 0.0) + pnl
        st["no_reentry_before"][symbol] = self.clock()
        self.save(bucket)
        self.log(action, bucket, symbol, price=exit_price, quantity=qty, entry_price=pos["entry_price"],
                 entry_time=utc(pos["entry_time"]), held_hours=round((self.clock() - pos["entry_time"]) / 3600, 2),
                 cost_usdt=round(cost, 4), proceeds_usdt=round(proceeds, 4), net_pnl_usdt=round(pnl, 4),
                 fees_total_usdt=round(max(cost - pos["entry_price"] * qty, 0) + exit_price * qty * config.FEE_PERCENT / 100, 4),
                 pnl_percent=round(pnl / cost * 100, 3) if cost else None, reason=reason, order_id=order_id,
                 bucket_equity_usdt=round(self.equity(bucket), 2))

    def exit_position(self, bucket, symbol, price, reason):
        pos = self.states[bucket]["positions"][symbol]
        if self.dry_run:
            fill = price * (1 - config.SLIPPAGE_PERCENT / 100)
            self.record_close(bucket, symbol, fill, reason, "DRY_RUN sell")
            return
        if pos.get("stop_order_id"):
            try:
                self.ex.cancel_order(pos["stop_order_id"], symbol)
            except Exception as e:
                status = self.ex.fetch_order(pos["stop_order_id"], symbol)["status"]
                if status == "closed":
                    self.reconcile_one(bucket, symbol)   # the stop already sold it
                    return
                if status == "open":
                    raise RuntimeError(f"{symbol}: could not cancel stop before exiting: {e}")
            pos["stop_order_id"] = None   # unprotected now: if the sell fails, reconcile re-places the stop
            self.save(bucket)
        qty = self.sellable_quantity(symbol, pos["quantity"])
        if not qty:
            self.urgent(f"Multi-coin bot: {symbol} position missing", f"{bucket}: wanted to sell {pos['quantity']} but the free balance doesn't cover it. Marked closed.")
            self.record_close(bucket, symbol, price, f"{reason} (balance missing)", "position missing", quantity=0)
            return
        order = self.ex.create_market_sell_order(symbol, qty)
        self.record_close(bucket, symbol, float(order.get("average") or price), reason, "LIVE sell", quantity=qty, order_id=order.get("id"))

    # ---------------- stop-loss (live) ----------------
    def place_stop(self, bucket, symbol):
        pos = self.states[bucket]["positions"][symbol]
        stop = pos["stop_price"]
        last_error = None
        for attempt in range(STOP_PLACE_ATTEMPTS):
            if attempt:
                self.sleep(STOP_RETRY_DELAY_SECONDS)
            try:
                order = self.ex.create_order(symbol, "stop_loss_limit", "sell", pos["quantity"],
                                             price=self.ex.price_to_precision(symbol, stop * 0.999),
                                             params={"stopPrice": self.ex.price_to_precision(symbol, stop)})
                pos["stop_order_id"] = order["id"]
                self.save(bucket)
                self.log("stop placed", bucket, symbol, stop_order_id=order["id"], stop_price=stop, quantity=pos["quantity"])
                return
            except Exception as e:
                last_error = e
                print(f"{symbol} stop attempt {attempt + 1}/{STOP_PLACE_ATTEMPTS} failed: {e}")
        self.urgent("Multi-coin bot: stop-loss failed, selling position",
                    f"Could not place a stop for {pos['quantity']} {symbol} ({bucket}) after {STOP_PLACE_ATTEMPTS} tries: {last_error}. Selling it.")
        try:
            qty = self.sellable_quantity(symbol, pos["quantity"])
            if qty:
                order = self.ex.create_market_sell_order(symbol, qty)
                self.record_close(bucket, symbol, float(order.get("average") or pos["entry_price"]),
                                  f"stop could not be placed: {last_error}", "LIVE emergency sell", quantity=qty, order_id=order.get("id"))
            else:
                self.record_close(bucket, symbol, pos["entry_price"], "stop failed, balance missing", "position missing", quantity=0)
        except Exception as e:
            self.urgent("Multi-coin bot: UNPROTECTED POSITION",
                        f"{symbol} ({bucket}) {pos['quantity']} has NO stop-loss and the emergency sell failed: {e}. "
                        "The bot retries next cycle. Check the exchange manually now.")
            raise

    def reconcile_one(self, bucket, symbol):
        pos = self.states[bucket]["positions"][symbol]
        if pos.get("stop_order_id"):
            stop = self.ex.fetch_order(pos["stop_order_id"], symbol)
            if stop["status"] == "closed":
                self.record_close(bucket, symbol, float(stop.get("average") or pos["stop_price"]), "stop-loss filled on the exchange",
                                  "LIVE stop-loss filled", quantity=stop.get("filled") or pos["quantity"], order_id=stop.get("id"))
                return
            if stop["status"] == "open":
                return
            pos["stop_order_id"] = None
            self.save(bucket)
        qty = self.sellable_quantity(symbol, pos["quantity"])
        if not qty:
            self.urgent(f"Multi-coin bot: {symbol} position missing on exchange",
                        f"{bucket}: state said {pos['quantity']} {symbol} with no live stop, but the free balance doesn't cover it. Marking closed.")
            self.record_close(bucket, symbol, pos["entry_price"], "balance missing", "position missing", quantity=0)
            return
        pos["quantity"] = qty
        self.save(bucket)
        self.place_stop(bucket, symbol)

    # ---------------- entering ----------------
    def adopt_buy(self, bucket, symbol, order, pending, label="LIVE buy"):
        st = self.states[bucket]
        fill = float(order.get("average") or pending["price"])
        filled = float(order.get("filled") or pending["quantity"])
        plan = make_plan(fill, pending["atr"], pending["params"])
        # record BEFORE anything else can fail, so the position is never untracked
        st["positions"][symbol] = {**plan, "quantity": filled, "cost_usdt": fill * filled + self.quote_fee(order),
                                   "entry_time": self.clock(), "style": bucket, "bar_seconds": BAR_SECONDS[bucket],
                                   "signal_bar_time": pending["signal_bar_time"], "highest_close": None,
                                   "last_bar_time": pending["signal_bar_time"], "stop_order_id": None,
                                   "stop_warning_sent": False, "day_id": int(trading_day_id(self.clock(), config.DAY_END_HOUR_UTC))}
        st["pending_buys"].pop(symbol, None)
        self.save(bucket)
        pos = st["positions"][symbol]
        pos["quantity"] = self.sellable_quantity(symbol, self.net_bought(order, symbol, filled))
        self.save(bucket)
        self.log(label, bucket, symbol, order_id=order.get("id"), price=fill, quantity=pos["quantity"],
                 stop_price=plan["stop_price"], target_price=plan["target_price"], cost_usdt=round(pos["cost_usdt"], 4))
        if not pos["quantity"]:
            self.record_close(bucket, symbol, fill, "bought quantity below exchange minimum", "position missing", quantity=0)
            return
        self.place_stop(bucket, symbol)

    @staticmethod
    def quote_fee(order):
        fees = order.get("fees") or ([order["fee"]] if order.get("fee") else [])
        return sum(float(f.get("cost") or 0) for f in fees if f and f.get("currency") == "USDT")

    def resolve_pending(self, bucket, symbol):
        st = self.states[bucket]
        pending = st["pending_buys"][symbol]
        try:
            order = self.ex.fetch_order(None, symbol, {"origClientOrderId": pending["client_order_id"]})
        except ccxt.OrderNotFound:
            if self.clock() - pending["sent_at"] < PENDING_BUY_GRACE_SECONDS:
                return
            self.log("buy never placed", bucket, symbol, client_order_id=pending["client_order_id"])
            st["pending_buys"].pop(symbol)
            self.save(bucket)
            return
        if order["status"] == "open":
            return
        if float(order.get("filled") or 0) > 0:
            self.adopt_buy(bucket, symbol, order, pending, label="LIVE buy (recovered after error)")
            return
        self.log("buy not filled", bucket, symbol, order_id=order.get("id"), status=order["status"])
        st["pending_buys"].pop(symbol)
        self.save(bucket)

    def position_size_usdt(self, bucket, price, plan):
        stop_frac = (price - plan["stop_price"]) / price
        if stop_frac <= 0:
            return 0.0, "stop is not below the price"
        eq = self.equity(bucket)
        by_risk = eq * config.RISK_PER_TRADE_PERCENT[bucket] / 100 / stop_frac
        by_cap = eq * config.MAX_POSITION_PERCENT[bucket] / 100
        by_cash = eq - self.open_cost(bucket)
        total_cap = sum(self.equity(b) for b in config.BUCKETS) * config.MAX_TOTAL_EXPOSURE_PERCENT / 100
        by_total = total_cap - sum(self.open_cost(b) for b in config.BUCKETS)
        size = min(by_risk, by_cap, by_cash, by_total)
        if not self.dry_run:
            free_usdt = float(self.ex.fetch_balance()["free"].get("USDT") or 0)
            size = min(size, free_usdt * 0.98)
        if size < config.MIN_ORDER_USDT:
            return 0.0, f"size {size:.2f} USDT below minimum (cash/exposure caps reached)"
        return size, None

    def enter(self, bucket, symbol, item, price):
        plan = make_plan(price, item["atr"], item["params"])
        size, why = self.position_size_usdt(bucket, price, plan)
        if not size:
            return why
        st = self.states[bucket]
        if self.dry_run:
            fill = price * (1 + config.SLIPPAGE_PERCENT / 100)
            plan = make_plan(fill, item["atr"], item["params"])
            qty = size / fill
            fee = size * config.FEE_PERCENT / 100
            st["positions"][symbol] = {**plan, "quantity": qty, "cost_usdt": size + fee, "entry_time": self.clock(),
                                       "style": bucket, "bar_seconds": BAR_SECONDS[bucket], "signal_bar_time": item["signal_bar_time"],
                                       "highest_close": None, "last_bar_time": item["signal_bar_time"], "stop_order_id": None,
                                       "stop_warning_sent": False, "day_id": int(trading_day_id(self.clock(), config.DAY_END_HOUR_UTC))}
            self.save(bucket)
            self.log("DRY_RUN buy", bucket, symbol, price=fill, quantity=qty, value_usdt=round(size, 4), fee_usdt=round(fee, 4),
                     stop_price=plan["stop_price"], target_price=plan["target_price"], max_hold_hours=plan["max_hold_bars"] * BAR_SECONDS[bucket] / 3600,
                     bucket_equity_usdt=round(self.equity(bucket), 2))
            return None
        qty = self.ex.amount_to_precision(symbol, size / price)
        client_id = f"mc{bucket[0]}-{config.base_asset(symbol)}-{int(self.clock() * 1000)}"[:36]
        st["pending_buys"][symbol] = {"client_order_id": client_id, "price": price, "quantity": float(qty), "sent_at": self.clock(),
                                      "atr": item["atr"], "params": item["params"], "signal_bar_time": item["signal_bar_time"]}
        self.save(bucket)   # saved BEFORE sending, so a lost reply can't cause a second buy
        try:
            order = self.ex.create_market_buy_order(symbol, qty, params={"clientOrderId": client_id})
        except Exception as e:
            print(f"{symbol} buy request failed ({e}) - asking the exchange whether it went through.")
            self.sleep(STOP_RETRY_DELAY_SECONDS)
            self.resolve_pending(bucket, symbol)
            if symbol in st["pending_buys"]:
                raise RuntimeError(f"{symbol} buy {client_id} status unknown, re-checking next cycle: {e}")
            return None
        self.adopt_buy(bucket, symbol, order, st["pending_buys"][symbol])
        return None

    # ---------------- per-cycle logic ----------------
    def manage_position(self, bucket, symbol, price, item):
        st = self.states[bucket]
        pos = st["positions"][symbol]
        now = self.clock()
        # trailing stop follows CLOSED candle closes after the entry (same as the backtest)
        if item and item["signal_bar_time"] > pos.get("last_bar_time", 0) and item["signal_bar_time"] > pos["entry_time"]:
            hc = pos.get("highest_close")
            pos["highest_close"] = item["bar_close"] if hc is None else max(hc, item["bar_close"])
            pos["last_bar_time"] = item["signal_bar_time"]
            self.save(bucket)
        stop_now = trailing_stop(pos, pos.get("highest_close"))

        if self.dry_run and price <= pos["stop_price"]:
            # paper: no exchange-side stop, so fill it here (limit 0.1% under the stop, or worse on a gap)
            self.record_close(bucket, symbol, min(price, pos["stop_price"] * 0.999), f"price {price} reached the stop {pos['stop_price']:.6g}", "DRY_RUN stop-loss filled")
            return
        reason = None
        if stop_now > pos["stop_price"] and price <= stop_now:
            reason = f"trailing stop {stop_now:.6g} hit (locks profit)"
        elif price >= pos["target_price"]:
            reason = f"target {pos['target_price']:.6g} reached"
        elif now - pos["entry_time"] >= pos["max_hold_bars"] * pos["bar_seconds"]:
            reason = f"time limit ({pos['max_hold_bars'] * pos['bar_seconds'] / 3600:g}h) reached"
        elif bucket == "day" and (int(trading_day_id(now, config.DAY_END_HOUR_UTC)) != pos["day_id"]
                                  or seconds_to_day_end(now, config.DAY_END_HOUR_UTC) <= DAY_EXIT_SECONDS_BEFORE_END):
            reason = "trading day ends - day trades never stay overnight"
        elif item and item.get("exit_now"):
            reason = f"anomaly: {item['exit_now']}"
        if reason:
            self.exit_position(bucket, symbol, price, reason)
            return
        self.warn_if_near_stop(bucket, symbol, price)

    def warn_if_near_stop(self, bucket, symbol, price):
        pos = self.states[bucket]["positions"][symbol]
        if pos.get("stop_warning_sent"):
            return
        entry, stop = pos["entry_price"], pos["stop_price"]
        if price > entry - config.STOP_WARNING_FRACTION * (entry - stop):
            return
        network = "PAPER TRADING" if self.dry_run else ("TESTNET" if config.USE_TESTNET else "REAL EXCHANGE")
        self.urgent(f"Multi-coin bot WARNING: {symbol} ({bucket}) close to its stop-loss",
                    f"{symbol} ({network}, {bucket} bucket)\nEntry: {entry:.6g}\nNow: {price:.6g}\nStop-loss: {stop:.6g}\n\n"
                    f"Qeemat stop-loss ke qareeb hai. {stop:.6g} tak giri to bot khud bech dega.")
        pos["stop_warning_sent"] = True
        self.save(bucket)
        self.log("stop warning", bucket, symbol, entry_price=entry, price=price, stop_price=stop)

    def entry_block_reason(self, bucket, symbol, item, price, now, decisions_fresh):
        st = self.states[bucket]
        if not decisions_fresh:
            return "decisions.json is stale"
        if config.PAUSE_FILE.exists():
            return "PAUSE file present (kill switch)"
        if item.get("blocked"):
            return f"blocked: {item['blocked']}"
        if self.held_anywhere(symbol):
            return "coin already held (one bucket at a time)"
        if len(st["positions"]) + len(st["pending_buys"]) >= config.MAX_OPEN_POSITIONS[bucket]:
            return f"max {config.MAX_OPEN_POSITIONS[bucket]} open positions in {bucket}"
        if self.daily_loss_hit(bucket):
            return f"daily loss limit {config.DAILY_LOSS_LIMIT_PERCENT[bucket]}% reached"
        if item["signal_bar_time"] <= st["no_reentry_before"].get(symbol, 0):
            return "no fresh signal since the last exit"
        if now - item["signal_bar_time"] > ENTRY_MAX_DELAY_SECONDS[bucket]:
            return "signal too old"
        if bucket == "day" and seconds_to_day_end(now, config.DAY_END_HOUR_UTC) <= config.DAY_LAST_ENTRY_MINUTES * 60:
            return "too close to the trading day end"
        if price > item["bar_close"] + CHASE_LIMIT_ATR * item["atr"]:
            return "price already ran away from the signal"
        return None

    def read_decisions(self):
        if not config.DECISIONS_FILE.exists():
            return None, False
        d = json.loads(config.DECISIONS_FILE.read_text())
        fresh = self.clock() - d.get("timestamp", 0) <= config.DECISION_MAX_AGE_MINUTES * 60
        return d, fresh

    def run_once(self):
        now = self.clock()
        decisions, fresh = self.read_decisions()
        items = (decisions or {}).get("items", {}) if fresh else {}
        errors = []
        for b in config.BUCKETS:
            self.roll_day(b)

        if not self.dry_run:
            for b in config.BUCKETS:
                for sym in list(self.states[b]["pending_buys"]):
                    try:
                        self.resolve_pending(b, sym)
                    except Exception as e:
                        errors.append(f"{b} {sym} pending: {e}")
                for sym in list(self.states[b]["positions"]):
                    try:
                        self.reconcile_one(b, sym)
                    except Exception as e:
                        errors.append(f"{b} {sym} reconcile: {e}")

        held = {s for st in self.states.values() for s in st["positions"]}
        candidates = {it["symbol"] for it in items.values() if it.get("signal")}
        symbols = sorted(held | candidates)
        prices = {}
        if symbols:
            tickers = self.ex.fetch_tickers(symbols)
            prices = {s: (tickers.get(s) or {}).get("last") for s in symbols}

        for b in config.BUCKETS:
            for sym in list(self.states[b]["positions"]):
                if not prices.get(sym):
                    continue
                try:
                    self.manage_position(b, sym, prices[sym], items.get(f"{b}:{sym}"))
                except Exception as e:
                    errors.append(f"{b} {sym} exit: {e}")

        for key, item in sorted(items.items(), key=lambda kv: -kv[1].get("score", 0)):
            b, sym = key.split(":", 1)
            if b not in config.BUCKETS or not item.get("signal") or not prices.get(sym):
                continue
            st = self.states[b]
            if item["signal_bar_time"] <= st["last_signal_bar"].get(sym, 0):
                continue   # this signal candle was already handled
            why = self.entry_block_reason(b, sym, item, prices[sym], now, fresh)
            if why is None:
                try:
                    why = self.enter(b, sym, item, prices[sym])
                except Exception as e:
                    errors.append(f"{b} {sym} entry: {e}")
                    continue
            st["last_signal_bar"][sym] = item["signal_bar_time"]
            self.save(b)
            if why:
                self.log("signal skipped", b, sym, reason=why, signal_bar=utc(item["signal_bar_time"]))
        if errors:
            raise RuntimeError("; ".join(errors[:5]))

    def summary(self):
        return {b: {"equity_usdt": round(self.equity(b), 2), "open": sorted(self.states[b]["positions"]),
                    "day_pnl_usdt": round(self.states[b]["day"].get("realized_usdt", 0.0), 2)} for b in config.BUCKETS}


if __name__ == "__main__":
    mode = "DRY RUN (paper, no orders)" if config.DRY_RUN else "LIVE ORDERS"
    network = "real public prices" if config.DRY_RUN else ("TESTNET" if config.USE_TESTNET else "REAL EXCHANGE")
    print(f"Multi-coin execution engine - {mode}, {network}")
    print(f"Paper trade emails (PAPER_TRADE_EMAIL): {PAPER_TRADE_EMAIL}")
    if not config.DRY_RUN and not config.USE_TESTNET:
        print("!!! LIVE TRADING WITH REAL MONEY ON A REAL EXCHANGE !!!")
    engine = Engine(make_exchange())
    engine.log("engine start", "all", "-", mode="DRY_RUN" if config.DRY_RUN else "LIVE", network=network,
               capital_usdt=config.CAPITAL_USDT, risk_per_trade_percent=config.RISK_PER_TRADE_PERCENT,
               max_open=config.MAX_OPEN_POSITIONS, fee_percent=config.FEE_PERCENT, summary=engine.summary())
    while True:
        try:
            engine.run_once()
            heartbeat("multi_execution", mode="DRY_RUN" if config.DRY_RUN else "LIVE", buckets=engine.summary())
        except Exception as e:
            print(f"Error: {e}")
            heartbeat("multi_execution", "error", e, buckets=engine.summary())
            alert_error("multi_execution", e)
        time.sleep(config.EXECUTION_INTERVAL_SECONDS)
