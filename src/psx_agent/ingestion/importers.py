"""File import services: raw store -> parse -> validate -> upsert, in one transaction per file."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ..core.context import App
from ..market.bars import flag_price_jumps, parse_bars, upsert_bars
from ..market.calendar import load_calendar_into_db
from ..market.corporate_actions import import_corporate_actions_csv
from ..market.instruments import upsert_instruments_csv
from ..shariah.eligibility import import_eligibility_csv
from .raw import log_issue, store_raw
from .sources import is_synthetic


@dataclass
class ImportReport:
    kind: str
    source_id: str
    event_id: str
    duplicate_file: bool
    stats: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        head = f"{self.kind}: " + ", ".join(f"{k}={v}" for k, v in self.stats.items())
        if self.duplicate_file:
            head += " (file already imported earlier; re-checked)"
        if self.errors:
            head += f"; {len(self.errors)} rejected rows"
        if self.warnings:
            head += f"; {len(self.warnings)} warnings"
        return head


def _read(path: Path) -> tuple[bytes, str]:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data, data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"{path} is not text")


def _zip_texts(data: bytes) -> list[str]:
    """Text members of a ZIP (PSX's Market Summary download is a ZIP holding one pipe-delimited file)."""
    import io
    import zipfile

    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir() or info.file_size > 50_000_000 or info.filename.startswith(("__MACOSX", ".")):
                continue
            raw = z.read(info)
            for enc in ("utf-8-sig", "cp1252"):
                try:
                    out.append(raw.decode(enc))
                    break
                except UnicodeDecodeError:
                    continue
    if not out:
        raise ValueError("the ZIP holds no readable text file")
    return out


def import_bars_file(app: App, path: Path, source_id: str = "owner_psx_prices", symbol: str | None = None) -> ImportReport:
    from ..market.summary_xlsx import is_xlsx, parse_market_summary_xlsx

    data = path.read_bytes()
    xlsx = is_xlsx(data)
    if xlsx and source_id == "owner_psx_prices":
        source_id = "stockintel_exports"  # keep StockIntel data separate from PSX files in the lineage
    if xlsx:  # StockIntel Market Summary export
        text = ""
    elif data[:4] == b"PK\x03\x04":  # a ZIP whatever its name (PSX names its Market Summary download *.lis.Z)
        texts = _zip_texts(data)
        text = "\n".join(t.strip("\n") for t in texts)
    else:
        _, text = _read(path)
    db = app.db
    with db.tx():
        ev = store_raw(db, app.settings.raw_dir, source_id, "bars", data, path.name)
        if xlsx:
            res = parse_market_summary_xlsx(data, path.name, db, today=app.clock.today_pkt())
        else:
            res = parse_bars(text, default_symbol=symbol, today=app.clock.today_pkt())
        stats = upsert_bars(db, res.bars, ev.event_id, synthetic=is_synthetic(db, source_id))
        rep = ImportReport("bars", source_id, ev.event_id, not ev.is_new, stats)
        for sev, code, detail, sym, row in res.issues:
            log_issue(db, ev.event_id, sev, code, detail, sym, row)
            (rep.errors if sev == "ERROR" else rep.warnings).append(f"row {row} {sym or ''} {code}: {detail}")
        jumps = flag_price_jumps(db, {b.symbol for b in res.bars}, ev.event_id)
        if jumps:
            rep.warnings.append(f"{jumps} large price jumps without a corporate action (see data-quality log)")
    return rep


def import_instruments_file(app: App, path: Path, source_id: str = "owner_psx_prices") -> ImportReport:
    data, text = _read(path)
    db = app.db
    with db.tx():
        ev = store_raw(db, app.settings.raw_dir, source_id, "instruments", data, path.name)
        n, errors = upsert_instruments_csv(db, text, synthetic=is_synthetic(db, source_id))
        for e in errors:
            log_issue(db, ev.event_id, "ERROR", "BAD_INSTRUMENT_ROW", e)
    return ImportReport("instruments", source_id, ev.event_id, not ev.is_new, {"rows": n}, errors)


def import_shariah_file(
    app: App, path: Path, list_name: str, effective_from: date | None = None, source_id: str = "owner_shariah_list"
) -> ImportReport:
    data, text = _read(path)
    db = app.db
    with db.tx():
        ev = store_raw(db, app.settings.raw_dir, source_id, "shariah_list", data, path.name, meta={"list_name": list_name})
        n, errors = import_eligibility_csv(db, text, list_name, f"{path.name} sha256:{ev.content_hash[:12]}", ev.event_id, effective_from)
        for e in errors:
            log_issue(db, ev.event_id, "ERROR", "BAD_SHARIAH_ROW", e)
    return ImportReport("shariah", source_id, ev.event_id, not ev.is_new, {"rows": n}, errors)


def import_corporate_actions_file(app: App, path: Path, source_id: str = "owner_corporate_actions") -> ImportReport:
    data, text = _read(path)
    db = app.db
    with db.tx():
        ev = store_raw(db, app.settings.raw_dir, source_id, "corporate_actions", data, path.name)
        n, errors = import_corporate_actions_csv(db, text, ev.event_id, synthetic=is_synthetic(db, source_id))
        for e in errors:
            log_issue(db, ev.event_id, "ERROR", "BAD_CORPORATE_ACTION", e)
    return ImportReport("corporate_actions", source_id, ev.event_id, not ev.is_new, {"rows": n}, errors)


def import_calendar_file(app: App, path: Path, source_id: str = "owner_calendar") -> ImportReport:
    data, text = _read(path)
    db = app.db
    with db.tx():
        ev = store_raw(db, app.settings.raw_dir, source_id, "calendar", data, path.name)
        cal = load_calendar_into_db(db, tomllib.loads(text))
    return ImportReport("calendar", source_id, ev.event_id, not ev.is_new,
                        {"version": cal.version, "verified": cal.verified, "valid_until": cal.valid_until.isoformat()})


def import_fundamentals_file(app: App, path: Path, source_id: str = "owner_fundamentals") -> ImportReport:
    from ..research.fundamentals import import_fundamentals_csv

    data, text = _read(path)
    db = app.db
    with db.tx():
        ev = store_raw(db, app.settings.raw_dir, source_id, "fundamentals", data, path.name)
        n, errors = import_fundamentals_csv(db, text, ev.event_id)
        for e in errors:
            log_issue(db, ev.event_id, "ERROR", "BAD_FUNDAMENTAL_ROW", e)
    return ImportReport("fundamentals", source_id, ev.event_id, not ev.is_new, {"rows": n}, errors)
