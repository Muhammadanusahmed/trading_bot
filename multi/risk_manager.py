"""
Risk manager: how much money each part of the plan gets, and when to stop buying.

Plan (backtested 2026-12-20, weekly, 0.15% cost per side, 74 coins incl. dead ones):
  70% BTC trend (BTC only while above its 50-day average, else USDT)
  30% altcoins: the 5 best by the robust score, each above its own 50-day
      average, equal weights, and ONLY while the market is risk-on.
  2020-07..2026-12: +1,336%, worst drop -42% (BTC hold: +424%, -75%).
Per-trade sizing, max open positions, the daily loss limit and the PAUSE kill
switch for the live/paper swing and day buckets stay in multi/execution.py.
"""

from multi import config, factors, selector


def halts(market_flag=None):
    """Reasons that stop NEW buys everywhere (exits still run)."""
    out = []
    if config.PAUSE_FILE.exists():
        out.append("PAUSE file present (kill switch)")
    if market_flag:
        out.append(f"market caution: {market_flag.get('reason')}")
    return out


def plan(view, lab_weeks=()):
    """Target weights {symbol: fraction of capital} for the smart_mix strategy, plus notes."""
    market, measures, scores = view["market"], view["coins"], view["scores"]
    notes, w = [], {}
    btc_ok, why = selector.entry_allowed("btc_trend", market, lab_weeks=lab_weeks)
    if btc_ok:
        w["BTC/USDT"] = config.BTC_SLEEVE
    else:
        notes.append(f"BTC part in USDT: {why}")
    alt_ok, why = selector.entry_allowed("smart_mix", market, lab_weeks=lab_weeks)
    if alt_ok:
        picks = factors.top_coins(measures, scores, config.ALT_COUNT, need_trend=True)
        each = min(config.ALT_SLEEVE / config.ALT_COUNT, config.MAX_COIN_PERCENT / 100)
        for s in picks:
            w[s] = each
        if len(picks) < config.ALT_COUNT:
            notes.append(f"only {len(picks)} coin(s) above their 50-day average; rest of the alt part in USDT")
    else:
        notes.append(f"alt part in USDT: {why}")
    return {s: round(v, 4) for s, v in w.items()}, notes
