"""Faisal's AI - entry-signal alert bot.

Polls the Finviz screen + watchlist every POLL_SEC between START_ET and END_ET (New York time),
applies the rules in signals.py and sends Telegram alerts with the reason. No AI tokens used.

Usage:  python bot.py            run the trading-hours loop
        python bot.py --once     one scan now, then exit
        python bot.py --dry-run  print alerts instead of sending
"""
from __future__ import annotations

import argparse
import html
import logging
import os
import sys
import time as clock
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

import signals as sig
import sources

NY = ZoneInfo("America/New_York")
log = logging.getLogger("bot")

# The "Faisal's AI" Finviz screen (US, $2-20, float >5M, avg vol >500K, cur vol >50K, up >3%).
DEFAULT_SCREEN = ("v=152&f=geo_usa,sh_avgvol_o500,sh_curvol_o50,sh_float_o5,sh_price_2to20,ta_change_u3"
                  "&o=-relativevolume&c=1,2,25,30,63,64,65,66,67,61")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def hhmm(s: str):
    h, m = s.split(":")
    return int(h), int(m)


def at(now: datetime, s: str) -> datetime:
    h, m = hhmm(s)
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def send(text: str, dry: bool) -> None:
    if dry:
        print("\n" + text + "\n")
        return
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=15, json={
        "chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True})
    if not r.ok:
        log.error("telegram %s: %s", r.status_code, r.text[:200])


def news_block(news: list[tuple[str, str]], risky: list[str]) -> str:
    lines = [f'📰 <a href="{html.escape(u, quote=True)}">{html.escape(t)}</a>' if u else f"📰 {html.escape(t)}"
             for t, u in news]
    if risky:
        lines.append("⚠️ <b>Dilution risk</b>: " + html.escape(risky[0][:120]))
    return "\n".join(lines) if lines else "📰 No fresh headline found (check catalyst before entering)"


def stats_line(row: dict | None) -> str:
    if not row:
        return ""
    parts = [f"Float {row['float']}" if row.get("float") else "",
             f"Short {row['short_float']}" if row.get("short_float") else "",
             f"RelVol {row['rel_volume']}" if row.get("rel_volume") else ""]
    return " · ".join(p for p in parts if p)


def format_signal(s: sig.Signal, row: dict | None, news, risky) -> str:
    head = (f"🌙 <b>PRE-MARKET</b> entry · <b>{s.ticker}</b> — {html.escape(s.kind)} · Momentum {s.score}/100"
            if s.premarket else f"🚀 <b>{s.ticker}</b> — {html.escape(s.kind)} · Momentum {s.score}/100")
    return "\n".join(filter(None, [
        head,
        "⚠️ <b>Pre-market</b>: thinner liquidity, wider spreads. Limit orders only, smaller size." if s.premarket else "",
        f"Price <b>{s.price}</b> | Entry {s.entry[0]}–{s.entry[1]}",
        f"Stop <b>{s.stop}</b> | TP1 {s.tp1} | TP2 {s.tp2}",
        "Why: " + " · ".join(html.escape(w) for w in s.why),
        stats_line(row),
        news_block(news, risky),
        f'<a href="https://www.tradingview.com/chart/?symbol={s.ticker}">Chart</a>',
    ]))


def format_watch(t: str, row: dict, news, risky) -> str:
    return "\n".join(filter(None, [
        f"👀 <b>{t}</b> on watch — pre-market {row['change']:+.1f}% at {row['price']}",
        stats_line(row),
        news_block(news, risky),
        "No entry yet: wait for an entry alert after the open.",
    ]))


def scan(now: datetime, state: dict, dry: bool) -> None:
    token = env("FINVIZ_TOKEN")
    rules = sig.Rules(
        min_gap_pct=float(env("MIN_GAP_PCT", "10")),
        vol_mult=float(env("VOL_MULT", "3")),
        min_rel_volume=float(env("MIN_REL_VOLUME", "2")),
        max_risk_pct=float(env("MAX_RISK_PCT", "8")),
        enable_vwap_reclaim=env("VWAP_RECLAIM", "0") == "1",
    )
    min_score = int(env("MIN_SCORE", "0"))
    allow_dilution = env("ALLOW_DILUTION", "0") == "1"

    rows: dict[str, dict] = {}
    if token:
        try:
            rows = sources.finviz_screener(token, env("SCREEN", DEFAULT_SCREEN))
        except Exception as e:  # noqa: BLE001
            log.error("finviz screener: %s", e)
    watch = [t.strip().upper() for t in env("WATCHLIST").split(",") if t.strip()]
    tickers = sorted(set(rows) | set(watch))[: int(env("MAX_TICKERS", "40"))]
    if not tickers:
        log.info("no candidates")
        return

    def news_for(t):
        if t not in state["news"]:
            n = sources.headlines(t, token)
            state["news"][t] = (n, sig.dilution_flags([x[0] for x in n]))
        return state["news"][t]

    # Optional pre-market heads-up (off by default: entry signals only)
    if env("WATCH_ALERTS", "0") == "1" and now < at(now, "09:30"):
        for t, row in rows.items():
            if t not in state["watched"] and row.get("change") is not None:
                state["watched"].add(t)
                send(format_watch(t, row, *news_for(t)), dry)

    # Real pre-market volume: Finviz's cumulative volume, sampled every scan.
    # (Yahoo's pre-market candles have volume 0.)
    for t, row in rows.items():
        v = sources._num(row.get("volume"))
        if v is not None:
            hist = state["cum"].setdefault(t, [])
            hist.append(v)
            del hist[:-25]

    def pm_volume(t):
        hist = state["cum"].get(t, [])
        deltas = [max(b - a, 0) for a, b in zip(hist, hist[1:])]
        if len(deltas) < 4:
            return None
        base = sorted(deltas[-21:-1])
        nz = [d for d in base if d > 0]
        med = nz[len(nz) // 2] if nz else 0
        return {"bar": deltas[-1], "median": med, "cum": hist[-1], "n": len(deltas)}

    bars = sources.minute_bars(tickers, now)
    misses: dict[str, int] = {}
    n_sig = 0
    for t in tickers:
        prev = (rows.get(t) or {}).get("prev_close")
        if not prev:
            if t not in state["prev"]:
                state["prev"][t] = sources.prev_close_yahoo(t)
            prev = state["prev"][t]
        row = rows.get(t) or {}
        why: list[str] = []
        found = sig.evaluate(t, bars.get(t), prev, rules, rel_volume=sources._num(row.get("rel_volume")),
                             avg_volume=sources._num(row.get("avg_volume")), pm_volume=pm_volume(t), why_not=why)
        if why:
            misses[why[0].split()[0]] = misses.get(why[0].split()[0], 0) + 1
        for s in found:
            n_sig += 1
            if s.score < min_score:
                continue
            key = (t, s.kind)
            if key in state["sent"] or now.timestamp() - state["last"].get(t, 0) < 600:
                continue  # one alert per setup per day, max one per ticker per 10 min
            news, risky = news_for(t)
            if risky and not allow_dilution:
                log.info("skip %s %s: dilution headline", t, s.kind)
                state["sent"].add(key)
                continue
            send(format_signal(s, rows.get(t), news, risky), dry)
            state["sent"].add(key)
            state["last"][t] = now.timestamp()
    log.info("scan %s ET: %d candidates, %d with bars, %d signals | blocked by: %s",
             now.strftime("%H:%M"), len(tickers), len(bars), n_sig,
             ", ".join(f"{k}={v}" for k, v in sorted(misses.items(), key=lambda kv: -kv[1])) or "-")


def session_window(now: datetime, phase: str):
    """pre = 04:00-09:30 ET, rth = 09:30-END_ET. 'auto' picks by the current time.
    Two phases because one GitHub job may run at most 6 hours."""
    if phase not in ("pre", "rth"):
        phase = "pre" if now < at(now, "09:30") else "rth"
    if phase == "pre":
        return phase, at(now, env("PRE_START_ET", "04:00")), at(now, "09:30")
    return phase, at(now, "09:30"), at(now, env("END_ET", "11:00"))


def self_test(now: datetime, dry: bool) -> int:
    """One-shot connectivity check. Error texts never include URLs, so tokens can't leak."""
    rows: dict = {}
    if not env("FINVIZ_TOKEN"):
        fz = "❌ Finviz: FINVIZ_TOKEN secret is empty"
    else:
        try:
            rows = sources.finviz_screener(env("FINVIZ_TOKEN"), env("SCREEN", DEFAULT_SCREEN))
            fz = f"✅ Finviz: screen works ({len(rows)} stocks match right now)"
        except Exception as e:  # noqa: BLE001
            fz = f"❌ Finviz: {e}"
    watch = [t.strip().upper() for t in env("WATCHLIST").split(",") if t.strip()]
    tickers = (sorted(set(rows) | set(watch)) or ["SPY"])[:10]
    try:
        got = sources.minute_bars(tickers, now)
        yb = f"✅ Yahoo: 1-min bars for {len(got)}/{len(tickers)} tickers ({', '.join(got) or 'none'})"
    except Exception as e:  # noqa: BLE001
        yb = f"❌ Yahoo: {type(e).__name__}"
    send("\n".join(["🧪 <b>Faisal's AI – setup test</b>", fz, yb, "✅ Telegram: you're reading this"]), dry)
    log.info("%s | %s", fz, yb)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test", action="store_true", help="check Finviz, Yahoo and Telegram, then exit")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    dry = a.dry_run or not env("TELEGRAM_BOT_TOKEN")
    state = {"sent": set(), "watched": set(), "news": {}, "prev": {}, "last": {}, "cum": {}}
    poll = int(env("POLL_SEC", "60"))
    now = datetime.now(NY)

    if a.test:
        return self_test(now, dry)
    if now.weekday() >= 5:
        log.info("weekend - nothing to do")
        return 0

    if a.once:
        scan(now, state, dry)
        return 0

    phase, start, end = session_window(now, env("PHASE", "auto"))
    # GitHub cron is UTC, so each phase has a summer and a winter schedule; the one that
    # doesn't match today's New York clock exits here in seconds.
    if env("TRIGGER") == "schedule" and not (start - timedelta(minutes=65) <= now <= start + timedelta(minutes=40)):
        log.info("scheduled %s run not for this season (now %s ET) - exiting", phase, now.strftime("%H:%M"))
        return 0
    if now >= end:
        log.info("%s window already over", phase)
        return 0
    if now < start:
        log.info("waiting until %s ET", start.strftime("%H:%M"))
        clock.sleep((start - now).total_seconds())
    label = "pre-market" if phase == "pre" else "regular session"
    send(f"✅ Faisal's AI alerts running ({label}) until {end.strftime('%H:%M')} ET", dry)
    handed_off = False
    while (now := datetime.now(NY)) < end:
        # GitHub's cron can start late or skip a run, so the pre-market job launches the
        # regular-session job itself a few minutes before the open.
        if phase == "pre" and not handed_off and now >= end - timedelta(minutes=4):
            handed_off = start_next_phase()
        try:
            scan(now, state, dry)
        except Exception as e:  # noqa: BLE001 - keep the loop alive
            log.exception("scan failed: %s", e)
        clock.sleep(max(5, poll - (datetime.now(NY) - now).total_seconds()))
    if phase == "pre" and not handed_off:
        start_next_phase()
    return 0


def start_next_phase() -> bool:
    """Dispatch this workflow again for the regular session (GitHub Actions only)."""
    repo, token = env("GITHUB_REPOSITORY"), env("GH_TOKEN")
    if not repo or not token:
        return True
    r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/alerts.yml/dispatches",
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                      json={"ref": "main", "inputs": {"mode": "session", "phase": "rth"}}, timeout=15)
    log.info("regular-session job dispatch: HTTP %s", r.status_code)
    return r.status_code == 204


if __name__ == "__main__":
    sys.exit(main())
