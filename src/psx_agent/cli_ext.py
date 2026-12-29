"""CLI commands for Phases 3–7."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from .core.clock import PKT, parse_date
from .core.money import fmt, to_paisa


def _app(args):
    from .cli import _app as base

    return base(args)


# ------------------------------------------------------------------ Phase 3: Stockify
def cmd_stockify(args) -> int:
    from .ingestion.stockify import lifecycle as lc
    from .ingestion.stockify.importer import ingest_file, ingest_message
    from .ingestion.stockify.policy import trade_eligibility

    app = _app(args)
    db = app.db
    channel = "NEWS_CHANNEL" if getattr(args, "news", False) else "GROUP"
    if args.action == "paste":
        text = args.text if args.text else sys.stdin.read()
        when = datetime.fromisoformat(args.posted_at).replace(tzinfo=PKT) if args.posted_at else None
        r = ingest_message(app, text, channel, when)
        print(r.summary())
        for f in r.flagged:
            print("  FLAG", f)
    elif args.action == "import":
        r = ingest_file(app, Path(args.target).expanduser(), channel, args.date_order)
        print(r.summary())
        for f in r.flagged:
            print("  FLAG", f)
    elif args.action == "list":
        q = "SELECT signal_id FROM signals"
        if not args.all:
            q += " WHERE state IN ('PENDING_REVIEW','ACTIVE')"
        for r in db.all(q + " ORDER BY published_at DESC, created_at DESC LIMIT 100"):
            s = lc.current(db, r["signal_id"])
            use = trade_eligibility(db, s["signal_id"])
            entry = fmt(s["entry_low"]) + ("" if s["entry_high"] == s["entry_low"] else f"–{fmt(s['entry_high'])}") if s["entry_low"] else "entry ?"
            tg = "/".join(fmt(t) for t in s["targets"]) or "targets ?"
            print(f"{s['signal_id']} {s['published_at']} {s['symbol']:10} {s['side']:5} {s['state']:14} {entry} SL {fmt(s['stop'])} TP {tg}"
                  f" conf {s['extraction_confidence']}{'' if use.tradeable else '  [' + ','.join(use.reasons) + ']'}")
    elif args.action == "show":
        s = lc.current(db, args.target)
        print(json.dumps(s, indent=2, default=str))
        for r in db.all("SELECT rev_no, change_kind, state, entry_low, entry_high, stop, targets_json, notes, recorded_at FROM signal_revisions"
                        " WHERE signal_id=? ORDER BY rev_no", (args.target,)):
            print(f"  rev {r['rev_no']} {r['change_kind']:16} {r['state']:14} entry {r['entry_low']}-{r['entry_high']} SL {r['stop']} TP {r['targets_json']} {r['notes'] or ''}")
        m = db.one("SELECT raw_text FROM stockify_messages WHERE msg_id=?", (s["first_msg_id"],))
        print("Original message (untrusted text):\n" + "\n".join("  | " + ln for ln in m["raw_text"].splitlines()))
    elif args.action == "confirm":
        edits = {}
        if args.entry:
            parts = args.entry.split("-")
            edits["entry_low"], edits["entry_high"] = to_paisa(parts[0]), to_paisa(parts[-1])
        if args.stop:
            edits["stop"] = to_paisa(args.stop)
        if args.targets:
            edits["targets"] = sorted(to_paisa(x) for x in args.targets.split("/"))
        lc.confirm(db, args.target, **edits)
        print(f"confirmed {args.target}")
    elif args.action == "cancel":
        lc.cancel(db, args.target, args.reason or "cancelled by owner")
        print(f"cancelled {args.target}")
    elif args.action == "refresh":
        print(lc.refresh_states(db, parse_date(args.date) if args.date else app.clock.today_pkt()))
    return 0


def cmd_news(args) -> int:
    app = _app(args)
    for n in app.db.all("SELECT * FROM news_items ORDER BY published_at DESC LIMIT ?", (args.limit,)):
        tag = "RUMOUR " if n["is_rumour"] else ""
        print(f"{n['published_at'][:10]} {n['category']:16} {n['materiality']:6} s={n['sentiment']:+d} {tag}{n['headline'][:90]}"
              f" {json.loads(n['symbols_json']) or ''}")
    return 0


def cmd_search(args) -> int:
    from .memory.search import search

    app = _app(args)
    for r in search(app.db, args.query, kind=args.kind, symbol=args.symbol):
        print(f"{r['kind']:10} {r['as_of'][:10]} {r['symbol']:10} {r['ref_id']}  {r['snippet']}")
    return 0


def register(sub) -> None:
    s = sub.add_parser("stockify", help="Stockify inbox: paste/import/list/show/confirm/cancel/refresh")
    s.add_argument("action", choices=["paste", "import", "list", "show", "confirm", "cancel", "refresh"])
    s.add_argument("target", nargs="?", help="file for import, signal id for show/confirm/cancel")
    s.add_argument("--text", help="message text for paste (otherwise read from stdin)")
    s.add_argument("--news", action="store_true", help="message is from the news channel")
    s.add_argument("--posted-at", help="when it was posted, PKT, e.g. 2026-12-11T09:41")
    s.add_argument("--date-order", choices=["dmy", "mdy"], default="dmy", help="date order in a WhatsApp export")
    s.add_argument("--entry", help="confirm with entry, e.g. 100 or 100-102")
    s.add_argument("--stop", help="confirm with stop")
    s.add_argument("--targets", help="confirm with targets, e.g. 110/120")
    s.add_argument("--reason")
    s.add_argument("--date")
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_stockify)

    s = sub.add_parser("news", help="recent news items")
    s.add_argument("--limit", type=int, default=30)
    s.set_defaults(fn=cmd_news)

    s = sub.add_parser("search", help="search memory (research, decisions, lessons, messages)")
    s.add_argument("query")
    s.add_argument("--kind")
    s.add_argument("--symbol")
    s.set_defaults(fn=cmd_search)

    for extra in ("cli_phase4", "cli_phase5", "cli_phase6", "cli_phase7", "cli_whatsapp", "cli_intraday"):
        try:
            mod = __import__(f"psx_agent.{extra}", fromlist=["register"])
        except ImportError:
            continue
        mod.register(sub)
