"""
Public market data for the Picks bot (no keys). OKX first, Binance as the
second source (the user does not want to depend on Binance alone), plus
CoinGecko trending / top gainers for meme hype.
Every function returns plain Python data and never raises for one bad coin.
"""

import json
import time
import urllib.request

UA = {"User-Agent": "crypto-bot/1.0"}
TIMEOUT = 20


def http_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT) as r:
        return json.loads(r.read())


def _try(fn, default, tries=3):
    for i in range(tries):
        try:
            return fn()
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (i + 1))
    return default


# ---------- tickers ----------

def okx_tickers(get=http_json):
    """coin -> {price, quote_volume} for OKX USDT spot pairs."""
    d = _try(lambda: get("https://www.okx.com/api/v5/market/tickers?instType=SPOT"), {}) or {}
    out = {}
    for t in d.get("data") or []:
        base, _, quote = t.get("instId", "").partition("-")
        if quote == "USDT":
            try:
                out[base] = {"price": float(t["last"]), "quote_volume": float(t.get("volCcy24h") or 0),
                             "open24": float(t.get("sodUtc0") or t.get("open24h") or 0)}
            except (TypeError, ValueError):
                continue
    return out


def binance_tickers(get=http_json):
    d = _try(lambda: get("https://api.binance.com/api/v3/ticker/24hr"), []) or []
    out = {}
    for t in d:
        s = t.get("symbol", "")
        if s.endswith("USDT"):
            try:
                out[s[:-4]] = {"price": float(t["lastPrice"]), "quote_volume": float(t["quoteVolume"]),
                               "open24": float(t["openPrice"])}
            except (TypeError, ValueError, KeyError):
                continue
    return out


def all_tickers(get=http_json):
    """coin -> {price, quote_volume (largest of the two exchanges), source}.
    Price from OKX when OKX lists the coin, else Binance."""
    okx, bn = okx_tickers(get), binance_tickers(get)
    out = {}
    for coin in set(okx) | set(bn):
        o, b = okx.get(coin), bn.get(coin)
        src = "okx" if o and o["price"] > 0 else "binance"
        px = (o or b)["price"] if src == "okx" else b["price"]
        out[coin] = {"price": px, "source": src,
                     "quote_volume": max((o or {}).get("quote_volume", 0), (b or {}).get("quote_volume", 0)),
                     "okx": bool(o), "binance": bool(b)}
    return out


# ---------- candles ----------
# rows: [open_time_ms, open, high, low, close, base_volume, quote_volume], CLOSED candles only, oldest first

_OKX_BAR = {"1d": "1Dutc", "1h": "1H", "4h": "4H"}
_MS = {"1d": 86_400_000, "1h": 3_600_000, "4h": 14_400_000}


def okx_candles(coin, interval, limit=250, get=http_json):
    d = _try(lambda: get(f"https://www.okx.com/api/v5/market/candles?instId={coin}-USDT&bar={_OKX_BAR[interval]}&limit={min(limit, 300)}"), {}) or {}
    rows = [[int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), float(k[7])]
            for k in d.get("data") or [] if len(k) > 8 and k[8] == "1"]
    return sorted(rows)


def binance_candles(coin, interval, limit=250, get=http_json):
    d = _try(lambda: get(f"https://api.binance.com/api/v3/klines?symbol={coin}USDT&interval={interval}&limit={min(limit + 1, 1000)}"), []) or []
    now = time.time() * 1000
    rows = [[int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), float(k[7])]
            for k in d if int(k[0]) + _MS[interval] <= now]
    return rows


def candles(coin, interval, source="okx", limit=250, get=http_json):
    """Closed candles from the preferred exchange, the other one if that fails."""
    first, second = (okx_candles, binance_candles) if source == "okx" else (binance_candles, okx_candles)
    rows = first(coin, interval, limit, get)
    if len(rows) < min(limit, 60):
        alt = second(coin, interval, limit, get)
        if len(alt) > len(rows):
            return alt, ("binance" if source == "okx" else "okx")
    return rows, source


# ---------- hype lists ----------

def coingecko_trending(get=http_json):
    d = _try(lambda: get("https://api.coingecko.com/api/v3/search/trending"), {}) or {}
    return [c["item"]["symbol"].upper() for c in d.get("coins", []) if c.get("item", {}).get("symbol")]


def coingecko_top_gainers(n=30, get=http_json):
    """Top n by 24h % change among the 250 coins with the most volume."""
    d = _try(lambda: get("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=volume_desc"
                         "&per_page=250&page=1&price_change_percentage=24h"), []) or []
    rows = [(c.get("price_change_percentage_24h") or 0, c["symbol"].upper()) for c in d if c.get("symbol")]
    return [s for _, s in sorted(rows, reverse=True)[:n]]
