"""Shadow tracking: what would have happened to picks the practice account skipped.

Read-only view over decisions and outcomes. Nothing here creates orders, uses cash or touches the paper portfolio.
Each pick is counted once: re-runs for the same day are merged, and while a stock's earlier pick (bought or shadow) is
still open, a new pick of that stock is a repeat, not new evidence. This mirrors the paper account, which never holds
two positions in one stock.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from ..memory.db import Database
from .metrics import OutcomeStats, stats_from_rows

OPEN = ("PENDING", "NO_DATA")
ENTRY_WINDOW = 2                # sessions a pick may wait to be bought, as in simulate()


@dataclass(frozen=True)
class ShadowPick:
    decision_id: str
    symbol: str
    strategy_id: str
    picked_on: str
    reasons: list[str]          # why the practice account skipped it
    entry_limit: int
    stop: int
    target: int
    status: str                 # as in simulate.SimOutcome
    entry_price: int | None
    entry_date: str | None
    exit_price: int | None
    exit_date: str | None
    net_return_bps: int | None  # after estimated fees
    r_multiple_x100: int | None

    @property
    def closed(self) -> bool:
        return self.net_return_bps is not None


def shadow_picks(db: Database, namespace: str = "PAPER") -> list[ShadowPick]:
    rows = [dict(r) for r in db.all(
        "SELECT d.decision_id, d.symbol, d.strategy_id, d.as_of_date, d.entry_high, d.stop, d.target, d.guard_result, d.reason_codes_json,"
        " o.status, o.entry_price, o.exit_price, o.net_return_bps, o.r_multiple_x100, o.detail_json,"
        " EXISTS(SELECT 1 FROM orders x WHERE x.decision_id=d.decision_id) AS ordered"
        " FROM decisions d LEFT JOIN outcomes o USING(decision_id)"
        " WHERE d.namespace=? AND d.action='BUY_CANDIDATE' AND d.guard_result IN ('APPROVED','REJECTED') ORDER BY d.as_of_date, d.score DESC, d.created_at, d.decision_id", (namespace,))]
    by_day: dict[tuple, dict] = {}
    for r in rows:                      # the same stock can be picked by two strategies or in two runs on one day
        key = (r["as_of_date"], r["symbol"])
        if key not in by_day or (r["ordered"] and not by_day[key]["ordered"]):
            by_day[key] = r
    busy_until: dict[str, str] = {}
    out = []
    for r in sorted(by_day.values(), key=lambda x: x["as_of_date"]):
        if r["as_of_date"] < busy_until.get(r["symbol"], ""):
            continue
        detail = json.loads(r["detail_json"] or "{}")
        status = r["status"] or "PENDING"
        if status in OPEN:
            busy_until[r["symbol"]] = "9999-12-31"
        else:                           # sold, or the buying window ended without a buy
            busy_until[r["symbol"]] = detail.get("exit_date") or db.scalar(
                "SELECT session_date FROM market_bars WHERE symbol=? AND session_date>? ORDER BY session_date LIMIT 1 OFFSET ?",
                (r["symbol"], r["as_of_date"], ENTRY_WINDOW - 1)) or r["as_of_date"]
        if r["ordered"] or r["guard_result"] != "REJECTED":
            continue
        out.append(ShadowPick(
            r["decision_id"], r["symbol"], r["strategy_id"], r["as_of_date"],
            [c for c in json.loads(r["reason_codes_json"] or "[]") if not c.startswith("WARN:")],
            r["entry_high"], r["stop"], r["target"], status, r["entry_price"], detail.get("entry_date"), r["exit_price"],
            detail.get("exit_date"), r["net_return_bps"], r["r_multiple_x100"]))
    return out


def shadow_stats(picks: list[ShadowPick]) -> OutcomeStats:
    return stats_from_rows("skipped picks", [
        {"status": p.status, "net_return_bps": p.net_return_bps, "r_multiple_x100": p.r_multiple_x100} for p in picks])
