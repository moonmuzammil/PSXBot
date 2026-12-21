"""Phase 5 CLI: paper sessions, portfolio, orders, halts/kill switch, manual tickets, sizing calculator."""

from __future__ import annotations

from datetime import date

from .core.clock import parse_date
from .core.money import fmt, to_paisa


def _app(args):
    from .cli import _app as base

    return base(args)


def _sessions(app, args) -> list[date]:
    if args.date:
        return [parse_date(args.date)]
    if args.since:
        rows = app.db.all("SELECT DISTINCT session_date FROM market_bars WHERE session_date >= ? ORDER BY session_date",
                          (parse_date(args.since).isoformat(),))
        return [date.fromisoformat(r[0]) for r in rows]
    latest = app.db.scalar("SELECT MAX(session_date) FROM market_bars")
    return [date.fromisoformat(latest)] if latest else []


def cmd_paper(args) -> int:
    from .core.lock import ProcessLock
    from .execution.runner import run_session
    from .learning.outcomes import label_outcomes

    app = _app(args)
    ns = "MANUAL" if args.manual else "PAPER"
    days = _sessions(app, args)
    if not days:
        print("no price data")
        return 1
    with ProcessLock(app.settings.lock_path):
        for d in days:
            r = run_session(app, d, namespace=ns, max_new=args.max_new)
            if ns == "PAPER":
                label_outcomes(app, d, ns)  # follow every pick, including the skipped ones
            print(f"{d} {ns} equity {fmt(r.equity)} regime {r.regime} reconcile {r.reconciliation.get('status')}")
            for f in r.fills:
                print(f"  FILL  {f.side} {f.qty} {f.symbol} @ {fmt(f.price)} fees {fmt(f.fees)} ({f.reason})")
            for s, why, oid in r.exits:
                print(f"  EXIT  {s} {why} -> {oid}")
            for s, strat, q, px, oid in r.orders:
                print(f"  ORDER BUY {q} {s} limit {fmt(px)} [{strat}] {oid}")
            for s, strat, codes in r.rejected[: args.show_rejected]:
                print(f"  SKIP  {s} [{strat}] {','.join(codes)}")
            for n in r.notes:
                print(f"  NOTE  {n}")
            for h in r.halts:
                print(f"  HALT  {h}")
            if ns == "MANUAL":
                from .execution.manual import ticket_text

                for _, _, _, _, oid in r.orders:
                    print(ticket_text(app.db, oid, app.settings))
                for _, _, oid in r.exits:
                    print(ticket_text(app.db, oid, app.settings))
    return 0


def cmd_portfolio(args) -> int:
    from .portfolio.ledger import mark, portfolio_id, positions

    app = _app(args)
    ns = args.namespace
    pid = portfolio_id(app.db, ns)
    if not pid:
        print(f"no {ns} portfolio yet (run psx-agent paper first)")
        return 1
    as_of = parse_date(args.date) if args.date else date.fromisoformat(app.db.scalar("SELECT MAX(session_date) FROM market_bars"))
    s = mark(app.db, pid, as_of)
    banner = "PAPER — simulated, no real money" if ns == "PAPER" else "MANUAL — fills you reported" if ns == "MANUAL" else ns
    print(f"[{banner}] as of {as_of}")
    print(f"Equity {fmt(s.equity)} | cash {fmt(s.cash)} (settled {fmt(s.settled_cash)}, reserved {fmt(s.reserved_cash)}) | "
          f"positions {fmt(s.market_value)}")
    print(f"Realized {fmt(s.realized_pnl, True)} | unrealized {fmt(s.unrealized_pnl, True)} | fees {fmt(s.fees_total)} | "
          f"drawdown {(s.hwm - s.equity) / s.hwm:.2%} from HWM {fmt(s.hwm)}")
    for sym, p in positions(app.db, pid, as_of).items():
        if p.qty:
            plan = app.db.one("SELECT stop, target, exit_by FROM position_plans WHERE portfolio_id=? AND symbol=?", (pid, sym))
            extra = f" stop {fmt(plan['stop'])} target {fmt(plan['target'])} exit by {plan['exit_by']}" if plan else ""
            print(f"  {sym:10} {p.qty:>6} @ {fmt(p.avg_cost)} (settled {p.settled_qty}){extra}")
    return 0


def cmd_orders(args) -> int:
    app = _app(args)
    q = "SELECT o.*, p.namespace FROM orders o JOIN portfolios p USING(portfolio_id) WHERE p.namespace NOT LIKE 'BT:%'"
    if not args.all:
        q += " AND o.state NOT IN ('FILLED','CANCELLED','REJECTED','EXPIRED')"
    for o in app.db.all(q + " ORDER BY o.created_at DESC LIMIT 50"):
        print(f"{o['order_id']} {o['namespace']:7} {o['created_session']} {o['side']:4} {o['qty']:>5} {o['symbol']:10} "
              f"@ {fmt(o['limit_price'])} {o['state']:12} filled {o['filled_qty']}")
    return 0


def cmd_halt(args) -> int:
    from .risk.halts import kill_switch

    app = _app(args)
    hid = kill_switch(app.db, args.reason or "kill switch pressed by owner")
    print(f"KILL SWITCH ON ({hid}). No new risk will be taken in any mode.")
    print("This does not sell holdings or cancel orders by itself. Review open orders: psx-agent orders")
    print("For real positions, act directly in MMK Trade-Flair.")
    return 0


def cmd_halts(args) -> int:
    from .risk.halts import clear_halt

    app = _app(args)
    if args.clear:
        clear_halt(app.db, args.clear, "owner", args.note or "")
        print(f"cleared {args.clear}")
        return 0
    rows = app.db.all("SELECT * FROM halt_events ORDER BY at DESC LIMIT 30")
    for h in rows:
        print(f"{h['halt_id']} {'ACTIVE ' if h['active'] else 'cleared'} {h['kind']:12} {h['at']} {h['reason']}"
              + (f" | cleared by {h['cleared_by']}: {h['clear_note']}" if not h["active"] else ""))
    if not rows:
        print("no halts")
    return 0


def cmd_manual(args) -> int:
    from .execution import manual

    app = _app(args)
    if args.action == "tickets":
        for o in app.db.all("SELECT order_id FROM orders o JOIN portfolios p USING(portfolio_id) WHERE p.namespace='MANUAL'"
                            " AND o.state IN ('GUARD_APPROVED','OWNER_APPROVED','PARTIAL') ORDER BY o.created_at"):
            print(manual.ticket_text(app.db, o["order_id"], app.settings))
            print()
    elif args.action == "entered":
        manual.mark_entered(app.db, args.order_id)
        print("marked as entered in broker app")
    elif args.action == "fill":
        with app.db.tx():
            manual.report_fill(app.db, app.settings, args.order_id, args.qty, to_paisa(args.price), parse_date(args.date),
                               to_paisa(args.fees) if args.fees else None)
        print("fill recorded")
    elif args.action == "cancel":
        manual.cancel(app.db, args.order_id, args.note or "cancelled by owner")
        print("cancelled")
    return 0


def cmd_size(args) -> int:
    from .risk.sizing import SizingInputs, size_position

    app = _app(args)
    eq = to_paisa(args.equity) if args.equity else app.settings.initial_capital
    x = SizingInputs(eq, to_paisa(args.cash) if args.cash else eq, to_paisa(args.entry), to_paisa(args.stop), to_paisa(args.target),
                     args.lot)
    r = size_position(x, app.settings.risk, app.settings.fees)
    print(f"Quantity: {r.qty}" + (f"  (limited by {', '.join(r.binding)})" if r.binding else ""))
    for k, v in r.detail.items():
        print(f"  {k:22} {fmt(v) if isinstance(v, int) and k != 'qty' else v}")
    if not app.settings.fees.verified:
        print("  note: fee schedule is an UNVERIFIED placeholder")
    return 0


def register(sub) -> None:
    s = sub.add_parser("paper", help="run the after-close paper session (fills, marks, halts, exits, research, orders)")
    s.add_argument("--date")
    s.add_argument("--since", help="replay every session from this date")
    s.add_argument("--manual", action="store_true", help="produce manual tickets instead of simulated fills")
    s.add_argument("--max-new", type=int, default=3)
    s.add_argument("--show-rejected", type=int, default=5)
    s.set_defaults(fn=cmd_paper)

    s = sub.add_parser("portfolio", help="paper or manual portfolio")
    s.add_argument("--namespace", default="PAPER", choices=["PAPER", "MANUAL"])
    s.add_argument("--date")
    s.set_defaults(fn=cmd_portfolio)

    s = sub.add_parser("orders", help="open orders (use --all for history)")
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_orders)

    s = sub.add_parser("halt", help="KILL SWITCH: stop all new risk immediately")
    s.add_argument("--reason")
    s.set_defaults(fn=cmd_halt)

    s = sub.add_parser("halts", help="list halts, or clear one with --clear ID --note WHY")
    s.add_argument("--clear")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_halts)

    s = sub.add_parser("manual", help="manual tickets: tickets | entered ID | fill ID | cancel ID")
    s.add_argument("action", choices=["tickets", "entered", "fill", "cancel"])
    s.add_argument("order_id", nargs="?")
    s.add_argument("--qty", type=int)
    s.add_argument("--price")
    s.add_argument("--date")
    s.add_argument("--fees")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_manual)

    s = sub.add_parser("size", help="position sizing calculator")
    s.add_argument("--entry", required=True)
    s.add_argument("--stop", required=True)
    s.add_argument("--target", required=True)
    s.add_argument("--equity")
    s.add_argument("--cash")
    s.add_argument("--lot", type=int, default=1)
    s.set_defaults(fn=cmd_size)
