"""Shared email sender used by every layer that needs to alert a human."""

import json
import os
import smtplib
import sys
import time
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid
from pathlib import Path
from dotenv import load_dotenv

from agent_status import append_jsonl, utc_now

load_dotenv()

SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", 465))
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")           # Gmail: App Password. Brevo: the SMTP key.
FROM_EMAIL = os.environ.get("FROM_EMAIL", SMTP_USER)       # Brevo: must be a verified sender, may differ from SMTP_USER
NOTIFY_TO = [addr.strip() for addr in os.environ.get("NOTIFY_TO", SMTP_USER or "").split(",") if addr.strip()]

ERROR_ALERT_COOLDOWN_MINUTES = int(os.environ.get("ERROR_ALERT_COOLDOWN_MINUTES", 30))


def flag_on(name, default):
    """Email switches: "true"/"false" in the env, anything else = default."""
    v = os.environ.get(name, "").strip().lower()
    return default if v not in ("true", "false") else v == "true"


# per-trade [PAPER] emails: off since 2026-12-25 (user prefers the nightly report, daily_report.py)
PAPER_TRADE_EMAIL = flag_on("PAPER_TRADE_EMAIL", False)
_ERROR_STATE_FILE = Path(__file__).parent / "error_alert_state.json"
EMAIL_LOG = Path(__file__).parent / "data" / "email_log.jsonl"


def _log_email(agent, subject, status, error=None):
    append_jsonl(EMAIL_LOG, {
        "time": utc_now(),
        "agent": agent or Path(sys.argv[0]).stem,  # the script that is running
        "subject": subject,
        "to": NOTIFY_TO,
        "status": status,  # sent / failed / skipped
        "error": str(error)[:300] if error else None,
    })


def send_email(subject, body, agent=None):
    """Send to NOTIFY_TO and record the attempt in data/email_log.jsonl.
    Raises on failure, as before, so callers keep their own handling."""
    if not SMTP_USER or not SMTP_PASSWORD:
        print(f"[email skipped - SMTP_USER/SMTP_PASSWORD not set in .env] {subject}: {body}")
        _log_email(agent, subject, "skipped", "SMTP_USER/SMTP_PASSWORD not set")
        return
    try:
        _send(subject, body)
    except Exception as e:
        _log_email(agent, subject, "failed", e)
        raise
    _log_email(agent, subject, "sent")


def _send(subject, body):
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = f"Crypto Trading Bot <{FROM_EMAIL}>"
    msg["To"] = ", ".join(NOTIFY_TO)
    # missing Date/Message-ID headers are a strong spam signal - MIMEText doesn't set them
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=FROM_EMAIL.split("@")[-1])

    if SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT) as server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(FROM_EMAIL, NOTIFY_TO, msg.as_string())
    else:
        # e.g. Brevo's smtp-relay.brevo.com uses STARTTLS on port 587
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(FROM_EMAIL, NOTIFY_TO, msg.as_string())


def alert_error(component, error):
    """Email that `component` hit an error, at most once per
    ERROR_ALERT_COOLDOWN_MINUTES so a repeating error doesn't spam the inbox
    every loop iteration."""
    state = json.loads(_ERROR_STATE_FILE.read_text()) if _ERROR_STATE_FILE.exists() else {}
    last_sent = state.get(component, 0)
    now = time.time()
    if now - last_sent < ERROR_ALERT_COOLDOWN_MINUTES * 60:
        return

    try:
        send_email(f"Crypto bot: {component} hit an error", str(error), agent=component)
        state[component] = now
        _ERROR_STATE_FILE.write_text(json.dumps(state))
    except Exception as email_error:
        print(f"Also failed to send error alert email: {email_error}")


def _n(v, digits=2):
    try:
        return f"{float(v):,.{digits}f}"
    except (TypeError, ValueError):
        return "-"


def paper_trade_email(kind, symbol, style, info, agent=None):
    """[PAPER] email for one paper buy (kind="buy") or sell (kind="sell").
    Never raises: a failed email must not break trading."""
    if not PAPER_TRADE_EMAIL:
        return
    try:
        price_digits = 2 if float(info.get("price") or 0) >= 100 else 6
        if kind == "buy":
            subject = (f"[PAPER] BUY {symbol} ({style}) @ {_n(info.get('price'), price_digits)}"
                       f" - {_n(info.get('value_usdt'))} USDT")
            lines = [
                f"Coin: {symbol}", f"Style: {style}",
                f"Buy price: {_n(info.get('price'), price_digits)}",
                f"Quantity: {_n(info.get('quantity'), 8)}",
                f"Amount: {_n(info.get('value_usdt'))} USDT (fee {_n(info.get('fee_usdt'), 4)} USDT)",
                f"Stop-loss: {_n(info.get('stop_price'), price_digits)}",
                f"Target: {_n(info.get('target_price'), price_digits) if info.get('target_price') else 'none (sells on trend/stop)'}",
            ]
        else:
            pnl = info.get("net_pnl_usdt")
            sign = "+" if (pnl or 0) >= 0 else ""
            subject = (f"[PAPER] SELL {symbol} ({style}) @ {_n(info.get('price'), price_digits)}"
                       f" - {'PROFIT' if (pnl or 0) >= 0 else 'LOSS'} {sign}{_n(pnl)} USDT ({sign}{_n(info.get('pnl_percent'))}%)")
            lines = [
                f"Coin: {symbol}", f"Style: {style}",
                f"Buy price: {_n(info.get('entry_price'), price_digits)} ({info.get('entry_time') or '-'})",
                f"Sell price: {_n(info.get('price'), price_digits)}",
                f"Quantity: {_n(info.get('quantity'), 8)}",
                f"Reason: {info.get('reason') or '-'}",
                f"Profit/loss: {sign}{_n(pnl)} USDT ({sign}{_n(info.get('pnl_percent'))}%)",
                f"Fees (buy + sell): {_n(info.get('fees_total_usdt'), 4)} USDT",
                f"Paper balance now: {_n(info.get('balance_usdt'))} USDT",
            ]
        lines.append("\nPaper trading: fake money, real market prices. No real order was sent.")
        send_email(subject, "\n".join(lines), agent=agent)
    except Exception as e:
        print(f"Paper trade email failed: {e}")
