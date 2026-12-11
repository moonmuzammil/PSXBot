"""Stockify source scoring (spec §4.3): every call counts — untriggered, unresolved and ambiguous ones included."""

from __future__ import annotations

from datetime import date

from ..core.context import App
from ..ingestion.stockify.lifecycle import current
from .metrics import stats_from_rows
from .outcomes import notional
from .simulate import simulate


def score_source(app: App, as_of: date, source_id: str | None = None) -> dict:
    db = app.db
    q = "SELECT signal_id FROM signals WHERE side='LONG' AND published_at < ?"
    p: list = [as_of.isoformat()]
    if source_id:
        q += " AND source_id=?"
        p.append(source_id)
    rows, missing, short_calls = [], 0, db.scalar("SELECT COUNT(*) FROM signals WHERE side='SHORT'")
    by_horizon: dict[str, list] = {}
    for r in db.all(q, p):
        s = current(db, r["signal_id"])
        if s["entry_high"] is None or s["stop"] is None or not s["targets"]:
            missing += 1
            continue
        if not db.scalar("SELECT 1 FROM market_bars WHERE symbol=? LIMIT 1", (s["symbol"],)):
            missing += 1
            continue
        sim = simulate(db, app.settings.fees, s["symbol"], date.fromisoformat(s["published_at"]) , s["entry_high"], s["stop"],
                       s["targets"][0], s["horizon_sessions"] or 20, as_of, notional(app))
        row = {"status": sim.status, "net_return_bps": sim.net_bps, "r_multiple_x100": sim.r_x100}
        rows.append(row)
        h = "short (<=10 sessions)" if (s["horizon_sessions"] or 20) <= 10 else "swing (11-30)" if (s["horizon_sessions"] or 20) <= 30 else "medium (>30)"
        by_horizon.setdefault(h, []).append(row)
    total = len(rows) + missing
    overall = stats_from_rows(source_id or "all sources", rows)
    return {
        "calls_total": total, "calls_scored": len(rows), "calls_missing_levels_or_data": missing, "short_calls_research_only": short_calls,
        "coverage": round(len(rows) / total, 3) if total else None,
        "entry_availability": round(1 - overall.not_triggered / len(rows), 3) if rows else None,
        "overall": overall.to_dict(), "by_horizon": {h: stats_from_rows(h, rs).to_dict() for h, rs in by_horizon.items()},
        "note": "measured from daily bars with the call's own levels and simulated costs; not the group's reputation",
    }
