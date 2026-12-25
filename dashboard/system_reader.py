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
}

TIMERS = [
    ("daily_report", "Raat ki report", "Roz raat 11 baje (Pakistan): sirf tab email jab us din koi trade ya khaas baat hui ho.",
     dr.DATA_DIR / "daily_report_state.json"),
    ("backup_reminder", "Backup yaad-dihani", "Roz subah check: 7 din se purana backup ho to email (hafte mein ek dafa).", None),
    ("dashboard", "Dashboard (ye website)", "Hamesha chalti hai. Sirf bot ki files parhti hai, kuch badal nahi sakti, koi trade nahi karti.", None),
]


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

    rows = []
    for coin, h in holdings.items():
        price = 1.0 if coin == "USDT" else prices.get(f"{coin}/USDT")
        rows.append({"coin": coin, "amount": h["amount"], "price": price,
                     "value_usdt": h["amount"] * price if price else None, "parts": h["parts"]})
    total = sum(r["value_usdt"] or 0 for r in rows)
    for r in rows:
        r["share_percent"] = (r["value_usdt"] or 0) / total * 100 if total else None
    rows.sort(key=lambda r: -(r["value_usdt"] or 0))
    invested = btc_start + m["money"]["invested"]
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
    log = dr.trade_log()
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
        "now": dr.iso(datetime.fromtimestamp(time.time(), timezone.utc)),
    }
