"""Strategy contracts (spec §6.2, §6.3). Scores are heuristic ranks, never probabilities."""

from __future__ import annotations

import hashlib
import json
import math
import tomllib
from dataclasses import dataclass, field
from importlib import resources

import pandas as pd

from ..research.fundamentals import FundamentalView
from ..research.regime import Regime


@dataclass(frozen=True)
class StrategySpec:
    id: str
    version: str
    bucket: str
    horizon_sessions: int
    params: dict

    @property
    def params_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.params, sort_keys=True).encode()).hexdigest()[:12]

    @classmethod
    def load(cls, name: str) -> StrategySpec:
        d = tomllib.loads(resources.files("psx_agent.defaults.strategies").joinpath(f"{name}.toml").read_text("utf-8"))
        return cls(d["id"], str(d["version"]), d["bucket"], int(d["horizon_sessions"]), d.get("params", {}))

    def with_params(self, version: str, params: dict) -> StrategySpec:
        return StrategySpec(self.id, version, self.bucket, self.horizon_sessions, params)


@dataclass
class SymbolContext:
    symbol: str
    sector: str | None
    as_of: str
    feats: pd.DataFrame
    regime: Regime
    tick_paisa: int = 1
    fundamentals: FundamentalView | None = None
    recent_news: list[dict] = field(default_factory=list)
    signal: dict | None = None

    @property
    def last(self) -> pd.Series:
        return self.feats.iloc[-1]


@dataclass
class Proposal:
    action: str                       # BUY_CANDIDATE | NO_TRADE
    strategy: StrategySpec
    symbol: str
    thesis: str
    entry_low: int | None = None      # paisa
    entry_high: int | None = None
    stop: int | None = None
    target: int | None = None
    score: int | None = None          # x1000 heuristic rank
    counter_evidence: list[str] = field(default_factory=list)
    missing_data: list[str] = field(default_factory=list)
    reason_codes: list[str] = field(default_factory=list)
    evidence: list[tuple[str, str, str]] = field(default_factory=list)  # (type, ref, detail)
    snapshot: dict = field(default_factory=dict)
    signal_id: str | None = None


def to_tick_down(pkr: float, tick: int) -> int:
    p = int(math.floor(pkr * 100 + 1e-9))
    return p - (p % tick)


def to_tick_up(pkr: float, tick: int) -> int:
    p = int(math.ceil(pkr * 100 - 1e-9))
    return p + ((-p) % tick)


def finite(*vals) -> bool:
    return all(v is not None and not (isinstance(v, float) and math.isnan(v)) for v in vals)


def common_counter_evidence(ctx: SymbolContext) -> list[str]:
    out = []
    if ctx.regime.label == "BEAR":
        out.append("market regime is BEAR")
    if ctx.regime.high_volatility:
        out.append("index volatility in top 20% of the past year")
    last = ctx.last
    if finite(last.get("rsi14")) and last["rsi14"] > 75:
        out.append(f"RSI {last['rsi14']:.0f} is overbought")
    for n in ctx.recent_news:
        if n["sentiment"] < 0:
            out.append(f"negative news {n['published_at'][:10]}: {n['headline'][:60]}" + (" (rumour)" if n["is_rumour"] else ""))
    return out


def snapshot_of(ctx: SymbolContext, keys: tuple[str, ...]) -> dict:
    last = ctx.last
    snap = {"session_date": last["session_date"], "close": round(float(last["close"]), 4),
            "raw_close_paisa": int(last["raw_close_paisa"]), "regime": ctx.regime.label}
    for k in keys:
        v = last.get(k)
        snap[k] = None if not finite(v) else round(float(v), 6)
    return snap
