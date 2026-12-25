"""
Read-only views that combine both bots (2026-12-26, user request):
- wallet(): what we hold right now, coin by coin (amount, price, value in USDT),
  with USDT (Tether) itself as one of the coins.
- system(): one "System health" page: every agent of both bots with a plain
  description, the health checks of both bots, timers, and the last emails.
Nothing here writes anywhere.
"""

import time
from datetime import datetime, timezone

import data_reader as dr
import multi_reader as mr

# Long descriptions for the System health page (Roman Urdu, simple)
AGENT_INFO = {
    "data_collector": ("BTC bot", "Har 5 min BTC ki price aur crypto news (CoinDesk, CoinTelegraph, Decrypt) jama karta hai. "
                       "Faisla kuch nahi karta, sirf record rakhta hai taake baqi agents aur dashboard parh saken."),
    "anomaly_detector": ("BTC bot", "Har minute BTC par nazar: 5 min mein 3% girawat ho to fauran bechne ka flag aur email; 3% uchaal "
                         "par sirf 1 ghanta nayi khareed band. Khatarnak news word par bhi 1 ghanta nayi khareed band (email nahi)."),
    "decision_agent": ("BTC bot", "Har 5 min 4 ghante wali candles par moving average (10 aur 50) dekh kar faisla likhta hai: "
                       "khareedo/rakho ya bahar raho. Khud trade nahi karta."),
    "execution_engine": ("BTC bot", "Faislay par paper trade karta hai (250 USDT), har trade ke saath 2% stop-loss, aur 1.5% girawat "
                         "par warning email. Stop lagne ke baad naye signal ka intezar karta hai."),
    "learning_agent": ("BTC bot", "Har nuqsan wali trade aur roz ke market se (Gemini AI) sabaq aur rule ke mashware likhta hai. "
                       "Koi rule khud lagu nahi karta, sirf Seekhna page par dikhata hai."),
    "multi_collector": ("Multi-coin", "Har 5 min 30 coins ki price, spread aur volume, aur har 15 min coins ki news jama karta hai."),
    "multi_anomaly": ("Multi-coin", "Har minute har coin par nazar: 5 min mein 3% girawat to wo coin bech do + 1 ghanta band; "
                      "uchaal par sirf nayi khareed band; BTC gire to poora market 1 ghanta ruke. Coin ki apni buri news par wo coin band."),
    "multi_decision": ("Multi-coin", "Har minute chune hue coins (day trading aur weekly) par breakout signal dhoondta hai aur "
                       "news/market rok ke saath decisions.json likhta hai."),
    "multi_execution": ("Multi-coin", "Signals par paper trade: size risk ke hisaab se, stop-loss, target, trailing stop, din ke "
                        "aakhir mein day trades band, roz ki loss limit aur kul exposure ki had."),
    "multi_analyst": ("Multi-coin", "Roz ek dafa (nayi daily candle par) market ka mausam: BTC apne 50 din average se upar/neeche "
                      "(risk-on/off), Fear & Greed, kaun se coins uptrend mein. Paper lab ke 6 portfolios bhi chalata hai."),
    "picks_scanner": ("Picks bot", "Har ghante poore market (OKX + Binance, 100+ coins) ko check karta hai: TradingView jaisi rating, "
                      "volume, aur meme coins ke liye CoinGecko trending. Jo coins sharten poori karein wahi 'picks' (0 se kitne bhi)."),
    "picks_trader": ("Picks bot", "Har minute picks par paper trade: har coin 20% tak, stop-loss lazmi, meme trades usi din band. "
                     "Roz 3% nuqsan par nayi khareed band. Sirf paper: is ke paas koi key ya order ka code nahi."),
}

PICKS_AGENTS = {"picks_scanner": ("PICKS_SCAN_INTERVAL_SECONDS", 3600), "picks_trader": ("PICKS_TRADER_INTERVAL_SECONDS", 60)}
AGENT_INFO["data_recorder"] = ("Data", "Sirf data record karta hai, trade nahi: har ghante Binance + OKX + Bybit se futures data "
                               "(funding, open interest, long/short, taker volume), har waqt liquidations, roz Fear & Greed aur ETF flows.")
EXTRA_DIR = dr.DATA_DIR / "market_extra"
SOURCE_NAMES = {"futures": "Futures data", "liquidations": "Liquidations", "news": "News", "sentiment": "Fear & Greed", "etf": "ETF flows"}
PICKS_DIR = dr.DATA_DIR / "picks"

TIMERS = [
    ("daily_report", "Raat ki report", "Roz raat 11 baje (Pakistan): sirf tab email jab us din koi trade ya khaas baat hui ho.",
     dr.DATA_DIR / "daily_report_state.json"),
    ("backup_reminder", "Backup yaad-dihani", "Roz subah check: 7 din se purana backup ho to email (hafte mein ek dafa).", None),
    ("dashboard", "Dashboard (ye website)", "Hamesha chalti hai. Sirf bot ki files parhti hai, kuch badal nahi sakti, koi trade nahi karti.", None),
]


def data_sources():
    """Every data source with its last update and OK / failing, plus the latest values."""
    now = time.time()
    rows = []
    for p in sorted((EXTRA_DIR / "status").glob("*.json")) if (EXTRA_DIR / "status").exists() else []:
        r = dr.read_json(p) or {}
        interval = float(r.get("interval_seconds") or 3600)
        last_ok = r.get("last_ok")
        if r.get("state") in ("blocked", "needs_key"):
            state = "blocked"
        elif last_ok and now - last_ok <= 2 * interval + 300 and r.get("state") == "ok":
            state = "ok"
        elif last_ok and now - last_ok <= 2 * interval + 300:
            state = "warn"          # failed lately, but not yet for 2 intervals
        else:
            state = "failing"
        rows.append({"source": r.get("source"), "group": SOURCE_NAMES.get(r.get("group"), r.get("group")), "state": state,
                     "last_ok": dr.iso(datetime.fromtimestamp(last_ok, timezone.utc)) if last_ok else None,
                     "error": r.get("last_error") if state != "ok" else None, "values": r.get("values") or {}})
    latest = dr.read_json(EXTRA_DIR / "latest.json") or {}
    liq = dr.read_jsonl(EXTRA_DIR / "liq_hourly.jsonl", max_lines=24)
    cutoff = datetime.now(timezone.utc).timestamp() - 86400
    liq = [h for h in liq if (dr._parse_utc(h.get("hour", "") + ":00") or datetime.min.replace(tzinfo=timezone.utc)).timestamp() >= cutoff]
    today = time.strftime("%Y-%m-%d", time.gmtime())
    headlines = sum(1 for n in dr.read_jsonl(dr.DATA_DIR / "news_log.jsonl", max_bytes=3_000_000) if str(n.get("timestamp", "")).startswith(today))
    return {"sources": rows,
            "latest": {"total_oi_usd": latest.get("total_oi_usd"), "btc_oi_usd": latest.get("btc_oi_usd"),
                       "btc_funding": latest.get("btc_funding"), "btc_long_short": latest.get("btc_long_short"),
                       "futures_time": dr.iso(dr._parse_utc(latest.get("futures_time"))),
                       "liq_long_24h": sum(h.get("total_long_usd") or 0 for h in liq),
                       "liq_short_24h": sum(h.get("total_short_usd") or 0 for h in liq), "liq_hours": len(liq),
                       "etf": latest.get("etf"), "fear_greed": latest.get("fear_greed"), "headlines_today": headlines}}


def picks_agent_statuses():
    now = time.time()
    enabled = dr.env("PICKS_ENABLED", "false").strip().lower() == "true"
    out = []
    agents_cfg = {**PICKS_AGENTS, "data_recorder": ("RECORDER_HEARTBEAT_SECONDS", 60)}
    for name, (var, default) in agents_cfg.items():
        if name == "data_recorder":
            enabled = True
        try:
            interval = int(float(dr.env(var, default)))
        except (TypeError, ValueError):
            interval = default
        hb = dr.read_json(dr.DATA_DIR / "heartbeat" / f"{name}.json")
        if not hb:
            status, age = ("Pending" if enabled else "Off"), None
        else:
            age = now - float(hb.get("last_run_epoch") or 0)
            status = ("Stopped" if enabled else "Off") if age > interval * 3 + 300 else ("Error" if hb.get("status") == "error" else "Active")
        out.append({"agent": name, "role": AGENT_INFO[name][1], "status": status,
                    "doing": (hb or {}).get("note"),
                    "last_run": dr.iso(datetime.fromtimestamp(hb["last_run_epoch"], timezone.utc)) if hb and hb.get("last_run_epoch") else None,
                    "age_seconds": round(age) if age is not None else None, "interval_seconds": interval,
                    "runs": (hb or {}).get("runs"), "errors": (hb or {}).get("errors"), "restarts": (hb or {}).get("restarts"),
                    "last_error": (hb or {}).get("last_error"),
                    "last_error_time": dr.iso(dr._parse_utc((hb or {}).get("last_error_time")))})
    return out


def picks():
    """Picks bot: money, open trades, today's picks, recent trades."""
    st = dr.read_json(PICKS_DIR / "state.json") or {}
    scan = dr.read_json(PICKS_DIR / "scan.json") or {}
    log = dr.read_jsonl(PICKS_DIR / "trade_log.jsonl", max_lines=3000)
    capital = float(st.get("capital") or dr.env("PICKS_CAPITAL_USDT", 1000) or 1000)
    prices = st.get("prices") or {}
    slip = float(dr.env("PICKS_SLIPPAGE_PERCENT", 0.1) or 0.1) / 100
    positions = []
    for coin, p in (st.get("positions") or {}).items():
        px = prices.get(coin) or p.get("last_price") or p["entry_price"]
        value = max(p["margin"] + p["qty"] * px * (1 - slip) - p["notional"], 0.0)
        positions.append({"coin": coin, "style": p.get("style"), "entry_price": p["entry_price"], "price": px,
                          "qty": p["qty"], "margin": p["margin"], "leverage": p.get("leverage", 1),
                          "value": value, "pnl": value - p["margin"] - p.get("fee_in", 0),
                          "move_percent": (px / p["entry_price"] - 1) * 100, "stop": p.get("stop"), "target": p.get("target"),
                          "liquidation": p.get("liquidation"), "reason": p.get("reason"),
                          "entry_time": dr.iso(datetime.fromtimestamp(p["entry_time"], timezone.utc))})
    sells = [r for r in log if str(r.get("action", "")).startswith("DRY_RUN") and "buy" not in r.get("action", "")]
    trades = [{"time": dr.iso(dr._parse_utc(r.get("timestamp"))), "coin": str(r.get("symbol", "")).split("/")[0],
               "style": r.get("style"), "entry_price": r.get("entry_price"), "price": r.get("price"),
               "pnl": r.get("net_pnl_usdt"), "pnl_percent": r.get("pnl_percent"), "reason": r.get("reason"),
               "held_hours": r.get("held_hours")} for r in sells][::-1][:50]
    equity = st.get("equity", capital)
    wins = sum(1 for t in sells if (t.get("net_pnl_usdt") or 0) > 0)
    return {
        "enabled": dr.env("PICKS_ENABLED", "false").strip().lower() == "true",
        "capital": capital, "equity": equity, "cash": st.get("cash", capital),
        "pnl": equity - capital, "pnl_percent": (equity / capital - 1) * 100 if capital else None,
        "realized": st.get("realized_pnl", 0.0), "fees": st.get("fees", 0.0), "leverage": st.get("leverage", 1),
        "blocked": st.get("blocked"), "updated": dr.iso(dr._parse_utc(st.get("updated"))),
        "positions": positions, "trades": trades,
        "stats": {"trades": len(sells), "wins": wins, "win_rate": wins / len(sells) * 100 if sells else None},
        "scan": {"time": dr.iso(dr._parse_utc(scan.get("time"))), "universe": scan.get("universe_size"),
                 "checked": scan.get("checked"), "btc_above_50d": scan.get("btc_above_50d"),
                 "trend_picks": scan.get("trend_picks", []), "strong_buy": scan.get("strong_buy_watch", [])[:25],
                 "meme_picks": scan.get("meme_picks", []),
                 "meme_watch": sorted(scan.get("meme_watch", []), key=lambda m: -(m.get("vol_x") or 0))[:15],
                 "trending": scan.get("trending", []), "top_gainers": scan.get("top_gainers", [])[:15],
                 "rules": scan.get("rules", {})},
        "agents": [a for a in picks_agent_statuses() if a["agent"] in PICKS_AGENTS],
    }


def _btc_cash_and_position():
    """BTC bot paper money: (free USDT, BTC quantity, starting balance)."""
    log = dr.trade_log()
    start = dr.starting_balance(log)
    state = dr.read_json(dr.BOT_DIR / "trade_state.json") or {}
    realized = start + float(state.get("paper_realized_pnl_usdt") or 0)
    qty = float(state.get("quantity") or 0) if state.get("in_position") else 0.0
    if qty:
        entry = float(state.get("entry_price") or 0)
        fee = float(state.get("entry_fee_usdt") or entry * qty * dr.env_float("FEE_PERCENT", 0.1) / 100)
        cash = realized - entry * qty - fee
    else:
        cash = realized
    return cash, qty, start


def wallet():
    prices = {s: v.get("price") for s, v in mr.latest_prices().items()}
    latest_btc = dr.latest_price()
    if latest_btc:
        prices["BTC/USDT"] = latest_btc["price"]
    holdings = {}   # coin -> {"amount", "parts": [(bot, amount)]}

    def add(coin, amount, bot):
        if amount <= 0:
            return
        h = holdings.setdefault(coin, {"amount": 0.0, "parts": []})
        h["amount"] += amount
        h["parts"].append({"bot": bot, "amount": amount})

    btc_cash, btc_qty, btc_start = _btc_cash_and_position()
    add("USDT", btc_cash, "BTC bot")
    add("BTC", btc_qty, "BTC bot")

    m = mr.overview("total", "all")
    add("USDT", m["money"]["cash_free"], "Multi-coin")
    for p in m["positions"]:
        add(p["symbol"].split("/")[0], float(p["quantity"]), f"Multi-coin {mr.BUCKET_LABEL.get(p['bucket'], p['bucket'])}")

    pk = dr.read_json(PICKS_DIR / "state.json")
    picks_capital = 0.0
    if pk:
        picks_capital = float(pk.get("capital") or 0)
        add("USDT", float(pk.get("cash") or 0), "Picks bot")
        slip = float(dr.env("PICKS_SLIPPAGE_PERCENT", 0.1) or 0.1) / 100
        for coin, p in (pk.get("positions") or {}).items():
            if (p.get("leverage") or 1) <= 1:
                add(coin, float(p["qty"]), "Picks bot")
                if (pk.get("prices") or {}).get(coin) and f"{coin}/USDT" not in prices:
                    prices[f"{coin}/USDT"] = pk["prices"][coin]
            else:   # leveraged paper trade: count what it is worth now, in USDT
                px = (pk.get("prices") or {}).get(coin) or p["entry_price"]
                add("USDT", max(p["margin"] + p["qty"] * px * (1 - slip) - p["notional"], 0.0), f"Picks bot ({coin} {p['leverage']:g}x)")

    rows = []
    for coin, h in holdings.items():
        price = 1.0 if coin == "USDT" else prices.get(f"{coin}/USDT")
        rows.append({"coin": coin, "amount": h["amount"], "price": price,
                     "value_usdt": h["amount"] * price if price else None, "parts": h["parts"]})
    total = sum(r["value_usdt"] or 0 for r in rows)
    for r in rows:
        r["share_percent"] = (r["value_usdt"] or 0) / total * 100 if total else None
    rows.sort(key=lambda r: -(r["value_usdt"] or 0))
    invested = btc_start + m["money"]["invested"] + picks_capital
    return {"rows": rows, "total_usdt": total, "as_of": dr.iso(datetime.now(timezone.utc)), "invested_usdt": invested,
            "pnl_usdt": total - invested, "pnl_percent": (total / invested - 1) * 100 if invested else None,
            "note": "Paper trading: nakli paisa, asli market prices. USDT (Tether) bhi ek coin hai: jo paisa trade mein nahi wo USDT mein para hai."}


def _timer_status(path):
    st = dr.read_json(path) if path else None
    if not st:
        return None
    return {"last_day": st.get("last_day"), "last_status": st.get("last_status"),
            "covered_until": dr.iso(datetime.fromtimestamp(st["covered_until"], timezone.utc)) if st.get("covered_until") else None}


def system():
    agents = []
    for a in dr.agent_statuses():
        bot, info = AGENT_INFO.get(a["agent"], ("BTC bot", a.get("role")))
        agents.append({**a, "bot": bot, "info": info})
    mh = mr.health()
    for a in mh["agents"]:
        bot, info = AGENT_INFO.get(a["agent"], ("Multi-coin", a.get("role")))
        agents.append({**a, "bot": bot, "info": info})
    for a in picks_agent_statuses():
        bot, info = AGENT_INFO[a["agent"]]
        agents.append({**a, "bot": bot, "info": info})
    log = dr.trade_log()
    sources = data_sources()
    checks = [{**c, "bot": "BTC bot"} for c in dr.health(dr.agent_statuses(), dr.round_trips(log), log)
              if not c["title"].startswith("Ye page sirf")]
    checks += [{**c, "bot": "Multi-coin"} for c in mh["checks"]]
    timers = [{"name": n, "title": t, "info": i, "state": _timer_status(p)} for n, t, i, p in TIMERS]
    counts = {"Active": 0, "Error": 0, "Stopped": 0, "Pending": 0, "Off": 0, "Not installed": 0}
    for a in agents:
        counts[a["status"]] = counts.get(a["status"], 0) + 1
    return {
        "agents": agents, "counts": counts, "checks": checks, "timers": timers,
        "multi": {k: mh[k] for k in ("flags", "alerts", "news_exits", "skipped", "skip_counts", "stop_warnings",
                                     "coin_news", "backup", "decisions_age_seconds", "paused", "mode")},
        "emails": dr.emails(15),
        "data": sources,
        "now": dr.iso(datetime.fromtimestamp(time.time(), timezone.utc)),
    }
