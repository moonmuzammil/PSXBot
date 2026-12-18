"""StockIntel "Market Summary" Excel exports (Historical Data > Market Summary > Export Excel).

Checked on a real export, MarketSummary_Stocks_2026-12-17.xlsx:
- one sheet named like the file; header Symbol | Name | Open | High | Low | Close | Volume | Change | Change (%)
- every cell is text; "-" means no value; a blank row and a merged disclaimer row follow the data
- the trading date is only in the file / sheet name (YYYY-MM-DD), never in a cell
- no sector code, so futures are recognised by a hyphen in the symbol, and anything not already known from a PSX
  file is kept as kind OTHER (sector UNCLASSIFIED) with a warning, so it never counts as an ordinary stock.

Read with the standard library only (an .xlsx is a ZIP of XML parts), so no Excel package is needed.
"""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from ..memory.db import Database
from .bars import ParseResult, parse_bars

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
RELS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
UNCLASSIFIED = "UNCLASSIFIED"
EXPECTED = ["symbol", "name", "open", "high", "low", "close", "volume"]


def is_xlsx(data: bytes) -> bool:
    if data[:4] != b"PK\x03\x04":
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return "xl/workbook.xml" in z.namelist()
    except zipfile.BadZipFile:
        return False


def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return n - 1


def read_first_sheet(data: bytes) -> tuple[str, list[list[str]]]:
    """(sheet name, rows of cell text) for the first worksheet."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        sheet = wb.find("m:sheets/m:sheet", NS)
        if sheet is None:
            raise ValueError("workbook has no sheets")
        sheet_name = sheet.get("name", "")
        target = "xl/worksheets/sheet1.xml"
        if "xl/_rels/workbook.xml.rels" in names:
            rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            for r in rels:
                if r.get("Id") == sheet.get(RELS):
                    t = r.get("Target", "")
                    target = t.lstrip("/") if t.startswith("/") else "xl/" + t
        ws = ET.fromstring(z.read(target))
        rows: list[list[str]] = []
        for row in ws.iter(f"{{{NS['m']}}}row"):
            cells: dict[int, str] = {}
            for c in row.findall("m:c", NS):
                idx = _col_index(c.get("r", "A"))
                typ = c.get("t")
                if typ == "inlineStr":
                    val = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
                else:
                    v = c.find("m:v", NS)
                    val = v.text if v is not None and v.text is not None else ""
                    if typ == "s" and val:
                        val = shared[int(val)]
                cells[idx] = val.strip()
            if cells:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
        return sheet_name, rows


def session_date_from(file_name: str, sheet_name: str) -> str:
    for s in (file_name, sheet_name):
        m = DATE_RE.search(s or "")
        if m:
            return "-".join(m.groups())
    raise ValueError("can't tell the trading date: StockIntel puts it only in the file name (…_YYYY-MM-DD.xlsx); "
                     "keep the original file name")


def parse_market_summary_xlsx(data: bytes, file_name: str, db: Database, today=None) -> ParseResult:
    sheet_name, rows = read_first_sheet(data)
    d = session_date_from(file_name, sheet_name)
    if not rows:
        raise ValueError("the Excel file is empty")
    header = [h.strip().lower() for h in rows[0]]
    if header[:7] != EXPECTED:
        raise ValueError(f"not a StockIntel Market Summary export (header {rows[0][:9]})")
    known = {r["symbol"]: (r["kind"], r["sector"]) for r in db.all("SELECT symbol, kind, sector FROM instruments")}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "symbol", "open", "high", "low", "close", "volume"])
    names: dict[str, str] = {}
    futures = blanks = 0
    no_price: list[str] = []
    for r in rows[1:]:
        r = (r + [""] * 7)[:7]
        sym = r[0].strip().upper()
        if not sym or not any(r[2:7]):
            blanks += 1   # blank separator / merged disclaimer row
            continue
        if "-" in sym:
            futures += 1
            continue
        if "-" in (r[2], r[3], r[4], r[5]):
            no_price.append(sym)
            continue
        names[sym] = r[1]
        w.writerow([d, sym, *r[2:7]])
    res = parse_bars(buf.getvalue(), today=today)
    unknown = []
    for b in res.bars:
        b.name = names.get(b.symbol) or None
        if b.symbol in known:
            b.kind = known[b.symbol][0]
            continue
        nm = (b.name or "").upper()
        b.kind = "ETF" if "(ETF)" in nm else "OTHER"
        b.sector = UNCLASSIFIED
        unknown.append(b.symbol)
    if futures:
        res.issues.append(("INFO", "NON_EQUITY_SKIPPED", f"{futures} futures rows skipped (symbol has a hyphen)", None, "-"))
    if no_price:
        res.issues.append(("INFO", "NO_PRICE_SKIPPED", f"{len(no_price)} rows with no price ('-'): {', '.join(no_price[:10])}", None, "-"))
    if unknown:
        res.issues.append(("WARN", "UNCLASSIFIED_SYMBOLS",
                           f"{len(unknown)} symbols not yet known from a PSX file, kept as OTHER until a PSX file "
                           f"classifies them (debt, new listings): {', '.join(sorted(unknown)[:15])}", None, "-"))
    return res
