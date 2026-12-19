"""Daily OHLCV import with validation, provenance and revision tracking."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date

from ..core.clock import now_iso, parse_date
from ..core.money import MoneyError, to_paisa
from ..memory.db import Database
from .instruments import ensure_instrument, normalize_symbol

ALIASES = {
    "date": ("date", "session_date", "trade_date", "time"),
    "symbol": ("symbol", "ticker", "scrip", "code"),
    "open": ("open",),
    "high": ("high",),
    "low": ("low",),
    "close": ("close", "price", "current", "last"),
    "volume": ("volume", "vol", "shares"),
}


@dataclass
class ParsedBar:
    symbol: str
    session_date: str
    open: int
    high: int
    low: int
    close: int
    volume: int
    row_ref: str
    kind: str = "EQUITY"          # instrument kind when first seen (EQUITY | ETF | OTHER)
    name: str | None = None
    sector: str | None = None


@dataclass
class ParseResult:
    bars: list[ParsedBar] = field(default_factory=list)
    issues: list[tuple[str, str, str, str | None, str]] = field(default_factory=list)  # severity, code, detail, symbol, row


def _pick(cols: dict[str, str], key: str) -> str | None:
    for a in ALIASES[key]:
        if a in cols:
            return cols[a]
    return None


PSX_ETF_SECTORS = {"0837"}
PSX_OTHER_SECTORS = {"0836", "0806"}   # REITs, closed-end funds


def psx_kind(sector: str, name: str) -> str:
    if sector in PSX_ETF_SECTORS:
        return "ETF"
    if sector in PSX_OTHER_SECTORS or re.search(r"\((PR|PRS)\)", name or ""):
        return "OTHER"
    return "EQUITY"


def parse_bars(text: str, default_symbol: str | None = None, today: date | None = None) -> ParseResult:
    """Parse a generic CSV (headers) or PSX pipe-delimited closing-rate file.

    PSX pipe format (Market Summary (Closing) file from the PSX data portal, checked on a real 14DEC2026 file):
    DATE|SYMBOL|SECTOR_CODE|COMPANY|OPEN|HIGH|LOW|CLOSE|VOLUME|LDCP
    Only sector codes 08xx (ready-market listed securities) are kept. Code 36 (government and corporate sukuk / debt)
    and 40/41 (single-stock and index futures) are skipped. Within 08xx, 0837 = ETF, 0836 (REITs), 0806 (closed-end
    funds) and preference / non-voting shares ("(PR)", "(PRS)" in the name) are kept as kind OTHER so they never
    count as ordinary stocks.
    """
    res = ParseResult()
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    if first.count("|") >= 5:
        rows = []
        skipped: dict[str, int] = {}
        for i, ln in enumerate(text.splitlines(), start=1):
            parts = [p.strip() for p in ln.split("|")]
            if len(parts) < 9 or not parts[1]:
                if ln.strip():
                    res.issues.append(("WARN", "UNPARSEABLE_LINE", ln[:80], None, str(i)))
                continue
            sector = parts[2]
            if not sector.startswith("08") or "-" in parts[1]:
                # 36 = debt (GoP and corporate sukuk), 40/41 = futures: not tradeable for this bot
                skipped[sector or "?"] = skipped.get(sector or "?", 0) + 1
                continue
            rows.append((str(i), dict(date=parts[0], symbol=parts[1], open=parts[4], high=parts[5], low=parts[6],
                                      close=parts[7], volume=parts[8], kind=psx_kind(sector, parts[3]),
                                      name=parts[3] or None, sector=sector)))
        if skipped:
            detail = ", ".join(f"sector {k}: {v}" for k, v in sorted(skipped.items()))
            res.issues.append(("INFO", "NON_EQUITY_SKIPPED",
                               f"{sum(skipped.values())} non-equity rows skipped (debt, futures): {detail}", None, "-"))
    else:
        reader = csv.DictReader(io.StringIO(text))
        cols = {c.lower().strip(): c for c in (reader.fieldnames or [])}
        keys = {k: _pick(cols, k) for k in ALIASES}
        missing = [k for k in ("date", "open", "high", "low", "close", "volume") if not keys[k]]
        if missing:
            raise ValueError(f"price file is missing columns: {', '.join(missing)}")
        if not keys["symbol"] and not default_symbol:
            raise ValueError("file has no symbol column; pass --symbol")
        rows = []
        for i, r in enumerate(reader, start=2):
            rows.append((str(i), {k: (r.get(c) or "") if c else "" for k, c in keys.items()}))

    seen: dict[tuple[str, str], ParsedBar] = {}
    poisoned: set[tuple[str, str]] = set()
    today = today or date.today()
    for ref, r in rows:
        sym = normalize_symbol(r.get("symbol") or default_symbol or "")
        try:
            d = parse_date(r["date"].split(" ")[0] if " " in r["date"] and ":" in r["date"] else r["date"])
        except ValueError:
            res.issues.append(("ERROR", "BAD_DATE", f"date {r['date']!r}", sym, ref))
            continue
        if d > today:
            res.issues.append(("ERROR", "FUTURE_DATE", f"{d} is in the future", sym, ref))
            continue
        try:
            o, h, lo, c = (to_paisa(r[k]) for k in ("open", "high", "low", "close"))
            v = int(str(r["volume"]).replace(",", "").split(".")[0] or "0")
        except (MoneyError, ValueError) as e:
            res.issues.append(("ERROR", "BAD_NUMBER", str(e), sym, ref))
            continue
        if min(o, h, lo, c) <= 0:
            res.issues.append(("ERROR", "NON_POSITIVE_PRICE", f"o={o} h={h} l={lo} c={c}", sym, ref))
            continue
        if v < 0:
            res.issues.append(("ERROR", "NEGATIVE_VOLUME", str(v), sym, ref))
            continue
        if not (h >= max(o, lo) and lo <= o):
            res.issues.append(("ERROR", "OHLC_INCONSISTENT", f"o={o} h={h} l={lo} c={c}", sym, ref))
            continue
        if not lo <= c <= h:
            # PSX's official close can sit outside the day's traded range on thinly traded stocks (seen on real
            # 17 Dec 2026 files, same values from PSX and StockIntel). Keep the official close and stretch the
            # range to include it, so indicators stay consistent; the original high/low are in the warning.
            res.issues.append(("WARN", "CLOSE_OUTSIDE_RANGE", f"official close {c} outside traded range l={lo} h={h}; range stretched", sym, ref))
            h, lo = max(h, c), min(lo, c)
        if d.weekday() >= 5:
            res.issues.append(("WARN", "WEEKEND_DATE", f"{d} is a weekend", sym, ref))
        if v == 0:
            res.issues.append(("INFO", "ZERO_VOLUME", f"{d} no trades", sym, ref))
        bar = ParsedBar(sym, d.isoformat(), o, h, lo, c, v, ref, r.get("kind") or "EQUITY", r.get("name"), r.get("sector"))
        key = (sym, bar.session_date)
        if key in poisoned:
            continue
        if key in seen:
            prev = seen[key]
            if (prev.open, prev.high, prev.low, prev.close, prev.volume) != (o, h, lo, c, v):
                res.issues.append(("ERROR", "CONFLICTING_DUPLICATE", f"{sym} {d} appears twice with different values", sym, ref))
                seen.pop(key)
                poisoned.add(key)
            continue
        seen[key] = bar
    res.bars = list(seen.values())
    return res


def upsert_bars(db: Database, bars: list[ParsedBar], event_id: str | None, synthetic: bool) -> dict[str, int]:
    """Insert bars; a changed existing bar is updated and its old values kept in bar_revisions."""
    stats = {"inserted": 0, "unchanged": 0, "revised": 0}
    now = now_iso()
    for b in bars:
        ensure_instrument(db, b.symbol, synthetic=synthetic, kind=b.kind, name=b.name, sector=b.sector)
        old = db.one("SELECT open, high, low, close, volume FROM market_bars WHERE symbol=? AND session_date=?",
                     (b.symbol, b.session_date))
        new_vals = (b.open, b.high, b.low, b.close, b.volume)
        if old is None:
            db.execute(
                "INSERT INTO market_bars(symbol, session_date, open, high, low, close, volume, event_id, ingested_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (b.symbol, b.session_date, *new_vals, event_id, now),
            )
            stats["inserted"] += 1
        elif tuple(old) == new_vals:
            stats["unchanged"] += 1
        else:
            db.execute(
                "INSERT INTO bar_revisions(symbol, session_date, old_json, new_json, event_id, at) VALUES (?,?,?,?,?,?)",
                (b.symbol, b.session_date, json.dumps(dict(old)), json.dumps(dict(zip(("open", "high", "low", "close", "volume"), new_vals, strict=True))), event_id, now),
            )
            db.execute(
                "UPDATE market_bars SET open=?, high=?, low=?, close=?, volume=?, event_id=?, ingested_at=? WHERE symbol=? AND session_date=?",
                (*new_vals, event_id, now, b.symbol, b.session_date),
            )
            stats["revised"] += 1
    return stats


def flag_price_jumps(db: Database, symbols: set[str], event_id: str | None, threshold_bps: int = 3000) -> int:
    """Warn on close-to-close moves beyond threshold (possible bad data or unadjusted corporate action)."""
    from ..ingestion.raw import log_issue

    n = 0
    for s in symbols:
        rows = db.all("SELECT session_date, close FROM market_bars WHERE symbol=? ORDER BY session_date", (s,))
        for prev, cur in zip(rows, rows[1:], strict=False):
            change = abs(cur["close"] - prev["close"]) * 10000 // prev["close"]
            if change > threshold_bps:
                has_ca = db.scalar("SELECT 1 FROM corporate_actions WHERE symbol=? AND ex_date=?", (s, cur["session_date"]))
                if not has_ca:
                    log_issue(db, event_id, "WARN", "PRICE_JUMP",
                              f"{s} moved {change / 100:.1f}% on {cur['session_date']} with no corporate action on file", s)
                    n += 1
    return n


def latest_session(db: Database) -> str | None:
    return db.scalar("SELECT MAX(session_date) FROM market_bars b JOIN instruments i USING(symbol) WHERE i.kind='EQUITY'")


def freshness(db: Database) -> list[dict]:
    """Per symbol: last bar date and how many market sessions behind the latest market date it is."""
    latest = latest_session(db)
    if not latest:
        return []
    dates = [r[0] for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY session_date DESC LIMIT 400")]
    idx = {d: i for i, d in enumerate(dates)}
    out = []
    for r in db.all(
        "SELECT i.symbol, i.status, i.is_synthetic, MAX(b.session_date) AS last FROM instruments i "
        "LEFT JOIN market_bars b USING(symbol) WHERE i.kind='EQUITY' GROUP BY i.symbol ORDER BY i.symbol"
    ):
        behind = idx.get(r["last"], len(dates)) if r["last"] else None
        out.append({"symbol": r["symbol"], "status": r["status"], "last_bar": r["last"], "sessions_behind": behind,
                    "synthetic": bool(r["is_synthetic"])})
    return out
