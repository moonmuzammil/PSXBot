"""One trading session of the paper (or manual-ticket) workflow, run after the close.

Order of work: (1) fills for the session, (2) mark, reconcile, halts, (3) exits for next session,
(4) research -> sizing -> guard -> new orders for next session. Every step is journaled.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date

from ..core.context import App
from ..core.modes import Mode
from ..portfolio.ledger import ensure_portfolio, mark, positions, reconcile
from ..research.pit import PointInTime
from ..risk.guard import OrderIntent, check, record
from ..risk.halts import evaluate_loss_halts
from ..risk.sizing import SizingInputs, size_position
from ..strategies.base import StrategySpec
from ..strategies.engine import run_research
from ..strategies.exits import exit_reason
from .base import get_adapter_caps
from .paper import check_intraday, create_order, process_session
from .states import OrderState


@dataclass
class SessionReport:
    session: str
    namespace: str
    fills: list = field(default_factory=list)
    expired: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    halts: list = field(default_factory=list)
    reconciliation: dict = field(default_factory=dict)
    equity: int = 0
    orders: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    exits: list = field(default_factory=list)
    run_id: str | None = None
    regime: str | None = None


def run_session(app: App, session: date, namespace: str = "PAPER", max_new: int = 3, pit: PointInTime | None = None,
                specs: list[StrategySpec] | None = None, entry_valid_sessions: int = 2) -> SessionReport:
    db, st = app.db, app.settings
    mode = Mode.MANUAL if namespace == "MANUAL" else Mode.PAPER if app.settings.mode != Mode.RESEARCH_ONLY else Mode.RESEARCH_ONLY
    caps = get_adapter_caps(Mode.PAPER if namespace.startswith("BT:") else mode)
    pid = ensure_portfolio(db, namespace, st.initial_capital, session)
    rep = SessionReport(session.isoformat(), namespace)
    pit = pit or PointInTime(db, session)
    with db.tx():
        if caps.simulated_fills:
            f = process_session(db, st, pid, session, "BACKTEST_SIM" if namespace.startswith("BT:") else "PAPER_SIM")
            rep.fills, rep.expired, rep.notes = f.fills, f.expired, f.notes
            for problem in check_intraday(db, pid, session):
                from .incidents import open_incident

                open_incident(db, "WARN", "INTRADAY_FILL_MISMATCH", problem)
                rep.notes.append(problem)
        snap = mark(db, pid, session, persist=True)
        rep.equity = snap.equity
        rep.reconciliation = reconcile(db, pid, session)
        if rep.reconciliation["status"] != "OK":
            from .incidents import open_incident

            open_incident(db, "CRITICAL", "RECONCILIATION_MISMATCH", f"{namespace} {session}: {rep.reconciliation['issues']}")
            from ..risk.halts import raise_halt

            rep.halts.append(raise_halt(db, pid, "INCIDENT", "reconciliation mismatch", session))
        rep.halts += evaluate_loss_halts(db, pid, session, st.risk)

        # exits for next session
        latest = db.scalar("SELECT MAX(session_date) FROM market_bars WHERE session_date <= ?", (session.isoformat(),))
        for sym, p in positions(db, pid, session).items():
            if p.qty <= 0:
                continue
            why = exit_reason(db, pid, sym, session, pit)
            if not why:
                continue
            intent = OrderIntent(pid, sym, "SELL", p.qty, 1, risk_reducing=True)
            if p.settled_qty < p.qty:
                rep.notes.append(f"{sym}: {why} wanted but only {p.settled_qty}/{p.qty} shares settled")
                continue
            res = check(db, st, intent, snap, session, mode, latest)
            record(db, intent, "SELL", res, st.risk.version, session)
            if res.approved:
                oid, new = create_order(db, st, pid, sym, "SELL", p.qty, 1, session, 3, {"exit_type": why}, None, namespace,
                                        OrderState.ACKNOWLEDGED if caps.simulated_fills else OrderState.GUARD_APPROVED)
                if new:
                    rep.exits.append((sym, why, oid))

        if mode is Mode.RESEARCH_ONLY:
            return rep
        run = run_research(app, session, namespace=namespace, specs=specs, pit=pit)
        rep.run_id, rep.regime = run.run_id, run.regime.label
        placed = 0
        for p in run.candidates:
            did = run.decision_ids.get(id(p))
            last = pit.last(p.symbol)
            avg_vol = float(last["volume"]) if last is not None else None
            if last is not None and "atv20" in last and last["close"]:
                avg_vol = float(last["atv20"] / last["close"])
            sector = db.scalar("SELECT sector FROM instruments WHERE symbol=?", (p.symbol,)) or "UNKNOWN"
            lot = db.scalar("SELECT lot_size FROM instruments WHERE symbol=?", (p.symbol,)) or st.lot_size_default
            from ..risk.guard import _open_risk

            x = SizingInputs(snap.equity, snap.available_cash, p.entry_high, p.stop, p.target, lot,
                             snap.exposures.get(p.symbol, 0), snap.sector_exposures.get(sector, 0), _open_risk(db, pid, session), avg_vol)
            sz = size_position(x, st.risk, st.fees)
            data_session = p.snapshot.get("session_date")
            if sz.qty == 0 or placed >= max_new:
                codes = sz.binding if sz.qty == 0 else ["MAX_NEW_ORDERS_PER_SESSION"]
                db.execute("UPDATE decisions SET guard_result='REJECTED', reason_codes_json=?, sizing_json=? WHERE decision_id=?",
                           (json.dumps(p.reason_codes + codes), json.dumps(sz.to_dict()), did))
                rep.rejected.append((p.symbol, p.strategy.id, codes))
                continue
            intent = OrderIntent(pid, p.symbol, "BUY", sz.qty, p.entry_high, p.stop, p.target, did, avg_daily_volume=avg_vol)
            res = check(db, st, intent, snap, session, mode, data_session)
            if not res.approved:
                record(db, intent, "BUY", res, st.risk.version, session)
                db.execute("UPDATE decisions SET guard_result='REJECTED', reason_codes_json=?, sizing_json=? WHERE decision_id=?",
                           (json.dumps(p.reason_codes + res.reason_codes), json.dumps(sz.to_dict()), did))
                rep.rejected.append((p.symbol, p.strategy.id, res.reason_codes))
                continue
            plan = {"stop": p.stop, "target": p.target, "bucket": p.strategy.bucket, "strategy_id": p.strategy.id,
                    "horizon_sessions": p.strategy.horizon_sessions, "entry_low": p.entry_low, "warnings": res.warnings}
            oid, new = create_order(db, st, pid, p.symbol, "BUY", sz.qty, p.entry_high, session, entry_valid_sessions, plan, did, namespace,
                                    OrderState.ACKNOWLEDGED if caps.simulated_fills else OrderState.GUARD_APPROVED)
            record(db, intent, "BUY", res, st.risk.version, session, oid)
            db.execute("UPDATE decisions SET guard_result='APPROVED', sizing_json=?, order_id=? WHERE decision_id=?",
                       (json.dumps(sz.to_dict()), oid, did))
            if new:
                placed += 1
                snap = mark(db, pid, session)  # reservations changed
                rep.orders.append((p.symbol, p.strategy.id, sz.qty, p.entry_high, oid))
    return rep
