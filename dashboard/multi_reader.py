"""
Read-only access to the multi-coin system's files (data/multi/) for the dashboard.

Like data_reader.py, nothing here writes anywhere, and every reader returns
empty data instead of raising when a file is missing or half-written. It does
NOT import multi/ (that needs ccxt/pandas and loads .env); the few settings it
needs are read from the same MULTI_* environment variables with the same
defaults as multi/config.py.

Buckets: "day" (day trading, 15m) and "swing" (weekly, 1d). "total" = both.
"""

import csv
import io
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import data_reader as dr

MULTI_DIR = dr.DATA_DIR / "multi"
RESEARCH_DIR = MULTI_DIR / "research"
BUCKETS = ("day", "swing")
BUCKET_LABEL = {"day": "Day trading", "swing": "Weekly", "total": "Total"}

# same names and defaults as multi/config.py
CAPITAL_DEFAULT = {"day": ("MULTI_DAY_CAPITAL_USDT", 500), "swing": ("MULTI_SWING_CAPITAL_USDT", 500)}
DAILY_LIMIT_DEFAULT = {"day": ("MULTI_DAY_DAILY_LOSS_LIMIT_PERCENT", 2.0), "swing": ("MULTI_SWING_DAILY_LOSS_LIMIT_PERCENT", 3.0)}
MAX_OPEN_DEFAULT = {"day": ("MULTI_DAY_MAX_OPEN", 3), "swing": ("MULTI_SWING_MAX_OPEN", 4)}

MULTI_AGENTS = {
    # heartbeat name: (interval env var, default seconds, what it does)
    "multi_collector": ("MULTI_COLLECT_INTERVAL_SECONDS", 300, "30 coins ki price/spread aur coin news jama karta hai"),
    "multi_anomaly": ("MULTI_ANOMALY_INTERVAL_SECONDS", 60, "Achanak girawat, pump aur khatarnak news par flag"),
    "multi_decision": ("MULTI_DECISION_INTERVAL_SECONDS", 60, "Chune hue coins par entry signal"),
    "multi_execution": ("MULTI_EXECUTION_INTERVAL_SECONDS", 60, "Paper trade, stop-loss, target, risk limits"),
    "multi_analyst": ("MULTI_ANALYST_CHECK_SECONDS", 900, "Roz market ka mausam aur paper lab"),
}

CLOSE_ACTIONS = ("DRY_RUN sell", "DRY_RUN stop-loss filled", "LIVE sell", "LIVE stop-loss filled",
                 "LIVE emergency sell", "position missing")


def capital(bucket, log=None):
    """Starting money of a bucket: the latest engine start record, else the env setting."""
    for rec in reversed(log or []):
        if rec.get("action") == "engine start" and isinstance(rec.get("capital_usdt"), dict):
            v = rec["capital_usdt"].get(bucket)
            if v is not None:
                return float(v)
    name, default = CAPITAL_DEFAULT[bucket]
    return dr.env_float(name, default)


def fee_percent():
    return dr.env_float("FEE_PERCENT", 0.1)


def mode():
    dry, testnet = dr.guard_on("MULTI_DRY_RUN"), dr.guard_on("MULTI_USE_TESTNET")
    enabled = os.environ.get("MULTI_ENABLED", "false").strip().lower() == "true"
    if dry:
        m = {"mode": "PAPER", "label": "PAPER", "note": "Fake paisa, asli market prices. Koi order nahi jata."}
    elif testnet:
        m = {"mode": "TESTNET", "label": "TESTNET", "note": "Binance testnet par fake paisa."}
    else:
        m = {"mode": "LIVE", "label": "LIVE - REAL MONEY", "note": "Asli paisa, asli exchange."}
    m["enabled"] = enabled
    return m


# ---------- raw files ----------

def trade_log():
    rows = []
    for rec in dr.read_jsonl(MULTI_DIR / "trade_log.jsonl", max_bytes=30_000_000):
        rec["_t"] = dr._parse_utc(rec.get("timestamp"))
        if rec["_t"]:
            rows.append(rec)
    return rows


def bucket_state(bucket):
    return dr.read_json(MULTI_DIR / f"state_{bucket}.json") or {}


def selection():
    return dr.read_json(MULTI_DIR / "selection.json") or {}


def selected_coins(buckets):
    """Coins each bucket watches. The decision agent's list wins (it includes the paper
    experiment's forced day coins); selection.json is the fallback."""
    items = (dr.read_json(MULTI_DIR / "decisions.json") or {}).get("items") or {}
    out = {b: [p.get("symbol") for p in (selection().get("styles") or {}).get(b, [])] for b in buckets}
    for b in buckets:
        live = [v.get("symbol") for v in items.values() if v.get("style") == b]
        if live:
            out[b] = live
    return out


def _price_csv_header(path):
    try:
        with open(path) as f:
            return f.readline().strip().split(",")
    except OSError:
        return None


def latest_prices():
    """symbol -> {price, t} from the newest rows of data/multi/price_history.csv."""
    path = MULTI_DIR / "price_history.csv"
    header = _price_csv_header(path)
    if not header:
        return {}
    out = {}
    lines = dr.tail_lines(path, max_bytes=40_000)
    for rec in csv.DictReader(io.StringIO("\n".join(lines)), fieldnames=header):
        try:
            out[rec["symbol"]] = {"price": float(rec["price"]), "t": dr._parse_utc(rec["timestamp"]),
                                  "change_24h": float(rec["change_24h_pct"]) if rec.get("change_24h_pct") else None}
        except (TypeError, ValueError, KeyError):
            continue
    return out


def prices_at(when):
    """symbol -> first price logged at or after `when` (binary search in the
    time-sorted csv, so a big file is not read whole)."""
    path = MULTI_DIR / "price_history.csv"
    header = _price_csv_header(path)
    if not header:
        return {}
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            f.readline()
            data_start = f.tell()
            lo, hi = data_start, size

            def ts_after(offset):
                f.seek(offset)
                if offset > data_start:
                    f.readline()  # skip the partial line
                line = f.readline().decode("utf-8", "replace")
                return dr._parse_utc(line.split(",", 1)[0]) if line else None

            while hi - lo > 4096:
                mid = (lo + hi) // 2
                t = ts_after(mid)
                if t is None or t >= when:
                    hi = mid
                else:
                    lo = mid
            f.seek(lo)
            if lo > data_start:
                f.readline()
            chunk = f.read(400_000).decode("utf-8", "replace")
    except OSError:
        return {}
    out, first_t = {}, None
    for rec in csv.DictReader(io.StringIO(chunk), fieldnames=header):
        t = dr._parse_utc(rec.get("timestamp"))
        if not t or t < when:
            continue
        if first_t is None:
            first_t = t
        if (t - first_t).total_seconds() > 1800:
            break
        try:
            out.setdefault(rec["symbol"], {"price": float(rec["price"]), "t": t})
        except (TypeError, ValueError, KeyError):
            continue
    return out


# ---------- periods ----------

def period_start(period, log):
    """Start of 'today' / 'week' (Pakistan time; the trading day also ends at
    PK midnight) or of the whole run ('all')."""
    now = datetime.now(dr.TZ)
    if period == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    if period == "week":
        monday = now - timedelta(days=now.weekday())
        return monday.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    first = next((r["_t"] for r in log if r.get("action") == "engine start"), None)
    return first or (log[0]["_t"] if log else None)


# ---------- trades ----------

def _exit_type(rec):
    action, reason = rec.get("action", ""), str(rec.get("reason") or "")
    if action == "position missing":
        return "Position missing"
    if "emergency" in action:
        return "Emergency"
    if "stop-loss" in action:
        return "Stop-loss"
    if reason.startswith("trailing stop"):
        return "Trailing stop"
    if reason.startswith("target"):
        return "Target"
    if reason.startswith("time limit"):
        return "Time limit"
    if reason.startswith("trading day ends"):
        return "Din khatam"
    if reason.startswith("anomaly"):
        return "News / price alert"
    return "Sell"


def closed_trades(log):
    out = []
    fee_pct = fee_percent()
    for rec in log:
        if rec.get("action") not in CLOSE_ACTIONS or rec.get("net_pnl_usdt") is None:
            continue
        qty = float(rec.get("quantity") or 0)
        price = float(rec.get("price") or 0)
        entry = float(rec.get("entry_price") or 0)
        cost = float(rec.get("cost_usdt") or 0)
        entry_fee = max(cost - entry * qty, 0.0) if qty else 0.0
        exit_fee = price * qty * fee_pct / 100
        out.append({
            "t": rec["_t"],
            "bucket": rec.get("bucket"),
            "symbol": rec.get("symbol"),
            "entry_time": dr.iso(dr._parse_utc(rec.get("entry_time"))),
            "exit_time": dr.iso(rec["_t"]),
            "entry_price": entry or None,
            "exit_price": price or None,
            "quantity": qty,
            "cost": cost,
            "net_pnl": float(rec["net_pnl_usdt"]),
            "pnl_percent": rec.get("pnl_percent"),
            "fees": round(entry_fee + exit_fee, 6),
            "held_hours": rec.get("held_hours"),
            "exit_type": _exit_type(rec),
            "reason": rec.get("reason"),
        })
    return out


def open_positions(buckets, prices):
    fee_pct = fee_percent()
    out = []
    for b in buckets:
        st = bucket_state(b)
        for sym, p in (st.get("positions") or {}).items():
            try:
                entry, qty, cost = float(p["entry_price"]), float(p["quantity"]), float(p["cost_usdt"])
            except (KeyError, TypeError, ValueError):
                continue
            stop = float(p.get("stop_price") or 0)
            hc = p.get("highest_close")
            eff_stop = stop
            if p.get("trail_distance") and hc is not None:
                eff_stop = max(stop, float(hc) - float(p["trail_distance"]))
            target = p.get("target_price")
            cur = (prices.get(sym) or {}).get("price")
            entry_t = datetime.fromtimestamp(float(p["entry_time"]), timezone.utc) if p.get("entry_time") else None
            hold_limit_h = (p.get("max_hold_bars") or 0) * (p.get("bar_seconds") or 0) / 3600
            pos = {
                "bucket": b, "symbol": sym, "entry_price": entry, "quantity": qty, "cost": cost,
                "entry_time": dr.iso(entry_t),
                "stop_price": stop, "effective_stop": eff_stop, "trailing_active": eff_stop > stop,
                "target_price": target,
                "close_by": dr.iso(entry_t + timedelta(hours=hold_limit_h)) if entry_t and hold_limit_h else None,
                "exchange_stop": bool(p.get("stop_order_id")),
                "stop_warning_sent": bool(p.get("stop_warning_sent")),
                "current_price": cur,
                "risk_usdt": (entry - eff_stop) * qty if eff_stop else None,
            }
            if cur:
                value = cur * qty * (1 - fee_pct / 100)
                pos["value_now"] = value
                pos["unrealized_pnl"] = value - cost
                pos["move_percent"] = (cur - entry) / entry * 100
                pos["to_stop_percent"] = (cur - eff_stop) / cur * 100 if eff_stop else None
                pos["to_target_percent"] = (float(target) - cur) / cur * 100 if target else None
            out.append(pos)
    return out


def _bucket_filter(bucket):
    return BUCKETS if bucket == "total" else (bucket,)


# ---------- the main view ----------

def overview(bucket="total", period="all"):
    buckets = _bucket_filter(bucket)
    log = trade_log()
    start = period_start(period, log)
    prices = latest_prices()
    caps = {b: capital(b, log) for b in buckets}
    invested = sum(caps.values())
    all_closed = [t for t in closed_trades(log) if t["bucket"] in buckets]
    before = [t for t in all_closed if start and t["t"] < start]
    closed = [t for t in all_closed if not start or t["t"] >= start]
    positions = open_positions(buckets, prices)
    unrealized = sum(p.get("unrealized_pnl") or 0 for p in positions)
    open_cost = sum(p["cost"] for p in positions)
    realized_all = sum(t["net_pnl"] for t in all_closed)
    realized_period = sum(t["net_pnl"] for t in closed)
    equity_now = invested + realized_all + unrealized
    equity_at_start = invested + sum(t["net_pnl"] for t in before)
    period_pnl = realized_period + unrealized   # open trades count in every period they are open
    fees = sum(t["fees"] for t in closed)
    fee_pct = fee_percent()
    open_fees = sum(max(p["cost"] - p["entry_price"] * p["quantity"], 0) for p in positions)

    return {
        "bucket": bucket, "label": BUCKET_LABEL[bucket], "period": period,
        "period_start": dr.iso(start),
        "mode": mode(),
        "money": {
            "invested": invested,
            "equity_at_start": equity_at_start,
            "equity_now": equity_now,
            "cash_free": invested + realized_all - open_cost,
            "in_trades": open_cost,
            "realized_pnl": realized_period,
            "unrealized_pnl": unrealized,
            "pnl": period_pnl,
            "pnl_percent": period_pnl / equity_at_start * 100 if equity_at_start else None,
            "total_growth_percent": (equity_now / invested - 1) * 100 if invested else None,
            "fees": fees,
            "fees_open": open_fees,
            "fee_percent": fee_pct,
        },
        "stats": stats(closed),
        "exit_types": exit_type_counts(closed),
        "equity_curve": equity_curve(all_closed, invested, unrealized, start),
        "daily_pnl": daily_pnl(all_closed, 30 if period != "today" else 7),
        "drawdown": drawdown(all_closed, invested, unrealized),
        "loss_limits": loss_limits(buckets, all_closed, caps),
        "positions": positions,
        "coins": per_coin(closed, positions),
        "trades": [_public_trade(t) for t in closed[::-1][:100]],
        "buy_hold": buy_hold(buckets, start, period_pnl, equity_at_start, closed, positions),
        "selected": selected_coins(buckets),
        "experiment": (dr.read_json(MULTI_DIR / "decisions.json") or {}).get("experiment"),
        "compare": compare_bots(start) if bucket == "total" else None,
        "max_open": {b: int(dr.env_float(*MAX_OPEN_DEFAULT[b])) for b in buckets},
    }


def _public_trade(t):
    return {k: v for k, v in t.items() if k != "t"}


def stats(closed):
    wins = [t["net_pnl"] for t in closed if t["net_pnl"] > 0]
    losses = [t["net_pnl"] for t in closed if t["net_pnl"] <= 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    return {
        "trades": len(closed), "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / len(closed) * 100 if closed else None,
        "avg_win": gross_win / len(wins) if wins else None,
        "avg_loss": -gross_loss / len(losses) if losses else None,
        "biggest_win": max(wins) if wins else None,
        "biggest_loss": min(losses) if losses else None,
        "profit_factor": gross_win / gross_loss if gross_loss else None,
        "avg_hours": sum(t["held_hours"] or 0 for t in closed) / len(closed) if closed else None,
    }


def exit_type_counts(closed):
    counts, pnl = defaultdict(int), defaultdict(float)
    for t in closed:
        counts[t["exit_type"]] += 1
        pnl[t["exit_type"]] += t["net_pnl"]
    return [{"type": k, "count": counts[k], "pnl": round(pnl[k], 4)}
            for k in sorted(counts, key=lambda k: -counts[k])]


def equity_curve(all_closed, invested, unrealized, start):
    """Money after every closed trade (both buckets summed when total), plus 'now'."""
    points, bal = [], invested
    first = all_closed[0]["t"] if all_closed else None
    log_start = start if start else first
    if log_start:
        points.append({"t": dr.iso(min(log_start, first) if first else log_start), "balance": round(bal, 4)})
    for t in all_closed:
        bal += t["net_pnl"]
        points.append({"t": dr.iso(t["t"]), "balance": round(bal, 4)})
    points.append({"t": dr.iso(datetime.now(timezone.utc)), "balance": round(bal + unrealized, 4)})
    if start:
        cut = dr.iso(start)
        before = [p for p in points if p["t"] < cut]
        after = [p for p in points if p["t"] >= cut]
        if before:
            after.insert(0, {"t": cut, "balance": before[-1]["balance"]})
        points = after
    return points


def drawdown(all_closed, invested, unrealized):
    """Biggest fall from a high point, over the whole run (closed trades + now)."""
    bal, peak, worst, worst_at = invested, invested, 0.0, None
    seq = [(t["t"], t["net_pnl"]) for t in all_closed] + [(datetime.now(timezone.utc), None)]
    for t, pnl in seq:
        bal = bal + pnl if pnl is not None else bal + unrealized
        peak = max(peak, bal)
        dd = (bal / peak - 1) * 100 if peak else 0
        if dd < worst:
            worst, worst_at = dd, t
    now_dd = (bal / peak - 1) * 100 if peak else 0
    return {"max_percent": worst, "max_at": dr.iso(worst_at), "now_percent": now_dd, "peak": peak}


def daily_pnl(all_closed, days):
    sums, counts = defaultdict(float), defaultdict(int)
    for t in all_closed:
        k = t["t"].astimezone(dr.TZ).strftime("%Y-%m-%d")
        sums[k] += t["net_pnl"]
        counts[k] += 1
    now = datetime.now(dr.TZ)
    keys = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days - 1, -1, -1)]
    return [{"label": k, "pnl": round(sums.get(k, 0.0), 4), "trades": counts.get(k, 0)} for k in keys]


def loss_limits(buckets, all_closed, caps):
    """How much of today's loss limit each bucket has used (trading day = PK date)."""
    today = datetime.now(dr.TZ).strftime("%Y-%m-%d")
    out = []
    for b in buckets:
        name, default = DAILY_LIMIT_DEFAULT[b]
        limit_pct = dr.env_float(name, default)
        limit = caps[b] * limit_pct / 100
        realized = sum(t["net_pnl"] for t in all_closed
                       if t["bucket"] == b and t["t"].astimezone(dr.TZ).strftime("%Y-%m-%d") == today)
        used = max(-realized, 0) / limit * 100 if limit else 0
        out.append({"bucket": b, "label": BUCKET_LABEL[b], "limit_percent": limit_pct, "limit_usdt": limit,
                    "today_pnl": realized, "used_percent": min(used, 100), "hit": realized <= -limit})
    return out


def per_coin(closed, positions):
    rows = defaultdict(lambda: {"trades": 0, "wins": 0, "losses": 0, "pnl": 0.0, "fees": 0.0, "stops": 0,
                                "targets": 0, "news_exits": 0, "open": False, "unrealized": 0.0, "buckets": set()})
    for t in closed:
        r = rows[t["symbol"]]
        r["trades"] += 1
        r["wins" if t["net_pnl"] > 0 else "losses"] += 1
        r["pnl"] += t["net_pnl"]
        r["fees"] += t["fees"]
        r["stops"] += t["exit_type"] == "Stop-loss"
        r["targets"] += t["exit_type"] in ("Target", "Trailing stop")
        r["news_exits"] += t["exit_type"] == "News / price alert"
        r["buckets"].add(t["bucket"])
    for p in positions:
        r = rows[p["symbol"]]
        r["open"] = True
        r["unrealized"] += p.get("unrealized_pnl") or 0
        r["buckets"].add(p["bucket"])
    out = []
    for sym, r in rows.items():
        r["symbol"] = sym
        r["buckets"] = sorted(r["buckets"])
        r["total"] = r["pnl"] + r["unrealized"]
        r["win_rate"] = r["wins"] / r["trades"] * 100 if r["trades"] else None
        out.append(r)
    return sorted(out, key=lambda r: -r["total"])


def buy_hold(buckets, start, bot_pnl, equity_at_start, closed, positions):
    """What 'just buy and hold' would have done over the same period: for every
    selected / traded coin, and an equal split of the money over the selected coins."""
    if not start:
        return None
    sel = selection().get("styles") or {}
    symbols = set()
    for b in buckets:
        symbols |= {p.get("symbol") for p in sel.get(b, []) if p.get("symbol")}
    symbols |= {t["symbol"] for t in closed} | {p["symbol"] for p in positions}
    symbols.discard(None)
    if not symbols:
        return None
    then, now = prices_at(start), latest_prices()
    coins = []
    for s in sorted(symbols):
        a, b = (then.get(s) or {}).get("price"), (now.get(s) or {}).get("price")
        if a and b:
            fee = 2 * fee_percent()
            coins.append({"symbol": s, "start_price": a, "now_price": b, "change_percent": (b / a - 1) * 100 - fee,
                          "since": dr.iso((then.get(s) or {}).get("t"))})
    if not coins:
        return {"coins": [], "note": "Is dauran ki price history abhi nahi (multi collector chalne ke baad banegi)."}
    selected = [c for c in coins if any(c["symbol"] in [p.get("symbol") for p in sel.get(b, [])] for b in buckets)] or coins
    avg = sum(c["change_percent"] for c in selected) / len(selected)
    bot_pct = bot_pnl / equity_at_start * 100 if equity_at_start else None
    return {"coins": coins, "hold_percent": avg, "hold_usdt": equity_at_start * avg / 100,
            "hold_coins": [c["symbol"] for c in selected], "bot_percent": bot_pct, "bot_usdt": bot_pnl,
            "bot_better": bot_pct is not None and bot_pct > avg}


def compare_bots(start):
    """Day vs weekly vs the old BTC bot over the same period."""
    rows = []
    log = trade_log()
    prices = latest_prices()
    for b in BUCKETS:
        cap = capital(b, log)
        closed_all = [t for t in closed_trades(log) if t["bucket"] == b]
        base = cap + sum(t["net_pnl"] for t in closed_all if start and t["t"] < start)
        closed = [t for t in closed_all if not start or t["t"] >= start]
        unreal = sum(p.get("unrealized_pnl") or 0 for p in open_positions((b,), prices))
        pnl = sum(t["net_pnl"] for t in closed) + unreal
        s = stats(closed)
        rows.append({"name": BUCKET_LABEL[b], "invested": cap, "pnl": pnl, "pnl_percent": pnl / base * 100 if base else None,
                     "trades": s["trades"], "win_rate": s["win_rate"], "fees": sum(t["fees"] for t in closed)})
    # the old BTC bot (its own money, data/trade_log.jsonl)
    try:
        blog = dr.trade_log()
        if blog:
            latest = dr.latest_price()
            pos = dr.open_position(latest["price"] if latest else None)
            bstart = dr.starting_balance(blog)
            trips = [t for t in dr.round_trips(blog) if t["net_pnl"] is not None]
            if start:
                cut = dr.iso(start)
                base = bstart + sum(t["net_pnl"] for t in trips if t["exit_time"] < cut)
                trips = [t for t in trips if t["exit_time"] >= cut]
            else:
                base = bstart
            pnl = sum(t["net_pnl"] for t in trips) + (pos.get("unrealized_pnl") or 0)
            s = dr.trade_stats(trips)
            rows.append({"name": "BTC bot (purana)", "invested": bstart, "pnl": pnl,
                         "pnl_percent": pnl / base * 100 if base else None, "trades": s["trades"],
                         "win_rate": s["win_rate"], "fees": s["fees_total"]})
    except Exception:
        pass
    return rows


# ---------- research ----------

def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def research():
    sel = selection()
    rows = []
    path = RESEARCH_DIR / "coin_report.csv"
    try:
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                rows.append({
                    "style": r.get("style"), "symbol": r.get("symbol"),
                    "passed": str(r.get("passed")).lower() == "true",
                    "score": _num(r.get("score")),
                    "fail_reasons": r.get("fail_reasons") or r.get("safety_reasons") or "",
                    "oos_monthly_return_pct": _num(r.get("oos_monthly_return_pct")),
                    "oos_total_return_pct": _num(r.get("oos_total_return_pct")),
                    "oos_win_rate": _num(r.get("oos_win_rate")),
                    "oos_profit_factor": _num(r.get("oos_profit_factor")),
                    "oos_max_drawdown_pct": _num(r.get("oos_max_drawdown_pct")),
                    "oos_trades": _num(r.get("oos_trades")),
                    "oos_buy_hold_pct": _num(r.get("oos_buy_hold_pct")),
                    "round_trip_cost_pct": _num(r.get("round_trip_cost_pct")),
                    "quote_volume_24h": _num(r.get("quote_volume_24h")),
                    "spread_pct": _num(r.get("spread_pct")),
                    "annual_vol_pct": _num(r.get("annual_vol_pct")),
                    "note": r.get("note") or "",
                })
    except OSError:
        pass
    groups = defaultdict(int)
    for r in rows:
        if r["passed"]:
            continue
        reason = r["fail_reasons"].lower()
        key = ("Kam volume / spread" if ("liquidity" in reason or "spread" in reason) else
               "Binance par nahi" if "not listed" in reason else
               "Backtest mein nuksan" if ("lost money" in reason or "profit factor" in reason) else
               "Bada girao (drawdown)" if "drawdown" in reason else
               "Kam trades" if "trades" in reason else "Doosri wajah")
        groups[(r["style"], key)] += 1
    try:
        mtime = (RESEARCH_DIR / "REPORT.md").stat().st_mtime
    except OSError:
        mtime = None
    return {
        "generated_at": dr.iso(dr._parse_utc(sel.get("generated_at"))),
        "out_of_sample_start": sel.get("out_of_sample_start"),
        "params": sel.get("params") or {},
        "selected": sel.get("styles") or {},
        "rows": rows,
        "reject_groups": [{"style": s, "reason": k, "count": n} for (s, k), n in sorted(groups.items())],
        "report_time": dr.iso(datetime.fromtimestamp(mtime, timezone.utc)) if mtime else None,
        "has_selection": bool(sel),
    }


# ---------- health, alerts, backup ----------

def agent_statuses():
    now = time.time()
    enabled = mode()["enabled"]
    out = []
    for name, (var, default, role) in MULTI_AGENTS.items():
        try:
            interval = int(os.environ.get(var, default))
        except ValueError:
            interval = default
        hb = dr.read_json(dr.DATA_DIR / "heartbeat" / f"{name}.json")
        if not hb:
            status, age = ("Pending" if enabled else "Off"), None
        else:
            age = now - float(hb.get("last_run_epoch") or 0)
            if age > interval * 3 + 120:
                status = "Stopped" if enabled else "Off"
            elif hb.get("status") == "error":
                status = "Error"
            else:
                status = "Active"
        out.append({"agent": name, "role": role, "status": status,
                     "last_run": dr.iso(datetime.fromtimestamp(hb["last_run_epoch"], timezone.utc)) if hb and hb.get("last_run_epoch") else None,
                     "age_seconds": round(age) if age is not None else None, "interval_seconds": interval,
                     "runs": (hb or {}).get("runs"), "errors": (hb or {}).get("errors"), "restarts": (hb or {}).get("restarts"),
                     "last_error": (hb or {}).get("last_error"),
                     "last_error_time": dr.iso(dr._parse_utc((hb or {}).get("last_error_time")))})
    return out


def last_backup():
    """When the laptop last took a backup (backup/take_backup.sh tells the
    server in /var/lib/crypto-backup/last_backup). On the laptop: newest archive."""
    marker = Path(os.environ.get("BACKUP_MARKER_FILE", "/var/lib/crypto-backup/last_backup"))
    try:
        epoch = float(marker.read_text().strip())
        return {"time": dr.iso(datetime.fromtimestamp(epoch, timezone.utc)), "source": "server"}
    except (OSError, ValueError):
        pass
    archives = sorted((dr.BOT_DIR / "backups" / "archive").glob("botdata_*.tar.xz"))
    if archives:
        return {"time": dr.iso(datetime.fromtimestamp(archives[-1].stat().st_mtime, timezone.utc)),
                "source": "laptop", "file": archives[-1].name}
    return {"time": None, "source": None}


def alerts(limit=60):
    rows = dr.read_jsonl(MULTI_DIR / "anomaly_log.jsonl", max_lines=limit)
    return [{"time": dr.iso(dr._parse_utc(r.get("timestamp"))), "scope": r.get("scope"), "reason": r.get("reason"),
             "details": r.get("details"), "force_exit": bool(r.get("force_exit"))} for r in rows][::-1]


def active_flags():
    flags = dr.read_json(MULTI_DIR / "anomaly_flags.json") or {}
    max_age = dr.env_float("MULTI_FLAG_MAX_AGE_MINUTES", 60) * 60
    now = time.time()
    out = []
    for sym, f in (flags.get("coins") or {}).items():
        if now - f.get("timestamp", 0) <= max_age:
            out.append({"scope": sym, "reason": f.get("reason"), "details": f.get("details"), "force_exit": f.get("force_exit"),
                        "until": dr.iso(datetime.fromtimestamp(f["timestamp"] + max_age, timezone.utc))})
    m = flags.get("market")
    if m and now - m.get("timestamp", 0) <= max_age:
        out.append({"scope": "market", "reason": m.get("reason"), "details": m.get("details"), "force_exit": False,
                    "until": dr.iso(datetime.fromtimestamp(m["timestamp"] + max_age, timezone.utc))})
    return out


def coin_news(limit=40):
    rows = dr.read_jsonl(MULTI_DIR / "coin_news.jsonl", max_lines=limit)
    return [{"time": dr.iso(dr._parse_utc(r.get("timestamp"))), "source": r.get("source"), "title": r.get("title"),
             "coins": r.get("coins") or [], "risk": r.get("risk_keywords") or [],
             "link": r.get("link") if str(r.get("link", "")).startswith("http") else None} for r in rows][::-1]


def health():
    log = trade_log()
    news_exits = [_public_trade(t) for t in closed_trades(log) if t["exit_type"] == "News / price alert"][::-1][:30]
    skipped = [{"time": dr.iso(r["_t"]), "bucket": r.get("bucket"), "symbol": r.get("symbol"), "reason": r.get("reason")}
               for r in log if r.get("action") == "signal skipped"][::-1][:40]
    skip_counts = defaultdict(int)
    for r in log:
        if r.get("action") == "signal skipped":
            skip_counts[str(r.get("reason", "")).split(":")[0][:60]] += 1
    warnings = [{"time": dr.iso(r["_t"]), "bucket": r.get("bucket"), "symbol": r.get("symbol"),
                 "price": r.get("price"), "stop_price": r.get("stop_price")}
                for r in log if r.get("action") == "stop warning"][::-1][:20]
    decisions = dr.read_json(MULTI_DIR / "decisions.json") or {}
    dec_age = time.time() - decisions["timestamp"] if decisions.get("timestamp") else None
    agents = agent_statuses()
    m = mode()
    sel = selection()
    checks = []

    def add(level, title, detail):
        checks.append({"level": level, "title": title, "detail": detail})

    if not m["enabled"]:
        add("info", "Multi-coin bot band hai (MULTI_ENABLED=false)",
            "Research ke baad /etc/crypto-bot.env mein MULTI_ENABLED=true kar ke setup_server.sh chalana hai (multi/README.md).")
    else:
        bad = [a["agent"] for a in agents if a["status"] in ("Stopped", "Pending")]
        err = [a["agent"] for a in agents if a["status"] == "Error"]
        if bad:
            add("bad", "Multi agents ruke hue hain", ", ".join(bad) + ". Server par: sudo systemctl status 'crypto-multi_*'")
        elif err:
            add("warn", "Multi agents mein error", ", ".join(err) + " error de rahe hain.")
        else:
            add("good", "Saare multi agents chal rahe hain", "Sab heartbeat taaza hain.")
        if dec_age is not None and dec_age > dr.env_float("MULTI_DECISION_MAX_AGE_MINUTES", 5) * 60:
            add("warn", "Faislay purane hain", f"decisions.json {dec_age / 60:.0f} min purana. Nayi trades nahi hongi (bechna chalta rehta hai).")
    if not sel:
        add("bad", "selection.json nahi mili", "Pehle research chalani hai: python -m multi.research")
    else:
        live = selected_coins(BUCKETS)   # includes the paper experiment's forced day coins
        for style, picks in (sel.get("styles") or {}).items():
            if not picks and not live.get(style):
                add("warn", f"{BUCKET_LABEL.get(style, style)}: koi coin pass nahi hua",
                    "Ye style trade nahi karegi. Research tab mein wajah dekhein.")
    if (MULTI_DIR / "PAUSE").exists():
        add("warn", "PAUSE file lagi hai", "Nayi trades band hain, sirf bechna chal raha hai. Hatane ke liye data/multi/PAUSE delete karein.")
    if decisions.get("errors"):
        add("warn", f"{len(decisions['errors'])} coin check nahi ho sake", "; ".join(decisions["errors"][:3]))
    bk = last_backup()
    remind_days = dr.env_float("BACKUP_REMIND_DAYS", 7)
    if not bk["time"]:
        add("warn", "Backup ka record nahi mila", "Laptop par: bash backup/take_backup.sh")
    else:
        days = (datetime.now(timezone.utc) - datetime.strptime(bk["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() / 86400
        add("good" if days <= remind_days else "warn", f"Aakhri backup: {days:.1f} din pehle",
            "Laptop par bash backup/take_backup.sh se naya backup." if days > remind_days else "Backup taaza hai.")
    return {
        "mode": m, "agents": agents, "checks": checks, "flags": active_flags(), "alerts": alerts(),
        "news_exits": news_exits, "skipped": skipped,
        "skip_counts": [{"reason": k, "count": v} for k, v in sorted(skip_counts.items(), key=lambda kv: -kv[1])][:10],
        "stop_warnings": warnings, "coin_news": coin_news(), "backup": bk,
        "decisions_age_seconds": round(dec_age) if dec_age is not None else None,
        "paused": (MULTI_DIR / "PAUSE").exists(),
    }
