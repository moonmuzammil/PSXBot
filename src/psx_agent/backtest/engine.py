"""Backtest engine (spec §10).

A backtest replays the same research -> guard -> paper-broker path used for paper trading, session by session, in a
scratch copy of the database so the owner's journal is never touched. Features are point-in-time: they are computed once
per (symbol, set of corporate actions known on that date) with causal indicators and then cut at each session, which is
equivalent to recomputing from scratch every day but much faster (verified by a test).

Every run records a frozen config, a hash of the input data and a hash of the result, so a rerun can be checked.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from ..core.clock import now_iso
from ..core.context import App
from ..core.ids import new_id
from ..market.corporate_actions import adjusted_bars, raw_bars
from ..memory.db import Database
from ..research.indicators import compute_features
from ..research.pit import PointInTime
from ..strategies.base import StrategySpec
from ..strategies.rules import DEFAULT_SPECS

NS = "BT:RUN"


class CachedPIT(PointInTime):
    """Point-in-time view backed by a shared feature cache."""

    def __init__(self, db: Database, as_of: date, cache: FeatureCache):
        super().__init__(db, as_of)
        self._shared = cache

    def features(self, symbol: str) -> pd.DataFrame:
        if symbol not in self._cache:
            full = self._shared.full(symbol, self.as_of)
            df = full[full["session_date"] <= self.as_of.isoformat()].reset_index(drop=True) if not full.empty else full
            self._cache[symbol] = df
        return self._cache[symbol]


class FeatureCache:
    def __init__(self, db: Database):
        self.db = db
        self._actions: dict[str, list[str]] = {}
        self._frames: dict[tuple[str, str | None], pd.DataFrame] = {}

    def full(self, symbol: str, as_of: date) -> pd.DataFrame:
        if symbol not in self._actions:
            self._actions[symbol] = [r[0] for r in self.db.all(
                "SELECT DISTINCT ex_date FROM corporate_actions WHERE symbol=? ORDER BY ex_date", (symbol,))]
        known = [d for d in self._actions[symbol] if d <= as_of.isoformat()]
        key = (symbol, known[-1] if known else None)
        if key not in self._frames:
            df = adjusted_all_bars(self.db, symbol, date.fromisoformat(key[1]) if key[1] else None)
            self._frames[key] = compute_features(df).reset_index(drop=True) if not df.empty else df
        return self._frames[key]


def _float_frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["raw_close_paisa"] = df["close"].astype("int64")
    for c in ("open", "high", "low", "close"):
        df[c] = df[c].astype(float) / 100.0
    df["volume"] = df["volume"].astype(float)
    df["adj_factor"] = 1.0
    return df


def adjusted_all_bars(db: Database, symbol: str, last_action: date | None) -> pd.DataFrame:
    """Every bar, adjusted only for the corporate actions with ex_date <= last_action (None = unadjusted).

    Bars after last_action are post-ex and need no adjustment for those actions.
    """
    if last_action is None:
        return _float_frame(raw_bars(db, symbol))
    head = adjusted_bars(db, symbol, as_of=last_action)
    tail = raw_bars(db, symbol)
    tail = tail[tail["session_date"] > last_action.isoformat()]
    if tail.empty:
        return head
    return pd.concat([head, _float_frame(tail)[list(head.columns)]], ignore_index=True)


@dataclass
class BacktestConfig:
    label: str
    start: date
    end: date
    split: str = "FULL"
    strategies: tuple[str, ...] = DEFAULT_SPECS
    param_overrides: dict = field(default_factory=dict)   # strategy_id -> {param: value}
    fee_factor: str = "1"
    max_new: int = 3
    initial_capital_pkr: str | None = None

    def frozen(self) -> dict:
        d = dataclasses.asdict(self)
        d["start"], d["end"] = self.start.isoformat(), self.end.isoformat()
        d["strategies"] = list(self.strategies)
        return d

    @property
    def config_hash(self) -> str:
        d = self.frozen()
        d.pop("label")
        return _h(d)


def _h(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def data_hash(db: Database, end: date) -> str:
    h = hashlib.sha256()
    for q in ("SELECT symbol, session_date, open, high, low, close, volume FROM market_bars WHERE session_date <= ? ORDER BY 1, 2",
              "SELECT symbol, action_type, ex_date, ratio, amount, subscription_price FROM corporate_actions WHERE ex_date <= ? ORDER BY 1, 3",
              "SELECT symbol, list_name, status, effective_from, effective_to FROM eligibility_history WHERE effective_from <= ? ORDER BY 1, 2, 4"):
        for r in db.all(q, (end.isoformat(),)):
            h.update(json.dumps(list(r), default=str).encode())
    return h.hexdigest()


def specs_for(cfg: BacktestConfig) -> list[StrategySpec]:
    out = []
    for name in cfg.strategies:
        s = StrategySpec.load(name)
        if s.id in cfg.param_overrides:
            params = dict(s.params) | cfg.param_overrides[s.id]
            s = s.with_params(f"{s.version}+exp{_h(params)[:6]}", params)
        out.append(s)
    return out


@dataclass
class BacktestResult:
    run_id: str
    config: dict
    data_hash: str
    result_hash: str
    metrics: dict
    benchmarks: dict
    outcome_stats: list
    equity_curve: list
    trades: list

    def summary(self) -> str:
        m = self.metrics
        return (f"{self.config['label']} [{self.config['split']}] {self.config['start']}..{self.config['end']}: "
                f"net {m.get('net_return', 0) * 100:.2f}%, max DD {m.get('max_drawdown', 0) * 100:.2f}%, "
                f"round trips {m.get('round_trips', 0)}, cost drag {m.get('cost_drag', 0) * 100:.2f}% | "
                f"index {self.benchmarks.get('buy_hold_index', {}).get('net_return', 0) * 100:.2f}%, cash 0.00%")


def _scratch(app: App) -> tuple[App, Path]:
    tmp = Path(tempfile.mkdtemp(prefix="psx-bt-"))
    for name in ("config.toml", "risk_policy.toml", "fees.toml"):
        src = app.settings.home / name
        if src.exists():
            shutil.copy(src, tmp / name)
    dst = sqlite3.connect(tmp / "psx_agent.db")
    with dst:
        app.db.conn.backup(dst)
    dst.close()
    return App.open(tmp, clock=app.clock), tmp


def sessions_between(db: Database, start: date, end: date) -> list[date]:
    rows = db.all("SELECT DISTINCT b.session_date FROM market_bars b JOIN instruments i USING(symbol) WHERE i.kind='EQUITY'"
                  " AND b.session_date BETWEEN ? AND ? ORDER BY 1", (start.isoformat(), end.isoformat()))
    return [date.fromisoformat(r[0]) for r in rows]


def index_symbol(db: Database) -> str | None:
    return db.scalar("SELECT symbol FROM instruments WHERE kind='INDEX' ORDER BY symbol LIMIT 1")


def buy_hold(db: Database, symbol: str, start: date, end: date) -> dict | None:
    rows = db.all("SELECT session_date, close FROM market_bars WHERE symbol=? AND session_date BETWEEN ? AND ? ORDER BY session_date",
                  (symbol, start.isoformat(), end.isoformat()))
    if len(rows) < 2:
        return None
    closes = [r["close"] for r in rows]
    peak, mdd = closes[0], 0.0
    for c in closes:
        peak = max(peak, c)
        mdd = max(mdd, (peak - c) / peak)
    return {"symbol": symbol, "net_return": round(closes[-1] / closes[0] - 1, 5), "max_drawdown": round(mdd, 5),
            "note": "price index, before costs and dividends"}


def run_backtest(app: App, cfg: BacktestConfig, persist: bool = True, keep_scratch: bool = False) -> BacktestResult:
    from ..execution.runner import run_session
    from ..learning.metrics import outcome_stats, portfolio_metrics
    from ..learning.outcomes import label_outcomes
    from ..portfolio.ledger import portfolio_id

    days = sessions_between(app.db, cfg.start, cfg.end)
    if len(days) < 2:
        raise ValueError(f"not enough sessions between {cfg.start} and {cfg.end}")
    dh = data_hash(app.db, cfg.end)
    bt, tmp = _scratch(app)
    try:
        st = bt.settings
        raw = dict(st.raw)
        if cfg.initial_capital_pkr:
            raw["portfolio"] = dict(raw["portfolio"]) | {"initial_capital_pkr": cfg.initial_capital_pkr}
        fees = st.fees.stressed(Decimal(cfg.fee_factor)) if Decimal(cfg.fee_factor) != 1 else st.fees
        bt.settings = dataclasses.replace(st, raw=raw, fees=fees)
        # a fresh namespace per run inside the scratch copy
        # the owner's current halts/kill switch apply to paper and manual trading, not to a historical replay
        bt.db.execute("UPDATE halt_events SET active=0, cleared_by='backtest-scratch', clear_note='scratch copy' WHERE active=1")
        specs = specs_for(cfg)
        cache = FeatureCache(bt.db)
        for d in days:
            run_session(bt, d, namespace=NS, max_new=cfg.max_new, pit=CachedPIT(bt.db, d, cache), specs=specs)
        label_outcomes(bt, cfg.end, NS)
        pid = portfolio_id(bt.db, NS)
        metrics = portfolio_metrics(bt.db, pid)
        curve = [(r["session_date"], r["equity"]) for r in bt.db.all(
            "SELECT session_date, equity FROM equity_snapshots WHERE portfolio_id=? ORDER BY session_date", (pid,))]
        trades = [dict(r) for r in bt.db.all(
            "SELECT o.symbol, o.side, f.session_date, f.qty, f.price, f.fees, json_extract(o.plan_json,'$.strategy_id') AS strategy"
            " FROM fills f JOIN orders o USING(order_id) WHERE f.portfolio_id=? ORDER BY f.session_date, o.symbol, o.side", (pid,))]
        stats = [s.to_dict() for s in outcome_stats(bt.db, "strategy_id", NS)]
        idx = index_symbol(bt.db)
        bench = {"cash": {"net_return": 0.0, "max_drawdown": 0.0},
                 "no_trade": {"net_return": 0.0, "note": "the no-trade baseline never buys"}}
        if idx:
            bh = buy_hold(bt.db, idx, days[0], days[-1])
            if bh:
                bench["buy_hold_index"] = bh
    finally:
        bt.close()
        if not keep_scratch:
            shutil.rmtree(tmp, ignore_errors=True)
    core = {"metrics": metrics, "benchmarks": bench, "outcome_stats": stats, "equity_curve": curve, "trades": trades}
    rh = _h(core)
    res = BacktestResult(new_id("BT"), cfg.frozen(), dh, rh, metrics, bench, stats, curve, trades)
    if persist:
        app.db.execute("INSERT INTO backtest_runs(run_id, label, split, config_json, data_hash, result_json, result_hash, created_at)"
                       " VALUES (?,?,?,?,?,?,?,?)", (res.run_id, cfg.label, cfg.split, json.dumps(res.config, sort_keys=True), dh,
                                                     json.dumps(core, default=str), rh, now_iso()))
    return res
