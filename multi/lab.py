"""
Paper lab: several strategies side by side, each with its own pretend money
(MULTI_LAB_CAPITAL_USDT, default 1000 USDT). Nothing here places orders.

Called by multi/analyst.py after each new daily candle:
- every day: value each portfolio at the latest closes, save equity history
- on the first run after a week's Sunday candle closes: rebalance to the
  strategy's target weights (cost MULTI_LAB_COST_PERCENT per side on what changes)

Portfolios
  btc_hold         benchmark: 100% BTC, never sells
  btc_trend        100% BTC while above its 50-day average, else USDT (checked Sundays)
  btc_trend_daily  same rule checked every day (backtest: +1,413% vs +899% weekly since 2020-07,
                   but worse in 2020-22 and max drop -58% vs -39%; mixed, so it is tested on paper)
  robust_rotation  5 best robust-score alts above their 50-day average, equal weights
  momentum         5 alts that beat BTC most over 3 weeks (comparison: failed 2023-26)
  smart_mix        risk_manager.plan(): 70% btc_trend + 30% alts only when risk-on

Files (data/multi/lab/): state.json, equity.jsonl (daily), weeks.jsonl (weekly
returns tagged with the market regime; the selector reads this as evidence).

Report: python -m multi.lab
"""

import json

from agent_status import append_jsonl
from multi import config, factors, risk_manager

PORTFOLIOS = ("btc_hold", "btc_trend", "btc_trend_daily", "robust_rotation", "momentum", "smart_mix")
DAILY = {"btc_trend_daily"}   # re-checked every day instead of every Sunday


def _paths():
    d = config.LAB_DIR
    return d / "state.json", d / "equity.jsonl", d / "weeks.jsonl"


def load_state():
    p, _, _ = _paths()
    if p.exists():
        st = json.loads(p.read_text())
        for n in PORTFOLIOS:   # a portfolio added later starts with fresh pretend money
            st["portfolios"].setdefault(n, {"cash": config.LAB_CAPITAL_USDT, "qty": {}, "peak": config.LAB_CAPITAL_USDT, "week_start_equity": None})
        return st
    return {"portfolios": {n: {"cash": config.LAB_CAPITAL_USDT, "qty": {}, "peak": config.LAB_CAPITAL_USDT,
                               "week_start_equity": None} for n in PORTFOLIOS},
            "last_day": None, "last_rebalance_week": None, "week_regime": None, "last_prices": {}}


def save_state(st):
    p, _, _ = _paths()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=2))
    tmp.replace(p)


def load_weeks():
    _, _, w = _paths()
    if not w.exists():
        return []
    out = []
    for line in w.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def equity(pf, prices):
    return pf["cash"] + sum(q * prices.get(s, 0) for s, q in pf["qty"].items())


def targets(name, view, lab_weeks):
    m, sc, mk = view["coins"], view["scores"], view["market"]
    if name == "btc_hold":
        return {"BTC/USDT": 1.0}
    if name in ("btc_trend", "btc_trend_daily"):
        return {"BTC/USDT": 1.0} if mk.get("risk_on") else {}
    if name == "robust_rotation":
        return {s: 1 / config.ALT_COUNT for s in factors.top_coins(m, sc, config.ALT_COUNT, need_trend=True)}
    if name == "momentum":
        ms = view.get("momentum_scores") or {}
        return {s: 1 / config.ALT_COUNT for s in factors.top_coins(m, ms, config.ALT_COUNT, need_trend=False)}
    if name == "smart_mix":
        return risk_manager.plan(view, lab_weeks)[0]
    return {}


def rebalance(pf, target, prices):
    eq = equity(pf, prices)
    cost = config.LAB_COST_PERCENT / 100
    want = {s: eq * w for s, w in target.items() if prices.get(s)}
    have = {s: q * prices[s] for s, q in pf["qty"].items() if prices.get(s)}
    turnover = sum(abs(want.get(s, 0) - have.get(s, 0)) for s in set(want) | set(have))
    eq_after = eq - turnover * cost
    scale = eq_after / eq if eq > 0 else 0
    pf["qty"] = {s: v * scale / prices[s] for s, v in want.items()}
    pf["cash"] = eq_after - sum(v * scale for v in want.values())
    return turnover * cost


def update(view, halted=False):
    """Run once per new daily candle. Returns a short summary dict."""
    st = load_state()
    day = view["as_of"]
    if st["last_day"] == day:
        return None
    prices = dict(st.get("last_prices") or {})
    prices.update({s: c["close"] for s, c in view["coins"].items() if c.get("close")})
    _, eq_path, wk_path = _paths()
    weeks = load_weeks()
    is_sunday = view.get("as_of_weekday") == 6
    week_id = view.get("as_of_week")
    summary = {"date": day, "rebalanced": False, "equity": {}}
    if is_sunday and st["last_rebalance_week"] != week_id:
        # close the finished week: returns tagged with the regime it started in
        if st["last_rebalance_week"] is not None:
            rets = {}
            for n, pf in st["portfolios"].items():
                start = pf.get("week_start_equity")
                if start:
                    rets[n] = round(equity(pf, prices) / start - 1, 6)
            append_jsonl(wk_path, {"week_end": day, "regime": st.get("week_regime"), "returns": rets})
            weeks = load_weeks()
        if not halted:
            for n, pf in st["portfolios"].items():
                rebalance(pf, targets(n, view, weeks), prices)
            summary["rebalanced"] = True
        for pf in st["portfolios"].values():
            pf["week_start_equity"] = equity(pf, prices)
        st["last_rebalance_week"] = week_id
        st["week_regime"] = "risk_on" if view["market"].get("risk_on") else "risk_off"
    if not halted and not summary["rebalanced"]:
        for n in DAILY:
            rebalance(st["portfolios"][n], targets(n, view, weeks), prices)
    for n, pf in st["portfolios"].items():
        e = equity(pf, prices)
        pf["peak"] = max(pf.get("peak") or e, e)
        summary["equity"][n] = round(e, 2)
    append_jsonl(eq_path, {"date": day, "regime": "risk_on" if view["market"].get("risk_on") else "risk_off",
                           "equity": summary["equity"],
                           "holdings": {n: sorted(pf["qty"]) for n, pf in st["portfolios"].items()}})
    st["last_day"], st["last_prices"] = day, prices
    save_state(st)
    return summary


def report():
    st = load_state()
    prices = st.get("last_prices") or {}
    start = config.LAB_CAPITAL_USDT
    print(f"Paper lab, last day {st.get('last_day')}, start {start:.0f} USDT each")
    for n, pf in st["portfolios"].items():
        e = equity(pf, prices)
        dd = (e / pf["peak"] - 1) * 100 if pf.get("peak") else 0
        print(f"  {n:16s} {e:9.2f} USDT  {100 * (e / start - 1):+7.2f}%  from peak {dd:+6.2f}%  holds: {', '.join(sorted(pf['qty'])) or 'USDT'}")
    weeks = load_weeks()
    print(f"  weeks recorded: {len(weeks)} (selector needs {config.MIN_WEEKS_FOR_EVIDENCE} in a regime before it pauses a strategy)")


if __name__ == "__main__":
    report()
