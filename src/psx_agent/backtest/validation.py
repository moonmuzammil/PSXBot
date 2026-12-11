"""Train / validation / holdout splits, walk-forward, cost stress and experiment validation (spec §10).

The holdout (last 20% of sessions by default) is locked: each distinct config may be run on it once, and every access is
logged. Experiment validation never touches the holdout.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import date

from ..core.clock import now_iso
from ..core.context import App
from .engine import BacktestConfig, BacktestResult, run_backtest, sessions_between


class HoldoutLocked(PermissionError):
    pass


@dataclass
class Splits:
    train: tuple[date, date]
    validation: tuple[date, date]
    holdout: tuple[date, date]


def make_splits(app: App, start: date, end: date, train: float = 0.6, validation: float = 0.2, warmup: int = 200) -> Splits:
    """Splits by session count. The first `warmup` sessions only feed indicators (200-day averages) and are not traded."""
    days = sessions_between(app.db, start, end)
    days = days[warmup:] if len(days) > warmup + 30 else days
    n = len(days)
    if n < 30:
        raise ValueError(f"only {n} tradable sessions; need at least 30 after warm-up")
    a, b = int(n * train), int(n * (train + validation))
    return Splits((days[0], days[a - 1]), (days[a], days[b - 1]), (days[b], days[-1]))


def run_split(app: App, cfg: BacktestConfig, splits: Splits, split: str, purpose: str = "") -> BacktestResult:
    s, e = {"TRAIN": splits.train, "VALIDATION": splits.validation, "HOLDOUT": splits.holdout}[split]
    c = replace(cfg, start=s, end=e, split=split)
    if split == "HOLDOUT":
        h = c.config_hash
        if app.db.scalar("SELECT 1 FROM holdout_access WHERE config_hash=?", (h,)):
            raise HoldoutLocked("this exact config has already been run on the holdout; holdout results are final")
        app.db.execute("INSERT INTO holdout_access(purpose, config_hash, at) VALUES (?,?,?)", (purpose or c.label, h, now_iso()))
        res = run_backtest(app, c)
        app.db.execute("UPDATE holdout_access SET run_id=? WHERE config_hash=?", (res.run_id, h))
        return res
    return run_backtest(app, c)


def walk_forward(app: App, cfg: BacktestConfig, start: date, end: date, window: int = 60, warmup: int = 200) -> dict:
    """Consecutive out-of-sample windows (rules are fixed, nothing is fitted). Reports consistency across windows."""
    days = sessions_between(app.db, start, end)[warmup:]
    windows = [days[i:i + window] for i in range(0, len(days), window) if len(days[i:i + window]) >= window // 2]
    rows = []
    for w in windows:
        r = run_backtest(app, replace(cfg, start=w[0], end=w[-1], split="WALK_FORWARD", label=f"{cfg.label} wf {w[0]}"))
        rows.append({"start": w[0].isoformat(), "end": w[-1].isoformat(), "net_return": r.metrics.get("net_return", 0.0),
                     "max_drawdown": r.metrics.get("max_drawdown", 0.0), "round_trips": r.metrics.get("round_trips", 0),
                     "index_return": r.benchmarks.get("buy_hold_index", {}).get("net_return")})
    pos = sum(1 for r in rows if r["net_return"] > 0)
    return {"windows": rows, "positive_windows": pos, "n_windows": len(rows),
            "consistency": round(pos / len(rows), 3) if rows else None}


def cost_stress(app: App, cfg: BacktestConfig, factors: tuple[str, ...] = ("1", "1.5", "2")) -> dict:
    out = {}
    for f in factors:
        r = run_backtest(app, replace(cfg, fee_factor=f, split="STRESS" if f != "1" else cfg.split, label=f"{cfg.label} costs x{f}"))
        out[f] = {"net_return": r.metrics.get("net_return", 0.0), "max_drawdown": r.metrics.get("max_drawdown", 0.0),
                  "cost_drag": r.metrics.get("cost_drag", 0.0)}
    return out


def _score(r: BacktestResult, strategy_id: str) -> dict:
    st = next((s for s in r.outcome_stats if s["group"] == strategy_id), None)
    return {"net_return": r.metrics.get("net_return", 0.0), "max_drawdown": r.metrics.get("max_drawdown", 0.0),
            "expectancy_bps": st["expectancy_bps"] if st else None, "resolved": st["resolved"] if st else 0}


def validate_experiment(app: App, exp_id: str, start: date, end: date) -> dict:
    """Compare an experiment's parameters with the current version on TRAIN and VALIDATION only, at normal and 1.5x costs.

    Pass needs: better validation expectancy (with at least 10 resolved trades), validation drawdown no worse than
    1.25x the base, and better net return at 1.5x costs on validation. Passing allows the owner to approve paper testing;
    it never changes the live strategy files.
    """
    e = app.db.one("SELECT * FROM experiments WHERE exp_id=?", (exp_id,))
    if e is None:
        raise KeyError(exp_id)
    params = json.loads(e["proposed_params_json"])
    splits = make_splits(app, start, end)
    base = BacktestConfig(f"{exp_id} base", start, end)
    exp = BacktestConfig(f"{exp_id} candidate", start, end, param_overrides={e["strategy_id"]: params})
    res: dict = {"splits": {k: [d.isoformat() for d in getattr(splits, k)] for k in ("train", "validation")}}
    for name, cfg in (("base", base), ("candidate", exp)):
        res[name] = {sp.lower(): _score(run_split(app, cfg, splits, sp), e["strategy_id"]) for sp in ("TRAIN", "VALIDATION")}
        res[name]["validation_costs_x1.5"] = _score(run_split(app, replace(cfg, fee_factor="1.5"), splits, "VALIDATION"), e["strategy_id"])
    b, c = res["base"]["validation"], res["candidate"]["validation"]
    checks = {
        "enough_trades": c["resolved"] >= 10,
        "better_expectancy": c["expectancy_bps"] is not None and (b["expectancy_bps"] is None or c["expectancy_bps"] > b["expectancy_bps"]),
        "drawdown_ok": c["max_drawdown"] <= max(b["max_drawdown"] * 1.25, b["max_drawdown"] + 0.005),
        "survives_costs": res["candidate"]["validation_costs_x1.5"]["net_return"] > res["base"]["validation_costs_x1.5"]["net_return"],
    }
    res["checks"] = checks
    res["passed"] = all(checks.values())
    app.db.execute("UPDATE experiments SET status=?, result_json=? WHERE exp_id=? AND status IN ('PROPOSED','VALIDATED_PASS','VALIDATED_FAIL')",
                   ("VALIDATED_PASS" if res["passed"] else "VALIDATED_FAIL", json.dumps(res), exp_id))
    return res
