"""Time helpers. Persist UTC ISO-8601; display Asia/Karachi."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

PKT = ZoneInfo("Asia/Karachi")


class Clock:
    """Injectable clock so tests and backtests control 'now'."""

    def __init__(self, fixed: datetime | None = None):
        self._fixed = fixed

    def now(self) -> datetime:
        if self._fixed is not None:
            return self._fixed
        return datetime.now(UTC)

    def today_pkt(self) -> date:
        return self.now().astimezone(PKT).date()


def utc_iso(dt: datetime | None = None) -> str:
    dt = dt or datetime.now(UTC)
    if dt.tzinfo is None:
        raise ValueError("naive datetime; attach a timezone")
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def now_iso() -> str:
    return utc_iso(datetime.now(UTC))


def parse_date(value: str) -> date:
    """Parse common PSX date formats: 2026-12-11, 11-Dec-2026, 14DEC2026 (PSX closing files), 11/12/2026 (d/m/y), Dec 11, 2026."""
    v = value.strip()
    for f in ("%Y-%m-%d", "%d-%b-%Y", "%d-%b-%y", "%d%b%Y", "%d%b%y", "%d/%m/%Y", "%b %d, %Y", "%d %b %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v, f).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognised date: {value!r}")
