# Crypto Trend Bot — Project Log

This file is the running memory of this project. Any AI (or human) picking
this up should read this whole file first, and append a dated entry after
any meaningful change (new file, new strategy, config/architecture decision,
backtest result). Do not delete past entries — this is a history, not a
snapshot.

## Goal
A crypto trading system built in stages, for learning + eventual live use.
Not a single "do everything" AI — a set of small, specialized components
(see Architecture) that each do one job well.

## Architecture (5 layers, planned)
1. **Research/News Collector** — `data_collector.py`. DONE (v1). Runs
   continuously: logs a price snapshot every `PRICE_LOG_INTERVAL_SECONDS` to
   `data/price_history.csv`, and every `NEWS_LOG_INTERVAL_SECONDS` appends
   *every* new headline (not just keyword matches) from RSS feeds to
   `data/news_log.jsonl`. Unlike Layer 2, it does not judge anything — it's
   raw history for Layer 3 to read later.
2. **Event/Anomaly Detector** — `anomaly_detector.py`. DONE (v1). Hard-coded
   (non-AI) checks: price shock (% move in a time window), volume spike
   (vs rolling average), and news keyword matches from free RSS feeds. Emails
   on any trigger and writes `anomaly_flag.json` for a future decision layer
   to read before trading.
3. **Decision/Strategy Agent** — `decision_agent.py`. DONE (v1). Computes the
   MA-crossover signal, overrides to flat if Layer 2's `anomaly_flag.json` is
   recent, pulls Layer 1's recent headlines for context, and writes it all to
   `decision.json`. Still rule-based, not a "smart" model — the point of this
   layer is separating decide-from-execute, so the rule can be upgraded later
   without touching Layer 4 at all.
4. **Execution Agent** — `execution_engine.py`. DONE (v1; order path verified
   on Binance TESTNET only, never on the real exchange — see Progress log).
   No longer computes any signal itself:
   reads `decision.json` from Layer 3 (refuses to act if it's missing or
   older than `DECISION_MAX_AGE_MINUTES`), fetches a fresh price for order
   sizing, and always attaches an exchange-side stop-loss on entry. Defaults
   to `DRY_RUN=true` + `USE_TESTNET=true`; both must be explicitly disabled
   before it can touch real money.
5. **Treasury Notifier** — `notify_on_balance.py`. DONE. Sends an email when
   balance crosses a threshold. Does NOT auto-transfer funds by design.

6. **Multi-coin system** - `multi/` (see `multi/README.md`, Roman Urdu).
   A second, separate pipeline with the same layers for a 30-coin universe
   (no meme/hype tokens): `multi/collector.py` (L1), `multi/anomaly.py`
   (L2), `multi/decision.py` (L3), `multi/execution.py` (L4), plus
   `multi/research.py` (research, backtest, ranking, selection). Two styles
   with separate capital buckets and state files: day (15m, out the same
   trading day) and swing/weekly (1d, up to 14 days). Rules live in
   `multi/strategies.py`, shared by backtest and live. Own guards
   `MULTI_DRY_RUN` / `MULTI_USE_TESTNET`; services off until
   `MULTI_ENABLED=true`. Files in `data/multi/`. The BTC bot above is
   unchanged and keeps running beside it.

## Progress log
- **2026-09-20**: Created the project. Built `backtest.py` — Moving Average
  Crossover (fast=10, slow=50) backtest on BTC/USDT, 1h candles, via ccxt
  (Binance public data, no API key needed). Result on ~951 candles: strategy
  +19.4% vs buy&hold +26.2%, max drawdown -8.4%. Strategy underperformed
  because the market was in one continuous uptrend with no crash — MA
  crossover's value is limiting downside during crashes, not beating a clean
  uptrend. Chart saved to `backtest_result.png`.
- **2026-09-20**: Built `notify_on_balance.py` (Layer 5). Polls exchange
  balance via ccxt, emails via SMTP when balance crosses a configurable
  threshold (`.env` controlled). Deliberately does **not** auto-withdraw —
  crypto transfers are irreversible, so that step stays a manual human
  action. Secrets live in `.env` (gitignored); `.env.example` documents the
  required variables.
- **2026-09-20**: Extracted `email_utils.py` (shared `send_email()`) out of
  `notify_on_balance.py` so every layer sends alerts the same way instead of
  duplicating SMTP code.
- **2026-09-20**: Built `anomaly_detector.py` (Layer 2). Three checks: price
  shock (default: alert if price moves >=3% in 5 minutes), volume spike
  (default: alert if 1m volume >= 3x the last 20-candle average), and a news
  keyword scanner over CoinDesk/CoinTelegraph RSS (free, no API key) for
  words like "sec", "regulation", "government", "bond", "hack", "ban", etc.
  On any trigger it emails and writes `anomaly_flag.json` (reason, details,
  timestamp) for a future decision/execution layer to check before trading.
  Smoke-tested live: price/volume checks ran cleanly against real Binance
  data, and the news scanner correctly caught and flagged a real "SEC"
  headline on the first run.
- **2026-09-20**: Built `data_collector.py` (Layer 1). Logs price snapshots
  to `data/price_history.csv` and every RSS headline (CoinDesk, CoinTelegraph,
  Decrypt) to `data/news_log.jsonl`, deduping by link via
  `data/seen_news_links.json`. `data/` is gitignored (it's generated, not
  source). Smoke-tested live: collected real price ticks and 92 real
  headlines on the first run.
- **2026-09-20**: Fixed a real bug found during Layer 1 testing — `ccxt`'s
  default `binance` client tries to load futures market data
  (`fapi.binance.com`) as part of `load_markets()`, which times out on this
  network even though the spot API works fine. Fixed in all three scripts
  (`backtest.py`, `anomaly_detector.py`, `data_collector.py`) by
  constructing the exchange with `{"options": {"fetchMarkets": ["spot"]}}`,
  since none of them need futures data. If a new script creates a ccxt
  exchange instance, apply the same option.
- **2026-09-20**: Built `execution_engine.py` (Layer 4). Reuses the
  MA-crossover signal (same FAST/SLOW windows as `backtest.py`) to decide
  enter/exit, refuses to act if `anomaly_flag.json` (Layer 2) was written
  within the last `ANOMALY_FLAG_MAX_AGE_MINUTES`, and on entry places an
  exchange-side `stop_loss_limit` sell order immediately (not relying on
  this script staying alive). Defaults: `DRY_RUN=true`, `USE_TESTNET=true` —
  both must be turned off deliberately for real orders. Logs every action to
  `data/trade_log.jsonl` and keeps position state in `trade_state.json`
  (gitignored). Smoke-tested in DRY_RUN+TESTNET mode only (no real API keys
  available): correctly fetched live candles, computed the MA signal, and
  took no action since no crossover had occurred. (At this point the live
  order path was still unverified; see the later testnet entry, where it
  passed.)
- **2026-09-20**: Added cross-layer alerting so an urgent issue on ANY layer
  reaches a human, not just the console of a background process nobody is
  watching. `email_utils.py` gained `alert_error(component, error)`, rate
  limited to one email per component per `ERROR_ALERT_COOLDOWN_MINUTES`
  (default 30) via `error_alert_state.json` (gitignored), so a repeating
  error doesn't spam the inbox once per loop. Wired into the exception
  handler of all four continuously-running scripts (`data_collector.py`,
  `anomaly_detector.py`, `notify_on_balance.py`, `execution_engine.py`).
  Also made `execution_engine.py`'s `log_trade()` email immediately
  (bypassing the cooldown) whenever a `LIVE` action fires — a real order
  is always urgent, unlike a `DRY_RUN` simulation. Also relaxed
  `email_utils.py` to read `SMTP_USER`/`SMTP_PASSWORD` via `.get()` instead
  of `os.environ[...]`, so any script importing it can still run (with
  emailing silently skipped and printed instead) even before SMTP is
  configured — previously importing it without a configured `.env` would
  crash immediately.
- **2026-09-20**: `email_utils.py`'s `NOTIFY_TO` now accepts a comma-separated
  list of addresses (parsed into a list, joined into the `To` header, passed
  as the recipient list to `sendmail`) instead of a single address — every
  alert from every layer now goes to all configured recipients. Current
  `.env.example` default: `humzakhan.karachi@gmail.com,iamanusfromcrypto@gmail.com`.
- **2026-09-20**: Added Brevo SMTP relay support (`SMTP_PORT` != 465 now uses
  `smtplib.SMTP` + `starttls()` instead of `SMTP_SSL`; added optional
  `FROM_EMAIL` since Brevo's verified sender can differ from the SMTP
  login). Ultimately not used — Brevo's signup/sender-verification flow was
  too much friction, so the project settled back on Gmail SMTP
  (port 465, App Password). The Brevo code path is still there and works if
  someone wants it later; `.env.example` documents both.
- **2026-09-20**: Verified email alerting actually works end-to-end: sent a
  real test email via Gmail SMTP (port 465, App Password) to both
  `NOTIFY_TO` addresses successfully, no errors. Real `.env` now exists
  locally (gitignored, not in this file) with working Gmail credentials.
- **2026-09-20**: First test emails landed in spam on both recipient
  accounts. Fixed two things in `email_utils.py`'s `send_email()`: added
  missing `Date` and `Message-ID` headers (their absence is a strong spam
  signal that `email.mime.text.MIMEText` doesn't set automatically), and
  gave the sender a display name (`"Crypto Trading Bot <...>"`) instead of a
  bare address. User also manually marked the first email "Not spam" on
  both accounts, which trains Gmail to inbox future mail from this sender.
  Second test email sent after the fix - confirmed working.
- **2026-09-20**: Built `decision_agent.py` (Layer 3) and refactored
  `execution_engine.py` to consume it instead of computing the MA signal and
  checking `anomaly_flag.json` itself. `decision_agent.py` writes
  `decision.json` (position, price, reason, anomaly status, up to 20 recent
  headlines from `data/news_log.jsonl` within `NEWS_LOOKBACK_HOURS`) on a
  `DECISION_CHECK_INTERVAL_SECONDS` schedule. `execution_engine.py` now has
  a `read_decision()` that returns `None` (causing it to skip the cycle) if
  `decision.json` is missing or older than `DECISION_MAX_AGE_MINUTES` — a
  safety net in case Layer 3 stops running. `execution_engine.py` still
  fetches a fresh ticker price at execution time for order sizing rather
  than trusting the decision's (possibly a few minutes old) cached price.
  Smoke-tested live end-to-end: `decision_agent.decide()` correctly computed
  the MA signal, found no anomaly, pulled real recent headlines (collected
  by the already-running `data_collector.py`) into the decision, wrote
  `decision.json`; `execution_engine.run_once()` then read it and correctly
  took no action (already flat, decision said stay out).
  `FAST_WINDOW`/`SLOW_WINDOW`/`TIMEFRAME`/`ANOMALY_FLAG_MAX_AGE_MINUTES` are
  now read by `decision_agent.py`, not `execution_engine.py`.

- **2026-09-20**: Connected Binance TESTNET and verified the live order path.
  Keys live in Windows *user* environment variables (not a `.env` file);
  `load_dotenv()` does not override existing env vars, so both work, but a
  process only sees new variables after it is fully restarted (a closed
  window is not enough). `verify_exchange.py` (read-only auth + balances,
  refuses unless `USE_TESTNET=true`) passed: 10,000 fake USDT. Then
  `verify_order_path.py` (also testnet-only, uses throwaway state/log files)
  ran `enter_position` -> confirmed the stop-loss order was open on the
  exchange with the right `stopPrice` -> `exit_position` -> confirmed no
  orders left behind. PASSED. ccxt reports the stop as `type=limit` plus
  `stopPrice` (that is how it represents Binance STOP_LOSS_LIMIT).
  Bugs found and fixed along the way: (1) Binance error -1021 (local clock
  1s ahead) — added `"adjustForTimeDifference": True` to the exchange
  options in `execution_engine.py`, `notify_on_balance.py`,
  `verify_exchange.py`; any new authenticated ccxt client needs it. (2)
  `notify_on_balance.py` was missing the `fetchMarkets: ["spot"]` fix from
  earlier; added. (3) `log_trade()` emailed after a LIVE order with no
  error handling, so a failed email (it was failing: bad SMTP password)
  raised before `enter_position` saved state, leaving an open position the
  bot didn't know about. Email failure is now caught and printed; confirmed
  the trade + state save complete even when email fails. (4) I earlier
  deleted the real `.env` while cleaning up after a test that had
  overwritten it — use a separate throwaway file for tests, never touch
  `.env`.
- **2026-10-03**: Hardened `execution_engine.py` after a risk review
  (full review: `reviews/risk-safety-review.md` in the project files).
  (1) Entry saves state right after the market buy, before placing the
  stop, so a failed stop can no longer leave an untracked position that
  gets bought again every cycle; the stop is retried 3x and, if it still
  fails, the position is market-sold back out with an urgent email.
  (2) Quantity is now the filled amount minus base-asset fees (Binance
  takes the 0.1% fee from the BTC received unless paying in BNB), capped
  at the real free balance, so the stop no longer tries to sell more than
  is held. (3) New `reconcile()` runs at the start of every LIVE cycle:
  stop filled -> logged as `LIVE stop-loss filled`, state reset to flat;
  stop cancelled/missing -> re-placed. Sells are always capped at what the
  bot bought and the free balance, so it can't sell coins held outside the
  bot. Exit won't sell while a stop it failed to cancel is still open.
  (4) `DRY_RUN`/`USE_TESTNET` now fail safe: only an explicit `false` turns
  a guard off (previously `1`/`yes`/typos turned live trading ON).
  Tested against a fake exchange covering stop failure, stop+sell failure,
  stop fill, external cancel, sell failure on exit, and fee rounding.
  `verify_order_path.py` re-run on Binance testnet the same day: PASSED.
- **2026-10-03**: Built `long_backtest.py`: all BTC/USDT 1h candles since
  2017-08 from data.binance.vision (cached in `data/binance_klines/`),
  closed-candle signals, next-open fills, 0.1% fees, stop modeled on candle
  lows. Results on real data (run on the user's PC): the live config
  (10/50, 1h, 2% stop, re-enter after stop) returned **+33% since 2017 vs
  buy & hold +1744%**, max drawdown -87%, 1555 trades, 550 stop-outs, ~$8.2k
  fees on a $1000 start. It lost money every year from 2021 on except 2023,
  and didn't protect much in crashes (2022: -62% vs -64% buy & hold).
  Re-entering right after a stop is the worst variant; waiting for a fresh
  crossover did +225%. Window check: best 2017-22 setting (10/100) made only
  +2.6% on 2023-now vs buy & hold +375%; no 1h setting beat buy & hold out of
  sample. Conclusion: the 1h MA strategy has no edge after fees; do NOT go
  live with it. Added a 4h/1d timeframe comparison to the script next.
- **2026-10-03**: Timeframe comparison (2017-22 in-sample, 2023-now out of
  sample, B&H +375%): best was **4h, 10/50, 2% stop, wait for the signal to
  go flat before re-buying after a stop-out**: +265% out of sample, max DD
  -31%, ~29 trades/yr. Neighbouring 4h settings (10/50, 20/50) all made
  +126% to +265%, so it isn't one lucky point, but 45 combos were tried, so
  expect live results to be worse. Switched the bot to it:
  `decision_agent.py` default `TIMEFRAME` is now `4h` and the MA uses
  closed candles only (the forming candle made the signal flip within the
  candle); `execution_engine.py` sets `wait_for_flat` in `trade_state.json`
  when a stop-loss fills and won't buy again until a decision says flat.
  `.env.example` updated to `TIMEFRAME=4h`. Unit-tested with fakes; needs a
  few weeks on testnet before real money.
- **2026-10-03**: Moved the testnet run to an Oracle Cloud free server
  (Ubuntu 24.04, Mumbai) as 4 systemd services; see `deploy/README.md`.
  Only one copy may run: the laptop scripts are stopped.
- **2026-10-03**: Fixed review item 5 (double-buy on a timeout). Each buy
  gets a client order id saved to `trade_state.json` as `pending_buy`
  before it is sent; after an error or a restart the bot looks the order up
  by that id and adopts the position (with a stop) if it filled. It sends
  no new buy until the exchange answers, and only clears the record once the
  order has been missing for 60s. Unit-tested with fakes, not yet on testnet.
- **2026-10-03**: Early stop-loss warning (user request): when the price is
  `STOP_WARNING_PERCENT` (default 1.5%) below the entry, `execution_engine.py`
  emails both NOTIFY_TO addresses once per position (flag
  `stop_warning_sent` in `trade_state.json`, reset on every entry/exit). It
  runs before the stale-decision check. Checked every 5 minutes, so a fast
  crash can hit the 2% stop before the email; the stop sells regardless.
- **2026-10-03**: Volume spikes no longer force the bot flat (user chose
  "email only"). `anomaly_detector.py` checks 1-minute volume against the
  last 20 minutes every minute; on the server that kept the 4h strategy out
  of the market for hours on ordinary bursts, and the backtest never had this
  rule. Now it only emails, at most once per `VOLUME_ALERT_COOLDOWN_MINUTES`
  (60). Price shock and news matches still force flat.
  `VOLUME_SPIKE_FORCES_FLAT=true` restores the old behaviour.
- **2026-11-22**: Phase 1 data recording before the one-week paper-trading
  run (DRY_RUN=true, no exchange keys) on the new Oracle server; a dashboard
  will read these files later. New `agent_status.py`: every layer writes
  `data/heartbeat/<agent>.json` each loop (last_run, status ok/error,
  last_error, runs, errors, restarts). `decision_agent.py` appends every
  decision to `data/decision_history.jsonl` (headline text stays in
  news_log). `email_utils.send_email` logs each attempt to
  `data/email_log.jsonl` (time, agent, subject, sent/failed/skipped).
  `anomaly_detector.py` logs alerts to `data/anomaly_log.jsonl`, and a failed
  alert email no longer stops the force-flat flag being written.
  `execution_engine.py` in DRY_RUN: uses no API keys and real-market public
  prices (it used to switch to testnet prices when USE_TESTNET=true), charges
  `FEE_PERCENT` (0.1) per side, fills the 2% stop itself (no exchange-side
  stop in paper mode), and logs price, qty, value, fee, reason, P/L and a
  paper balance from `STARTING_BALANCE_USDT` (1000); an "engine start" line
  records the settings. Strategy logic unchanged. Tested with a fake
  exchange only (Binance unreachable from the test machine).
- **2026-11-22**: Dashboard + learning agent (deploy steps in
  `deploy/DASHBOARD.md`, Roman Urdu). `dashboard/` is a Flask app (waitress)
  served as `crypto-dashboard` on 127.0.0.1:8787, reached from phone/laptop
  through Tailscale (`tailscale serve`, HTTPS, private to the owner's
  devices; user chose one link + installable PWA, no native apps). It is
  READ-ONLY: `data_reader.py` only reads the bot files, and systemd runs it
  with ProtectSystem=strict so it cannot write the bot folder. One login
  (user wanted a single simple account): `dashboard/set_password.py` writes
  a scrypt hash + session secret to /etc/crypto-bot.env; 5 wrong passwords
  lock logins for 15 min; logins logged in /var/lib/crypto-dashboard. Pages:
  Home (invested vs now, P/L today/week/month, open position + stop),
  Charts (P/L bars day/week/month, balance, price with buy/sell markers),
  Trades (round trips, win rate, fees, AI lesson per loss), Agents
  (heartbeat: Active/Error/Stopped/Pending + what each is doing), Market,
  Decisions, Seekhna (lessons), Situation (health checks + known gaps),
  Emails, Settings (whitelisted keys only; secrets shown as set/not set).
  `learning_agent.py` (Layer 6, 5th bot service, Nice=10) uses the Google
  Gemini free tier (`gemini_client.py`, GEMINI_API_KEY; falls back across
  free flash models; max GEMINI_MAX_CALLS_PER_DAY, waits an hour on 429):
  per losing trade it sends context (prices, MAs, news, alerts, earlier
  lessons) and stores reason/lesson/one suggested rule in
  `data/lessons.jsonl`; a daily market report (mood, risks, new risky news
  words) in `data/market_reports.jsonl`; once, stats of 2017-2022 backtest
  losses for rule ideas. Suggested rules are limited to the menu in
  `rule_lab.py` and backtested there (live 4h strategy, base vs +rule,
  verdict on 2023-now). Nothing is applied automatically: the user wants
  an Approve button later (not built yet), and the bot must never change
  its own rules. Tested locally with fake data, a mocked Gemini and
  synthetic candles (Binance and Gemini unreachable from the test machine).
- **2026-12-15**: Manual data backup, "WhatsApp style" (user does not want
  automatic uploads). `backup/take_backup.sh`, run by hand on the laptop,
  rsyncs the server's data (skips heartbeat/, binance_klines/,
  seen_news_links.json, learning_status.json) plus `trade_state.json` into
  one xz file in `backups/archive/` (gitignored), keeps the newest 3, makes
  no new file if nothing changed, and writes the time to
  `/var/lib/crypto-backup/last_backup` on the server. `backup_reminder.py`
  (systemd timer `crypto-backup_reminder.timer`, daily 04:00 UTC, installed
  by `setup_server.sh`) emails via email_utils when the last backup is older
  than `BACKUP_REMIND_DAYS` (7), at most once per 7 days. First backup:
  ~5 MB of data -> 241 KB. User guide (Roman Urdu): `backup/BACKUP_GUIDE.md`.

- **2026-12-15**: News filter fix + multi-coin system (paper only, tested
  offline with fakes; NOT yet run on real data or the server).
  (1) `news_filter.py`: keyword matching is now whole-word (regex `\b`),
  acronyms like SEC only in capitals. The old `kw in title` substring test
  made "sec" hit "security"/"second" and "ban" hit "bank"; on the server's
  news_log.jsonl 25 headlines matched before, 14 now; the 11 dropped were
  bank/banker/Bankman-Fried/neobanks, security, second, and one "regulatory
  relief" (not a risk). Many kept matches are still benign ("SEC approves
  ...") - next step would be scoring headlines, not more keywords. Added keywords
  "delist" and "insolvency" (none in that log); tried CFTC but it matched
  routine rulemaking news, so left out.
  `anomaly_detector.py` uses it (`NEWS_KEYWORDS` kept as a name for
  `learning_agent.py`). (2) No re-entry after a news/anomaly exit:
  `decision.json` now carries `ma_position` (raw MA signal before the
  override); `execution_engine.py` sets `wait_for_flat` (+`wait_reason`)
  when it sells because of an anomaly while the MA is still long, and only
  clears `wait_for_flat` when `ma_position` goes 0 (previously a forced-flat
  decision cleared it, and the bot re-bought when the 60-min flag expired).
  (3) `multi/` package: 30-coin universe with `MEME_BLOCKLIST` (user: no
  DOGE/SHIB/TRUMP-type coins); research filters on listing age (540 days),
  24h volume (20M), spread (0.08%); picks ONE parameter set per style on
  pooled in-sample data (before 2024-07-01), checks each coin out of sample;
  pass = profitable IS and OOS after fee+half spread+slippage, PF >= 1.15,
  DD within 20%, enough trades; score = profit 35 / chance 20 / risk 25 /
  cost 20; greedy pick up to 7 per style skipping corr > 0.85. Execution
  ports the BTC engine's safety (exchange stop on entry, stop retry then
  emergency sell, pending buy by client id, reconcile, sell capped at
  free balance, cancel stop before selling) per coin, plus risk caps
  (risk-per-trade sizing, 25% per position, max open per bucket, 80% total
  exposure, daily loss limit, PAUSE file, one coin in one bucket only).
  `deploy/setup_server.sh` installs 4 `crypto-multi_*` services, started
  only with `MULTI_ENABLED=true`. 22 offline tests in `tests/`
  (`python -m pytest tests -q`). On synthetic random-walk data the day
  style correctly fails after costs (no fake edge); real results pending
  the user's research run. Note: pandas may store timestamps in us, so
  use `index.as_unit("s")` for epoch seconds (found as a bug in tests).

- **2026-12-15**: First real research run (user's laptop, `python -m
  multi.research`, 22 tests passed). DAY: all 16 parameter sets lost
  money on every coin (pooled about -0.26%/trade after ~0.24% round-trip
  cost, PF ~0.5; even before costs ~0 edge), so day trading stays OFF.
  SWING: passed ETH (unseen period 20 trades, +1.58%/trade, PF 1.42, bot
  +3.0% with max DD -3.9% vs ETH buy&hold -51.6%) and BTC (25 trades,
  +0.9%/trade, PF 1.35), BTC skipped as corr 0.91 with ETH. Returns are
  small because of 1%-risk sizing (~10% of the bucket per trade). 21 of 30
  coins were never tested: the 20M volume / 0.08% spread floor was far
  too strict for <=125 USDT orders (spread is charged in the backtest
  anyway); lowered to 3M / 0.15%. REPORT.md now also lists coins that
  passed but were skipped for correlation, and an unseen-period table
  (trades, PF, bot total, DD, buy&hold). TON/USDT is not on Binance spot.
  Re-run pending.
- 2026-12-20: Market analyst + strategy selector + risk manager + paper lab
  (multi/analyst.py, factors.py, marketdata.py, selector.py, risk_manager.py,
  lab.py; new service crypto-multi_analyst). Based on a 2020-07..2026-12 weekly
  backtest of 74 coins incl. delisted ones (project files strategy-data/):
  momentum and "old record" selection failed out of sample; robust factors
  were low volatility, low funding, crowd not long, taker-buy trend; BTC held
  only above its 50-day average beat buy-and-hold on drawdown (-37% vs -75%).
  Analyst runs once per daily candle, writes data/multi/market_view.json and
  attention_log.jsonl; decision.py now blocks NEW swing/day entries when the
  selector says no (market risk-off or coin not in an uptrend). Lab runs 5
  paper portfolios (btc_hold, btc_trend, robust_rotation, momentum, smart_mix
  70/30) with 1000 USDT each; report: python -m multi.lab. 33 tests pass.
- 2026-12-21: BTC bot looked "stuck": it did trade (paper buy 19 Dec 46,905,
  stop 20 Dec 45,921, -1.15 USDT) but $50 trades barely move a $1000 balance,
  and keyword news ("SEC nominees confirmed", "AI helps hackers") forced it
  flat up to 3x a day. User chose: news now only emails and blocks NEW buys
  for ANOMALY_FLAG_MAX_AGE_MINUTES (news_caution.json -> decision
  block_new_entry); price shock still forces a sale; NEWS_FORCES_FLAT=true
  restores the old way. TRADE_AMOUNT_USDT 50 -> 250. 36 tests pass.
- 2026-12-21: "No trades in 4 hours" check (server, read-only): nothing broken.
  BTC bot waits for the MA to go flat after its 20 Dec stop-out (wait_for_flat,
  by design); multi day style has no coins (research failed it); swing entries
  blocked by the selector (risk-off, BTC -22% vs 50d). Fixed a crash in
  `python -m multi.lab` (report() had 3 stray lines using undefined names);
  added test_lab_report_runs. pytest not installed on laptop or server, so the
  fix was checked by running the report on a copy of the server's lab data.
- 2026-12-25: Paper experiment, user's choice ("filters off" so the multi bot
  trades; accepted it no longer tests the real plan). Server env:
  MULTI_USE_SELECTOR=false (risk-off / coin regime no longer block entries)
  and new MULTI_DAY_FORCE_COINS=ETH,SOL,XRP,BNB,NEAR /USDT (top 30d volume
  ex-BTC): config.apply_day_override fills the day list with them using
  selection.json's day params (= research set 5, least bad: -0.29%/trade,
  PF 0.52). Only with MULTI_DRY_RUN on, meme/unknown coins dropped; used by
  decision.py and anomaly.py. Loss limits, sizing, stops unchanged. Expect day
  trades to lose to fees (research). decisions.json "experiment" field ->
  dashboard banner "Paper: filters off (experiment)". Revert: remove both env
  lines (or MULTI_USE_SELECTOR=true, MULTI_DAY_FORCE_COINS=) and restart
  crypto-multi_*. 39 tests pass (pytest run on the server from /tmp).
- 2026-12-25: Emails (user: ~19/day was too many; wants mail when the bot
  trades). Off by default, behaviour unchanged (still logged, dashboard, news
  still blocks new buys): VOLUME_SPIKE_EMAIL, NEWS_EMAIL (anomaly_detector.py),
  MULTI_MARKET_NEWS_EMAIL (multi/anomaly.py). New PAPER_TRADE_EMAIL (default
  true): email_utils.paper_trade_email sends "[PAPER] BUY/SELL ..." from both
  execution engines (coin, style, prices, qty, amount, stop/target; on sell
  reason, P/L USDT and %, fees, balance); never raises. Kept: price shock,
  coin news/moves, stop warnings, errors, backup reminder, LIVE emails.
  tests/conftest.py stops any test from sending mail. 46 tests pass.
  Same day, user changed it: per-trade [PAPER] emails OFF (PAPER_TRADE_EMAIL
  default now false), replaced by `daily_report.py` (timer
  crypto-daily_report, 18:00 UTC = 23:00 PKT, DAILY_REPORT_EMAIL=true). It
  emails ONLY if since the last report there was a buy/sell in either bot
  (paper or live) or an important event (price shock, stop-loss hit, agent
  error; news flags are left out as they are often false alarms). Content:
  trades (bot/style, coin, buy/sell price+time, reason, P/L, fees), open
  trades with current P/L and stop, balances, events. data/daily_report_state.json
  stops a second email for the same day. Goal (user): every bot email is worth
  reading. 50 tests pass.
- 2026-12-25: One sudden-move rule for every coin (user's choice). Shared env
  PRICE_SHOCK_PERCENT=3 / PRICE_WINDOW_MINUTES=5 (multi's own MULTI_PRICE_*
  and MULTI_BTC_SHOCK_PERCENT, alt default 4%, removed). Drop >= 3% in 5 min:
  sell that coin + no new buys 1h + email (BTC bot: anomaly_flag.json; multi:
  force_exit). Jump >= 3%: never sells (the BTC bot used to sell on a jump),
  only blocks new buys on that coin 1h (BTC bot: news_caution.json with reason
  "Price jump"), no email, listed in the nightly report. A BTC drop still
  blocks new buys on every coin in the multi bot. 56 tests pass.
- 2026-12-26: Dashboard restructure (user request). Tabs now: Multi-coin, System
  health, Research, Charts, Trades, Market, Decisions, Seekhna, Settings. Removed
  the "BTC bot", Agents and Emails tabs (old /api routes kept). New
  `dashboard/system_reader.py`: /api/wallet = "Mere coins" table at the top of
  Multi-coin: every coin held by both bots (amount, price, value) with free cash
  shown as USDT, plus a total (= paper equity of all bots). /api/system = "System
  health" (was "Multi sehat"): all 10 agents (5 BTC bot + 5 multi, analyst now
  listed) with a Roman Urdu description, both bots' health checks, timers
  (daily report, backup reminder) + dashboard, multi alerts, and a collapsed
  Emails list. Multi "day: no coin passed" check now ignores days with forced
  coins. 57 tests pass.
- 2026-12-26: Free data research + Picks bot (user: "trade whatever coins are top
  each day, no fixed count; memes only with hype, same-day"). research/data_sources/:
  OKX/Bybit/Coinbase candles match Binance (since 2024 avg diff 0.01-0.05%, never
  >0.5%); Farside ETF flows and Fear & Greed gave no edge in two periods;
  CryptoPanic is paid now ($50/week). New `picks/` package (paper only, no order
  code): scanner (hourly, OKX + Binance tickers, 2M$+ volume coins, our own
  TradingView-style rating in picks/rating.py, CoinGecko trending/gainers) and
  trader (every minute, 20%/coin, stops, memes out by 19:00 UTC, 3% daily loss
  limit, PICKS_LEVERAGE paper-only with simulated liquidation). Rules in
  picks/rules.py, shared with research/picks_backtest.py. Backtest (106 Binance
  coins since 2023, survivorship bias): rating>=0.5 + volume lost badly (-41% /
  -80%); default rating>=0.7 + volume 1.5x + BTC above 50-day: +33% (41 trades)
  and +13% (24 trades) vs BTC +261% / -47%; meme hype rule lost in both periods
  (PF 0.76 / 0.82) but runs in paper at the user's request. Dashboard tab "Picks
  bot", wallet + System health + nightly report include it. Services
  crypto-picks_scanner/trader, started only with PICKS_ENABLED=true.

- 2026-12-26: Data recorder (user: "no data missing, don't rely only on Binance").
  New `market_extra/` + service crypto-data_recorder (records only, never trades,
  always on): hourly futures data for the 30 multi coins from Binance + OKX + Bybit
  (funding, OI USD, long/short all accounts, top traders on Binance/OKX, taker
  buy/sell on Binance/OKX) plus cross-exchange totals (OI sum, OI-weighted funding)
  -> data/market_extra/futures/YYYY-MM.jsonl; live liquidation websockets (Binance
  all-market forceOrder = max 1 event/coin/second so a floor, OKX all swaps, Bybit
  the 30 coins) -> liquidations/DAY.jsonl + liq_hourly.jsonl; Fear & Greed daily;
  ETF flows daily after 23:00 UTC: Farside is behind Cloudflare and returns 403
  to the server (not bypassed), so status "blocked" until SOSOVALUE_API_KEY is set
  (SoSoValue v2 API, key by email request). News: `news_sources.py` = 15 RSS feeds
  (was 3; bitcoinist/newsbtc 403, blockworks/cryptobriefing empty) used by
  data_collector, anomaly_detector and multi; feeds fetched with a 20s timeout,
  one dead feed no longer stops the rest; alert layers ignore headlines older
  than 6h (else a new feed's backlog would fire alerts / multi coin sells);
  seen-link lists 8000 and ordered (data_collector trimmed a set at random).
  news_log.jsonl records gain feed, published_epoch, coins. Each source writes
  data/market_extra/status/<source>.json; dashboard System health has a "Data
  sources" panel; a source broken > 2 intervals is an event in the nightly
  report. Trading rules unchanged. 77 tests pass.
## Key decisions and why (read before changing these)
- **Strategy chosen: trend/momentum (MA crossover)** over mean-reversion or
  market-making — simplest to reason about, most tolerant of slow/simple
  infrastructure. Good first strategy, not a final one.
- **Layer 5 notifies only, never transfers funds** — user wants irreversible
  money movement to always be a manual decision, not automated.
- **Exchange API keys must be read-only / no-withdraw permission** wherever
  possible — a leaked key should never be able to move funds.
- **Crash protection = code, not AI reasoning.** An LLM/agent is too slow to
  react to a crash happening in seconds. Real protection comes from
  exchange-side stop-loss orders and small position sizing. Any execution
  layer (Layer 4) must implement this in code, not rely on an agent noticing
  in time.
- **Every layer must be able to email a human on an urgent issue or action**
  — user explicitly asked for this. "Urgent" = a real (LIVE) trade firing,
  or a layer erroring persistently enough that it may have silently stopped
  working. Routine DRY_RUN activity and one-off transient errors should not
  email (cooldown-limited) to avoid alert fatigue.
- **Decide and execute are separate processes on purpose.** Layer 3
  (`decision_agent.py`) decides what to do; Layer 4 (`execution_engine.py`)
  only carries it out. Do not let execution_engine.py compute trading
  signals again - if the strategy changes, change `decision_agent.py`. This
  is what makes it possible to upgrade the decision logic (e.g. to a real
  model) later without touching order-placement code.
- **`decision.json` staleness is a safety check, not a formality.**
  `execution_engine.py` must keep refusing to act when `decision.json` is
  missing/old - this is what stops it from trading blind if Layer 3 crashes.

- **Multi-coin: parameters are chosen per style, not per coin**, and a
  coin/style only trades if it passed out-of-sample. If no coin passes a
  style, that style stays off - never force coins in. Meme/hype tokens are
  never allowed (user rule). `multi/strategies.py` is the single source of
  the rules for both backtest and live; change them there only.
- **Multi-coin news handling:** a risk keyword naming a coin closes that
  coin and blocks it; a severe keyword with no coin (or BTC) only blocks new
  entries market-wide (no forced exits, stops protect). After any exit a
  coin is only bought on a signal candle that closed after the exit.
- **Sudden price moves: one rule for all coins** (user, 2026-12-25): sell only
  on a sudden DROP; a sudden JUMP only pauses new buys. Same threshold for BTC
  and alts in both bots (PRICE_SHOCK_PERCENT / PRICE_WINDOW_MINUTES). Don't give
  BTC or any coin a special threshold without asking the user.
- **Multi-coin guards are separate** (`MULTI_DRY_RUN`, `MULTI_USE_TESTNET`)
  so flipping the BTC bot live can't take the multi system live.
- **Multi-coin strategy choice = today's market, not a coin's past.** The
  selector picks what may trade from the market regime (BTC vs its 50-day
  average) and each coin's current trend, plus paper-lab evidence per regime
  (needs MIN_WEEKS_FOR_EVIDENCE weeks). Never pick strategies per coin from
  that coin's own backtest: tested 2026-12-20, it fits noise. Alts at most
  30% of capital (smart_mix).

- **Picks bot is paper only by construction** (picks/ has no order or key code).
  Meme coins are allowed there only (user, 2026-12-25), only with hype and only
  as same-day trades; the other bots keep the meme block. Going live would need
  a separate, reviewed execution layer, not a flag.

## Not yet built
- Dashboard part 3: an Approve button that turns a backtested lesson rule
  on (decision_agent.py would read an approved-rules file; must log who
  approved what), and approving new risky news words for
  anomaly_detector.py. Also: alert email when an agent's heartbeat goes
  stale, admin controls (pause/resume) with confirmation.
- `NOTIFY_TO` is not set in the Windows environment variables, so alert
  emails currently go only to `SMTP_USER` itself. It must be set to
  `humzakhan.karachi@gmail.com,iamanusfromcrypto@gmail.com` (comma-separated,
  no spaces) for alerts to reach the intended recipients. (`SMTP_PASSWORD`
  was fixed 2026-09-20: it had been a normal account password, which Gmail
  rejects; now the 16-char App Password and Gmail login succeeds.)
- Running the whole pipeline (data_collector, anomaly_detector,
  decision_agent, execution_engine) together as long-running processes on
  testnet for a few days before trusting it with real money. The order path
  itself is verified; sustained behaviour (stop-loss actually triggering,
  stale-decision handling, restarts mid-position) is not.
- Reconciliation: built and testnet-verified 2026-10-03 (see Progress log). Double-buy on timeout fixed and closed-candle signal done (see Progress
  log). Remaining review items not yet done: no max trade size / daily loss limit / kill switch, notifier
  shares the trading API key. See `reviews/risk-safety-review.md`.
- Layer 3's decision rule is still just MA-crossover + a hard override on
  anomalies; the recent headlines are collected and included in
  `decision.json` but not yet scored/reasoned over (e.g. by an LLM or
  sentiment model) — that's the natural next upgrade to this layer.

- Multi-coin: real research run (user's laptop), then 2-4 weeks of paper
  trading; testnet run of `multi/execution.py` live path (only tested with
  a fake exchange); dashboard pages for `data/multi/` (user: dashboard
  changes come last); retire the BTC-only bot or drop BTC from the multi
  universe before either goes live (both would trade BTC).

## Instructions for the next AI/session
- Read this entire file before making changes.
- After finishing meaningful work, add a new dated bullet under
  **Progress log** (what changed, why, results/numbers if applicable).
- If you make an architectural decision or change one listed above, update
  **Key decisions and why** instead of leaving the reasoning only in chat.
- Keep entries factual and short — this file is context, not a report.
