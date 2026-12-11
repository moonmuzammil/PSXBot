"""Cash ledger, positions, settlement and mark-to-market (spec §7.2, §14). Derived state is reproducible from the ledger."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date

from ..core.clock import now_iso
from ..core.ids import new_id
from ..memory.db import Database

OPEN_ORDER_STATES = ("PROPOSED", "GUARD_APPROVED", "OWNER_APPROVED", "SUBMISSION_PENDING", "ACKNOWLEDGED", "PARTIAL", "UNKNOWN")


def ensure_portfolio(db: Database, namespace: str, initial_cash: int, start_date: date) -> str:
    r = db.one("SELECT portfolio_id FROM portfolios WHERE namespace=?", (namespace,))
    if r:
        return r["portfolio_id"]
    pid = new_id("PF")
    with db.tx():
        db.execute("INSERT INTO portfolios(portfolio_id, namespace, initial_cash, created_at, start_date) VALUES (?,?,?,?,?)",
                   (pid, namespace, initial_cash, now_iso(), start_date.isoformat()))
        add_cash(db, pid, start_date, "DEPOSIT", initial_cash, start_date, None, "initial paper capital" if namespace != "MANUAL" else "starting balance")
    return pid


def portfolio_id(db: Database, namespace: str) -> str | None:
    return db.scalar("SELECT portfolio_id FROM portfolios WHERE namespace=?", (namespace,))


def add_cash(db: Database, pid: str, session: date, kind: str, amount: int, settles_on: date, ref: str | None, note: str = "") -> None:
    db.execute(
        "INSERT INTO cash_ledger(entry_id, portfolio_id, session_date, kind, amount, settles_on, ref_id, note, at) VALUES (?,?,?,?,?,?,?,?,?)",
        (new_id("CL"), pid, session.isoformat(), kind, amount, settles_on.isoformat(), ref, note, now_iso()),
    )


def cash(db: Database, pid: str, as_of: date) -> int:
    return db.scalar("SELECT COALESCE(SUM(amount),0) FROM cash_ledger WHERE portfolio_id=? AND session_date <= ?", (pid, as_of.isoformat()))


def settled_cash(db: Database, pid: str, as_of: date) -> int:
    """Cash whose settlement date has passed. Unsettled sale proceeds are not spendable; unsettled purchases already reduce it."""
    pos = db.scalar("SELECT COALESCE(SUM(amount),0) FROM cash_ledger WHERE portfolio_id=? AND amount > 0 AND settles_on <= ?",
                    (pid, as_of.isoformat()))
    neg = db.scalar("SELECT COALESCE(SUM(amount),0) FROM cash_ledger WHERE portfolio_id=? AND amount < 0 AND session_date <= ?",
                    (pid, as_of.isoformat()))
    return pos + neg


def reserved_cash(db: Database, pid: str) -> int:
    return db.scalar(f"SELECT COALESCE(SUM(reserved_cash),0) FROM orders WHERE portfolio_id=? AND side='BUY' AND state IN {OPEN_ORDER_STATES}",
                     (pid,))


@dataclass
class Position:
    symbol: str
    qty: int = 0
    settled_qty: int = 0          # possession: only settled shares can be sold
    cost: int = 0                 # remaining cost basis incl. buy fees, paisa
    realized: int = 0             # realized P&L net of all fees
    fees: int = 0
    lots: list[list[int]] = field(default_factory=list)  # [qty, cost_total, settles_on_ordinal]

    @property
    def avg_cost(self) -> int:
        return self.cost // self.qty if self.qty else 0


def positions(db: Database, pid: str, as_of: date) -> dict[str, Position]:
    out: dict[str, Position] = {}
    for f in db.all("SELECT * FROM fills WHERE portfolio_id=? AND session_date <= ? ORDER BY session_date, at", (pid, as_of.isoformat())):
        p = out.setdefault(f["symbol"], Position(f["symbol"]))
        p.fees += f["fees"]
        if f["side"] == "BUY":
            p.lots.append([f["qty"], f["qty"] * f["price"] + f["fees"], date.fromisoformat(f["settles_on"]).toordinal()])
            p.qty += f["qty"]
            p.cost += f["qty"] * f["price"] + f["fees"]
        else:
            remaining = f["qty"]
            proceeds = f["qty"] * f["price"] - f["fees"]
            removed_cost = 0
            while remaining and p.lots:
                lot = p.lots[0]
                take = min(remaining, lot[0])
                c = lot[1] * take // lot[0]
                removed_cost += c
                lot[0] -= take
                lot[1] -= c
                remaining -= take
                if lot[0] == 0:
                    p.lots.pop(0)
            if remaining:
                raise ValueError(f"ledger inconsistency: sold more {f['symbol']} than held")
            p.qty -= f["qty"]
            p.cost -= removed_cost
            p.realized += proceeds - removed_cost
    today = as_of.toordinal()
    for p in out.values():
        p.settled_qty = sum(lot[0] for lot in p.lots if lot[2] <= today)
    return out


def last_close(db: Database, symbol: str, as_of: date) -> tuple[int | None, str | None]:
    r = db.one("SELECT close, session_date FROM market_bars WHERE symbol=? AND session_date <= ? ORDER BY session_date DESC LIMIT 1",
               (symbol, as_of.isoformat()))
    return (r["close"], r["session_date"]) if r else (None, None)


@dataclass
class Snapshot:
    session_date: str
    cash: int
    settled_cash: int
    reserved_cash: int
    market_value: int
    equity: int
    hwm: int
    realized_pnl: int
    unrealized_pnl: int
    fees_total: int
    stale_marks: int
    exposures: dict[str, int]
    sector_exposures: dict[str, int]

    @property
    def available_cash(self) -> int:
        return self.settled_cash - self.reserved_cash


def mark(db: Database, pid: str, as_of: date, persist: bool = False) -> Snapshot:
    pos = positions(db, pid, as_of)
    mv = unreal = stale = 0
    exposures, sectors = {}, {}
    for p in pos.values():
        if p.qty == 0:
            continue
        px, d = last_close(db, p.symbol, as_of)
        if px is None:
            px = p.avg_cost
            stale += 1
        elif d != as_of.isoformat():
            stale += 1
        val = p.qty * px
        mv += val
        unreal += val - p.cost
        exposures[p.symbol] = p.cost
        sec = db.scalar("SELECT sector FROM instruments WHERE symbol=?", (p.symbol,)) or "UNKNOWN"
        sectors[sec] = sectors.get(sec, 0) + p.cost
    c = cash(db, pid, as_of)
    eq = c + mv
    prev_hwm = db.scalar("SELECT MAX(hwm) FROM equity_snapshots WHERE portfolio_id=? AND session_date < ?", (pid, as_of.isoformat()))
    initial = db.scalar("SELECT initial_cash FROM portfolios WHERE portfolio_id=?", (pid,))
    hwm = max(eq, prev_hwm or initial)
    snap = Snapshot(as_of.isoformat(), c, settled_cash(db, pid, as_of), reserved_cash(db, pid), mv, eq, hwm,
                    sum(p.realized for p in pos.values()), unreal, sum(p.fees for p in pos.values()), stale, exposures, sectors)
    if persist:
        db.execute(
            "INSERT INTO equity_snapshots(portfolio_id, session_date, cash, settled_cash, reserved_cash, market_value, equity, hwm,"
            " realized_pnl, unrealized_pnl, fees_total, stale_marks, at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(portfolio_id, session_date) DO UPDATE SET cash=excluded.cash, settled_cash=excluded.settled_cash,"
            " reserved_cash=excluded.reserved_cash, market_value=excluded.market_value, equity=excluded.equity, hwm=excluded.hwm,"
            " realized_pnl=excluded.realized_pnl, unrealized_pnl=excluded.unrealized_pnl, fees_total=excluded.fees_total,"
            " stale_marks=excluded.stale_marks, at=excluded.at",
            (pid, snap.session_date, snap.cash, snap.settled_cash, snap.reserved_cash, mv, eq, hwm, snap.realized_pnl, unreal,
             snap.fees_total, stale, now_iso()),
        )
    return snap


def reconcile(db: Database, pid: str, as_of: date) -> dict:
    """Self-consistency check: cash ledger vs fills, and no negative holdings. Recorded every session."""
    issues = []
    fills_cash = db.scalar("SELECT COALESCE(SUM(CASE WHEN side='BUY' THEN -(qty*price+fees) ELSE qty*price-fees END),0) FROM fills"
                           " WHERE portfolio_id=? AND session_date <= ?", (pid, as_of.isoformat()))
    ledger_trades = db.scalar("SELECT COALESCE(SUM(amount),0) FROM cash_ledger WHERE portfolio_id=? AND kind IN ('BUY','SELL','FEE')"
                              " AND session_date <= ?", (pid, as_of.isoformat()))
    if fills_cash != ledger_trades:
        issues.append(f"ledger trades {ledger_trades} != fills {fills_cash}")
    try:
        pos = positions(db, pid, as_of)
        if any(p.qty < 0 for p in pos.values()):
            issues.append("negative position")
    except ValueError as e:
        issues.append(str(e))
    if cash(db, pid, as_of) < 0:
        issues.append("negative cash")
    status = "OK" if not issues else "MISMATCH"
    db.execute("INSERT INTO reconciliations(portfolio_id, session_date, status, detail_json, at) VALUES (?,?,?,?,?)",
               (pid, as_of.isoformat(), status, json.dumps(issues), now_iso()))
    return {"status": status, "issues": issues}
