"""
Picks bot - scanner (service crypto-picks_scanner). Runs every
PICKS_SCAN_INTERVAL_SECONDS (1 hour), a couple of minutes after the hour.

1. Tickers from OKX + Binance -> every USDT coin with enough 24h volume
   (stablecoins / leveraged tokens left out).
2. Daily candles for each (OKX first, Binance if OKX lacks the coin) ->
   TradingView-style rating, volume vs normal, ATR, EMA20 on the last CLOSED day.
   "Top coin" picks = picks.rules.is_trend_pick. No fixed number: 0 to many.
3. Meme coins: CoinGecko trending + top gainers = the hype list; 1h candles
   for memes in the universe -> picks.rules.is_meme_pick.
4. Writes data/picks/scan.json (read by picks/trader.py and the dashboard)
   and one summary line per scan to data/picks/scan_log.jsonl.
It decides what is strong; it never trades.
"""

import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from agent_status import append_jsonl, heartbeat  # noqa: E402
from picks import config as C  # noqa: E402
from picks import market  # noqa: E402
from picks.rating import label  # noqa: E402
from picks.rules import daily_features, hourly_features, is_meme_pick, is_trend_pick, to_frame  # noqa: E402
from picks.universe import MEME, is_excluded  # noqa: E402


def _r(v, d=6):
    try:
        return None if v != v else round(float(v), d)
    except (TypeError, ValueError):
        return None


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


def held_coins():
    try:
        return set(json.loads(C.STATE_FILE.read_text()).get("positions", {}))
    except (OSError, ValueError):
        return set()


def scan(get=market.http_json, now=None, pause=0.12):
    now = now or time.time()
    tickers = market.all_tickers(get)
    held = held_coins()
    universe = {c: t for c, t in tickers.items()
                if not is_excluded(c) and (t["quote_volume"] >= C.MIN_QUOTE_VOLUME or c in held)}
    trending = market.coingecko_trending(get)
    gainers = market.coingecko_top_gainers(get=get)
    hype = set(trending) | set(gainers)

    daily, trend_picks, strong_buy, errors = {}, [], [], []
    for coin, t in sorted(universe.items()):
        rows, src = market.candles(coin, "1d", "okx" if t["okx"] else "binance", 250, get)
        time.sleep(pause)
        if len(rows) < 30:
            errors.append(f"{coin}: only {len(rows)} daily candles")
            continue
        feat = daily_features(to_frame(rows))
        last = feat.iloc[-1]
        sma50 = feat.close.rolling(50).mean().iloc[-1]
        daily[coin] = {"sma50": _r(sma50),"day": datetime.fromtimestamp(rows[-1][0] / 1000, timezone.utc).strftime("%Y-%m-%d"),
                       "close": _r(last.close), "ema20": _r(last.ema20), "atr": _r(last.atr),
                       "rating": _r(last.rating, 3), "vol_x": _r(last.vol_x, 2),
                       "quote_volume": _r(last.quote_volume, 0), "meme": coin in MEME, "source": src,
                       "price": t["price"]}
        if coin not in MEME and is_trend_pick(last):
            trend_picks.append({"coin": coin, **daily[coin], "label": label(last.rating)})
        elif coin not in MEME and (last.rating or 0) > 0.5 and last.quote_volume >= C.MIN_QUOTE_VOLUME:
            strong_buy.append({"coin": coin, **daily[coin], "label": label(last.rating)})
    trend_picks.sort(key=lambda p: (p["rating"] or 0, p["vol_x"] or 0), reverse=True)
    strong_buy.sort(key=lambda p: p["rating"] or 0, reverse=True)

    meme_picks, meme_watch = [], []
    if C.MEME_ENABLED:
        for coin in sorted(c for c in universe if c in MEME):
            rows, src = market.candles(coin, "1h", "okx" if universe[coin]["okx"] else "binance", 100, get)
            time.sleep(pause)
            if len(rows) < 40:
                continue
            last = hourly_features(to_frame(rows)).iloc[-1]
            in_hype = coin in hype
            info = {"coin": coin, "hour": datetime.fromtimestamp(rows[-1][0] / 1000, timezone.utc).strftime("%Y-%m-%d %H:00"),
                    "close": _r(last.close), "atr": _r(last.atr), "rating": _r(last.rating, 3),
                    "vol_x": _r(last.vol_x, 2), "rise4": _r(last.rise4, 2), "in_hype_list": in_hype,
                    "source": src, "price": universe[coin]["price"]}
            meme_watch.append(info)
            if is_meme_pick(last, hype=in_hype or not C.MEME_NEED_HYPE_LIST):
                meme_picks.append({**info, "label": label(last.rating)})

    btc = daily.get("BTC")
    out = {
        "timestamp": now, "time": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "universe_size": len(universe), "checked": len(daily),
        "trend_picks": trend_picks, "strong_buy_watch": strong_buy, "meme_picks": meme_picks, "meme_watch": meme_watch,
        "trending": trending, "top_gainers": gainers,
        "btc_above_50d": (btc["close"] > btc["sma50"]) if btc and btc.get("sma50") else None,
        "daily": daily, "errors": errors[:30],
        "rules": {"rating_min": C.RATING_MIN, "volume_x": C.VOLUME_X, "min_quote_volume": C.MIN_QUOTE_VOLUME,
                  "meme_volume_x": C.MEME_VOLUME_X, "meme_rise_4h": C.MEME_MIN_RISE_4H},
    }
    return out


def run_once(get=market.http_json, now=None, pause=0.12):
    out = scan(get, now, pause)
    write_json(C.SCAN_FILE, out)
    append_jsonl(C.SCAN_LOG, {"timestamp": out["time"], "universe": out["universe_size"], "checked": out["checked"],
                              "trend_picks": [p["coin"] for p in out["trend_picks"]],
                              "meme_picks": [p["coin"] for p in out["meme_picks"]],
                              "trending": out["trending"][:15]})
    return out


def main():
    print(f"Picks scanner (paper). Every {C.SCAN_INTERVAL_SECONDS}s. Enabled: {C.ENABLED}")
    while True:
        if not C.ENABLED:
            heartbeat("picks_scanner", note="PICKS_ENABLED=false - idle")
            time.sleep(300)
            continue
        try:
            out = run_once()
            note = f"{out['checked']} coins checked: {len(out['trend_picks'])} top picks, {len(out['meme_picks'])} meme picks"
            print(f"[{out['time']}] {note}: {[p['coin'] for p in out['trend_picks']]} {[p['coin'] for p in out['meme_picks']]}")
            heartbeat("picks_scanner", note=note)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            heartbeat("picks_scanner", "error", e)
        # next run ~2 minutes after the next full hour (candles have closed by then)
        wait = C.SCAN_INTERVAL_SECONDS - (time.time() % C.SCAN_INTERVAL_SECONDS) + 120
        time.sleep(min(max(wait, 60), C.SCAN_INTERVAL_SECONDS + 120))


if __name__ == "__main__":
    main()
