"""Session arithmetic for settlement and order validity, using the calendar where it is known."""

from __future__ import annotations

from datetime import date, timedelta

from ..memory.db import Database
from .calendar import active_calendar


def next_sessions(db: Database, d: date, n: int) -> list[date]:
    """The next n trading sessions after d. Uses known market dates first, then the calendar, then weekdays."""
    out: list[date] = []
    known = [date.fromisoformat(r[0]) for r in db.all(
        "SELECT DISTINCT session_date FROM market_bars WHERE session_date > ? ORDER BY session_date LIMIT ?", (d.isoformat(), n))]
    out.extend(known)
    cur = out[-1] if out else d
    while len(out) < n:
        cur += timedelta(days=1)
        cal = active_calendar(db, cur)
        ok = cal.is_trading_day(cur) if cal else None
        if ok is None:
            ok = cur.weekday() < 5
        if ok:
            out.append(cur)
    return out


def add_sessions(db: Database, d: date, n: int) -> date:
    return d if n <= 0 else next_sessions(db, d, n)[-1]
