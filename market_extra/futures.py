"""Futures data from three exchanges (free public APIs, no key), like CoinGlass.

Per coin and exchange: funding rate (per period, usually 8h), open interest in USD,
long/short ratio of all accounts, top traders' long/short (Binance, OKX), taker buy/sell
volume of the last hour (Binance, OKX). Then a cross-exchange total: OI summed,
funding weighted by OI.

A failing exchange gives None values; the others still count. Nothing here trades.
"""
import json
import time
import urllib.request

BINANCE = "https://fapi.binance.com"
OKX = "https://www.okx.com"
BYBIT = "https://api.bybit.com"
EXCHANGES = ("binance", "okx", "bybit")


def http_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "crypto-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _try(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


def binance(coin, get=http_json):
    s = f"{coin}USDT"
    prem = get(f"{BINANCE}/fapi/v1/premiumIndex?symbol={s}")       # raises if the coin has no perp: whole exchange None
    mark = _f(prem.get("markPrice"))
    out = {"funding": _f(prem.get("lastFundingRate")), "mark": mark}
    oi = _try(get, f"{BINANCE}/fapi/v1/openInterest?symbol={s}")
    out["oi_usd"] = _f(oi.get("openInterest")) * mark if oi and mark and _f(oi.get("openInterest")) is not None else None
    ls = _try(get, f"{BINANCE}/futures/data/globalLongShortAccountRatio?symbol={s}&period=1h&limit=1")
    out["long_short"] = _f(ls[-1].get("longShortRatio")) if ls else None
    top = _try(get, f"{BINANCE}/futures/data/topLongShortPositionRatio?symbol={s}&period=1h&limit=1")
    out["top_long_short"] = _f(top[-1].get("longShortRatio")) if top else None
    tk = _try(get, f"{BINANCE}/futures/data/takerlongshortRatio?symbol={s}&period=1h&limit=1")
    if tk and mark:
        out["taker_buy_usd"] = (_f(tk[-1].get("buyVol")) or 0) * mark
        out["taker_sell_usd"] = (_f(tk[-1].get("sellVol")) or 0) * mark
    return out


def okx(coin, get=http_json):
    inst = f"{coin}-USDT-SWAP"
    fr = get(f"{OKX}/api/v5/public/funding-rate?instId={inst}")["data"]
    if not fr:
        raise ValueError("no swap")
    out = {"funding": _f(fr[0].get("fundingRate"))}
    oi = _try(get, f"{OKX}/api/v5/public/open-interest?instType=SWAP&instId={inst}")
    out["oi_usd"] = _f(oi["data"][0].get("oiUsd")) if oi and oi.get("data") else None
    ls = _try(get, f"{OKX}/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy={coin}&period=1H")
    out["long_short"] = _f(ls["data"][0][1]) if ls and ls.get("data") else None
    top = _try(get, f"{OKX}/api/v5/rubik/stat/contracts/long-short-account-ratio-contract-top-trader?instId={inst}&period=1H")
    out["top_long_short"] = _f(top["data"][0][1]) if top and top.get("data") else None
    tk = _try(get, f"{OKX}/api/v5/rubik/stat/taker-volume?ccy={coin}&instType=CONTRACTS&period=1H")
    if tk and tk.get("data"):
        # [ts, sellVol, buyVol] in USD for CONTRACTS; data[0] is the current (forming) hour
        row = tk["data"][1] if len(tk["data"]) > 1 else tk["data"][0]
        out["taker_sell_usd"], out["taker_buy_usd"] = _f(row[1]), _f(row[2])
    return out


def bybit(coin, get=http_json):
    s = f"{coin}USDT"
    t = get(f"{BYBIT}/v5/market/tickers?category=linear&symbol={s}")["result"]["list"]
    if not t:
        raise ValueError("no perp")
    t = t[0]
    out = {"funding": _f(t.get("fundingRate")), "oi_usd": _f(t.get("openInterestValue")), "mark": _f(t.get("markPrice"))}
    ls = _try(get, f"{BYBIT}/v5/market/account-ratio?category=linear&symbol={s}&period=1h&limit=1")
    if ls and ls.get("result", {}).get("list"):
        r = ls["result"]["list"][0]
        buy, sell = _f(r.get("buyRatio")), _f(r.get("sellRatio"))
        out["long_short"] = buy / sell if buy is not None and sell else None
    return out


FETCHERS = {"binance": binance, "okx": okx, "bybit": bybit}


def aggregate(per_exchange):
    """Total OI and OI-weighted funding over the exchanges that answered."""
    oi = [(v["oi_usd"], v.get("funding")) for v in per_exchange.values() if v and v.get("oi_usd")]
    total = sum(o for o, _ in oi)
    wf = [(o, f) for o, f in oi if f is not None]
    weight = sum(o for o, _ in wf)
    ls = [v["long_short"] for v in per_exchange.values() if v and v.get("long_short")]
    buy = sum(v.get("taker_buy_usd") or 0 for v in per_exchange.values() if v)
    sell = sum(v.get("taker_sell_usd") or 0 for v in per_exchange.values() if v)
    return {"oi_usd": total or None,
            "funding_oi_weighted": sum(o * f for o, f in wf) / weight if weight else None,
            "long_short_avg": sum(ls) / len(ls) if ls else None,
            "taker_buy_usd": buy or None, "taker_sell_usd": sell or None,
            "exchanges": sorted(k for k, v in per_exchange.items() if v)}


def snapshot(coins, get=http_json, pause=0.05):
    """{coin: {"binance": {...}|None, "okx": ..., "bybit": ..., "all": {...}}}, plus per-exchange counts."""
    out, worked = {}, {e: 0 for e in EXCHANGES}
    errors = {e: None for e in EXCHANGES}
    for coin in coins:
        row = {}
        for ex, fn in FETCHERS.items():
            try:
                row[ex] = fn(coin, get)
                worked[ex] += 1
            except Exception as e:
                row[ex] = None
                errors[ex] = f"{coin}: {e}"
            time.sleep(pause)
        row["all"] = aggregate({e: row[e] for e in EXCHANGES})
        out[coin] = row
    return out, worked, errors
