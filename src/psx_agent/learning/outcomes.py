"""Outcome labelling (spec §9.1 steps 1-2). Decisions are frozen; outcomes are stored separately.

PENDING rows are re-evaluated until they resolve; a resolved outcome is never rewritten.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date

from ..core.clock import now_iso
from ..core.context import App
from ..core.ids import new_id
from ..core.money import pct_of
from .simulate import simulate


def notional(app: App) -> int:
    return pct_of(app.settings.initial_capital, app.settings.risk.max_stock_exposure_bps)


def label_outcomes(app: App, as_of: date, namespace_like: str = "%") -> dict[str, int]:
    db = app.db
    stats: dict[str, int] = {}
    rows = db.all(
        "SELECT d.* FROM decisions d LEFT JOIN outcomes o USING(decision_id) WHERE d.action='BUY_CANDIDATE' AND d.namespace LIKE ?"
        " AND d.as_of_date < ? AND (o.outcome_id IS NULL OR o.status='PENDING')",
        (namespace_like, as_of.isoformat()),
    )
    n = notional(app)
    with db.tx():
        for d in rows:
            sim = simulate(db, app.settings.fees, d["symbol"], date.fromisoformat(d["as_of_date"]), d["entry_high"], d["stop"],
                           d["target"], d["horizon_sessions"] or 10, as_of, n)
            detail = asdict(sim) | {"notional": n, "fee_schedule_verified": app.settings.fees.verified}
            db.execute(
                "INSERT INTO outcomes(outcome_id, decision_id, status, exit_reason, entry_price, exit_price, sessions_held, gross_return_bps,"
                " net_return_bps, r_multiple_x100, mfe_bps, mae_bps, detail_json, labelled_at, horizon_end) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(decision_id) DO UPDATE SET status=excluded.status, exit_reason=excluded.exit_reason,"
                " entry_price=excluded.entry_price, exit_price=excluded.exit_price, sessions_held=excluded.sessions_held,"
                " gross_return_bps=excluded.gross_return_bps, net_return_bps=excluded.net_return_bps, r_multiple_x100=excluded.r_multiple_x100,"
                " mfe_bps=excluded.mfe_bps, mae_bps=excluded.mae_bps, detail_json=excluded.detail_json, labelled_at=excluded.labelled_at,"
                " horizon_end=excluded.horizon_end WHERE outcomes.status='PENDING'",
                (new_id("OUT"), d["decision_id"], sim.status, sim.exit_reason, sim.entry_price, sim.exit_price, sim.sessions_held,
                 sim.gross_bps, sim.net_bps, sim.r_x100, sim.mfe_bps, sim.mae_bps, json.dumps(detail), now_iso(), sim.horizon_end),
            )
            stats[sim.status] = stats.get(sim.status, 0) + 1
    return stats
