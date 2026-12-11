"""Build a small database shaped like WhatsApp Desktop's ChatStorage.sqlite (only the tables/columns the reader uses)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

EPOCH = datetime(2001, 1, 1, tzinfo=UTC)


def make_db(path: Path, wal: bool = True) -> sqlite3.Connection:
    c = sqlite3.connect(path, isolation_level=None)
    if wal:
        c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZSESSIONTYPE INTEGER);
    CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZMEMBERJID TEXT, ZCONTACTNAME TEXT);
    CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZGROUPMEMBER INTEGER, ZISFROMME INTEGER,
      ZMESSAGEDATE REAL, ZTEXT TEXT, ZSTANZAID TEXT, ZMESSAGETYPE INTEGER, ZFROMJID TEXT);
    INSERT INTO ZWACHATSESSION VALUES (1, '1203@g.us', 'Stockify Premium', 1), (2, '9230@s.whatsapp.net', 'Family', 0);
    INSERT INTO ZWAGROUPMEMBER VALUES (1, 1, '92300@s.whatsapp.net', 'Stockify Admin');
    """)
    return c


def add_msg(c: sqlite3.Connection, chat: int, when: datetime, text: str | None, from_me: int = 0, member: int | None = 1) -> int:
    cur = c.execute("INSERT INTO ZWAMESSAGE(ZCHATSESSION, ZGROUPMEMBER, ZISFROMME, ZMESSAGEDATE, ZTEXT, ZSTANZAID, ZMESSAGETYPE)"
                    " VALUES (?,?,?,?,?,?,0)", (chat, member, from_me, (when - EPOCH).total_seconds(), text, f"ST{when.timestamp()}"))
    return cur.lastrowid
