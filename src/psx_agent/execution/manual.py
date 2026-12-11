"""Manual ticket workflow (spec §11.1 MANUAL): the owner places the order in Trade-Flair and reports the actual fill."""

from __future__ import annotations

import json
from datetime import date

from ..core.config import Settings
from ..core.money import fmt
from ..memory.db import Database
from .paper import record_fill
from .states import OrderState, transition


def ticket_text(db: Database, order_id: str, settings: Settings) -> str:
    o = db.one("SELECT * FROM orders WHERE order_id=?", (order_id,))
    plan = json.loads(o["plan_json"])
    lines = [
        f"MANUAL ORDER TICKET {o['order_id']}  (enter yourself in MMK Trade-Flair; this app sends nothing)",
        f"  {o['side']} {o['qty']} {o['symbol']} LIMIT {fmt(o['limit_price'])}   valid through {o['valid_until']}",
    ]
    if plan.get("stop"):
        lines.append(f"  Plan: stop {fmt(plan['stop'])}, target {fmt(plan['target'])}, horizon {plan.get('horizon_sessions')} sessions")
    if plan.get("warnings"):
        lines.append(f"  Warnings: {', '.join(plan['warnings'])}")
    if not settings.fees.verified:
        lines.append("  Fee estimate uses an UNVERIFIED schedule.")
    lines.append(f"  After it fills: psx-agent manual fill {o['order_id']} --qty N --price P --date YYYY-MM-DD [--fees F]")
    return "\n".join(lines)


def mark_entered(db: Database, order_id: str) -> None:
    transition(db, order_id, OrderState.OWNER_APPROVED, "owner entered the order in the broker app")


def report_fill(db: Database, settings: Settings, order_id: str, qty: int, price: int, session: date, fees: int | None) -> None:
    o = dict(db.one("SELECT * FROM orders WHERE order_id=?", (order_id,)))
    if o["state"] == "GUARD_APPROVED":
        mark_entered(db, order_id)
        o = dict(db.one("SELECT * FROM orders WHERE order_id=?", (order_id,)))
    if qty <= 0 or qty > o["qty"] - o["filled_qty"]:
        raise ValueError(f"fill qty {qty} exceeds remaining {o['qty'] - o['filled_qty']}")
    record_fill(db, settings, o, qty, price, session, "MANUAL_IMPORT", "OWNER_REPORTED_FILL", fee_override=fees)


def cancel(db: Database, order_id: str, note: str) -> None:
    transition(db, order_id, OrderState.CANCELLED, note)
