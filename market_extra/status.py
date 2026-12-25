"""One small status file per data source: data/market_extra/status/<source>.json.
Each source has one writer, so no two processes write the same file."""
import json
import os
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA_DIR = BASE / "data" / "market_extra"
STATUS_DIR = DATA_DIR / "status"


def _path(source):
    return STATUS_DIR / f"{source.replace('/', '_').replace(' ', '_')}.json"


def read(source):
    try:
        return json.loads(_path(source).read_text())
    except (OSError, ValueError):
        return {}


def _write(source, rec):
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _path(source).with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, default=str))
    os.replace(tmp, _path(source))


def ok(source, group, interval_seconds, **values):
    old = read(source)
    _write(source, {"source": source, "group": group, "state": "ok", "interval_seconds": interval_seconds,
                    "last_ok": time.time(), "last_try": time.time(), "fails": 0,
                    "last_error": old.get("last_error"), "last_error_time": old.get("last_error_time"),
                    "values": values})


def fail(source, group, interval_seconds, error, state="error"):
    """state: 'error' (counts as failing) or 'blocked' / 'needs_key' (known, not retried as an outage)."""
    old = read(source)
    _write(source, {"source": source, "group": group, "state": state, "interval_seconds": interval_seconds,
                    "last_ok": old.get("last_ok"), "last_try": time.time(), "fails": int(old.get("fails") or 0) + 1,
                    "last_error": str(error)[:300], "last_error_time": time.time(), "values": old.get("values", {})})


def all_status():
    out = []
    if STATUS_DIR.exists():
        for p in sorted(STATUS_DIR.glob("*.json")):
            try:
                out.append(json.loads(p.read_text()))
            except (OSError, ValueError):
                pass
    return out


def failing(rec, now=None):
    """True if a source has been broken for more than 2 of its intervals."""
    if rec.get("state") != "error":
        return False
    now = now or time.time()
    last_ok = rec.get("last_ok") or 0
    return int(rec.get("fails") or 0) > 2 and now - last_ok > 2 * float(rec.get("interval_seconds") or 3600)
