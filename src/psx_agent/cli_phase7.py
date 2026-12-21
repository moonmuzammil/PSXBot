"""Phase 7 CLI: backtests and validation, reports, scheduler, dashboard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

from .core.clock import parse_date


def _app(args):
    from .cli import _app as base

    return base(args)


def _range(app, args) -> tuple[date, date]:
    s = parse_date(args.start) if args.start else date.fromisoformat(app.db.scalar("SELECT MIN(session_date) FROM market_bars"))
    e = parse_date(args.end) if args.end else date.fromisoformat(app.db.scalar("SELECT MAX(session_date) FROM market_bars"))
    return s, e


def cmd_backtest(args) -> int:
    from .backtest.engine import BacktestConfig, run_backtest
    from .backtest.validation import (
        HoldoutLocked,
        cost_stress,
        make_splits,
        run_split,
        validate_experiment,
        walk_forward,
    )

    app = _app(args)
    if not app.db.scalar("SELECT 1 FROM market_bars LIMIT 1"):
        print("no price data")
        return 1
    s, e = _range(app, args)
    strategies = tuple(args.strategies.split(",")) if args.strategies else None
    cfg = BacktestConfig(args.label, s, e, fee_factor=args.costs, max_new=args.max_new)
    if strategies:
        cfg = replace(cfg, strategies=strategies)
    if args.kind == "validate":
        if not args.experiment:
            print("--experiment is required")
            return 2
        res = validate_experiment(app, args.experiment, s, e)
        print(json.dumps({"passed": res["passed"], "checks": res["checks"], "base": res["base"], "candidate": res["candidate"]}, indent=2))
        return 0
    if args.kind == "walk-forward":
        print(json.dumps(walk_forward(app, cfg, s, e, window=args.window), indent=2))
        return 0
    if args.kind == "stress":
        print(json.dumps(cost_stress(app, cfg), indent=2))
        return 0
    if args.kind in ("train", "validation", "holdout"):
        sp = make_splits(app, s, e)
        try:
            r = run_split(app, cfg, sp, args.kind.upper(), purpose=args.label)
        except HoldoutLocked as ex:
            print(f"Refused: {ex}")
            return 1
    else:
        r = run_backtest(app, cfg)
    print(r.summary())
    print(f"run {r.run_id} · data hash {r.data_hash[:12]} · result hash {r.result_hash[:12]}")
    for st in r.outcome_stats:
        print(f"  {st['group']:20} n={st['n']:3} resolved={st['resolved']:3} expectancy={st['expectancy_bps']} bps"
              f"{'' if st['sufficient_sample'] else ' (small sample)'}")
    return 0


def cmd_report(args) -> int:
    from .reports.build import daily_report, weekly_report

    app = _app(args)
    d = parse_date(args.date) if args.date else date.fromisoformat(app.db.scalar("SELECT MAX(session_date) FROM market_bars"))
    path = daily_report(app, d) if args.kind == "daily" else weekly_report(app, d)
    print(f"Report written: {path}")
    return 0


def cmd_scheduler(args) -> int:
    from .scheduler.jobs import status, tick

    app = _app(args)
    if args.action == "tick":
        r = tick(app)
        print(f"ran {r.ran or '-'}; failed {r.failed or '-'}; {'; '.join(r.notes)}")
        return 1 if r.failed else 0
    print(json.dumps(status(app), indent=2))
    return 0


def cmd_ui(args) -> int:
    try:
        import streamlit  # noqa: F401
    except ImportError:
        print("The dashboard needs Streamlit: pip install 'psx-agent[ui]'")
        return 1
    env = dict(os.environ)
    if args.home:
        env["PSX_AGENT_HOME"] = str(Path(args.home).expanduser().resolve())
    app_py = Path(__file__).parent / "ui" / "app.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(app_py), "--server.address", "127.0.0.1", "--server.port", str(args.port),
           "--server.headless", "true", "--browser.gatherUsageStats", "false", "--client.toolbarMode", "minimal"]
    return subprocess.call(cmd, env=env)


def register(sub) -> None:
    s = sub.add_parser("backtest", help="run a backtest, a split, walk-forward, cost stress or experiment validation")
    s.add_argument("kind", nargs="?", default="full",
                   choices=["full", "train", "validation", "holdout", "walk-forward", "stress", "validate"])
    s.add_argument("--start")
    s.add_argument("--end")
    s.add_argument("--label", default="cli")
    s.add_argument("--costs", default="1", help="cost multiplier, e.g. 1.5")
    s.add_argument("--max-new", type=int, default=3)
    s.add_argument("--strategies", help="comma-separated strategy files, e.g. swing_pullback,swing_breakout")
    s.add_argument("--window", type=int, default=60)
    s.add_argument("--experiment")
    s.set_defaults(fn=cmd_backtest)

    s = sub.add_parser("report", help="write the daily or weekly report (Markdown + CSV)")
    s.add_argument("kind", choices=["daily", "weekly"])
    s.add_argument("--date")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("scheduler", help="run due jobs once (tick) or show status")
    s.add_argument("action", choices=["tick", "status"])
    s.set_defaults(fn=cmd_scheduler)

    s = sub.add_parser("ui", help="open the local dashboard on 127.0.0.1")
    s.add_argument("--port", type=int, default=8501)
    s.set_defaults(fn=cmd_ui)
