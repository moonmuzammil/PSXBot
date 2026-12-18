"""Instrument master (symbols, sectors, lot sizes, status)."""

from __future__ import annotations

import csv
import io

from ..core.clock import now_iso
from ..memory.db import Database

VALID_STATUS = {"ACTIVE", "SUSPENDED", "DELISTED", "UNKNOWN"}


def normalize_symbol(s: str) -> str:
    return s.strip().upper().replace(" ", "")


def ensure_instrument(db: Database, symbol: str, synthetic: bool = False, kind: str = "EQUITY",
                      name: str | None = None, sector: str | None = None) -> None:
    """Create an instrument the first time it is seen; fill name/sector if still empty. Never overwrites owner data."""
    db.execute(
        "INSERT OR IGNORE INTO instruments(symbol, name, sector, kind, status, is_synthetic, updated_at) VALUES (?,?,?,?,?,?,?)",
        (symbol, name, sector, kind, "ACTIVE", int(synthetic), now_iso()),
    )
    if sector and sector != "UNCLASSIFIED":
        # a symbol first seen without a sector (StockIntel Excel export) gets its real kind once a PSX file names it
        db.execute("UPDATE instruments SET kind=?, sector=? WHERE symbol=? AND sector='UNCLASSIFIED'", (kind, sector, symbol))
    if name or sector:
        db.execute("UPDATE instruments SET name=COALESCE(name, ?), sector=COALESCE(sector, ?) WHERE symbol=?", (name, sector, symbol))


def upsert_instruments_csv(db: Database, text: str, synthetic: bool = False) -> tuple[int, list[str]]:
    """Columns: symbol, name, sector, kind?, lot_size?, status?"""
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.lower().strip(): c for c in reader.fieldnames or []}
    if "symbol" not in cols:
        raise ValueError("instruments file needs a 'symbol' column")
    n, errors = 0, []
    for i, row in enumerate(reader, start=2):
        g = {k: (row.get(v) or "").strip() for k, v in cols.items()}
        sym = normalize_symbol(g["symbol"])
        if not sym:
            errors.append(f"line {i}: empty symbol")
            continue
        status = (g.get("status") or "ACTIVE").upper()
        if status not in VALID_STATUS:
            errors.append(f"line {i}: bad status {status}")
            continue
        kind = (g.get("kind") or "EQUITY").upper()
        lot = int(g.get("lot_size") or 1)
        db.execute(
            "INSERT INTO instruments(symbol, name, sector, kind, lot_size, status, is_synthetic, updated_at) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(symbol) DO UPDATE SET name=COALESCE(excluded.name, name), sector=COALESCE(excluded.sector, sector),"
            " kind=excluded.kind, lot_size=excluded.lot_size, status=excluded.status, updated_at=excluded.updated_at",
            (sym, g.get("name") or None, g.get("sector") or None, kind, lot, status, int(synthetic), now_iso()),
        )
        n += 1
    return n, errors


def get_instrument(db: Database, symbol: str):
    return db.one("SELECT * FROM instruments WHERE symbol=?", (symbol,))
