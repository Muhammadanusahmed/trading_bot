"""Which coins the Picks bot may look at. Plain data, no imports."""

# Meme / hype coins: allowed in the Picks bot ONLY with hype (trending or a big
# volume surge) and only as short same-day trades (user, 2026-12-25).
# Same list as multi/config.py MEME_BLOCKLIST plus newer names.
MEME = {
    "DOGE", "SHIB", "PEPE", "TRUMP", "MELANIA", "BONK", "WIF", "FLOKI", "BOME", "MEME",
    "NEIRO", "PNUT", "ACT", "TURBO", "BRETT", "POPCAT", "MOG", "PENGU", "FARTCOIN",
    "1000SATS", "PEOPLE", "BABYDOGE", "DOGS", "HMSTR", "NOT", "CAT", "MEW", "SPX",
    "GOAT", "MOODENG", "BANANA", "CHILLGUY", "SUNDOG", "PONKE", "GIGA", "MYRO", "WEN",
    "SATS", "ORDI", "LADYS", "ELON", "BABY", "PUMP", "BOOP", "USELESS", "TOSHI", "DEGEN",
}

# Never trade these: stablecoins, fiat, gold tokens, wrapped copies.
STABLE = {
    "USDT", "USDC", "DAI", "TUSD", "FDUSD", "USDE", "PYUSD", "USDD", "USDP", "BUSD", "USD1",
    "RLUSD", "USDG", "EURC", "EUR", "EURT", "GBP", "AUD", "TRY", "BRL", "XAUT", "PAXG",
    "WBTC", "WETH", "STETH", "WSTETH", "CBBTC", "SUSDE", "USDS", "FRAX", "LUSD", "GUSD",
}


def is_excluded(base):
    b = base.upper()
    if b in STABLE:
        return True
    # leveraged tokens (BTC3L, ETHDOWN ...)
    return b.endswith(("3L", "3S", "5L", "5S")) and len(b) > 3
