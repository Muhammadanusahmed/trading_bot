# Naye data sources: free research (26 Dec 2026)

Ye sirf research hai. Bot ya server mein kuch nahi badla.

## Files

- `fetch.py`: public history download karta hai. Sirf standard library, koi key nahi.
  Chalane ka tareeqa: `python3 research/data_sources/fetch.py`
  Farside ke liye: page ek dafa haath se save karein, phir `--only "" --farside-html FILE`.
- `analyze.py`: pehli jaanch. pandas chahiye.
  Chalane ka tareeqa: `python3 research/data_sources/analyze.py`
- `data/` (git mein nahi jata, ~19 MB):

| File | Kya hai | Kab se |
|---|---|---|
| `binance_{COIN}_1d/4h.csv` | Binance spot candles | listing se (BTC 2017-08) |
| `okx_{COIN}_1d/4h.csv` | OKX spot candles | BTC/ETH 2018-01, SOL 2020-10, XRP 2020-01, BNB 2022-12 |
| `bybit_{COIN}_1d/4h.csv` | Bybit spot candles | 2021-07 se (BNB 2022-03) |
| `coinbase_{COIN}_1d/6h.csv` | Coinbase USD candles (4h hota hi nahi, BNB nahi) | BTC/ETH 2017, SOL 2021, XRP 2023-07 |
| `binance_funding_{COIN}.csv` | Binance futures funding rate, har 8 ghante | 2019-20 se |
| `fear_greed.csv` | Fear & Greed index (alternative.me), roz ka | 2018-02 |
| `farside_btc_etf_flows.csv` | America ke Bitcoin ETF ka roz ka paisa (million $), har fund | 2024-01-11 |

COIN = BTC, ETH, SOL, XRP, BNB.

## Server (India) se kaun si site khulti hai (25 Dec, check kiya)

- OKX, Bybit, Coinbase, Binance, Binance Futures, alternative.me, farside.co.uk: sab khulti hain (200).
- Laptop (Pakistan) se OKX aur Bybit nahi khulti. Isliye in ka data server se liya.
- CryptoPanic API: key ke baghair 403. Website par ab free plan likha hua nahi hai. Sab se sasta plan $50/hafta hai, aur us mein bhi sirf 1 mahine ki history milti hai.

## Natija (seedhi zubaan mein)

1. Binance ki price ghalat nahi hai. OKX, Bybit aur Coinbase ki daily close Binance se 2024 ke baad average sirf 0.01 se 0.05% mukhtalif hai, aur ek bhi din 0.5% se zyada farq nahi aaya. Purane saalon (2017-18) mein Coinbase par kabhi kabhi bara farq tha. Doosre exchange backup ke liye achhe hain, lekin naya "signal" in se nahi milta.
2. ETF flows (Farside): koi pakka faida nahi mila.
   - 2024: "sirf inflow ke baad BTC rakho" ne +58.7% kiya, jab ke seedha BTC rakhne ne +118.7%.
   - 2025 se ab tak: is rule ne -30.1% kiya aur BTC rakhne ne -47.2%. Lekin ye sirf isliye kam gira ke aadha waqt bahar tha, signal ki wajah se nahi.
   - Inflow aur outflow wale dinon ke baad BTC ki chaal mein koi seedha pattern nahi.
3. Fear & Greed: koi pakka faida nahi mila.
   - "Extreme fear par khareedo" dono periods mein buy & hold se bahut peeche raha.
   - Extreme fear ke baad 7 din ka return 2018-22 mein +1.75% tha, lekin 2023 ke baad -1.01%. Matlab ulta ho gaya.

Khulasa: in free sources se akele koi asaan "khareedo/becho" signal nahi nikla. Inka sahi istemal ye hai:
- backup price ke liye (Binance band ho to)
- risk filter ke liye (jaise bahut khatarnak din par nayi trade na lena)
Agla qadam: funding rate aur Binance futures metrics (open interest, long/short) ko isi tarah test karna, aur in ko 4h/day strategy ke filter ki tarha jaanchna, akele signal ki tarha nahi.

Testing ka tareeqa: signal sirf us data se jo trade se pehle maloom tha (ETF flow 2 din der se, F&G 1 din der se). 0.1% fee har taraf. Do alag periods, aur idea dono mein chalna chahiye.

## Picks bot: tayyari (sirf jaanch, kuch bana nahi, 26 Dec)

Server (India) se ye free cheezen kaam karti hain (25 Dec, check kiya):
- OKX spot: 506 USDT pairs ke 24 ghante ke tickers ek call mein, aur 15m/4h/1d candles. Ye Binance ki jagah ya saath mein price source ban sakta hai. Laptop se OKX nahi khulta, server se khulta hai.
- Coinbase products/candles: khulta hai (USD pairs, BNB nahi).
- CoinGecko `/coins/markets` (top 100, 24h/7d badlao) aur `/search/trending`: key ke baghair 200.

TradingView jaisi "Technical rating" hum khud bana sakte hain (TradingView ka tareeqa unki help mein likha hai):
- Moving averages: SMA/EMA 10, 20, 30, 50, 100, 200, VWMA 20, HMA 9, Ichimoku base line. Price upar ho to +1, neeche ho to -1.
- Oscillators: RSI 14, Stoch 14/3/3, CCI 20, ADX 14, Awesome Osc, Momentum 10, MACD 12/26, Stoch RSI, Williams %R, Bull Bear Power, Ultimate Osc. Har ek +1/0/-1.
- Rating = dono groups ka average. > 0.5 = Strong Buy, 0.1..0.5 = Buy, -0.1..0.1 = Neutral, aur isi tarah Sell / Strong Sell.
- Ye sab candles se nikalta hai. TradingView ka page parhne ki zaroorat nahi.

`fetch_metrics.py` aur `filter_study.py` (futures data se filter) likhe gaye, magar Hamza ke kehne par (25 Dec) chalaye nahi gaye.
