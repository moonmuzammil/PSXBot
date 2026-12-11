"""WhatsApp Desktop reader CLI: check access, list chats, poll now."""

from __future__ import annotations

import os
import sys

from .core.clock import PKT


def cmd_whatsapp(args) -> int:
    from .cli import _app
    from .ingestion.stockify.whatsapp_desktop import (
        CORE_DATA_EPOCH,
        Snapshot,
        WhatsAppUnavailable,
        db_path,
        list_chats,
        poll,
        settings_of,
    )

    app = _app(args)
    w = settings_of(app)
    src = db_path(app)
    try:
        if args.action == "check":
            print(f"Reader enabled in config: {w['enabled']}")
            print(f"Database: {src} ({'found' if src.exists() else 'NOT FOUND'})")
            print(f"Python to give Full Disk Access (for the scheduler): {os.path.realpath(sys.executable)}")
            with Snapshot(src) as conn:
                names = {c["name"].strip().lower() for c in list_chats(conn, 1000)}
            for c in w["group_chats"] + w["news_chats"]:
                print(f"  chat '{c}': {'found' if c.strip().lower() in names else 'NOT FOUND'}")
            print("Read access OK.")
            return 0
        if args.action == "chats":
            from datetime import timedelta

            with Snapshot(src) as conn:
                for c in list_chats(conn, args.limit):
                    last = (CORE_DATA_EPOCH + timedelta(seconds=float(c["last"]))).astimezone(PKT).strftime("%Y-%m-%d %H:%M") if c["last"] else "-"
                    print(f"{c['name'][:40]:40} {c['messages']:7} msgs  last {last}")
            return 0
        r = poll(app, force=args.force)
        print(r.summary())
        return 0
    except WhatsAppUnavailable as e:
        print(f"Cannot read WhatsApp: {e}")
        return 1


def register(sub) -> None:
    s = sub.add_parser("whatsapp", help="read Stockify messages from WhatsApp Desktop (read-only): check | chats | poll")
    s.add_argument("action", choices=["check", "chats", "poll"])
    s.add_argument("--force", action="store_true", help="poll even if the database looks unchanged")
    s.add_argument("--limit", type=int, default=40)
    s.set_defaults(fn=cmd_whatsapp)

