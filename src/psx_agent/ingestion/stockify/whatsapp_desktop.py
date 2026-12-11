"""Read Stockify messages from WhatsApp Desktop's local chat database on the Mac (read-only).

How it stays safe:
- It never opens WhatsApp's own files for writing. Each poll copies ChatStorage.sqlite (plus its -wal/-shm files)
  to a private temp folder, reads the copy, and deletes it. WhatsApp itself is never contacted or automated.
- Only the chats named in config ([whatsapp] group_chats / news_chats) are read. Nothing else leaves the database.
- Messages go through the normal Stockify inbox (ingest_message): same parser, dedup, Shariah and risk gates.
  Calls stay advisory and need the usual confirmation rules before they can seed a candidate.

The database layout is WhatsApp's internal Core Data schema (ZWAMESSAGE, ZWACHATSESSION, ZWAGROUPMEMBER). It is not a
public API, so an app update can change it; the reader checks the tables and says plainly when it no longer matches.
The fallback is a chat export (.txt) dropped into inbox/stockify/.

macOS needs Full Disk Access for the process that reads the file (Terminal, or the venv's Python for launchd).
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ...core.clock import now_iso
from ...core.context import App
from ..raw import store_raw
from .importer import CHANNEL_SOURCE, InboxResult, ingest_message

DEFAULT_DB = "~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite"
CORE_DATA_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)
REQUIRED = {"ZWAMESSAGE": {"Z_PK", "ZCHATSESSION", "ZTEXT", "ZMESSAGEDATE"}, "ZWACHATSESSION": {"Z_PK", "ZPARTNERNAME"}}


class WhatsAppUnavailable(RuntimeError):
    pass


@dataclass
class PollResult:
    chats: dict[str, InboxResult] = field(default_factory=dict)
    skipped_unchanged: bool = False
    missing_chats: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.skipped_unchanged:
            return "WhatsApp database unchanged since the last poll"
        parts = [f"{c}: {r.summary()}" for c, r in self.chats.items()]
        if self.missing_chats:
            parts.append(f"not found: {', '.join(self.missing_chats)} (see `psx-agent whatsapp chats`)")
        return " | ".join(parts) or "nothing to read"


def settings_of(app: App) -> dict:
    w = dict(app.settings.raw.get("whatsapp", {}))
    w.setdefault("enabled", False)
    w.setdefault("db_path", DEFAULT_DB)
    w.setdefault("group_chats", ["Stockify"])
    w.setdefault("news_chats", [])
    w.setdefault("backfill_days", 30)
    return w


def db_path(app: App) -> Path:
    return Path(settings_of(app)["db_path"]).expanduser()


def _signature(src: Path) -> list:
    sig = []
    for suffix in ("", "-wal"):
        p = Path(str(src) + suffix)
        if p.exists():
            st = p.stat()
            sig.append([suffix, st.st_size, st.st_mtime_ns])
    return sig


class Snapshot:
    """A private, read-only copy of the WhatsApp database for one poll."""

    def __init__(self, src: Path):
        self.src = src
        self.tmp: Path | None = None
        self.conn: sqlite3.Connection | None = None

    def __enter__(self) -> sqlite3.Connection:
        if not self.src.exists():
            raise WhatsAppUnavailable(f"WhatsApp database not found at {self.src}. Is WhatsApp Desktop installed and signed in?")
        self.tmp = Path(tempfile.mkdtemp(prefix="psx-wa-"))
        try:
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(self.src) + suffix)
                if p.exists():
                    shutil.copy2(p, self.tmp / (self.src.name + suffix))
        except PermissionError as e:
            raise WhatsAppUnavailable(
                "macOS blocked reading WhatsApp's data. Give Full Disk Access to the app running psx-agent "
                "(Terminal, or the Python shown by `psx-agent whatsapp check`). See docs/operations-runbook.md.") from e
        # the copy is ours: opening it normally lets SQLite apply the copied WAL; WhatsApp's files are untouched
        self.conn = sqlite3.connect(self.tmp / self.src.name)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA query_only = ON")
        return self.conn

    def __exit__(self, *exc) -> None:
        if self.conn:
            self.conn.close()
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def check_schema(conn: sqlite3.Connection) -> dict[str, set[str]]:
    cols = {t: _columns(conn, t) for t in ("ZWAMESSAGE", "ZWACHATSESSION", "ZWAGROUPMEMBER")}
    for t, need in REQUIRED.items():
        if not need <= cols[t]:
            raise WhatsAppUnavailable(
                f"WhatsApp's database layout changed ({t} lacks {sorted(need - cols[t])}). Use a chat export "
                "(.txt) in inbox/stockify/ until the reader is updated.")
    return cols


def list_chats(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    check_schema(conn)
    return [dict(r) for r in conn.execute(
        "SELECT s.ZPARTNERNAME AS name, COUNT(m.Z_PK) AS messages, MAX(m.ZMESSAGEDATE) AS last FROM ZWACHATSESSION s"
        " LEFT JOIN ZWAMESSAGE m ON m.ZCHATSESSION = s.Z_PK WHERE s.ZPARTNERNAME IS NOT NULL"
        " GROUP BY s.Z_PK ORDER BY last DESC LIMIT ?", (limit,))]


def _to_dt(v) -> datetime | None:
    if v is None:
        return None
    return CORE_DATA_EPOCH + timedelta(seconds=float(v))


def read_messages(conn: sqlite3.Connection, chat: str, after_pk: int, since: datetime | None) -> tuple[list[dict], bool]:
    """Text messages in one chat after a cursor. Returns (messages, chat_found)."""
    cols = check_schema(conn)
    sess = [r[0] for r in conn.execute("SELECT Z_PK FROM ZWACHATSESSION WHERE lower(trim(ZPARTNERNAME)) = lower(trim(?))", (chat,))]
    if not sess:
        return [], False
    m, g = cols["ZWAMESSAGE"], cols["ZWAGROUPMEMBER"]
    sel = ["m.Z_PK AS pk", "m.ZTEXT AS text", "m.ZMESSAGEDATE AS ts"]
    sel.append("m.ZSTANZAID AS stanza" if "ZSTANZAID" in m else "NULL AS stanza")
    sel.append("m.ZISFROMME AS from_me" if "ZISFROMME" in m else "0 AS from_me")
    join = ""
    if "ZGROUPMEMBER" in m and {"Z_PK", "ZCONTACTNAME"} <= g:
        join = " LEFT JOIN ZWAGROUPMEMBER gm ON gm.Z_PK = m.ZGROUPMEMBER"
        sel.append("COALESCE(gm.ZCONTACTNAME, gm.ZMEMBERJID) AS sender" if "ZMEMBERJID" in g else "gm.ZCONTACTNAME AS sender")
    else:
        sel.append("NULL AS sender")
    q = (f"SELECT {', '.join(sel)} FROM ZWAMESSAGE m{join} WHERE m.ZCHATSESSION IN ({','.join('?' * len(sess))})"
         " AND m.Z_PK > ? AND m.ZTEXT IS NOT NULL AND trim(m.ZTEXT) != ''")
    p: list = [*sess, after_pk]
    if since is not None:
        q += " AND m.ZMESSAGEDATE >= ?"
        p.append((since - CORE_DATA_EPOCH).total_seconds())
    rows = [dict(r) for r in conn.execute(q + " ORDER BY m.Z_PK", p)]
    for r in rows:
        r["posted_at"] = _to_dt(r.pop("ts"))
    return rows, True


def poll(app: App, force: bool = False) -> PollResult:
    w = settings_of(app)
    src = db_path(app)
    db = app.db
    res = PollResult()
    sig = _signature(src)
    if not force and sig and db.get_state("whatsapp:signature") == sig:
        res.skipped_unchanged = True
        return res
    chats = [(c, "GROUP") for c in w["group_chats"]] + [(c, "NEWS_CHANNEL") for c in w["news_chats"]]
    with Snapshot(src) as conn:
        for chat, channel in chats:
            key = f"whatsapp:last_pk:{chat.lower()}"
            cursor = int(db.get_state(key, 0))
            since = None if cursor else datetime.now(UTC) - timedelta(days=int(w["backfill_days"]))
            msgs, found = read_messages(conn, chat, cursor, since)
            if not found:
                res.missing_chats.append(chat)
                continue
            if cursor and not msgs:
                top = conn.execute("SELECT MAX(Z_PK) FROM ZWAMESSAGE").fetchone()[0] or 0
                if top < cursor:  # WhatsApp was reinstalled or resynced: re-read; content-hash dedup prevents repeats
                    db.set_state(key, 0)
                    msgs, _ = read_messages(conn, chat, 0, datetime.now(UTC) - timedelta(days=int(w["backfill_days"])))
            r = InboxResult()
            if msgs:
                payload = json.dumps([{"stanza": m["stanza"], "posted_at": m["posted_at"].isoformat() if m["posted_at"] else None,
                                       "sender": m["sender"], "text": m["text"]} for m in msgs], ensure_ascii=False).encode()
                with db.tx():
                    ev = store_raw(db, app.settings.raw_dir, CHANNEL_SOURCE[channel], "whatsapp_desktop", payload,
                                   f"whatsapp-{chat}.json", meta={"chat": chat, "first_pk": msgs[0]["pk"], "last_pk": msgs[-1]["pk"]})
                for m in msgs:
                    if m["from_me"]:
                        continue  # the owner's own replies are not Stockify calls
                    ingest_message(app, m["text"], channel, m["posted_at"], m["sender"], ev.event_id, r)
                db.set_state(key, msgs[-1]["pk"])
            res.chats[chat] = r
    db.set_state("whatsapp:signature", sig)
    db.set_state("whatsapp:last_poll", now_iso())
    return res
