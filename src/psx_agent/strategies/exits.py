"""Exit rules for open positions, evaluated after the close (spec §6.2 step 7). Stops/targets are handled by the broker model."""

from __future__ import annotations

from datetime import date

import pandas as pd

from ..memory.db import Database
from ..research.pit import PointInTime


def exit_reason(db: Database, pid: str, symbol: str, as_of: date, pit: PointInTime) -> str | None:
    plan = db.one("SELECT * FROM position_plans WHERE portfolio_id=? AND symbol=?", (pid, symbol))
    if plan is None:
        return None
    if plan["exit_by"] and as_of.isoformat() >= plan["exit_by"]:
        return "TIME_EXIT"
    last = pit.last(symbol)
    if last is None:
        return None
    if plan["bucket"] == "SWING" and pd.notna(last.get("sma50")) and last["close"] < last["sma50"]:
        return "TREND_EXIT"
    if plan["bucket"] == "MEDIUM" and pd.notna(last.get("sma100")) and last["close"] < last["sma100"]:
        return "TREND_EXIT"
    return None
