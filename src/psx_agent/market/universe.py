"""Point-in-time eligible and liquid universe (spec §6.2 step 1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..core.config import Settings
from ..core.money import to_paisa
from ..memory.db import Database
from ..research.pit import PointInTime
from ..shariah.eligibility import status_on


@dataclass
class UniverseMember:
    symbol: str
    sector: str | None
    eligible: bool
    shariah: str
    reasons: list[str] = field(default_factory=list)
    last_session: str | None = None
    atv20_pkr: float | None = None


def build_universe(db: Database, pit: PointInTime, settings: Settings) -> list[UniverseMember]:
    as_of: date = pit.as_of
    latest = pit.latest_session()
    min_hist = int(settings.get("universe", "min_history_sessions", 60))
    min_atv = to_paisa(settings.get("universe", "min_avg_daily_value_pkr", "2000000")) / 100
    out = []
    for inst in db.all("SELECT * FROM instruments WHERE kind='EQUITY' ORDER BY symbol"):
        sym = inst["symbol"]
        reasons = []
        sh, _ = status_on(db, sym, as_of)
        if sh != "COMPLIANT":
            reasons.append(f"SHARIAH_{sh}")
        if inst["status"] != "ACTIVE":
            reasons.append(f"STATUS_{inst['status']}")
        df = pit.features(sym)
        last_session = None if df.empty else df["session_date"].iloc[-1]
        atv = None
        if df.empty or len(df) < min_hist:
            reasons.append("INSUFFICIENT_HISTORY")
        else:
            if last_session != latest:
                reasons.append("STALE_DATA")
            atv = float(df["atv20"].iloc[-1]) if df["atv20"].notna().iloc[-1] else None
            if atv is None or atv < min_atv:
                reasons.append("ILLIQUID")
        out.append(UniverseMember(sym, inst["sector"], not reasons, str(sh), reasons, last_session, atv))
    return out
