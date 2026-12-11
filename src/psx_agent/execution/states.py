"""Order state machine (spec §11.2). Proposals and acknowledgements are never treated as fills."""

from __future__ import annotations

from enum import StrEnum

from ..core.clock import now_iso
from ..memory.db import Database


class OrderState(StrEnum):
    PROPOSED = "PROPOSED"
    GUARD_APPROVED = "GUARD_APPROVED"
    OWNER_APPROVED = "OWNER_APPROVED"
    SUBMISSION_PENDING = "SUBMISSION_PENDING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"


S = OrderState
ALLOWED: dict[OrderState, set[OrderState]] = {
    S.PROPOSED: {S.GUARD_APPROVED, S.REJECTED, S.CANCELLED},
    S.GUARD_APPROVED: {S.OWNER_APPROVED, S.SUBMISSION_PENDING, S.CANCELLED, S.REJECTED},
    S.OWNER_APPROVED: {S.SUBMISSION_PENDING, S.CANCELLED, S.PARTIAL, S.FILLED, S.EXPIRED},
    S.SUBMISSION_PENDING: {S.ACKNOWLEDGED, S.REJECTED, S.UNKNOWN},
    S.ACKNOWLEDGED: {S.PARTIAL, S.FILLED, S.CANCELLED, S.EXPIRED, S.UNKNOWN},
    S.PARTIAL: {S.PARTIAL, S.FILLED, S.CANCELLED, S.EXPIRED, S.UNKNOWN},
    S.UNKNOWN: {S.ACKNOWLEDGED, S.PARTIAL, S.FILLED, S.CANCELLED, S.REJECTED, S.EXPIRED},
    S.FILLED: set(),
    S.CANCELLED: set(),
    S.REJECTED: set(),
    S.EXPIRED: set(),
}
TERMINAL = {S.FILLED, S.CANCELLED, S.REJECTED, S.EXPIRED}


class IllegalTransition(RuntimeError):
    pass


def transition(db: Database, order_id: str, to: OrderState, note: str | None = None) -> None:
    cur = db.scalar("SELECT state FROM orders WHERE order_id=?", (order_id,))
    if cur is None:
        raise KeyError(order_id)
    frm = OrderState(cur)
    if to not in ALLOWED[frm]:
        raise IllegalTransition(f"{order_id}: {frm} -> {to} not allowed")
    now = now_iso()
    db.execute("UPDATE orders SET state=?, updated_at=? WHERE order_id=?", (str(to), now, order_id))
    if to in TERMINAL:
        db.execute("UPDATE orders SET reserved_cash=0 WHERE order_id=?", (order_id,))
    db.execute("INSERT INTO order_events(order_id, from_state, to_state, note, at) VALUES (?,?,?,?,?)", (order_id, str(frm), str(to), note, now))
