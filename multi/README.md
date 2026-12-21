# Multi-coin bot (day + weekly) - guide (Roman Urdu)

Yeh BTC bot ke saath ek **alag** system hai. Purana BTC bot aur dashboard waise hi chalte rahenge.
Isi tarah ke 4 hisse hain (BTC bot ki tarah), sab `multi/` folder mein:

| File | Kaam |
|---|---|
| `multi/research.py` | 30 coins ki history, risk, fees/spread, backtest, ranking, aur coin selection. Haath se chalana hai. |
| `multi/collector.py` | Har 5 min sab 30 coins ki price/spread aur jis news mein coin ka naam ho wo record karta hai |
| `multi/anomaly.py` | Achanak girawat, pump, aur khatarnak news (poore lafz) par flag |
| `multi/decision.py` | Chune hue coins par entry signal (sirf band candles par) |
| `multi/execution.py` | Paper trading (default), stop-loss, target, time limit, risk limits |
| `multi/strategies.py` | Dono strategies ke rules - backtest aur live **ek hi** file use karte hain |
| `multi/config.py` | Saari settings aur 30 coins ki list (meme coins band) |

## Kaunse coins
30 bade, purane, asli network wale coins (BTC, ETH, BNB, SOL, XRP, ADA, TRX, AVAX, LINK, DOT, TON, LTC, BCH, NEAR, UNI,
ATOM, XLM, ETC, APT, FIL, ARB, OP, SUI, ICP, HBAR, INJ, AAVE, POL, ALGO, VET).
**Meme / hype coins (DOGE, SHIB, PEPE, TRUMP, BONK, WIF, FLOKI ...) bilkul band hain** - `MEME_BLOCKLIST` mein hain, koi galti se add bhi kare to research unhe hata deti hai.
Research phir yeh bhi check karti hai: coin kam se kam ~1.5 saal se Binance par ho, volume kafi ho, spread tight ho.

## Coin kaise chune jate hain
1. Safety filter (upar wala).
2. Har strategy ke liye ek hi parameter set chuna jata hai, sab coins par mila kar, sirf purane data (2024-07 se pehle) par.
3. Har coin ka backtest do hisson mein: purana data, aur naya data (2024-07 ke baad) jo parameters chunte waqt dekha hi nahi gaya. Fees + spread + slippage shamil.
4. **Pass** sirf tab: dono hisson mein munafa, kafi trades, profit factor >= 1.15, drawdown -20% se kam.
5. Pass hone walon ka score: munafa 35%, munafe ka chance (win rate, profit factor) 20%, risk (drawdown, volatility) 25%, fees/liquidity 20%.
6. Score ke hisaab se har style mein zyada se zyada 7 coins, lekin aise do coin nahi jo bilkul ek jaise chalte hon (correlation > 0.85). Agar kam coins pass hon to kam hi chalenge. **Agar koi bhi pass na ho to wo style band rahegi** - zabardasti koi coin nahi dala jata.

## Do strategies, alag paisa
- **Day (15 min candles):** breakout + uptrend + volume. Stop-loss 1-1.5 ATR neeche, target ATR se upar, zyada se zyada 4 ghante, aur Pakistan raat 12 baje (19:00 UTC) se pehle hamesha bahar. Aakhri 1 ghante mein nayi trade nahi.
- **Weekly (daily candles):** 10/20 din ka breakout + uptrend. Stop-loss ATR se, target ATR se, munafa barhe to trailing stop upar chalta hai, 14 din baad zaroor bahar.
- Alag bucket: `MULTI_DAY_CAPITAL_USDT` aur `MULTI_SWING_CAPITAL_USDT` (paper mein 500 + 500), alag state files.

## Risk limits
- Har trade par sirf bucket ka 0.5% (day) / 1% (weekly) risk - position size stop ki doori se nikalta hai
- Ek coin bucket ke 25% se bada nahi; ek coin ek waqt mein sirf ek bucket mein
- Day mein max 3, weekly mein max 4 positions; sab mila kar total paise ka 80% se zyada nahi lagta
- Roz ka loss limit (day 2%, weekly 3%) - us din nayi trade band
- `data/multi/PAUSE` file bana dein to nayi trades band (bechna chalta rehta hai)
- News/price shock se bahar nikle to **naye signal candle tak dobara nahi kharidta**

---

## Aap ko kya chalana hai (laptop par, bot folder mein)

```
cd /run/media/muhammad-anus-ahmed/18564E89564E6798/projects/oracle_server_project/crypto_trading_bot/HamzaAnusTradingBot
python3 -m venv .venv            # sirf pehli baar (agar .venv pehle se hai to skip)
source .venv/bin/activate
pip install -r requirements.txt pytest
```

**1. Tests (internet nahi chahiye):**
```
python -m pytest tests -q
```
Sab `passed` aana chahiye.

**2. Research + backtest (pehli baar 30 coins ki history download hogi, 15-40 min lag sakte hain, ~0.5 GB):**
```
python -m multi.research
cat data/multi/research/REPORT.md
```
Result `data/multi/selection.json` mein. Mujhe `REPORT.md` aur `coin_report.csv` bhej dein to main numbers samjha dunga.

**3. Git (laptop):**
```
git status
git add news_filter.py anomaly_detector.py decision_agent.py execution_engine.py multi tests deploy/setup_server.sh deploy/crypto-bot.env.example CLAUDE.md
git commit -m "Multi-coin day + weekly system, news whole-word filter fix"
git push
```

**4. Server update (paper trading):**
```
ssh -i ~/.ssh/oracle_new ubuntu@79.76.100.232
cd ~/trading_bot
GIT_SSH_COMMAND="ssh -i ~/.ssh/trading_bot_deploy" git pull
sudo rsync -a --exclude .git ~/trading_bot/ /opt/crypto-trend-bot/
cd /opt/crypto-trend-bot
sudo sed -i 's/\r$//' deploy/setup_server.sh
sudo bash deploy/setup_server.sh
```
Is se BTC bot ka news fix chalu ho jayega. Multi-coin abhi **band** rahega.

**5. selection.json server par bhejna (laptop se, naye terminal mein):**
```
scp -i ~/.ssh/oracle_new data/multi/selection.json ubuntu@79.76.100.232:/tmp/
```
Server par:
```
sudo mkdir -p /opt/crypto-trend-bot/data/multi
sudo cp /tmp/selection.json /opt/crypto-trend-bot/data/multi/
sudo chown -R bot:bot /opt/crypto-trend-bot/data/multi
sudo nano /etc/crypto-bot.env      # MULTI_ENABLED=true kar dein
sudo bash /opt/crypto-trend-bot/deploy/setup_server.sh
journalctl -u crypto-multi_execution -f
```
(Research server par bhi chal sakti hai: `cd /opt/crypto-trend-bot && sudo -u bot .venv/bin/python -m multi.research` - lekin free server ki RAM kam hai, laptop behtar hai.)

**Band karna:** `/etc/crypto-bot.env` mein `MULTI_ENABLED=false`, phir `sudo bash deploy/setup_server.sh`.
**Sirf nayi trades rokna:** `sudo -u bot touch /opt/crypto-trend-bot/data/multi/PAUSE` (wapas: `sudo rm` usi file ka).

## Data files (server par `data/multi/`)
`selection.json`, `decisions.json`, `anomaly_flags.json`, `state_day.json`, `state_swing.json`,
`trade_log.jsonl`, `decision_history.jsonl`, `anomaly_log.jsonl`, `price_history.csv`, `coin_news.jsonl`,
`research/` (REPORT.md, coin_report.csv, param_search.csv, correlation.csv). Dashboard baad mein inhi ko parhega.

## Zaroori baat
Real paise se pehle: kam se kam 2-4 hafte paper trading, phir testnet. `MULTI_DRY_RUN` aur `MULTI_USE_TESTNET`
BTC bot ke `DRY_RUN` se alag hain. Live se pehle purana BTC bot band karna hoga (dono BTC na kharidein).
Backtest munafa ki guarantee nahi - sirf yeh batata hai ke purane data par rule ne kya kiya.

## Market analyst, strategy selector, risk manager, paper lab (2026-12-20)

`crypto-multi_analyst` runs once per new daily candle (just after 00:00 UTC = 5 AM Pakistan):

1. **Market analyst** (`multi/analyst.py`): daily candles, funding and long/short ratio for all 30 coins,
   coin trend (up / down / sideways), robust score, market risk-on/off. Writes `data/multi/market_view.json`.
2. **Strategy selector** (`multi/selector.py`): no new altcoin buys while BTC is below its 50-day average;
   swing/day only buy coins whose trend is "up"; a strategy that keeps losing in a market regime in the
   paper lab (8+ weeks) is paused in that regime. `multi/decision.py` obeys it (`MULTI_USE_SELECTOR=false` turns it off).
3. **Risk manager** (`multi/risk_manager.py`): smart_mix plan = 70% BTC trend + max 30% alts (5 coins, max 10% each),
   alts only when risk-on; PAUSE file or a market anomaly flag stops new buys.
4. **Paper lab** (`multi/lab.py`): 5 strategies with 1000 pretend USDT each, rebalanced every Sunday close.
   See how they are doing: `python -m multi.lab`

Run one analysis by hand: `python -m multi.analyst --once`
