# Picks bot (sirf paper)

Hamza ka idea (25 Dec 2026): ginti fixed nahi. Roz poore market mein se jo coins "top" sharten poori karein, sirf wahi khareedo. Kisi din 0, kisi din kai.

## Kaise kaam karta hai

- **scanner** (`crypto-picks_scanner`, har ghante):
  - OKX aur Binance ke sab USDT coins dekhta hai jin ka 24h volume 2M$ se zyada ho. Abhi lagbhag 70 coins. Stablecoins nikal diye jate hain.
  - Har coin par TradingView jaisi rating banata hai (`rating.py`: moving averages aur oscillators ka jor).
  - Volume ko normal se milata hai.
  - Meme coins ke liye CoinGecko trending aur top gainers dekhta hai.
  - Natija `data/picks/scan.json` mein likhta hai.
- **trader** (`crypto-picks_trader`, har minute): picks par paper trade karta hai. Is ke paas koi key nahi aur order bhejne ka koi code nahi.
- Rules ek hi jagah hain: `rules.py`. Backtest (`research/picks_backtest.py`) aur live dono yahi use karte hain.

## Rules (default)

Top coin (meme nahi), daily candle par:
- Kab khareede: rating 0.7 ya zyada, volume normal ka 1.5 guna, aur BTC apne 50 din average se upar ho.
- Kitna lagaye: har coin par equity ka 20% tak.
- Kab beche:
  - stop: entry se 2 ATR neeche
  - ya din EMA20 se neeche band ho
  - ya 10 din guzar jayein

Meme coin, 1 ghante ki candle par:
- Kab khareede: sirf hype mein. Yani CoinGecko trending ya top gainers mein ho, 1 ghante ka volume normal ka 3 guna ho, 4 ghante mein 2% upar gaya ho, aur rating 0.5 ya zyada ho.
- Kitna lagaye: 10% har trade, ek waqt mein zyada se zyada 5.
- Kab beche:
  - stop: 1.5 ATR neeche
  - target: 3 ATR upar
  - ya 6 ghante guzar jayein
  - ya din khatam ho (19:00 UTC = raat 12 baje PK). Usi din band.

Baqi:
- Roz 3% nuqsan ho jaye to us din nayi khareed band.
- `data/picks/PAUSE` file bana dein to nayi khareed band.

Settings `/etc/crypto-bot.env` mein `PICKS_*` naam se hain:
- `PICKS_ENABLED`: bot chalu ya band
- `PICKS_LEVERAGE`: 1 = koi leverage nahi. Sirf paper. Is se zyada par liquidation bhi simulate hoti hai.
- `PICKS_RATING_MIN`, `PICKS_BTC_FILTER`, `PICKS_MEME_ENABLED`, waghera

## Backtest (26 Dec 2026)

Data: Binance par aaj list 106 coins ki daily candles (2023 se), aur meme coins ki 1 ghante ki candles (Jul 2024 se). Costs: fee 0.1% + spread/slippage 0.1% har taraf (meme 0.15%).

Ek kami: jo coins mar kar delist ho gaye, wo is data mein nahi hain. Isliye asal natija kuch bura hoga.

| Rule | Sep 2023 - Dec 2024 | Jan 2025 - Dec 2026 |
|---|---|---|
| BTC seedha rakhna | +261% (girao -26%) | -47% (girao -65%) |
| rating 0.5+ aur volume 1.5x | -41% (299 trades) | -80% (396 trades) |
| upar wala + BTC filter | -25% | -5% |
| rating 0.7+ aur volume 1.5x | +32% (42 trades, girao -27%) | +1% (29 trades) |
| **rating 0.7+ + BTC filter (default)** | **+33% (41 trades, girao -26%)** | **+13% (24 trades, girao -13%)** |
| Meme hype (trending ke baghair) | -15% (391 trades, PF 0.76) | -21% (812 trades, PF 0.82) |

Seedhi baat:
- Aam "Strong Buy" (0.5) wale coins khareedna dono periods mein bura nikla.
- Sirf bahut taqatwar coins (0.7+), aur woh bhi tab jab BTC upar ho, dono periods mein profit mein raha.
- Lekin trades bahut kam hain: lagbhag mahine mein 1. Aur ye 6 tareeqon mein se chuna gaya hai, isliye asal mein kam achha ho sakta hai.
- Meme hype wala rule backtest mein nuqsan mein hai. Ye Hamza ke kehne par paper mein chal raha hai. `PICKS_MEME_ENABLED=false` se band ho jata hai.
