"""Data sources: Finviz Elite (screener + news) and Yahoo Finance (1-minute bars). No AI calls."""
from __future__ import annotations

import csv
import io
import logging
from datetime import datetime, timedelta

import pandas as pd
import requests
import yfinance as yf

log = logging.getLogger(__name__)
NY = "America/New_York"
FINVIZ = "https://elite.finviz.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (faisals-ai-alerts)"}


def _num(v: str | None) -> float | None:
    if v in (None, "", "-"):
        return None
    s = str(v).replace("%", "").replace(",", "").strip()
    mult = {"K": 1e3, "M": 1e6, "B": 1e9}.get(s[-1:].upper(), 1)
    try:
        return float(s[:-1] if mult != 1 else s) * mult
    except ValueError:
        return None


def finviz_screener(token: str, screen: str) -> dict[str, dict]:
    """Run the saved screen (URL params) through Finviz Elite CSV export. Returns {ticker: row}."""
    r = requests.get(f"{FINVIZ}/export.ashx?{screen}&auth={token}", headers=HEADERS, timeout=20)
    if not r.ok:  # never raise requests' own error: its message contains the URL with the token
        raise RuntimeError(f"Finviz export HTTP {r.status_code}")
    if not r.text.lstrip().startswith(("No.", '"No.', "Ticker", '"Ticker')):
        raise RuntimeError("Finviz export returned a non-CSV page (token wrong or expired?)")
    rows = {}
    for row in csv.DictReader(io.StringIO(r.text)):
        t = row.get("Ticker")
        if not t:
            continue
        price, chg = _num(row.get("Price")), _num(row.get("Change"))
        rows[t] = {
            "price": price,
            "change": chg,
            "prev_close": price / (1 + chg / 100) if price and chg is not None else None,
            "float": row.get("Float", ""),
            "short_float": row.get("Short Float", ""),
            "rel_volume": row.get("Relative Volume", ""),
            "volume": row.get("Volume", ""),            # pre-market volume before the open
            "avg_volume": row.get("Average Volume", ""),
        }
    return rows


def headlines(ticker: str, token: str | None, limit: int = 3) -> list[tuple[str, str]]:
    """Latest headlines [(title, url)]: Finviz Elite news export, falling back to Yahoo."""
    if token:
        try:
            r = requests.get(f"{FINVIZ}/news_export.ashx?v=3&t={ticker}&auth={token}", headers=HEADERS, timeout=15)
            if not r.ok:
                raise RuntimeError(f"HTTP {r.status_code}")
            items = [(row.get("Title", ""), row.get("Url", "")) for row in csv.DictReader(io.StringIO(r.text))]
            items = [i for i in items if i[0]]
            if items:
                return items[:limit]
        except Exception as e:  # noqa: BLE001 - never let news break alerts
            log.warning("finviz news %s: %s", ticker, e)
    try:
        out = []
        for n in yf.Ticker(ticker).news[:limit]:
            c = n.get("content", n)
            url = (c.get("canonicalUrl") or {}).get("url") or c.get("link", "")
            out.append((c.get("title", ""), url))
        return [i for i in out if i[0]]
    except Exception as e:  # noqa: BLE001
        log.warning("yahoo news %s: %s", ticker, e)
        return []


def prev_close_yahoo(ticker: str) -> float | None:
    try:
        return float(yf.Ticker(ticker).fast_info["previous_close"])
    except Exception:  # noqa: BLE001
        return None


def minute_bars(tickers: list[str], now: datetime) -> dict[str, pd.DataFrame]:
    """Today's 1-min bars incl. pre-market, one batched request. Drops the still-forming bar."""
    if not tickers:
        return {}
    df = yf.download(tickers, period="1d", interval="1m", prepost=True, group_by="ticker",
                     auto_adjust=False, progress=False, threads=True)
    out = {}
    for t in tickers:
        try:
            sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
        except KeyError:
            continue
        sub = sub.dropna(subset=["Close"])
        if sub.empty:
            continue
        sub.index = sub.index.tz_convert(NY) if sub.index.tz else sub.index.tz_localize("UTC").tz_convert(NY)
        sub = sub[sub.index + timedelta(minutes=1) <= now]  # closed bars only
        out[t] = sub[["Open", "High", "Low", "Close", "Volume"]]
    return out
