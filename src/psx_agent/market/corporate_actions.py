"""Corporate actions and point-in-time adjusted price series (spec §10).

Adjusted prices are used for indicators only. Orders, fills and P&L always use raw traded prices.
Methodology (backward adjustment, applied to bars strictly before ex_date):
  BONUS  r      -> factor 1/(1+r)            (r=0.10 for a 10% bonus)
  SPLIT  r      -> factor 1/r                (r=2 for a 2-for-1 split)
  RIGHT  r, S   -> factor TERP/P, TERP=(P + r*S)/(1+r), P = close before ex_date
  DIVIDEND D    -> factor (P-D)/P            (default on, so indicators see total-return prices; pass include_dividends=False for price-only)
Volumes are divided by the share-count factors (bonus, split, right).
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pandas as pd

from ..core.clock import now_iso, parse_date
from ..core.money import to_paisa
from ..memory.db import Database
from .instruments import ensure_instrument, normalize_symbol

TYPES = {"BONUS", "SPLIT", "DIVIDEND", "RIGHT"}


def import_corporate_actions_csv(db: Database, text: str, event_id: str | None, synthetic: bool = False) -> tuple[int, list[str]]:
    """Columns: symbol, ex_date, type, ratio?, amount_pkr?, subscription_price_pkr?, announced_date?"""
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.lower().strip(): c for c in reader.fieldnames or []}
    for need in ("symbol", "ex_date", "type"):
        if need not in cols:
            raise ValueError(f"corporate actions file needs a '{need}' column")
    n, errors = 0, []
    for i, row in enumerate(reader, start=2):
        g = {k: (row.get(v) or "").strip() for k, v in cols.items()}
        sym = normalize_symbol(g["symbol"])
        t = g["type"].upper()
        try:
            if t not in TYPES:
                raise ValueError(f"type must be one of {sorted(TYPES)}")
            ex = parse_date(g["ex_date"])
            ratio = str(Decimal(g["ratio"])) if g.get("ratio") else None
            amount = to_paisa(g["amount_pkr"]) if g.get("amount_pkr") else None
            sub = to_paisa(g["subscription_price_pkr"]) if g.get("subscription_price_pkr") else None
            if t in ("BONUS", "SPLIT", "RIGHT") and not ratio:
                raise ValueError(f"{t} needs ratio")
            if t == "RIGHT" and sub is None:
                raise ValueError("RIGHT needs subscription_price_pkr")
            if t == "DIVIDEND" and amount is None:
                raise ValueError("DIVIDEND needs amount_pkr")
            ann = parse_date(g["announced_date"]).isoformat() if g.get("announced_date") else None
        except Exception as e:  # noqa: BLE001 - report per line
            errors.append(f"line {i}: {e}")
            continue
        ensure_instrument(db, sym, synthetic=synthetic)
        db.execute(
            "INSERT OR IGNORE INTO corporate_actions(symbol, ex_date, action_type, ratio, amount, subscription_price, announced_date, event_id, recorded_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (sym, ex.isoformat(), t, ratio, amount, sub, ann, event_id, now_iso()),
        )
        n += 1
    return n, errors


def raw_bars(db: Database, symbol: str, as_of: date | None = None, start: date | None = None) -> pd.DataFrame:
    q = "SELECT session_date, open, high, low, close, volume FROM market_bars WHERE symbol=?"
    p: list = [symbol]
    if as_of:
        q += " AND session_date <= ?"
        p.append(as_of.isoformat())
    if start:
        q += " AND session_date >= ?"
        p.append(start.isoformat())
    rows = db.all(q + " ORDER BY session_date", p)
    df = pd.DataFrame([dict(r) for r in rows], columns=["session_date", "open", "high", "low", "close", "volume"])
    return df


def adjusted_bars(db: Database, symbol: str, as_of: date | None = None, include_dividends: bool = True) -> pd.DataFrame:
    """Return bars with float PKR adjusted OHLC + raw_close_paisa, using only actions with ex_date <= as_of."""
    df = raw_bars(db, symbol, as_of)
    if df.empty:
        return df.assign(raw_close_paisa=pd.Series(dtype="int64"))
    df["raw_close_paisa"] = df["close"].astype("int64")
    for c in ("open", "high", "low", "close"):
        df[c] = df[c].astype(float) / 100.0
    df["volume"] = df["volume"].astype(float)
    q = "SELECT * FROM corporate_actions WHERE symbol=?"
    p: list = [symbol]
    if as_of:
        q += " AND ex_date <= ?"
        p.append(as_of.isoformat())
    price_factor = pd.Series(1.0, index=df.index)
    vol_factor = pd.Series(1.0, index=df.index)
    for ca in db.all(q, p):
        before = df["session_date"] < ca["ex_date"]
        if not before.any():
            continue
        prev_close = df.loc[before, "raw_close_paisa"].iloc[-1] / 100.0
        t = ca["action_type"]
        if t == "BONUS":
            f = 1.0 / (1.0 + float(ca["ratio"]))
            vf = f
        elif t == "SPLIT":
            f = 1.0 / float(ca["ratio"])
            vf = f
        elif t == "RIGHT":
            r = float(ca["ratio"])
            s = ca["subscription_price"] / 100.0
            terp = (prev_close + r * s) / (1.0 + r)
            f = terp / prev_close if prev_close > 0 else 1.0
            vf = 1.0 / (1.0 + r)
        elif t == "DIVIDEND" and include_dividends:
            d = ca["amount"] / 100.0
            f = (prev_close - d) / prev_close if prev_close > d else 1.0
            vf = 1.0
        else:
            continue
        price_factor[before] *= f
        vol_factor[before] *= vf
    for c in ("open", "high", "low", "close"):
        df[c] = df[c] * price_factor
    df["volume"] = df["volume"] / vol_factor
    df["adj_factor"] = price_factor
    return df
