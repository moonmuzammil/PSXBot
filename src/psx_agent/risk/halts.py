"""Persistent loss halts and kill switch (spec §7.2, §11.3). Clearing a halt is always an explicit owner action."""

from __future__ import annotations

from datetime import date, timedelta

from ..core.clock import now_iso
from ..core.config import RiskPolicy
from ..core.ids import new_id
from ..memory.db import Database


def active_halts(db: Database, pid: str | None) -> list[dict]:
    return [dict(r) for r in db.all("SELECT * FROM halt_events WHERE active=1 AND (portfolio_id IS NULL OR portfolio_id=?)", (pid,))]


def raise_halt(db: Database, pid: str | None, kind: str, reason: str, session: date | None = None) -> str:
    existing = db.scalar("SELECT halt_id FROM halt_events WHERE active=1 AND kind=? AND portfolio_id IS ?", (kind, pid))
    if existing:
        return existing
    hid = new_id("HALT")
    db.execute("INSERT INTO halt_events(halt_id, portfolio_id, kind, reason, session_date, active, at) VALUES (?,?,?,?,?,1,?)",
               (hid, pid, kind, reason, session.isoformat() if session else None, now_iso()))
    return hid


def clear_halt(db: Database, halt_id: str, by: str, note: str) -> None:
    if not note.strip():
        raise ValueError("a note explaining why the halt is cleared is required")
    cur = db.execute("UPDATE halt_events SET active=0, cleared_at=?, cleared_by=?, clear_note=? WHERE halt_id=? AND active=1",
                     (now_iso(), by, note, halt_id))
    if cur.rowcount == 0:
        raise KeyError(f"no active halt {halt_id}")


def kill_switch(db: Database, reason: str) -> str:
    return raise_halt(db, None, "KILL_SWITCH", reason)


def _external_flows(db: Database, pid: str, after: str, upto: str) -> int:
    return db.scalar("SELECT COALESCE(SUM(amount),0) FROM cash_ledger WHERE portfolio_id=? AND kind IN ('DEPOSIT','WITHDRAWAL')"
                     " AND session_date > ? AND session_date <= ?", (pid, after, upto))


def evaluate_loss_halts(db: Database, pid: str, session: date, policy: RiskPolicy) -> list[str]:
    """Compare today's equity to the previous session, the last week-end, and the high-water mark. Adjusts for deposits."""
    raised = []
    today = db.one("SELECT equity, hwm FROM equity_snapshots WHERE portfolio_id=? AND session_date=?", (pid, session.isoformat()))
    if today is None:
        return raised
    eq = today["equity"]
    prev = db.one("SELECT session_date, equity FROM equity_snapshots WHERE portfolio_id=? AND session_date < ? ORDER BY session_date DESC LIMIT 1",
                  (pid, session.isoformat()))
    if prev:
        base = prev["equity"] + _external_flows(db, pid, prev["session_date"], session.isoformat())
        if base > 0 and (base - eq) * 10000 > base * policy.daily_loss_halt_bps:
            raised.append(raise_halt(db, pid, "DAILY_LOSS", f"equity fell {(base - eq) / base:.2%} vs previous session", session))
    week_start = session - timedelta(days=session.weekday())
    wk = db.one("SELECT session_date, equity FROM equity_snapshots WHERE portfolio_id=? AND session_date < ? ORDER BY session_date DESC LIMIT 1",
                (pid, week_start.isoformat()))
    if wk:
        base = wk["equity"] + _external_flows(db, pid, wk["session_date"], session.isoformat())
        if base > 0 and (base - eq) * 10000 > base * policy.weekly_loss_halt_bps:
            raised.append(raise_halt(db, pid, "WEEKLY_LOSS", f"equity fell {(base - eq) / base:.2%} vs last week's close", session))
    hwm = today["hwm"]
    if hwm > 0 and (hwm - eq) * 10000 > hwm * policy.drawdown_halt_bps:
        raised.append(raise_halt(db, pid, "DRAWDOWN", f"drawdown {(hwm - eq) / hwm:.2%} from high-water mark", session))
    return raised
