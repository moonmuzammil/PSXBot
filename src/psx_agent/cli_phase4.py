"""Phase 4 CLI: research runs and decision journal."""

from __future__ import annotations

import json

from .core.clock import parse_date
from .core.money import fmt


def cmd_research(args) -> int:
    from .cli import _app
    from .strategies.engine import run_research

    app = _app(args)
    as_of = parse_date(args.as_of) if args.as_of else None
    if as_of is None:
        latest = app.db.scalar("SELECT MAX(session_date) FROM market_bars")
        if not latest:
            print("no price data; import bars first (or psx-agent demo)")
            return 1
        as_of = parse_date(latest)
    run = run_research(app, as_of, persist=not args.dry_run)
    r = run.regime
    print(f"Research {run.run_id} as of {as_of} | regime {r.label} ({r.basis})")
    elig = [m for m in run.universe if m.eligible]
    print(f"Universe: {len(elig)} eligible of {len(run.universe)}")
    for m in run.universe:
        if not m.eligible:
            print(f"  excluded {m.symbol}: {', '.join(m.reasons)}")
    cands = run.candidates
    print(f"Candidates: {len(cands)}")
    for p in cands:
        print(f"  {p.symbol:10} {p.strategy.id:18} entry {fmt(p.entry_low)}–{fmt(p.entry_high)} stop {fmt(p.stop)} target {fmt(p.target)}"
              f" score {p.score}")
        print(f"      {p.thesis}")
        for c in p.counter_evidence:
            print(f"      against: {c}")
    nt = [p for p in run.proposals if p.action == "NO_TRADE"]
    if nt:
        print(f"No-trade decisions: {len(nt)}")
        for p in nt[: args.show_no_trade]:
            print(f"  {p.symbol:10} {p.strategy.id:18} {','.join(p.reason_codes)}")
    if not cands:
        print("No opportunities today: holding cash is the decision.")
    return 0


def cmd_decisions(args) -> int:
    from .cli import _app

    app = _app(args)
    q = "SELECT * FROM decisions WHERE namespace NOT LIKE 'BT:%'"
    p: list = []
    if args.symbol:
        q += " AND symbol=?"
        p.append(args.symbol.upper())
    if args.action:
        q += " AND action=?"
        p.append(args.action)
    for d in app.db.all(q + " ORDER BY as_of_date DESC, created_at DESC LIMIT ?", (*p, args.limit)):
        print(f"{d['as_of_date']} {d['decision_id']} {d['namespace']:8} {d['symbol'] or '-':10} {d['action']:14} {d['strategy_id']:18}"
              f" guard={d['guard_result']:11} {','.join(json.loads(d['reason_codes_json']))}")
    return 0


def register(sub) -> None:
    s = sub.add_parser("research", help="run research and record candidate / no-trade decisions")
    s.add_argument("--as-of", help="session date (default: latest in data)")
    s.add_argument("--dry-run", action="store_true", help="don't record decisions")
    s.add_argument("--show-no-trade", type=int, default=10)
    s.set_defaults(fn=cmd_research)

    s = sub.add_parser("decisions", help="decision journal")
    s.add_argument("--symbol")
    s.add_argument("--action", choices=["BUY_CANDIDATE", "HOLD", "EXIT_CANDIDATE", "NO_TRADE"])
    s.add_argument("--limit", type=int, default=40)
    s.set_defaults(fn=cmd_decisions)
