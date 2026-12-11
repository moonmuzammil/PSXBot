"""Company fundamentals as point-in-time facts (spec §6.2 step 5). A fact is unknown before its publish date."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from ..core.clock import now_iso, parse_date
from ..market.instruments import normalize_symbol
from ..memory.db import Database

KNOWN_METRICS = {
    "eps", "revenue", "net_income", "operating_cash_flow", "total_debt", "total_equity", "dividend_per_share",
    "shares_outstanding", "gross_margin", "book_value_per_share",
}


def import_fundamentals_csv(db: Database, text: str, event_id: str | None) -> tuple[int, list[str]]:
    """Columns: symbol, period_end, metric, value, published_date, unit? (long format, one fact per row)."""
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.lower().strip(): c for c in reader.fieldnames or []}
    for need in ("symbol", "period_end", "metric", "value", "published_date"):
        if need not in cols:
            raise ValueError(f"fundamentals file needs a '{need}' column")
    n, errors = 0, []
    for i, row in enumerate(reader, start=2):
        g = {k: (row.get(v) or "").strip() for k, v in cols.items()}
        try:
            metric = g["metric"].lower()
            if metric not in KNOWN_METRICS:
                raise ValueError(f"unknown metric {metric!r} (known: {sorted(KNOWN_METRICS)})")
            val = str(Decimal(g["value"].replace(",", "")))
            pe = parse_date(g["period_end"])
            pub = parse_date(g["published_date"])
            if pub < pe:
                raise ValueError("published_date before period_end")
        except (ValueError, InvalidOperation) as e:
            errors.append(f"line {i}: {e}")
            continue
        db.execute(
            "INSERT OR IGNORE INTO financial_facts(symbol, period_end, metric, value, unit, published_date, event_id, recorded_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (normalize_symbol(g["symbol"]), pe.isoformat(), metric, val, g.get("unit") or "PKR", pub.isoformat(), event_id, now_iso()),
        )
        n += 1
    return n, errors


@dataclass
class FundamentalView:
    symbol: str
    as_of: str
    facts: dict[str, tuple[str, Decimal, str]] = field(default_factory=dict)  # metric -> (period_end, value, published)
    prior: dict[str, tuple[str, Decimal, str]] = field(default_factory=dict)  # same metric one year earlier
    derived: dict[str, float] = field(default_factory=dict)
    score: int | None = None          # 0..5 heuristic quality points, NOT a probability
    missing: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def view_as_of(db: Database, symbol: str, as_of: date, price_pkr: float | None = None) -> FundamentalView:
    v = FundamentalView(symbol, as_of.isoformat())
    rows = db.all(
        "SELECT metric, period_end, value, published_date FROM financial_facts WHERE symbol=? AND published_date <= ?"
        " ORDER BY metric, period_end DESC, published_date DESC",
        (symbol, as_of.isoformat()),
    )
    by_metric: dict[str, list] = {}
    for r in rows:
        by_metric.setdefault(r["metric"], []).append(r)
    for m, lst in by_metric.items():
        latest = lst[0]
        v.facts[m] = (latest["period_end"], Decimal(latest["value"]), latest["published_date"])
        pe = date.fromisoformat(latest["period_end"])
        for r in lst[1:]:
            d = date.fromisoformat(r["period_end"])
            if 330 <= (pe - d).days <= 400:
                v.prior[m] = (r["period_end"], Decimal(r["value"]), r["published_date"])
                break
    f = {k: float(x[1]) for k, x in v.facts.items()}
    p = {k: float(x[1]) for k, x in v.prior.items()}
    points, possible = 0, 0
    if "eps" in f and "eps" in p and p["eps"] != 0:
        v.derived["eps_growth_yoy"] = (f["eps"] - p["eps"]) / abs(p["eps"])
        possible += 1
        points += v.derived["eps_growth_yoy"] > 0
    else:
        v.missing.append("eps_growth_yoy")
    if "total_debt" in f and f.get("total_equity", 0) > 0:
        v.derived["debt_to_equity"] = f["total_debt"] / f["total_equity"]
        possible += 1
        points += v.derived["debt_to_equity"] < 1.0
    else:
        v.missing.append("debt_to_equity")
    if "operating_cash_flow" in f and "net_income" in f:
        possible += 1
        points += f["operating_cash_flow"] > 0 and f["operating_cash_flow"] >= 0.7 * f["net_income"]
        v.derived["ocf_to_net_income"] = f["operating_cash_flow"] / f["net_income"] if f["net_income"] else 0.0
    else:
        v.missing.append("cash_flow_quality")
    if price_pkr and "eps" in f and f["eps"] > 0:
        v.derived["pe_trailing_naive"] = price_pkr / f["eps"]
        v.notes.append("P/E uses the latest reported EPS as-is (not annualised)")
    if price_pkr and "dividend_per_share" in f:
        v.derived["dividend_yield_naive"] = f["dividend_per_share"] / price_pkr
        possible += 1
        points += v.derived["dividend_yield_naive"] > 0.03
    else:
        v.missing.append("dividend_yield")
    v.score = points if possible >= 3 else None
    if v.score is None:
        v.notes.append(f"only {possible} of 4 fundamental checks possible; score withheld")
    return v
