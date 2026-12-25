"""Nightly report email (systemd timer crypto-daily_report, 23:00 Pakistan time = 18:00 UTC).

User's choice (2026-12-25): no email per trade; instead one report at night, and
ONLY when something happened since the last report: a buy or sell in either bot
(paper or live), or an important event (price shock, a coin closed on a sudden
drop/news, a stop-loss hit, an agent error). Quiet day -> no email, so every
email from the bot is worth reading. Urgent emails (stop warning, stop failed,
errors, price shock, backup reminder) still go out immediately as before.

Read-only on the bots' files. Remembers what it covered in data/daily_report_state.json
so the same day is never reported twice.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import email_utils

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
MULTI = DATA / "multi"
PICKS = DATA / "picks"
STATE_FILE = DATA / "daily_report_state.json"
PKT = timezone(timedelta(hours=5))
DAILY_REPORT_EMAIL = email_utils.flag_on("DAILY_REPORT_EMAIL", True)
STYLE = {"day": "day trading", "swing": "weekly"}


def _jsonl(path):
    try:
        with open(path) as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def _json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _epoch(ts):
    """'YYYY-mm-dd HH:MM:SS' (UTC) -> epoch, or None."""
    try:
        return datetime.strptime(str(ts)[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _pkt(ts):
    e = _epoch(ts)
    return datetime.fromtimestamp(e, PKT).strftime("%d %b %H:%M") if e else str(ts)


def _n(v, d=2):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "-"
    if d == "p":   # price: more digits for cheap coins
        d = 2 if abs(v) >= 100 else 4 if abs(v) >= 1 else 6
    return f"{v:,.{d}f}"


def _signed(v, d=2):
    try:
        return ("+" if float(v) >= 0 else "") + _n(v, d)
    except (TypeError, ValueError):
        return "-"


def is_trade(action):
    a = action or ""
    return a.startswith(("DRY_RUN", "LIVE")) and ("buy" in a or "sell" in a or "stop-loss filled" in a)


def collect(since, until):
    """Everything between since and until (epochs): trades and important events."""
    def inside(ts):
        e = _epoch(ts)
        return e is not None and since <= e < until

    trades, events = [], []
    for r in _jsonl(DATA / "trade_log.jsonl"):
        if inside(r.get("timestamp")) and is_trade(r.get("action")):
            trades.append({**r, "bot": "BTC bot (4h)"})
    for r in _jsonl(MULTI / "trade_log.jsonl"):
        if inside(r.get("timestamp")) and is_trade(r.get("action")):
            trades.append({**r, "bot": f"Multi-coin {STYLE.get(r.get('bucket'), r.get('bucket'))}"})
    for r in _jsonl(PICKS / "trade_log.jsonl"):
        if inside(r.get("timestamp")) and is_trade(r.get("action")):
            trades.append({**r, "bot": "Picks bot " + ("meme" if r.get("style") == "meme" else "top coin")})
    trades.sort(key=lambda r: r["timestamp"])
    for t in trades:
        if "stop-loss filled" in t["action"] or "emergency" in t["action"]:
            events.append((t["timestamp"], f"Stop-loss lag gaya: {t['bot']} {t.get('symbol')} @ {_n(t.get('price'), 'p')}"))

    for r in _jsonl(DATA / "anomaly_log.jsonl"):
        if inside(r.get("timestamp")) and r.get("reason") in ("Price shock", "Price jump"):
            events.append((r["timestamp"], f"BTC {r.get('reason').lower()}: {(r.get('details') or '').splitlines()[0][:160] if r.get('details') else ''}"))
    for r in _jsonl(MULTI / "anomaly_log.jsonl"):
        if not inside(r.get("timestamp")):
            continue
        # price shocks only: news flags are often false alarms, and if a coin the bot
        # held was closed because of news, that sale is already in the trades list
        if any(w in (r.get("reason") or "").lower() for w in ("shock", "spike")):
            events.append((r["timestamp"], f"{r.get('scope')}: {r.get('reason')} - {(r.get('details') or '').splitlines()[0][:140]}"))
    for r in _jsonl(DATA / "email_log.jsonl"):
        if inside(r.get("time") or r.get("timestamp")) and "hit an error" in (r.get("subject") or ""):
            events.append((r.get("time") or r.get("timestamp"), r.get("subject")))
    # data sources (futures, liquidations, news, ETF, F&G) broken for more than 2 of their intervals
    try:
        from market_extra import status as source_status
        for rec in source_status.all_status():
            if source_status.failing(rec, until):
                last = time.strftime("%Y-%m-%d %H:%M", time.gmtime(rec["last_ok"])) if rec.get("last_ok") else "kabhi nahi"
                events.append((time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(until)),
                               f"Data source band: {rec.get('source')} (aakhri data {last} UTC): {str(rec.get('last_error'))[:120]}"))
    except Exception as e:      # the report must still go out
        print(f"data source check failed: {e}")
    events.sort(key=lambda e: str(e[0]))
    return trades, events


def latest_prices():
    """symbol -> latest price from the collectors' CSVs (BTC + multi)."""
    out = {}
    for path in (DATA / "price_history.csv", MULTI / "price_history.csv"):   # both: timestamp,symbol,price,...
        try:
            with open(path) as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 20000))
                lines = f.read().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split(",")
            try:
                out[parts[1]] = float(parts[2])
            except (IndexError, ValueError):
                continue
    return out


def open_positions(prices):
    rows = []
    st = _json(BASE / "trade_state.json", {}) or {}
    if st.get("in_position"):
        rows.append(("BTC bot (4h)", "BTC/USDT", st.get("entry_price"), st.get("quantity"),
                     st.get("entry_time"), (st.get("entry_price") or 0) * (1 - float(os.environ.get("STOP_LOSS_PERCENT", 2)) / 100)))
    for bucket in ("day", "swing"):
        s = _json(MULTI / f"state_{bucket}.json", {}) or {}
        for sym, p in (s.get("positions") or {}).items():
            et = p.get("entry_time")
            et = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(et)) if isinstance(et, (int, float)) else et
            rows.append((f"Multi-coin {STYLE[bucket]}", sym, p.get("entry_price"), p.get("quantity"), et, p.get("stop_price")))
    pk = _json(PICKS / "state.json", {}) or {}
    for coin, p in (pk.get("positions") or {}).items():
        et = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(p["entry_time"])) if p.get("entry_time") else None
        prices.setdefault(f"{coin}/USDT", (pk.get("prices") or {}).get(coin))
        rows.append((f"Picks bot {p.get('style')}", f"{coin}/USDT", p.get("entry_price"), p.get("qty"), et, p.get("stop")))
    out = []
    for bot, sym, entry, qty, et, stop in rows:
        now = prices.get(sym)
        pnl = (now - entry) * qty if now and entry and qty else None
        pct = (now / entry - 1) * 100 if now and entry else None
        out.append(f"- {bot} {sym}: khareeda {_n(entry, 'p')} ({_pkt(et)}), abhi {_n(now, 'p')}, "
                   f"P/L {_signed(pnl)} USDT ({_signed(pct)}%), stop {_n(stop, 'p')}")
    return out


def balances(trades):
    lines = []
    btc = [t for t in _jsonl(DATA / "trade_log.jsonl") if t.get("paper_balance_usdt") is not None]
    st = _json(BASE / "trade_state.json", {}) or {}
    if btc:
        day = sum(float(t.get("net_pnl_usdt") or 0) for t in trades if t["bot"].startswith("BTC"))
        lines.append(f"- BTC bot: paper balance {_n(btc[-1]['paper_balance_usdt'])} USDT (khuli trade ke ilawa), "
                     f"aaj band trades ka P/L {_signed(day)} USDT, shuru se {_signed(st.get('paper_realized_pnl_usdt'))} USDT")
    for bucket in ("day", "swing"):
        s = _json(MULTI / f"state_{bucket}.json")
        if s is None:
            continue
        day = sum(float(t.get("net_pnl_usdt") or 0) for t in trades if t.get("bucket") == bucket)
        lines.append(f"- Multi-coin {STYLE[bucket]}: aaj {_signed(day)} USDT, shuru se {_signed(s.get('realized_pnl_usdt'))} USDT, "
                     f"khuli trades {len(s.get('positions') or {})}")
    pk = _json(PICKS / "state.json")
    if pk:
        day = sum(float(t.get("net_pnl_usdt") or 0) for t in trades if t["bot"].startswith("Picks"))
        eq = float(pk.get("equity") or pk.get("cash") or 0)
        cap = float(pk.get("capital") or 0)
        lines.append(f"- Picks bot: abhi {_n(eq)} USDT (shuru {_n(cap)}), aaj band trades {_signed(day)} USDT, "
                     f"khuli trades {len(pk.get('positions') or {})}")
    return lines


def trade_line(t):
    a = t["action"]
    when = _pkt(t["timestamp"])
    if a.endswith("buy"):
        return (f"- KHAREEDA  {t['bot']} {t.get('symbol')} @ {_n(t.get('price'), 'p')} ({when}), "
                f"{_n(t.get('value_usdt') or (float(t.get('price') or 0) * float(t.get('quantity') or 0)))} USDT, "
                f"stop {_n(t.get('stop_price'), 'p')}" + (f", target {_n(t.get('target_price'), 'p')}" if t.get("target_price") else ""))
    fees = t.get("fees_total_usdt")
    return (f"- BECHA     {t['bot']} {t.get('symbol')}: khareeda {_n(t.get('entry_price'), 'p')} ({_pkt(t.get('entry_time'))}), "
            f"becha {_n(t.get('price'), 'p')} ({when}), wajah: {t.get('reason') or a}, "
            f"P/L {_signed(t.get('net_pnl_usdt'))} USDT ({_signed(t.get('pnl_percent'))}%)"
            + (f", fees {_n(fees, 4)} USDT" if fees is not None else ""))


def build(trades, events, day_label):
    prices = latest_prices()
    parts = [f"Bot ki raat ki report - {day_label} (Pakistan time)", ""]
    parts.append(f"TRADES ({len(trades)})" if trades else "TRADES: aaj koi khareed/farokht nahi")
    parts += [trade_line(t) for t in trades]
    opens = open_positions(prices)
    parts += ["", "KHULI TRADES" if opens else "KHULI TRADES: koi nahi"] + opens
    parts += ["", "BALANCE"] + balances(trades)
    if events:
        parts += ["", "KHAAS BAATEIN"] + [f"- {_pkt(ts)}: {text}" for ts, text in events]
    parts += ["", "Paper trading: nakli paisa, asli market prices. Poori tafseel dashboard par."]
    return "\n".join(parts)


def run(now=None, send=None):
    """Returns 'sent', 'quiet' (nothing happened) or 'already' (this day was reported)."""
    send = send or email_utils.send_email
    now = now or time.time()
    day_label = datetime.fromtimestamp(now, PKT).strftime("%d %b %Y")
    state = _json(STATE_FILE, {}) or {}
    if state.get("last_day") == day_label:
        print(f"Report for {day_label} already done.")
        return "already"
    since = state.get("covered_until") or now - 86400
    trades, events = collect(since, now)
    status = "quiet"
    if not DAILY_REPORT_EMAIL:
        print("DAILY_REPORT_EMAIL=false - not sending.")
        status = "off"
    elif trades or events:
        sells = [t for t in trades if not t["action"].endswith("buy")]
        pnl = sum(float(t.get("net_pnl_usdt") or 0) for t in sells)
        bits = []
        if trades:
            bits.append(f"{len(trades)} trade" + ("s" if len(trades) != 1 else ""))
        if sells:
            bits.append(f"P/L {_signed(pnl)} USDT")
        if events:
            bits.append(f"{len(events)} khaas baat")
        subject = f"Bot report {day_label}: " + ", ".join(bits)
        send(subject, build(trades, events, day_label), agent="daily_report")
        status = "sent"
        print(f"Report sent: {subject}")
    else:
        print(f"Nothing happened since the last report - no email for {day_label}.")
    DATA.mkdir(exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"last_day": day_label, "covered_until": now, "last_status": status}))
    tmp.replace(STATE_FILE)
    return status


if __name__ == "__main__":
    run()
