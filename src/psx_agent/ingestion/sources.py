"""Source registry with entitlement notes (spec §4.2). A source cannot be enabled without one."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.clock import now_iso
from ..memory.db import Database


class SourceNotEnabled(PermissionError):
    pass


@dataclass(frozen=True)
class BuiltinSource:
    source_id: str
    name: str
    kind: str
    allowed_uses: str
    synthetic: bool = False
    entitlement: str | None = None  # only synthetic sources ship pre-enabled


BUILTIN_SOURCES = [
    BuiltinSource("fixture", "Synthetic test fixtures", "fixture", "tests and demos only", True,
                  "Synthetic data generated locally by this project; not market data."),
    BuiltinSource("owner_psx_prices", "PSX price files downloaded by owner", "file",
                  "personal research, local storage, no redistribution"),
    BuiltinSource("stockintel_exports", "StockIntel Market Summary Excel exports saved by owner", "file",
                  "personal research, local storage, no redistribution; Excel button only (StockIntel: no API history)"),
    BuiltinSource("stockintel_api", "StockIntel API daily candles (read-only scripts/stockintel_probe.py)", "file",
                  "personal research, local storage, no redistribution; StockIntel support allowed daily API fetch (21 Dec 2026)"),
    BuiltinSource("owner_shariah_list", "Official Shariah-compliant list files supplied by owner", "file",
                  "eligibility screening"),
    BuiltinSource("owner_corporate_actions", "Corporate action files supplied by owner", "file",
                  "price adjustment and portfolio accounting"),
    BuiltinSource("owner_fundamentals", "Company financials entered or exported by owner", "file",
                  "fundamental research"),
    BuiltinSource("owner_calendar", "PSX trading calendar maintained by owner", "file", "session checks"),
    BuiltinSource("stockify_group", "Stockify WhatsApp group (paste, export, or read-only WhatsApp Desktop reader)", "manual",
                  "personal research only; raw text stays local"),
    BuiltinSource("stockify_news", "Stockify WhatsApp news channel (paste, export, or read-only WhatsApp Desktop reader)", "manual",
                  "personal research only; raw text stays local"),
    BuiltinSource("owner_manual_fills", "Fills the owner confirms from Trade-Flair", "manual",
                  "manual-mode reconciliation"),
]


def ensure_builtin_sources(db: Database) -> None:
    now = now_iso()
    for s in BUILTIN_SOURCES:
        db.execute(
            "INSERT OR IGNORE INTO sources(source_id, name, kind, entitlement_note, allowed_uses, is_synthetic, enabled, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (s.source_id, s.name, s.kind, s.entitlement, s.allowed_uses, int(s.synthetic), int(s.entitlement is not None), now, now),
        )


def enable_source(db: Database, source_id: str, entitlement_note: str) -> None:
    if not entitlement_note or not entitlement_note.strip():
        raise ValueError("an entitlement note is required: say why you're allowed to use this source")
    cur = db.execute(
        "UPDATE sources SET enabled=1, entitlement_note=?, updated_at=? WHERE source_id=?",
        (entitlement_note.strip(), now_iso(), source_id),
    )
    if cur.rowcount == 0:
        raise KeyError(source_id)


def disable_source(db: Database, source_id: str) -> None:
    db.execute("UPDATE sources SET enabled=0, updated_at=? WHERE source_id=?", (now_iso(), source_id))


def require_enabled(db: Database, source_id: str) -> dict:
    r = db.one("SELECT * FROM sources WHERE source_id=?", (source_id,))
    if r is None:
        raise KeyError(f"unknown source {source_id}")
    if not r["enabled"]:
        raise SourceNotEnabled(
            f"source '{source_id}' is not enabled. Record why you may use it first:\n"
            f"  psx-agent sources enable {source_id} --note \"<your entitlement>\""
        )
    return dict(r)


def is_synthetic(db: Database, source_id: str) -> bool:
    return bool(db.scalar("SELECT is_synthetic FROM sources WHERE source_id=?", (source_id,)))
