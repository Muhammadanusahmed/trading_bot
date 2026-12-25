"""Dashboard wallet + System health readers (read-only) on a temp bot folder."""
import importlib
import json
import sys
import time
from pathlib import Path

DASH = Path(__file__).resolve().parent.parent / "dashboard"


def _load(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_DIR", str(tmp_path))
    monkeypatch.setenv("MULTI_ENABLED", "true")
    monkeypatch.setenv("BACKUP_MARKER_FILE", str(tmp_path / "no_marker"))
    monkeypatch.syspath_prepend(str(DASH))
    for m in ("data_reader", "multi_reader", "system_reader"):
        sys.modules.pop(m, None)
    return importlib.import_module("system_reader")


def test_wallet_and_system(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "multi").mkdir(parents=True)
    (data / "heartbeat").mkdir()
    now = time.time()
    for name in ("data_collector", "multi_analyst"):
        (data / "heartbeat" / f"{name}.json").write_text(json.dumps({"last_run_epoch": now, "status": "ok", "runs": 3}))
    (tmp_path / "trade_state.json").write_text(json.dumps(
        {"in_position": True, "entry_price": 100.0, "quantity": 2.0, "entry_fee_usdt": 0.2}))
    (tmp_path / "decision.json").write_text(json.dumps({"timestamp": now, "price": 110.0, "position": 1}))
    sr = _load(tmp_path, monkeypatch)

    w = sr.wallet()
    coins = {r["coin"]: r for r in w["rows"]}
    assert set(coins) == {"USDT", "BTC"}
    assert abs(coins["BTC"]["amount"] - 2.0) < 1e-9
    # BTC bot 1000 start - 200 - 0.2 fee, plus 1000 multi cash
    assert abs(coins["USDT"]["amount"] - 1799.8) < 1e-6
    assert coins["USDT"]["price"] == 1.0

    s = sr.system()
    names = [a["agent"] for a in s["agents"]]
    assert len(names) == 13 and "data_recorder" in names and "multi_analyst" in names and "learning_agent" in names and "picks_trader" in names
    assert all(a["info"] for a in s["agents"])
    assert {a["agent"]: a["status"] for a in s["agents"]}["multi_analyst"] == "Active"
    assert not any(c["title"].startswith("Ye page sirf") for c in s["checks"])
    json.dumps(s)
