"""Deterministic SYNTHETIC market data for tests and demos. Tickers start with FX_ and are never real.

Nothing here represents PSX prices. The dashboard and reports label this data as synthetic.
"""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

import numpy as np

SECTORS = {
    "FX_CEMA": "Synthetic Cement", "FX_CEMB": "Synthetic Cement",
    "FX_BANKA": "Synthetic Islamic Banking", "FX_BANKB": "Synthetic Islamic Banking",
    "FX_FERTA": "Synthetic Fertilizer", "FX_TECHA": "Synthetic Technology",
    "FX_OILA": "Synthetic Oil & Gas", "FX_PHARMA": "Synthetic Pharma",
}
NON_COMPLIANT = {"FX_BANKB"}
NOT_ON_LIST = {"FX_PHARMA"}  # missing from the list -> UNKNOWN
INDEX = "FX_KMI30"


def trading_days(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def generate(out_dir: Path, sessions: int = 500, seed: int = 7, start: date = date(2024, 9, 2)) -> dict[str, Path]:
    rng = np.random.default_rng(seed)
    days = trading_days(start, sessions)
    bonus_i, div_i = (300, 250) if sessions > 300 else (int(sessions * 0.9), int(sessions * 0.75))  # corporate action sessions
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    closes_by_sym: dict[str, np.ndarray] = {}
    for k, sym in enumerate(SECTORS):
        price = 40.0 + 30.0 * k
        # regime drifts: alternate up/down/sideways blocks to create trends and pullbacks
        drift = np.repeat(rng.choice([0.0015, -0.001, 0.0003, 0.002], size=sessions // 50 + 1), 50)[:sessions]
        vol = 0.012 + 0.004 * (k % 3)
        rets = drift + rng.normal(0, vol, sessions)
        closes = []
        for i, d in enumerate(days):
            if sym == "FX_CEMA" and i == bonus_i:
                price = price / 1.10  # 10% bonus ex-date (matched by corporate action file)
            o = price * (1 + rng.normal(0, vol / 3))
            c = price * (1 + rets[i])
            h = max(o, c) * (1 + abs(rng.normal(0, vol / 2)))
            lo = min(o, c) * (1 - abs(rng.normal(0, vol / 2)))
            v = int(rng.lognormal(12.5, 0.5)) * 10
            rows.append((d.isoformat(), sym, round(o, 2), round(h, 2), round(lo, 2), round(c, 2), v))
            price = c
            closes.append(c)
        closes_by_sym[sym] = np.array(closes)
    # synthetic index: equal-weight average of normalized compliant closes
    comp = [s for s in SECTORS if s not in NON_COMPLIANT]
    norm = np.mean([closes_by_sym[s] / closes_by_sym[s][0] for s in comp], axis=0) * 10000
    for i, d in enumerate(days):
        c = norm[i]
        rows.append((d.isoformat(), INDEX, round(c, 2), round(c * 1.004, 2), round(c * 0.996, 2), round(c, 2), 1_000_000))

    paths = {}
    p = out_dir / "fixture_prices.csv"
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "symbol", "open", "high", "low", "close", "volume"])
        for r in rows:
            # keep OHLC consistent after rounding
            d, s, o, h, lo, c, v = r
            h = max(h, o, c)
            lo = min(lo, o, c)
            w.writerow([d, s, f"{o:.2f}", f"{h:.2f}", f"{lo:.2f}", f"{c:.2f}", v])
    paths["prices"] = p

    p = out_dir / "fixture_instruments.csv"
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "name", "sector", "kind", "lot_size", "status"])
        for s, sec in SECTORS.items():
            w.writerow([s, f"{s} (synthetic)", sec, "EQUITY", 1, "ACTIVE"])
        w.writerow([INDEX, "Synthetic Shariah index", "Index", "INDEX", 1, "ACTIVE"])
    paths["instruments"] = p

    p = out_dir / "fixture_shariah.csv"
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "status", "effective_from"])
        for s in SECTORS:
            if s in NOT_ON_LIST:
                continue
            w.writerow([s, "NON_COMPLIANT" if s in NON_COMPLIANT else "COMPLIANT", days[0].isoformat()])
    paths["shariah"] = p

    p = out_dir / "fixture_corporate_actions.csv"
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "ex_date", "type", "ratio", "amount_pkr", "subscription_price_pkr", "announced_date"])
        w.writerow(["FX_CEMA", days[bonus_i].isoformat(), "BONUS", "0.10", "", "", days[bonus_i - 20].isoformat()])
        w.writerow(["FX_FERTA", days[div_i].isoformat(), "DIVIDEND", "", "3.50", "", days[div_i - 20].isoformat()])
    paths["corporate_actions"] = p

    # synthetic quarterly fundamentals (long format), published 45 days after period end
    p = out_dir / "fixture_fundamentals.csv"
    quality = {"FX_CEMA": 1.0, "FX_FERTA": 1.0, "FX_TECHA": 1.0, "FX_OILA": -1.0, "FX_BANKA": 0.2}
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "period_end", "metric", "value", "published_date"])
        for s, q in quality.items():
            eps = 5.0
            for yr in (2023, 2024, 2025, 2026):
                for qe in ("03-31", "06-30", "09-30", "12-31"):
                    pe = date.fromisoformat(f"{yr}-{qe}")
                    pub = pe + timedelta(days=45)
                    if pub > days[-1]:
                        continue
                    eps = eps * (1 + 0.03 * q + rng.normal(0, 0.01))
                    ni = eps * 100e6
                    for m, v in (("eps", eps), ("net_income", ni), ("operating_cash_flow", ni * (1.1 if q > 0 else 0.4)),
                                 ("total_debt", 400e6 if q > 0 else 2500e6), ("total_equity", 1500e6),
                                 ("dividend_per_share", eps * 0.8 if q > 0 else 0)):
                        w.writerow([s, pe.isoformat(), m, f"{v:.4f}", pub.isoformat()])
    paths["fundamentals"] = p
    return paths


def load_into(app, out_dir: Path | None = None, sessions: int = 500) -> dict[str, str]:
    """Generate and import fixtures through the normal import path using the 'fixture' source."""
    from .ingestion.importers import (
        import_bars_file,
        import_corporate_actions_file,
        import_fundamentals_file,
        import_instruments_file,
        import_shariah_file,
    )

    out_dir = out_dir or app.settings.home / "fixtures"
    paths = generate(out_dir, sessions=sessions)
    reps = [
        import_instruments_file(app, paths["instruments"], source_id="fixture"),
        import_corporate_actions_file(app, paths["corporate_actions"], source_id="fixture"),
        import_bars_file(app, paths["prices"], source_id="fixture"),
        import_shariah_file(app, paths["shariah"], list_name="FIXTURE_LIST", source_id="fixture"),
        import_fundamentals_file(app, paths["fundamentals"], source_id="fixture"),
    ]
    return {r.kind: r.summary() for r in reps}
