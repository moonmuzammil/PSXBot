"""What a Stockify signal may and may not be used for (spec §4.3, §7.1, §11.4)."""

from __future__ import annotations

from dataclasses import dataclass

from ...memory.db import Database
from .lifecycle import current


@dataclass(frozen=True)
class SignalUse:
    tradeable: bool
    reasons: tuple[str, ...]


def trade_eligibility(db: Database, signal_id: str) -> SignalUse:
    """A signal can seed a BUY candidate only if it is a confirmed, active, long call with entry and stop.
    Even then it is evaluated independently by strategies and the guard; it is never copied blindly."""
    s = current(db, signal_id)
    reasons = []
    if s["side"] != "LONG":
        reasons.append("SHORT_CALL_RESEARCH_ONLY")
    if s["state"] != "ACTIVE":
        reasons.append(f"STATE_{s['state']}")
    if not s["confirmed"]:
        reasons.append("NOT_CONFIRMED")
    if s["entry_low"] is None:
        reasons.append("MISSING_ENTRY")
    if s["stop"] is None:
        reasons.append("MISSING_STOP")
    if not db.scalar("SELECT 1 FROM instruments WHERE symbol=?", (s["symbol"],)):
        reasons.append("UNKNOWN_SYMBOL")
    return SignalUse(not reasons, tuple(reasons))
