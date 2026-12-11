"""Entry-signal rules. Pure functions: no network, no clock -> fully unit-testable."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import time

import pandas as pd

# Headlines that mean new shares are coming -> supply caps the move.
DILUTION_RE = re.compile(
    r"\b(offering|priced|registered direct|at-the-market|atm program|warrants?|"
    r"reverse (stock )?split|dilut\w*|s-1|s-3|424b\d?)\b",
    re.I,
)


@dataclass
class Rules:
    min_gap_pct: float = 3.0     # stock must still be this % above prior close
    vol_mult: float = 2.0        # signal-bar volume vs median of previous 20 bars
    reclaim_vol_mult: float = 1.5
    max_risk_pct: float = 8.0    # skip setups whose stop is further away than this
    tp1_r: float = 1.5           # take-profits as multiples of risk (R)
    tp2_r: float = 3.0
    orb_minutes: int = 5         # opening-range length
    reclaim_lookback: int = 10   # bars to look back for a dip under VWAP


@dataclass
class Signal:
    ticker: str
    kind: str
    price: float
    entry: tuple[float, float]
    stop: float
    tp1: float
    tp2: float
    why: list[str] = field(default_factory=list)


def vwap(bars: pd.DataFrame) -> pd.Series:
    """VWAP over all of today's bars (pre-market included)."""
    typical = (bars["High"] + bars["Low"] + bars["Close"]) / 3
    cum_vol = bars["Volume"].cumsum()
    return (typical * bars["Volume"]).cumsum() / cum_vol.where(cum_vol > 0)


def dilution_flags(headlines: list[str]) -> list[str]:
    return [h for h in headlines if DILUTION_RE.search(h)]


def _plan(ticker: str, kind: str, price: float, stop: float, rules: Rules, why: list[str]) -> Signal | None:
    risk = price - stop
    if risk <= 0 or risk / price * 100 > rules.max_risk_pct:
        return None
    return Signal(
        ticker=ticker,
        kind=kind,
        price=round(price, 2),
        entry=(round(price, 2), round(price * 1.01, 2)),  # don't chase >1% above trigger
        stop=round(stop, 2),
        tp1=round(price + rules.tp1_r * risk, 2),
        tp2=round(price + rules.tp2_r * risk, 2),
        why=[w for w in why if w],
    )


def evaluate(ticker: str, bars: pd.DataFrame, prev_close: float, rules: Rules = Rules()) -> list[Signal]:
    """Check today's 1-minute bars (America/New_York index, last row = last CLOSED bar)."""
    if bars is None or len(bars) < 3 or not prev_close:
        return []
    bars = bars.copy()
    bars["vwap"] = vwap(bars)
    last, prev = bars.iloc[-1], bars.iloc[-2]
    now = bars.index[-1].time()

    gap = (last["Close"] / prev_close - 1) * 100
    if gap < rules.min_gap_pct:
        return []

    med = bars["Volume"].iloc[-21:-1].median()
    vol_x = last["Volume"] / med if med and med > 0 else 0.0
    above_vwap = last["Close"] > last["vwap"]
    common = [f"Volume {vol_x:.1f}x normal", f"Above VWAP {last['vwap']:.2f}", f"Gap +{gap:.1f}%"]

    pre = bars.between_time("04:00", "09:29")
    rth = bars.between_time("09:30", "15:59")
    out: list[Signal | None] = []

    # 1) Pre-market high breakout (regular session only)
    if now >= time(9, 30) and len(pre):
        pmh = pre["High"].max()
        if prev["Close"] <= pmh < last["Close"] and vol_x >= rules.vol_mult and above_vwap:
            out.append(_plan(ticker, "PRE-MARKET HIGH BREAKOUT", last["Close"], last["Low"] - 0.01, rules,
                             [f"Broke pre-market high {pmh:.2f}", *common]))

    # 2) Opening-range breakout
    if len(rth) > rules.orb_minutes:
        orh = rth["High"].iloc[: rules.orb_minutes].max()
        if prev["Close"] <= orh < last["Close"] and vol_x >= rules.vol_mult and above_vwap:
            out.append(_plan(ticker, f"{rules.orb_minutes}-MIN OPENING RANGE BREAKOUT", last["Close"],
                             last["Low"] - 0.01, rules, [f"Broke opening-range high {orh:.2f}", *common]))

    # 3) VWAP reclaim after a pullback (gap still holding)
    if now >= time(9, 40) and len(rth) >= rules.reclaim_lookback:
        win = bars.iloc[-rules.reclaim_lookback - 1 : -1]
        dipped = (win["Close"] < win["vwap"]).any()
        if dipped and prev["Close"] <= prev["vwap"] and above_vwap and vol_x >= rules.reclaim_vol_mult:
            out.append(_plan(ticker, "VWAP RECLAIM (pullback entry)", last["Close"], win["Low"].min() - 0.01,
                             rules, ["Pulled back under VWAP and reclaimed it", *common]))

    return [s for s in out if s]
