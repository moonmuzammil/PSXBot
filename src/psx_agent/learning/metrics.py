"""Performance metrics with sample size and uncertainty (spec §10). No annualising of tiny samples."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from ..memory.db import Database

MIN_SAMPLE = 30


@dataclass
class OutcomeStats:
    group: str
    n: int
    resolved: int
    pending: int
    not_triggered: int
    ambiguous: int
    wins: int
    losses: int
    win_rate: float | None
    win_rate_ci95: tuple[float, float] | None
    avg_win_bps: float | None
    avg_loss_bps: float | None
    expectancy_bps: float | None
    expectancy_se_bps: float | None
    profit_factor: float | None
    avg_r: float | None
    sufficient_sample: bool

    def to_dict(self) -> dict:
        return asdict(self)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(c - h, 4), round(c + h, 4))


def stats_from_rows(group: str, rows: list) -> OutcomeStats:
    by = {s: [r for r in rows if r["status"] == s] for s in ("WIN", "LOSS", "FLAT", "PENDING", "NOT_TRIGGERED", "AMBIGUOUS", "NO_DATA")}
    # ambiguous bars are counted as losses (stop assumed first) — never as wins
    closed = by["WIN"] + by["LOSS"] + by["FLAT"] + by["AMBIGUOUS"]
    nets = [r["net_return_bps"] for r in closed if r["net_return_bps"] is not None]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    exp = sum(nets) / len(nets) if nets else None
    se = (math.sqrt(sum((x - exp) ** 2 for x in nets) / (len(nets) - 1)) / math.sqrt(len(nets))) if len(nets) > 1 else None
    rs = [r["r_multiple_x100"] / 100 for r in closed if r["r_multiple_x100"] is not None]
    return OutcomeStats(
        group, len(rows), len(closed), len(by["PENDING"]), len(by["NOT_TRIGGERED"]), len(by["AMBIGUOUS"]), len(wins), len(losses),
        round(len(wins) / len(nets), 4) if nets else None, wilson(len(wins), len(nets)),
        round(sum(wins) / len(wins), 1) if wins else None, round(sum(losses) / len(losses), 1) if losses else None,
        round(exp, 1) if exp is not None else None, round(se, 1) if se is not None else None,
        round(sum(wins) / -sum(losses), 3) if losses and sum(losses) < 0 else None,
        round(sum(rs) / len(rs), 3) if rs else None, len(nets) >= MIN_SAMPLE,
    )


def outcome_stats(db: Database, by: str = "strategy_id", namespace_like: str = "%") -> list[OutcomeStats]:
    col = {"strategy_id": "d.strategy_id", "symbol": "d.symbol", "regime": "json_extract(d.input_snapshot_json,'$.regime.label')",
           "namespace": "d.namespace"}[by]
    rows = db.all(f"SELECT {col} AS g, o.* FROM outcomes o JOIN decisions d USING(decision_id) WHERE d.namespace LIKE ?", (namespace_like,))
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(str(r["g"]), []).append(r)
    return [stats_from_rows(g, rs) for g, rs in sorted(groups.items())]


def portfolio_metrics(db: Database, pid: str) -> dict:
    snaps = db.all("SELECT * FROM equity_snapshots WHERE portfolio_id=? ORDER BY session_date", (pid,))
    if not snaps:
        return {}
    init = db.scalar("SELECT initial_cash FROM portfolios WHERE portfolio_id=?", (pid,))
    eq = [s["equity"] for s in snaps]
    peak, mdd = eq[0], 0.0
    for e in eq:
        peak = max(peak, e)
        mdd = max(mdd, (peak - e) / peak if peak else 0)
    fills = db.all("SELECT side, qty, price, fees FROM fills WHERE portfolio_id=?", (pid,))
    traded = sum(f["qty"] * f["price"] for f in fills)
    fees = sum(f["fees"] for f in fills)
    exposure_days = sum(1 for s in snaps if s["market_value"] > 0)
    sells = [f for f in fills if f["side"] == "SELL"]
    return {
        "sessions": len(snaps), "start": snaps[0]["session_date"], "end": snaps[-1]["session_date"],
        "start_equity": init, "end_equity": eq[-1], "net_return": round((eq[-1] - init) / init, 5),
        "max_drawdown": round(mdd, 5), "fees_total": fees, "cost_drag": round(fees / init, 5),
        "turnover": round(traded / init, 3), "round_trips": len(sells), "buys": len(fills) - len(sells),
        "time_in_market": round(exposure_days / len(snaps), 3), "realized_pnl": snaps[-1]["realized_pnl"],
        "unrealized_pnl": snaps[-1]["unrealized_pnl"],
        "note": "net of simulated costs; sample too small to annualise" if len(snaps) < 250 else "net of simulated costs",
    }
