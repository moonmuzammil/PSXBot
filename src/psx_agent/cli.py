"""psx-agent command line. Every command runs in PAPER/RESEARCH/MANUAL mode; live trading does not exist."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core.clock import parse_date
from .core.context import App


def _app(args) -> App:
    return App.open(Path(args.home).expanduser() if args.home else None)


def _print_report(rep) -> None:
    print(rep.summary())
    for e in rep.errors[:20]:
        print("  ERROR", e)
    for w in rep.warnings[:20]:
        print("  WARN ", w)
    if len(rep.errors) + len(rep.warnings) > 40:
        print("  … more in the data-quality log (psx-agent dq)")


# ---------------------------------------------------------------- phase 2 commands
def cmd_init(args) -> int:
    from .market.calendar import ensure_default_calendar

    app = _app(args)
    ensure_default_calendar(app.db)
    print(f"Initialised {app.settings.home}")
    print(f"  database: {app.settings.db_path} (schema v{app.db.schema_version()})")
    print(f"  mode: {app.settings.mode}  (live trading is not available in this build)")
    print(f"  drop files in: {app.settings.inbox}")
    return 0


def cmd_status(args) -> int:
    from .market.bars import freshness, latest_session
    from .market.calendar import active_calendar

    app = _app(args)
    db = app.db
    today = app.clock.today_pkt()
    cal = active_calendar(db, today)
    print(f"Mode: {app.settings.mode} | live trading: NOT AVAILABLE | risk policy: {app.settings.risk.version}")
    print(f"Fee schedule: {'verified' if app.settings.fees.verified else 'UNVERIFIED placeholder'} ({app.settings.fees.source})")
    if cal:
        print(f"Calendar: {cal.version} ({'verified' if cal.verified else 'UNVERIFIED'}) valid until {cal.valid_until}; "
              f"now {cal.status_at(app.clock.now())}")
    else:
        print("Calendar: NONE ACTIVE -> session status UNKNOWN (orders blocked)")
    print(f"Latest market session in data: {latest_session(db) or 'no price data yet'}")
    fr = freshness(db)
    stale = [f for f in fr if f["sessions_behind"] not in (0, None)]
    print(f"Instruments: {len(fr)} equities, {len(stale)} behind the latest session, "
          f"{sum(f['synthetic'] for f in fr)} synthetic")
    halts = db.all("SELECT kind, reason FROM halt_events WHERE active=1")
    print("Halts: " + ("; ".join(f"{h['kind']}: {h['reason']}" for h in halts) if halts else "none"))
    print("Sources:")
    for s in db.all("SELECT source_id, enabled, is_synthetic FROM sources ORDER BY source_id"):
        print(f"  {'ON ' if s['enabled'] else 'off'} {s['source_id']}{' (synthetic)' if s['is_synthetic'] else ''}")
    return 0


def cmd_sources(args) -> int:
    from .ingestion.sources import disable_source, enable_source

    app = _app(args)
    if args.action == "enable":
        enable_source(app.db, args.source_id, args.note)
        print(f"enabled {args.source_id}")
    elif args.action == "disable":
        disable_source(app.db, args.source_id)
        print(f"disabled {args.source_id}")
    else:
        for s in app.db.all("SELECT * FROM sources ORDER BY source_id"):
            print(f"{s['source_id']:26} {'enabled ' if s['enabled'] else 'disabled'}  {s['name']}")
            if s["entitlement_note"]:
                print(f"{'':26} entitlement: {s['entitlement_note']}")
    return 0


def cmd_import(args) -> int:
    from .ingestion import importers as im

    app = _app(args)
    path = Path(args.file).expanduser()
    kw = {"source_id": args.source} if args.source else {}
    if args.kind == "bars":
        rep = im.import_bars_file(app, path, symbol=args.symbol, **kw)
    elif args.kind == "instruments":
        rep = im.import_instruments_file(app, path, **kw)
    elif args.kind == "shariah":
        if not args.list_name:
            print("--list-name is required for shariah imports (e.g. KMI_ALL_SHARE_2026H2)")
            return 2
        eff = parse_date(args.effective_from) if args.effective_from else None
        rep = im.import_shariah_file(app, path, args.list_name, eff, **kw)
    elif args.kind == "actions":
        rep = im.import_corporate_actions_file(app, path, **kw)
    elif args.kind == "fundamentals":
        rep = im.import_fundamentals_file(app, path, **kw)
    elif args.kind == "calendar":
        rep = im.import_calendar_file(app, path, **kw)
    else:  # pragma: no cover
        raise ValueError(args.kind)
    _print_report(rep)
    return 1 if rep.errors and not rep.stats else 0


def cmd_demo(args) -> int:
    from .fixtures import load_into
    from .market.calendar import ensure_default_calendar

    app = _app(args)
    ensure_default_calendar(app.db)
    for _k, v in load_into(app, sessions=args.sessions).items():
        print(v)
    print("Loaded SYNTHETIC demo data (FX_* tickers). It is not market data.")
    return 0


def cmd_dq(args) -> int:
    app = _app(args)
    rows = app.db.all("SELECT * FROM data_quality_issues ORDER BY id DESC LIMIT ?", (args.limit,))
    for r in rows:
        print(f"{r['at']} {r['severity']:5} {r['code']:22} {r['symbol'] or '':10} {r['detail']}")
    if not rows:
        print("no data-quality issues recorded")
    return 0


def cmd_shariah(args) -> int:
    from .shariah.eligibility import status_on

    app = _app(args)
    on = parse_date(args.date) if args.date else app.clock.today_pkt()
    st, ev = status_on(app.db, args.symbol.upper(), on)
    print(f"{args.symbol.upper()} on {on}: {st}")
    for e in ev:
        print(f"  {e['list_name']}: {e['status']} from {e['effective_from']} ({e['evidence']})")
    return 0


# ---------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="psx-agent", description="PSX research & paper-trading assistant (no live trading)")
    p.add_argument("--home", help="data folder (default ./local_data or $PSX_AGENT_HOME)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the local database").set_defaults(fn=cmd_init)
    sub.add_parser("status", help="mode, data freshness, halts, sources").set_defaults(fn=cmd_status)

    s = sub.add_parser("sources", help="list/enable/disable data sources")
    s.add_argument("action", choices=["list", "enable", "disable"], nargs="?", default="list")
    s.add_argument("source_id", nargs="?")
    s.add_argument("--note", help="entitlement note (required to enable)")
    s.set_defaults(fn=cmd_sources)

    s = sub.add_parser("import", help="import a file")
    s.add_argument("kind", choices=["bars", "instruments", "shariah", "actions", "fundamentals", "calendar"])
    s.add_argument("file")
    s.add_argument("--source", help="source id (defaults per kind)")
    s.add_argument("--symbol", help="symbol for single-symbol price files")
    s.add_argument("--list-name", help="Shariah list name, e.g. KMI_ALL_SHARE_2026H2")
    s.add_argument("--effective-from", help="Shariah list effective date (YYYY-MM-DD)")
    s.set_defaults(fn=cmd_import)

    s = sub.add_parser("demo", help="load SYNTHETIC demo data")
    s.add_argument("--sessions", type=int, default=500)
    s.set_defaults(fn=cmd_demo)

    s = sub.add_parser("dq", help="show data-quality issues")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(fn=cmd_dq)

    s = sub.add_parser("shariah", help="point-in-time Shariah status")
    s.add_argument("symbol")
    s.add_argument("--date")
    s.set_defaults(fn=cmd_shariah)

    _register_later_phases(sub)
    return p


def _register_later_phases(sub) -> None:
    """Hook for commands added in later phases (kept in their own modules)."""
    try:
        from .cli_ext import register
    except ImportError:
        return
    register(sub)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except (PermissionError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

