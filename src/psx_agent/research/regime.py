"""Market regime from actual data (index trend + breadth), never from an LLM guess (spec §6.2 step 2)."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

from ..memory.db import Database
from .pit import PointInTime


@dataclass
class Regime:
    label: str                 # BULL | NEUTRAL | BEAR | UNKNOWN
    index_symbol: str | None
    index_above_sma50: bool | None
    sma50_above_sma200: bool | None
    breadth_above_sma50: float | None
    high_volatility: bool | None
    basis: str

    def to_dict(self) -> dict:
        return asdict(self)


def detect_regime(db: Database, pit: PointInTime, universe_symbols: list[str], index_symbol: str | None = None) -> Regime:
    idx = index_symbol or db.scalar("SELECT symbol FROM instruments WHERE kind='INDEX' ORDER BY symbol LIMIT 1")
    above = s50_200 = hv = None
    if idx:
        f = pit.features(idx)
        if len(f) >= 60:
            last = f.iloc[-1]
            above = bool(last["close"] > last["sma50"]) if pd.notna(last["sma50"]) else None
            if pd.notna(last["sma200"]):
                s50_200 = bool(last["sma50"] > last["sma200"])
            atrp = f["atr_pct"].dropna()
            if len(atrp) > 120:
                hv = bool(atrp.iloc[-1] > atrp.iloc[-250:].quantile(0.8))
    vals = []
    for s in universe_symbols:
        last = pit.last(s)
        if last is not None and pd.notna(last.get("sma50")):
            vals.append(last["close"] > last["sma50"])
    breadth = (sum(vals) / len(vals)) if vals else None
    if above is None and breadth is None:
        return Regime("UNKNOWN", idx, None, None, None, None, "no index or breadth data")
    bull_votes = sum(x is True for x in (above, s50_200)) + (1 if breadth is not None and breadth >= 0.55 else 0)
    bear_votes = sum(x is False for x in (above, s50_200)) + (1 if breadth is not None and breadth <= 0.35 else 0)
    label = "BULL" if bull_votes >= 2 and bear_votes == 0 else "BEAR" if bear_votes >= 2 else "NEUTRAL"
    basis = f"index {idx or 'n/a'}; breadth over {len(vals)} symbols"
    return Regime(label, idx, above, s50_200, breadth, hv, basis)
