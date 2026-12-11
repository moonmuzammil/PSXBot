"""Paper broker on daily bars (spec §10, §11). Conservative fills; paper fills are labelled and never sent anywhere.

Fill rules for an order placed after the close of session D (fills start on D+1):
- BUY limit L: open <= L fills at open; otherwise fills at L only if the low traded through L by at least one tick.
- Participation: at most `participation` of the bar's volume fills per session; the rest stays open (PARTIAL).
- Protective exits (settled shares only): stop touched -> sell at min(open, stop); target touched -> sell at max(open, target);
  both in one bar -> the stop is assumed first. Market-on-open exits sell at the open. Slippage applies to every sell.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date

from ..core.clock import now_iso
from ..core.config import Settings
from ..core.ids import new_id
from ..market.sessions import add_sessions, next_sessions
from ..memory.db import Database
from ..portfolio.ledger import OPEN_ORDER_STATES, add_cash, positions
from ..risk.fees import slip_buy, slip_sell, trade_costs
from .states import OrderState, transition

PARTICIPATION = 0.10


@dataclass
class FillEvent:
    order_id: str
    symbol: str
    side: str
    qty: int
    price: int
    fees: int
    reason: str


@dataclass
class SessionFills:
    fills: list[FillEvent] = field(default_factory=list)
    expired: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def corr_id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def create_order(db: Database, settings: Settings, pid: str, symbol: str, side: str, qty: int, limit_price: int,
                 as_of: date, valid_sessions: int, plan: dict, decision_id: str | None, namespace: str,
                 final_state: OrderState = OrderState.ACKNOWLEDGED) -> tuple[str, bool]:
    """Persist an order intent with a unique correlation id BEFORE any (simulated) submission. Idempotent."""
    cid = corr_id(namespace, pid, symbol, side, as_of.isoformat(), decision_id or plan.get("exit_type", ""))
    existing = db.scalar("SELECT order_id FROM orders WHERE client_corr_id=?", (cid,))
    if existing:
        return existing, False
    prefix = "PAPER" if namespace == "PAPER" else "MAN" if namespace == "MANUAL" else "BT"
    oid = new_id(prefix)
    reserve = 0
    if side == "BUY":
        fill = slip_buy(settings.fees, limit_price)
        reserve = qty * fill + trade_costs(settings.fees, qty, fill).total
    valid_until = next_sessions(db, as_of, max(1, valid_sessions))[-1]
    now = now_iso()
    db.execute(
        "INSERT INTO orders(order_id, client_corr_id, portfolio_id, decision_id, symbol, side, qty, limit_price, state, created_session,"
        " valid_until, reserved_cash, plan_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (oid, cid, pid, decision_id, symbol, side, qty, limit_price, "PROPOSED", as_of.isoformat(), valid_until.isoformat(), reserve,
         json.dumps(plan), now, now),
    )
    db.execute("INSERT INTO order_events(order_id, from_state, to_state, note, at) VALUES (?,?,?,?,?)", (oid, None, "PROPOSED", "intent saved", now))
    transition(db, oid, OrderState.GUARD_APPROVED, "guard approved")
    if final_state in (OrderState.ACKNOWLEDGED,):
        transition(db, oid, OrderState.SUBMISSION_PENDING, "paper submission")
        transition(db, oid, OrderState.ACKNOWLEDGED, "paper broker accepted (simulated)")
    return oid, True


def record_fill(db: Database, settings: Settings, order: dict, qty: int, price: int, session: date, source: str, reason: str,
                fee_override: int | None = None) -> FillEvent:
    costs = trade_costs(settings.fees, qty, price)
    fees = costs.total if fee_override is None else fee_override
    settles = add_sessions(db, session, settings.settlement_days)
    fid = new_id("FILL")
    db.execute(
        "INSERT INTO fills(fill_id, order_id, portfolio_id, symbol, side, qty, price, fees, fee_detail_json, session_date, settles_on, source, at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (fid, order["order_id"], order["portfolio_id"], order["symbol"], order["side"], qty, price, fees,
         json.dumps(costs.to_dict() | {"fee_schedule_verified": settings.fees.verified, "reason": reason}), session.isoformat(),
         settles.isoformat(), source, now_iso()),
    )
    pid = order["portfolio_id"]
    if order["side"] == "BUY":
        add_cash(db, pid, session, "BUY", -qty * price, settles, fid, f"buy {qty} {order['symbol']}")
    else:
        add_cash(db, pid, session, "SELL", qty * price, settles, fid, f"sell {qty} {order['symbol']}")
    add_cash(db, pid, session, "FEE", -fees, session, fid, "transaction charges")
    filled = order["filled_qty"] + qty
    db.execute("UPDATE orders SET filled_qty=? WHERE order_id=?", (filled, order["order_id"]))
    if order["side"] == "BUY":
        remaining = order["qty"] - filled
        fill_px = slip_buy(settings.fees, order["limit_price"])
        db.execute("UPDATE orders SET reserved_cash=? WHERE order_id=?",
                   (remaining * fill_px + trade_costs(settings.fees, remaining, fill_px).total if remaining else 0, order["order_id"]))
        plan = json.loads(order["plan_json"])
        if plan.get("stop"):
            exit_by = add_sessions(db, session, int(plan.get("horizon_sessions") or 0)) if plan.get("horizon_sessions") else None
            db.execute(
                "INSERT INTO position_plans(portfolio_id, symbol, bucket, stop, target, exit_by, decision_id, strategy_id, opened_on, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(portfolio_id, symbol) DO UPDATE SET stop=excluded.stop, target=excluded.target,"
                " exit_by=excluded.exit_by, decision_id=excluded.decision_id, strategy_id=excluded.strategy_id, updated_at=excluded.updated_at",
                (pid, order["symbol"], plan.get("bucket", "SWING"), plan["stop"], plan["target"], exit_by.isoformat() if exit_by else None,
                 order["decision_id"], plan.get("strategy_id"), session.isoformat(), now_iso()),
            )
    transition(db, order["order_id"], OrderState.FILLED if filled >= order["qty"] else OrderState.PARTIAL, f"{reason}: {qty} @ {price}")
    if order["side"] == "SELL":
        pos = positions(db, pid, session).get(order["symbol"])
        if pos is None or pos.qty == 0:
            db.execute("DELETE FROM position_plans WHERE portfolio_id=? AND symbol=?", (pid, order["symbol"]))
    return FillEvent(order["order_id"], order["symbol"], order["side"], qty, price, fees, reason)


def _bar(db: Database, symbol: str, session: date):
    return db.one("SELECT * FROM market_bars WHERE symbol=? AND session_date=?", (symbol, session.isoformat()))


def process_session(db: Database, settings: Settings, pid: str, session: date, source: str = "PAPER_SIM") -> SessionFills:
    out = SessionFills()
    tick = int(round(float(settings.get("portfolio", "tick_size_pkr", "0.01")) * 100))
    fees = settings.fees
    # 1) protective exits for settled positions with a plan (risk-reducing first)
    pos = positions(db, pid, session)
    for plan in db.all("SELECT * FROM position_plans WHERE portfolio_id=?", (pid,)):
        p = pos.get(plan["symbol"])
        if not p or p.qty == 0:
            continue
        bar = _bar(db, plan["symbol"], session)
        if bar is None:
            out.notes.append(f"{plan['symbol']}: no bar on {session} (halt/suspension?); stop not evaluated")
            continue
        sellable = p.settled_qty
        hit_stop = bar["low"] <= plan["stop"]
        hit_tgt = bar["high"] >= plan["target"] + tick or bar["open"] >= plan["target"]
        if not (hit_stop or hit_tgt):
            continue
        if sellable == 0:
            out.notes.append(f"{plan['symbol']}: {'stop' if hit_stop else 'target'} touched but shares not yet settled; cannot sell")
            if hit_stop:
                _queue_moo_exit(db, settings, pid, plan["symbol"], p.qty, session, "STOP_WHILE_UNSETTLED")
            continue
        if hit_stop and not (bar["open"] >= plan["target"]):
            px, why = min(bar["open"], plan["stop"]), "STOP" + ("_GAP" if bar["open"] < plan["stop"] else "")
        else:
            px, why = max(bar["open"], plan["target"]), "TARGET"
        px = slip_sell(fees, px)
        oid, _ = create_order(db, settings, pid, plan["symbol"], "SELL", sellable, max(tick, px), session, 1,
                              {"exit_type": why}, plan["decision_id"], _ns(db, pid))
        order = dict(db.one("SELECT * FROM orders WHERE order_id=?", (oid,)))
        if order["state"] in ("ACKNOWLEDGED", "PARTIAL"):
            out.fills.append(record_fill(db, settings, order, sellable, max(tick, px), session, source, why))
    # 2) working orders placed in earlier sessions
    for o in db.all("SELECT * FROM orders WHERE portfolio_id=? AND state IN ('ACKNOWLEDGED','PARTIAL') AND created_session < ?"
                    " ORDER BY side DESC, created_at", (pid, session.isoformat())):
        o = dict(o)
        bar = _bar(db, o["symbol"], session)
        remaining = o["qty"] - o["filled_qty"]
        if bar is not None and remaining > 0:
            plan = json.loads(o["plan_json"])
            cap = max(1, int(bar["volume"] * PARTICIPATION)) if bar["volume"] else 0
            q = min(remaining, cap)
            if o["side"] == "BUY":
                px = None
                if bar["open"] <= o["limit_price"]:
                    px = slip_buy(fees, bar["open"])
                    px = min(px, o["limit_price"])
                elif bar["low"] <= o["limit_price"] - tick:
                    px = o["limit_price"]
                if px and q > 0:
                    out.fills.append(record_fill(db, settings, o, q, px, session, source, "LIMIT_BUY"))
                    o = dict(db.one("SELECT * FROM orders WHERE order_id=?", (o["order_id"],)))
            else:
                held = positions(db, pid, session).get(o["symbol"])
                sellable = held.settled_qty if held else 0
                q = min(q, sellable)
                if plan.get("exit_type") in ("MOO", "TIME_EXIT", "TREND_EXIT", "STOP_WHILE_UNSETTLED", "OWNER_EXIT"):
                    px = slip_sell(fees, bar["open"])
                elif bar["open"] >= o["limit_price"]:
                    px = slip_sell(fees, bar["open"])
                elif bar["high"] >= o["limit_price"] + tick:
                    px = o["limit_price"]
                else:
                    px = None
                if px and q > 0:
                    out.fills.append(record_fill(db, settings, o, q, px, session, source, plan.get("exit_type", "LIMIT_SELL")))
                    o = dict(db.one("SELECT * FROM orders WHERE order_id=?", (o["order_id"],)))
                elif q == 0 and sellable == 0:
                    out.notes.append(f"{o['symbol']}: exit waiting for settlement")
        if o["state"] in ("ACKNOWLEDGED", "PARTIAL") and o["valid_until"] <= session.isoformat():
            transition(db, o["order_id"], OrderState.EXPIRED, "validity ended")
            out.expired.append(o["order_id"])
    return out


def _ns(db: Database, pid: str) -> str:
    return db.scalar("SELECT namespace FROM portfolios WHERE portfolio_id=?", (pid,))


def _queue_moo_exit(db: Database, settings: Settings, pid: str, symbol: str, qty: int, session: date, why: str) -> None:
    open_sell = db.scalar(f"SELECT 1 FROM orders WHERE portfolio_id=? AND symbol=? AND side='SELL' AND state IN {OPEN_ORDER_STATES}",
                          (pid, symbol))
    if open_sell:
        return
    tick = int(round(float(settings.get("portfolio", "tick_size_pkr", "0.01")) * 100))
    create_order(db, settings, pid, symbol, "SELL", qty, tick, session, 5, {"exit_type": why}, None, _ns(db, pid))
