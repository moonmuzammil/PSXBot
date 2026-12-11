"""Phase 6 CLI: outcome labelling, metrics, source scoring, lessons, experiments, context packets, backup/restore."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .core.clock import parse_date


def _app(args):
    from .cli import _app as base

    return base(args)


def _as_of(app, args) -> date:
    if getattr(args, "date", None):
        return parse_date(args.date)
    latest = app.db.scalar("SELECT MAX(session_date) FROM market_bars")
    return date.fromisoformat(latest) if latest else app.clock.today_pkt()


def cmd_learn(args) -> int:
    from .learning.outcomes import label_outcomes
    from .learning.proposals import generate

    app = _app(args)
    as_of = _as_of(app, args)
    print(f"Outcomes labelled as of {as_of}: {label_outcomes(app, as_of, args.namespace)}")
    if not args.label_only:
        out = generate(app, args.namespace)
        print(f"Lessons updated: {len(out['lessons'])}; new experiment proposals: {len(out['experiments'])}")
        print("Proposals are saved only. Nothing changes until a proposal passes validation and you approve it.")
    return 0


def cmd_metrics(args) -> int:
    from .learning.metrics import outcome_stats, portfolio_metrics
    from .portfolio.ledger import portfolio_id

    app = _app(args)
    if args.json:
        print(json.dumps([s.to_dict() for s in outcome_stats(app.db, args.by, args.namespace)], indent=2))
        return 0
    print(f"{'group':22} {'n':>4} {'res':>4} {'pend':>4} {'miss':>4} {'win%':>6} {'95% CI':>15} {'exp bps':>8} {'±SE':>6} {'PF':>6}")
    for s in outcome_stats(app.db, args.by, args.namespace):
        ci = f"{s.win_rate_ci95[0]:.2f}-{s.win_rate_ci95[1]:.2f}" if s.win_rate_ci95 else "-"
        wr = f"{s.win_rate * 100:.0f}" if s.win_rate is not None else "-"
        flag = "" if s.sufficient_sample else "  (small sample)"
        print(f"{s.group[:22]:22} {s.n:4} {s.resolved:4} {s.pending:4} {s.not_triggered:4} {wr:>6} {ci:>15}"
              f" {s.expectancy_bps if s.expectancy_bps is not None else '-':>8} {s.expectancy_se_bps or '-':>6} {s.profit_factor or '-':>6}{flag}")
    pid = portfolio_id(app.db, "PAPER")
    if pid:
        print("\nPaper portfolio:", json.dumps(portfolio_metrics(app.db, pid), indent=2))
    return 0


def cmd_source_score(args) -> int:
    from .learning.sources import score_source

    app = _app(args)
    print(json.dumps(score_source(app, _as_of(app, args), args.source), indent=2))
    return 0


def cmd_lessons(args) -> int:
    app = _app(args)
    for r in app.db.all("SELECT * FROM lessons ORDER BY updated_at DESC LIMIT ?", (args.limit,)):
        print(f"[{r['category']}] {r['title']}  (n={r['sample_size']}, {r['lesson_id']})\n    {r['body']}")
    return 0


def cmd_experiments(args) -> int:
    from .learning.proposals import decide_experiment

    app = _app(args)
    if args.action == "list":
        for r in app.db.all("SELECT * FROM experiments ORDER BY created_at DESC"):
            print(f"{r['exp_id']} {r['status']:15} {r['strategy_id']:18} {r['rationale']}\n    params: {r['proposed_params_json']}")
        return 0
    if not args.exp_id:
        print("experiment id required")
        return 2
    try:
        decide_experiment(app, args.exp_id, "APPROVED_PAPER" if args.action == "approve" else "REJECTED", args.by)
    except PermissionError as e:
        print(f"Refused: {e}")
        return 1
    print(f"{args.exp_id}: {args.action}d")
    return 0


def cmd_context(args) -> int:
    from .memory.context import build_context

    app = _app(args)
    print(json.dumps(build_context(app, _as_of(app, args), args.symbol), indent=2, default=str))
    return 0


def cmd_backup(args) -> int:
    from .memory.backup import backup, verify

    app = _app(args)
    out = backup(app.db.conn, app.settings.backups_dir, keep=args.keep)
    print(f"Backup written: {out}\n{verify(out)}")
    return 0


def cmd_restore(args) -> int:
    from .core.config import load_settings
    from .core.lock import ProcessLock
    from .memory.backup import restore

    st = load_settings(Path(args.home).expanduser() if args.home else None)
    with ProcessLock(st.lock_path):
        print(json.dumps(restore(Path(args.file), st.db_path), indent=2))
    return 0


def register(sub) -> None:
    s = sub.add_parser("learn", help="label outcomes, then update lessons and experiment proposals")
    s.add_argument("--date")
    s.add_argument("--namespace", default="%")
    s.add_argument("--label-only", action="store_true")
    s.set_defaults(fn=cmd_learn)

    s = sub.add_parser("metrics", help="outcome statistics with sample size and confidence intervals")
    s.add_argument("--by", choices=["strategy_id", "symbol", "regime", "namespace"], default="strategy_id")
    s.add_argument("--namespace", default="%")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_metrics)

    s = sub.add_parser("source-score", help="score Stockify calls against later prices")
    s.add_argument("--date")
    s.add_argument("--source")
    s.set_defaults(fn=cmd_source_score)

    s = sub.add_parser("lessons", help="list lessons")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_lessons)

    s = sub.add_parser("experiments", help="list, approve (paper only) or reject experiment proposals")
    s.add_argument("action", choices=["list", "approve", "reject"])
    s.add_argument("exp_id", nargs="?")
    s.add_argument("--by", default="owner")
    s.set_defaults(fn=cmd_experiments)

    s = sub.add_parser("context", help="print a context packet (policy, state, facts, analogues, lessons)")
    s.add_argument("--date")
    s.add_argument("--symbol")
    s.set_defaults(fn=cmd_context)

    s = sub.add_parser("backup", help="write a verified database backup")
    s.add_argument("--keep", type=int, default=14)
    s.set_defaults(fn=cmd_backup)

    s = sub.add_parser("restore", help="restore a verified backup (current database is kept aside)")
    s.add_argument("file")
    s.set_defaults(fn=cmd_restore)
