"""Entry-signal rules. Pure functions: no network, no clock -> fully unit-testable.

Strong-momentum mode (default): only breakouts that pass ALL momentum gates are alerted.
"""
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
    min_gap_pct: float = 10.0      # must still be >= this % above prior close
    vol_mult: float = 3.0          # signal-bar volume vs median of previous 20 bars
    min_rel_volume: float = 2.0    # day's relative volume (Finviz), when known
    min_close_pos: float = 0.70    # signal bar must close in the top 30% of its range
    require_ema_trend: bool = True # close > EMA9 > EMA20 on 1-min
    enable_vwap_reclaim: bool = False  # pullback setup: off in strong mode
    reclaim_vol_mult: float = 2.0
    max_risk_pct: float = 8.0      # skip setups whose stop is further away than this
    tp1_r: float = 1.5             # take-profits as multiples of risk (R)
    tp2_r: float = 3.0
    orb_minutes: int = 5           # opening-range length
    reclaim_lookback: int = 10     # bars to look back for a dip under VWAP
    # Pre-market entries (04:00-09:29 ET): thinner book, so extra liquidity gates
    enable_premarket: bool = True
    pm_min_bars: int = 15          # pre-market candles needed before a "high" means anything
    pm_min_bar_volume: int = 10_000    # shares on the signal candle
    pm_min_volume: int = 100_000       # total pre-market shares so far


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
    score: int = 0
    premarket: bool = False


def vwap(bars: pd.DataFrame) -> pd.Series:
    """VWAP over all of today's bars (pre-market included)."""
    typical = (bars["High"] + bars["Low"] + bars["Close"]) / 3
    cum_vol = bars["Volume"].cumsum()
    return (typical * bars["Volume"]).cumsum() / cum_vol.where(cum_vol > 0)


def dilution_flags(headlines: list[str]) -> list[str]:
    return [h for h in headlines if DILUTION_RE.search(h)]


def _plan(ticker, kind, price, stop, rules, why, score) -> Signal | None:
    risk = price - stop
    if risk <= 0 or risk / price * 100 > rules.max_risk_pct:
        return None
    return Signal(ticker=ticker, kind=kind, price=round(price, 2),
                  entry=(round(price, 2), round(price * 1.01, 2)),  # don't chase >1% above trigger
                  stop=round(stop, 2), tp1=round(price + rules.tp1_r * risk, 2),
                  tp2=round(price + rules.tp2_r * risk, 2), why=[w for w in why if w], score=score)


def momentum_score(gap: float, vol_x: float, rel_vol: float | None, close_pos: float) -> int:
    """0-100 summary shown in the alert (gates decide; the score only ranks)."""
    s = min(gap, 40) / 40 * 30 + min(vol_x, 10) / 10 * 30 + min(close_pos, 1) * 15
    s += (min(rel_vol, 10) / 10 * 25) if rel_vol else 12
    return int(round(s))


def evaluate(ticker: str, bars: pd.DataFrame, prev_close: float, rules: Rules = Rules(),
             rel_volume: float | None = None) -> list[Signal]:
    """Check today's 1-minute bars (America/New_York index, last row = last CLOSED bar)."""
    if bars is None or len(bars) < 3 or not prev_close:
        return []
    bars = bars.copy()
    bars["vwap"] = vwap(bars)
    bars["ema9"] = bars["Close"].ewm(span=9, adjust=False).mean()
    bars["ema20"] = bars["Close"].ewm(span=20, adjust=False).mean()
    last, prev = bars.iloc[-1], bars.iloc[-2]
    now = bars.index[-1].time()

    # ---- momentum gates (all must pass) ----
    gap = (last["Close"] / prev_close - 1) * 100
    if gap < rules.min_gap_pct:
        return []
    is_pm = now < time(9, 30)
    # Day relative volume is meaningless before the open (partial volume); pre-market uses
    # absolute pre-market volume gates instead.
    if not is_pm and rel_volume is not None and rel_volume < rules.min_rel_volume:
        return []
    rng = last["High"] - last["Low"]
    close_pos = (last["Close"] - last["Low"]) / rng if rng > 0 else 1.0
    if close_pos < rules.min_close_pos or last["Close"] <= last["Open"]:
        return []  # weak candle: green and closing near its high only
    if rules.require_ema_trend and not (last["Close"] > last["ema9"] > last["ema20"]):
        return []
    if last["Close"] <= last["vwap"]:
        return []

    med = bars["Volume"].iloc[-21:-1].median()
    vol_x = last["Volume"] / med if med and med > 0 else 0.0
    score = momentum_score(gap, vol_x, rel_volume, close_pos)
    common = [f"Volume {vol_x:.1f}x normal",
              f"RelVol {rel_volume:.1f}" if rel_volume is not None else "",
              f"Gap +{gap:.1f}%", f"Strong close ({close_pos:.0%} of bar)",
              "EMA9 > EMA20" if rules.require_ema_trend else "", f"Above VWAP {last['vwap']:.2f}"]

    pre = bars.between_time("04:00", "09:29")
    rth = bars.between_time("09:30", "15:59")
    out: list[Signal | None] = []

    # 0) PRE-MARKET entry: close breaks to a new pre-market high (04:00-09:29 ET)
    if is_pm and rules.enable_premarket and vol_x >= rules.vol_mult:
        earlier = pre.iloc[:-1]
        pm_vol = pre["Volume"].sum()
        if (len(earlier) >= rules.pm_min_bars and last["Volume"] >= rules.pm_min_bar_volume
                and pm_vol >= rules.pm_min_volume):
            hod = earlier["High"].max()
            if prev["Close"] <= hod < last["Close"]:
                s = _plan(ticker, "BREAKOUT TO NEW PRE-MARKET HIGH", last["Close"], last["Low"] - 0.01, rules,
                          [f"New pre-market high above {hod:.2f}", f"Pre-market volume {pm_vol / 1000:,.0f}K",
                           *[c for c in common if not c.startswith("RelVol")]], score)
                if s:
                    s.premarket = True
                out.append(s)

    # 1) Pre-market high breakout (regular session only)
    if now >= time(9, 30) and len(pre) and vol_x >= rules.vol_mult:
        pmh = pre["High"].max()
        if prev["Close"] <= pmh < last["Close"]:
            out.append(_plan(ticker, "PRE-MARKET HIGH BREAKOUT", last["Close"], last["Low"] - 0.01, rules,
                             [f"Broke pre-market high {pmh:.2f}", *common], score))

    # 2) Opening-range breakout
    if len(rth) > rules.orb_minutes and vol_x >= rules.vol_mult:
        orh = rth["High"].iloc[: rules.orb_minutes].max()
        if prev["Close"] <= orh < last["Close"]:
            out.append(_plan(ticker, f"{rules.orb_minutes}-MIN OPENING RANGE BREAKOUT", last["Close"],
                             last["Low"] - 0.01, rules, [f"Broke opening-range high {orh:.2f}", *common], score))

    # 3) VWAP reclaim after a pullback (off by default in strong mode)
    if rules.enable_vwap_reclaim and now >= time(9, 40) and len(rth) >= rules.reclaim_lookback:
        win = bars.iloc[-rules.reclaim_lookback - 1 : -1]
        if (win["Close"] < win["vwap"]).any() and prev["Close"] <= prev["vwap"] and vol_x >= rules.reclaim_vol_mult:
            out.append(_plan(ticker, "VWAP RECLAIM (pullback entry)", last["Close"], win["Low"].min() - 0.01,
                             rules, ["Pulled back under VWAP and reclaimed it", *common], score))

    return [s for s in out if s]
