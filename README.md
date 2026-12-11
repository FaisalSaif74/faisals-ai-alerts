# Faisal's AI – entry-signal alerts

Rule-based bot. Every 60 s from 04:00 to 11:00 New York time (11:00 AM–6:00 PM Riyadh in winter) it:

1. Runs your **"Faisal's AI"** Finviz Elite screen (plus any `WATCHLIST` tickers).
2. Pulls 1-minute bars including pre-market (Yahoo Finance, one batched request).
3. Checks three entry rules and sends a **Telegram** alert with entry, stop, TP1/TP2 and **why**:
   the rule that fired, volume, VWAP, gap and the latest headline.

No AI and no paid APIs: it costs $0 to run.

**Strong-momentum mode (default): entry alerts only.** An alert fires only when ALL gates pass:

| Gate | Threshold | Env var |
|---|---|---|
| Up on the day | ≥ 10% vs prior close | `MIN_GAP_PCT` |
| Day relative volume (Finviz) | ≥ 2.0 | `MIN_REL_VOLUME` |
| Signal-bar volume | ≥ 3× median of last 20 bars | `VOL_MULT` |
| Candle | Green, closes in top 30% of its range | – |
| Trend | Close > EMA9 > EMA20 (1-min) and above VWAP | – |
| Risk | Stop ≤ 8% away | `MAX_RISK_PCT` |
| Dilution | No offering/warrant/ATM/S-1/S-3/424B/reverse-split headline | `ALLOW_DILUTION` |

Setups:
- 🌙 **PRE-MARKET entry** (04:00–09:29 ET): close breaks to a new pre-market high. Extra liquidity gates: ≥15 pre-market candles, signal candle ≥10K shares, ≥100K pre-market shares. The message starts with **PRE-MARKET** in bold and a limit-order warning.
- 🚀 **Pre-market high breakout** (from 09:30) and 🚀 **5-min opening range breakout** (from 09:35).
Off by default: VWAP-reclaim pullbacks (`VWAP_RECLAIM=1`) and pre-market 👀 watch alerts (`WATCH_ALERTS=1`).
Each alert shows a **Momentum score 0–100** (gap, volume, relative volume, candle strength); `MIN_SCORE` filters further.
Max one alert per setup per stock per day, and per stock every 10 min.

Stop = signal-bar low. TP1 = 1.5R, TP2 = 3R.

## Setup (about 10 minutes)

1. **Telegram bot:** in Telegram, message `@BotFather` → `/newbot` → copy the **bot token**.
   Send your new bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates`
   and copy `"chat":{"id": ...}`. That number is your **chat ID**.
2. **Finviz token:** Finviz Elite → Screener → **Export**. The download link ends in `auth=XXXX`. That's your token.
3. **GitHub:** create a repo, upload these files, then go to **Settings → Secrets and variables → Actions**:
   - Secrets: `FINVIZ_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   - Variable (optional): `WATCHLIST` = `SFIX,NXL`
4. Open **Actions → Faisal's AI alerts → Run workflow** once to test. After that it starts by itself every weekday.

**Cost note:** a **public** repo gets unlimited free Actions minutes, and your secrets stay hidden.
A private repo's 2,000 free minutes/month cover about 2 hours a day. If you use one, set `END_ET` to `10:00`.

### Run on your own PC instead
```
pip install -r requirements.txt
set FINVIZ_TOKEN=...  &  set TELEGRAM_BOT_TOKEN=...  &  set TELEGRAM_CHAT_ID=...
python bot.py              # full session
python bot.py --once --dry-run   # quick test, prints instead of sending
```

## Tuning (environment variables)
`MIN_GAP_PCT` (3) · `MAX_RISK_PCT` (8) · `POLL_SEC` (60) · `START_ET` / `END_ET` · `MAX_TICKERS` (40) ·
`ALLOW_DILUTION=1` to alert anyway · `SCREEN` = any Finviz screener URL parameters.

Rules live in `signals.py`. Tests: `pytest -q tests`.

**Limits:** Yahoo's 1-minute data is free but unofficial; it can lag about 1 minute or rate-limit.
This bot gives alerts, not orders: you confirm the setup on the chart and the spread before entering.
