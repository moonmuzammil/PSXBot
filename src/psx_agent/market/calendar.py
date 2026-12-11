"""Trading calendar: versioned, effective-dated, owner-maintained (spec §12)."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import StrEnum
from importlib import resources

from ..core.clock import PKT, now_iso
from ..memory.db import Database


class SessionStatus(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    UNKNOWN = "UNKNOWN"   # calendar missing or expired: blocks orders


@dataclass(frozen=True)
class Calendar:
    version: str
    effective_from: date
    valid_until: date
    verified: bool
    mon_thu: tuple[tuple[time, time], ...]
    friday: tuple[tuple[time, time], ...]
    holidays: frozenset[date]
    overrides: dict[date, tuple[tuple[time, time], ...]]

    @classmethod
    def from_dict(cls, d: dict) -> Calendar:
        def sess(lst):
            return tuple((time.fromisoformat(a), time.fromisoformat(b)) for a, b in lst)

        return cls(
            version=d["version"],
            effective_from=date.fromisoformat(d["effective_from"]),
            valid_until=date.fromisoformat(d["valid_until"]),
            verified=bool(d.get("verified")),
            mon_thu=sess(d["sessions"]["mon_thu"]),
            friday=sess(d["sessions"]["friday"]),
            holidays=frozenset(date.fromisoformat(x) for x in d["sessions"].get("holidays", [])),
            overrides={date.fromisoformat(o["date"]): sess(o["sessions"]) for o in d.get("overrides", [])},
        )

    def covers(self, d: date) -> bool:
        return self.effective_from <= d <= self.valid_until

    def sessions_on(self, d: date) -> tuple[tuple[time, time], ...] | None:
        """None = unknown (outside calendar validity)."""
        if not self.covers(d):
            return None
        if d in self.overrides:
            return self.overrides[d]
        if d in self.holidays or d.weekday() >= 5:
            return ()
        return self.friday if d.weekday() == 4 else self.mon_thu

    def is_trading_day(self, d: date) -> bool | None:
        s = self.sessions_on(d)
        return None if s is None else bool(s)

    def status_at(self, when: datetime) -> SessionStatus:
        local = when.astimezone(PKT)
        s = self.sessions_on(local.date())
        if s is None:
            return SessionStatus.UNKNOWN
        t = local.time()
        return SessionStatus.OPEN if any(a <= t < b for a, b in s) else SessionStatus.CLOSED


def default_calendar_dict() -> dict:
    return tomllib.loads(resources.files("psx_agent.defaults").joinpath("calendar.toml").read_text("utf-8"))


def load_calendar_into_db(db: Database, d: dict) -> Calendar:
    cal = Calendar.from_dict(d)  # validates
    db.execute(
        "INSERT INTO market_calendars(version, effective_from, valid_until, verified, content_json, loaded_at) VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(version) DO UPDATE SET effective_from=excluded.effective_from, valid_until=excluded.valid_until,"
        " verified=excluded.verified, content_json=excluded.content_json, loaded_at=excluded.loaded_at",
        (cal.version, cal.effective_from.isoformat(), cal.valid_until.isoformat(), int(cal.verified), json.dumps(d), now_iso()),
    )
    return cal


def active_calendar(db: Database, on: date) -> Calendar | None:
    r = db.one(
        "SELECT content_json FROM market_calendars WHERE effective_from <= ? AND valid_until >= ? ORDER BY effective_from DESC, loaded_at DESC LIMIT 1",
        (on.isoformat(), on.isoformat()),
    )
    return Calendar.from_dict(json.loads(r["content_json"])) if r else None


def ensure_default_calendar(db: Database) -> None:
    if db.scalar("SELECT COUNT(*) FROM market_calendars") == 0:
        load_calendar_into_db(db, default_calendar_dict())
