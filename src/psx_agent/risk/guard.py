"""Independent hard guard (spec §11.3). Deterministic; no model can bypass it. Unknown conditions reject risk-increasing orders."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date

from ..core.clock import now_iso
from ..core.config import Settings
from ..core.modes import LIVE_MODES, Mode
from ..market.calendar import active_calendar
from ..market.sessions import next_sessions
from ..memory.db import Database
from ..portfolio.ledger import OPEN_ORDER_STATES, Snapshot, positions
from ..shariah.eligibility import status_on
from .halts import active_halts
from .sizing import SizingInputs, evaluate_qty


@dataclass
class OrderIntent:
    portfolio_id: str
    symbol: str
    side: str            # BUY | SELL
    qty: int
    limit_price: int
    stop: int | None = None
    target: int | None = None
    decision_id: str | None = None
    risk_reducing: bool = False   # exits
    avg_daily_volume: float | None = None


@dataclass
class GuardResult:
    approved: bool
    reason_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def check(db: Database, settings: Settings, intent: OrderIntent, snap: Snapshot, as_of: date, mode: Mode,
          data_session: str | None) -> GuardResult:
    pol, fees = settings.risk, settings.fees
    res = GuardResult(True)

    def add(name: str, ok: bool, code: str, detail: str = "", warn_only: bool = False) -> None:
        res.checks.append({"check": name, "ok": ok, "detail": detail})
        if not ok:
            if warn_only:
                res.warnings.append(code)
            else:
                res.approved = False
                res.reason_codes.append(code)

    increasing = intent.side == "BUY" and not intent.risk_reducing
    # 1. mode
    add("mode", mode not in LIVE_MODES and mode in (Mode.PAPER, Mode.MANUAL), "MODE_DOES_NOT_ALLOW_ORDERS", str(mode))
    # 2. halts
    halts = active_halts(db, intent.portfolio_id)
    if increasing:
        add("halts", not halts, "HALT_ACTIVE", "; ".join(f"{h['kind']}: {h['reason']}" for h in halts))
    # 3. calendar / session for the session the order would trade in
    nxt = next_sessions(db, as_of, 1)[0]
    replay = bool(db.scalar("SELECT 1 FROM market_bars WHERE session_date=? LIMIT 1", (nxt.isoformat(),)))
    cal = active_calendar(db, nxt)
    if replay:
        add("calendar", True, "", f"next session {nxt} is a recorded market date (historical replay)")
    else:
        add("calendar", cal is not None and bool(cal.is_trading_day(nxt)), "CALENDAR_UNKNOWN", f"next session {nxt}")
        if cal is not None:
            add("calendar_verified", cal.verified, "CALENDAR_UNVERIFIED", cal.version, warn_only=True)
    # 4. data freshness: decision must use the latest session's data
    latest = db.scalar("SELECT MAX(session_date) FROM market_bars WHERE session_date <= ?", (as_of.isoformat(),))
    add("data_fresh", data_session is not None and data_session == latest == as_of.isoformat(), "STALE_DATA",
        f"decision bar {data_session}, latest {latest}, as_of {as_of}")
    # 5. Shariah + mechanism
    if intent.side == "BUY":
        sh, _ = status_on(db, intent.symbol, as_of)
        add("shariah", str(sh) == "COMPLIANT", f"SHARIAH_{sh}", str(sh))
    # 6. possession / no shorting
    pos = positions(db, intent.portfolio_id, as_of)
    p = pos.get(intent.symbol)
    if intent.side == "SELL":
        held = p.settled_qty if p else 0
        add("possession", intent.qty <= held, "NOT_IN_POSSESSION", f"sell {intent.qty}, settled {held}")
    # 7. duplicates / averaging down / one position per symbol
    open_same = db.scalar(f"SELECT COUNT(*) FROM orders WHERE portfolio_id=? AND symbol=? AND side=? AND state IN {OPEN_ORDER_STATES}",
                          (intent.portfolio_id, intent.symbol, intent.side))
    add("duplicate", open_same == 0, "DUPLICATE_OPEN_ORDER", f"{open_same} open {intent.side} orders")
    if intent.side == "BUY" and p and p.qty > 0:
        code = "AVERAGING_DOWN" if intent.limit_price < p.avg_cost else "POSITION_EXISTS"
        add("single_position", False, code, f"holding {p.qty} @ {p.avg_cost}")
    # 8. order sanity: lot and tick
    lot = db.scalar("SELECT lot_size FROM instruments WHERE symbol=?", (intent.symbol,)) or settings.lot_size_default
    add("lot", intent.qty > 0 and intent.qty % lot == 0, "BAD_LOT", f"qty {intent.qty} lot {lot}")
    tick = int(round(float(settings.get("portfolio", "tick_size_pkr", "0.01")) * 100))
    add("tick", intent.limit_price > 0 and intent.limit_price % tick == 0, "BAD_TICK", f"limit {intent.limit_price}")
    # 9. fee schedule
    add("fees_verified", fees.verified, "FEES_UNVERIFIED", fees.source, warn_only=True)
    # 10. order rate
    today_orders = db.scalar("SELECT COUNT(*) FROM orders WHERE portfolio_id=? AND created_session=?", (intent.portfolio_id, as_of.isoformat()))
    add("order_rate", today_orders < pol.max_orders_per_day, "ORDER_RATE_LIMIT", f"{today_orders} today")
    # 11. risk re-check with the exact quantity (independent of the sizing code path that proposed it)
    if increasing:
        if not (intent.stop and intent.target and intent.stop < intent.limit_price < intent.target):
            add("levels", False, "INVALID_LEVELS", f"stop {intent.stop} limit {intent.limit_price} target {intent.target}")
        else:
            sector = db.scalar("SELECT sector FROM instruments WHERE symbol=?", (intent.symbol,)) or "UNKNOWN"
            open_risk = _open_risk(db, intent.portfolio_id, as_of)
            x = SizingInputs(snap.equity, snap.available_cash, intent.limit_price, intent.stop, intent.target, lot,
                             snap.exposures.get(intent.symbol, 0), snap.sector_exposures.get(sector, 0), open_risk,
                             intent.avg_daily_volume)
            fails, detail = evaluate_qty(intent.qty, x, pol, fees)
            res.checks.append({"check": "risk_limits", "ok": not fails, "detail": detail})
            for f in fails:
                res.approved = False
                res.reason_codes.append(f)
    return res


def _open_risk(db: Database, pid: str, as_of: date) -> int:
    """Planned risk of open positions (cost minus value at stop) plus pending buy orders."""
    total = 0
    pos = positions(db, pid, as_of)
    for sym, p in pos.items():
        if p.qty <= 0:
            continue
        stop = db.scalar("SELECT stop FROM position_plans WHERE portfolio_id=? AND symbol=?", (pid, sym))
        if stop:
            total += max(0, p.cost - p.qty * stop)
    for o in db.all(f"SELECT qty, limit_price, plan_json FROM orders WHERE portfolio_id=? AND side='BUY' AND state IN {OPEN_ORDER_STATES}", (pid,)):
        stop = json.loads(o["plan_json"]).get("stop")
        if stop:
            total += max(0, o["qty"] * (o["limit_price"] - stop))
    return total


def record(db: Database, intent: OrderIntent, action: str, res: GuardResult, policy_version: str, session: date,
           order_id: str | None = None) -> None:
    db.execute(
        "INSERT INTO guard_events(portfolio_id, decision_id, order_id, action, result, reason_codes_json, checks_json, policy_version,"
        " session_date, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (intent.portfolio_id, intent.decision_id, order_id, action, "APPROVED" if res.approved else "REJECTED",
         json.dumps(res.reason_codes + [f"WARN:{w}" for w in res.warnings]), json.dumps(res.checks, default=str), policy_version,
         session.isoformat(), now_iso()),
    )
