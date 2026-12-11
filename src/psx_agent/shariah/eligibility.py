"""Effective-dated Shariah eligibility (spec §7.1). Unknown or conflicting means NOT eligible for new trades."""

from __future__ import annotations

import csv
import io
from datetime import date
from enum import StrEnum

from ..core.clock import now_iso, parse_date
from ..market.instruments import normalize_symbol
from ..memory.db import Database


class ShariahStatus(StrEnum):
    COMPLIANT = "COMPLIANT"
    NON_COMPLIANT = "NON_COMPLIANT"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


def import_eligibility_csv(
    db: Database, text: str, list_name: str, evidence: str, event_id: str | None, default_effective_from: date | None = None
) -> tuple[int, list[str]]:
    """Columns: symbol, status (COMPLIANT/NON_COMPLIANT; default COMPLIANT), effective_from?, effective_to?

    A list that only names compliant symbols (like the KMI All Share constituents) works with just 'symbol'
    plus --effective-from. Symbols missing from the list are NOT inferred non-compliant; they stay UNKNOWN.
    """
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.lower().strip(): c for c in reader.fieldnames or []}
    if "symbol" not in cols:
        raise ValueError("Shariah file needs a 'symbol' column")
    n, errors = 0, []
    for i, row in enumerate(reader, start=2):
        g = {k: (row.get(v) or "").strip() for k, v in cols.items()}
        sym = normalize_symbol(g["symbol"])
        if not sym:
            continue
        status = (g.get("status") or "COMPLIANT").upper().replace("-", "_").replace(" ", "_")
        if status in ("YES", "Y", "SHARIAH_COMPLIANT"):
            status = "COMPLIANT"
        if status in ("NO", "N"):
            status = "NON_COMPLIANT"
        if status not in ("COMPLIANT", "NON_COMPLIANT"):
            errors.append(f"line {i}: unknown status {status!r}")
            continue
        try:
            eff_from = parse_date(g["effective_from"]) if g.get("effective_from") else default_effective_from
            eff_to = parse_date(g["effective_to"]) if g.get("effective_to") else None
        except ValueError as e:
            errors.append(f"line {i}: {e}")
            continue
        if eff_from is None:
            errors.append(f"line {i}: no effective_from (column or --effective-from)")
            continue
        db.execute(
            "INSERT OR IGNORE INTO eligibility_history(symbol, status, effective_from, effective_to, list_name, evidence, event_id, recorded_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (sym, status, eff_from.isoformat(), eff_to.isoformat() if eff_to else None, list_name, evidence, event_id, now_iso()),
        )
        n += 1
    return n, errors


def status_on(db: Database, symbol: str, on: date) -> tuple[ShariahStatus, list[dict]]:
    """Point-in-time status. For each list, the most recent record effective on that date wins."""
    rows = db.all(
        "SELECT * FROM eligibility_history WHERE symbol=? AND effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)"
        " ORDER BY effective_from DESC, id DESC",
        (symbol, on.isoformat(), on.isoformat()),
    )
    if not rows:
        return ShariahStatus.UNKNOWN, []
    latest_per_list: dict[str, dict] = {}
    for r in rows:
        latest_per_list.setdefault(r["list_name"], dict(r))
    statuses = {r["status"] for r in latest_per_list.values()}
    evidence = list(latest_per_list.values())
    if len(statuses) > 1:
        return ShariahStatus.CONFLICT, evidence
    return ShariahStatus(statuses.pop()), evidence


def is_eligible_for_new_trade(db: Database, symbol: str, on: date) -> bool:
    return status_on(db, symbol, on)[0] is ShariahStatus.COMPLIANT
