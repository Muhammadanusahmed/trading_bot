"""
Strategy selector: which strategy may open NEW trades on which coin, right now.

The choice is made from TODAY's market and coin condition, never from a coin's
own old backtest (fitting strategies per coin to its history mostly fits noise;
see CLAUDE.md "Key decisions"). Two parts:

1. Rules (tested 2026-12-20 on 2020-2026 data):
   - market risk-off (BTC below its 50-day average): no new altcoin buys at all;
     btc_trend holds USDT. Gating alts this way improved return and drawdown
     in both 2020-22 and 2023-26.
   - per coin: trend strategies only buy a coin whose own regime is "up"
     (rotation: above its 50-day average).
2. Evidence from the paper lab: a strategy whose weekly results in the current
   market regime are negative AND worse than holding BTC, over at least
   MIN_WEEKS_FOR_EVIDENCE weeks, is paused in that regime until that changes.
"""

from multi import config

# strategy -> (needs market risk_on, coin regimes allowed for a new buy)
RULES = {
    "swing_breakout": (True, {"up"}),
    "day_breakout": (True, {"up"}),
    "btc_trend": (True, None),            # BTC itself: buy only when risk on
    "robust_rotation": (False, None),     # coin filter: above 50-day avg (factors.top_coins)
    "momentum": (False, None),            # comparison only, no filter (as backtested)
    "smart_mix": (True, None),            # alts part gated by risk_on inside risk_manager
}


def evidence_pause(strategy, regime_key, lab_weeks):
    """True if the lab shows this strategy losing in this market regime.
    lab_weeks: list of {"regime": "risk_on"/"risk_off", "returns": {strategy: r, "btc_hold": r}}."""
    rows = [w for w in lab_weeks if w.get("regime") == regime_key and strategy in (w.get("returns") or {})]
    if len(rows) < config.MIN_WEEKS_FOR_EVIDENCE:
        return False
    mine = sum(w["returns"][strategy] for w in rows) / len(rows)
    btc = sum(w["returns"].get("btc_hold", 0) for w in rows) / len(rows)
    return mine < 0 and mine < btc


def entry_allowed(strategy, market, coin_regime=None, lab_weeks=()):
    """(allowed, reason). market: market_view["market"]."""
    needs_risk_on, regimes = RULES.get(strategy, (True, {"up"}))
    regime_key = "risk_on" if market.get("risk_on") else "risk_off"
    if needs_risk_on and not market.get("risk_on"):
        return False, f"market risk-off: BTC {market.get('btc_vs_sma50_pct')}% vs its 50-day average"
    if regimes is not None and coin_regime not in regimes:
        return False, f"coin trend is '{coin_regime}', {strategy} only buys in {sorted(regimes)}"
    if evidence_pause(strategy, regime_key, list(lab_weeks)):
        return False, f"paper lab: {strategy} has lost money in {regime_key} weeks (paused there)"
    return True, None
