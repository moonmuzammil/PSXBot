"""Immutable raw event store with content-hash dedup and a data-quality log."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..core.clock import now_iso
from ..core.ids import new_id, sha256_bytes
from ..memory.db import Database
from .sources import require_enabled


@dataclass(frozen=True)
class RawEvent:
    event_id: str
    source_id: str
    content_hash: str
    is_new: bool
    raw_path: str | None


def store_raw(
    db: Database,
    raw_dir: Path,
    source_id: str,
    kind: str,
    data: bytes,
    original_name: str | None = None,
    published_at: str | None = None,
    meta: dict | None = None,
) -> RawEvent:
    require_enabled(db, source_id)
    h = sha256_bytes(data)
    existing = db.one("SELECT event_id, raw_path FROM source_events WHERE source_id=? AND content_hash=?", (source_id, h))
    if existing:
        return RawEvent(existing["event_id"], source_id, h, False, existing["raw_path"])
    ext = Path(original_name).suffix if original_name else ".bin"
    dest = raw_dir / h[:2] / f"{h}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        dest.write_bytes(data)
    event_id = new_id("EVT")
    db.execute(
        "INSERT INTO source_events(event_id, source_id, kind, content_hash, original_name, raw_path, received_at, published_at, meta_json)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (event_id, source_id, kind, h, original_name, str(dest), now_iso(), published_at, json.dumps(meta or {})),
    )
    return RawEvent(event_id, source_id, h, True, str(dest))


def log_issue(
    db: Database, event_id: str | None, severity: str, code: str, detail: str, symbol: str | None = None, row_ref: str | None = None
) -> None:
    db.execute(
        "INSERT INTO data_quality_issues(event_id, severity, code, symbol, row_ref, detail, at) VALUES (?,?,?,?,?,?,?)",
        (event_id, severity, code, symbol, row_ref, detail, now_iso()),
    )
