# Faisal's AI – entry-signal alerts

Rule-based bot. Every 60 s from 08:00 to 11:00 New York time it:

1. Runs your **"Faisal's AI"** Finviz Elite screen (plus any `WATCHLIST` tickers).
2. Pulls 1-minute bars including pre-market (Yahoo Finance, one batched request).
3. Checks three entry rules and sends a **Telegram** alert with entry, stop, TP1/TP2 and **why**:
   the rule that fired, volume, VWAP, gap and the latest headline.

No AI and no paid APIs: it costs $0 to run.

| Alert | When | Rule |
|---|---|---|
| 👀 Watch | 08:00–09:29 | Ticker enters the screen (once a day), with headline |
| 🚀 Pre-market high breakout | from 09:30 | 1-min close crosses the pre-market high, volume ≥2× normal, above VWAP |
| 🚀 5-min opening range breakout | from 09:35 | Close crosses the first 5-min high, volume ≥2×, above VWAP |
| 🚀 VWAP reclaim | from 09:40 | Dipped under VWAP in the last 10 bars, closes back above, volume ≥1.5× |

**Filters:** the stock must still be up ≥3% on the day. A setup is skipped if its stop is more than 8% away.
Entries are **suppressed** when a recent headline mentions an offering, warrants, ATM program, S-1/S-3/424B or a reverse split.
Each setup alerts at most once a day, and each ticker at most once per 10 min.

Stop = signal-bar low (breakouts) or the pullback low (VWAP reclaim). TP1 = 1.5R, TP2 = 3R.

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
