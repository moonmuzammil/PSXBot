"""Full-text memory search over research notes, decisions, lessons and Stockify messages (spec §8.1)."""

from __future__ import annotations

import re

from .db import Database


def index_text(db: Database, kind: str, ref_id: str, symbol: str | None, as_of: str | None, title: str, body: str) -> None:
    db.execute("DELETE FROM memory_fts WHERE kind=? AND ref_id=?", (kind, ref_id))
    db.execute("INSERT INTO memory_fts(kind, ref_id, symbol, as_of, title, body) VALUES (?,?,?,?,?,?)",
               (kind, ref_id, symbol or "", as_of or "", title, body))


def _fts_query(q: str) -> str:
    # quote each term so user text can't inject FTS syntax
    terms = re.findall(r"[\w.]+", q)
    return " ".join(f'"{t}"' for t in terms) or '""'


def search(db: Database, q: str, kind: str | None = None, symbol: str | None = None, limit: int = 20) -> list[dict]:
    sql = ("SELECT kind, ref_id, symbol, as_of, title, snippet(memory_fts, 5, '[', ']', '…', 12) AS snippet, bm25(memory_fts) AS rank"
           " FROM memory_fts WHERE memory_fts MATCH ?")
    p: list = [_fts_query(q)]
    if kind:
        sql += " AND kind=?"
        p.append(kind)
    if symbol:
        sql += " AND symbol=?"
        p.append(symbol.upper())
    sql += " ORDER BY rank LIMIT ?"
    p.append(limit)
    return [dict(r) for r in db.all(sql, p)]
