"""Research run: universe -> regime -> strategies -> journaled decisions (spec §6.2 steps 1-8, 10).

Risk and Shariah checks that gate orders happen in risk.guard; here every candidate starts as NOT_CHECKED.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..core.clock import now_iso
from ..core.context import App
from ..core.ids import new_id
from ..core.money import to_paisa
from ..ingestion.stockify.lifecycle import current as signal_current
from ..ingestion.stockify.policy import trade_eligibility
from ..market.universe import UniverseMember, build_universe
from ..memory.search import index_text
from ..research.fundamentals import view_as_of
from ..research.llm import get_summarizer
from ..research.pit import PointInTime
from ..research.regime import Regime, detect_regime
from ..shariah.eligibility import status_on
from .base import Proposal, StrategySpec, SymbolContext
from .rules import DEFAULT_SPECS, RULES

BASELINE = StrategySpec.load("no_trade_baseline")


@dataclass
class ResearchRun:
    run_id: str
    as_of: date
    namespace: str
    regime: Regime
    universe: list[UniverseMember]
    proposals: list[Proposal] = field(default_factory=list)
    decision_ids: dict[int, str] = field(default_factory=dict)  # id(proposal) -> decision_id

    @property
    def candidates(self) -> list[Proposal]:
        return sorted((p for p in self.proposals if p.action == "BUY_CANDIDATE"), key=lambda p: -(p.score or 0))


def load_specs(names: tuple[str, ...] = DEFAULT_SPECS) -> list[StrategySpec]:
    return [StrategySpec.load(n) for n in names]


def register_specs(app: App, specs: list[StrategySpec]) -> None:
    for s in specs + [BASELINE]:
        app.db.execute(
            "INSERT OR IGNORE INTO strategy_versions(strategy_id, version, params_json, params_hash, status, created_at, approved_by)"
            " VALUES (?,?,?,?,'ACTIVE_PAPER',?,'default')",
            (s.id, s.version, json.dumps(s.params, sort_keys=True), s.params_hash, now_iso()),
        )


def _recent_news(app: App, symbol: str, as_of: date, days: int = 7) -> list[dict]:
    return [dict(r) for r in app.db.all(
        "SELECT news_id, headline, sentiment, is_rumour, published_at FROM news_items WHERE symbols_json LIKE ?"
        " AND substr(published_at,1,10) BETWEEN ? AND ? ORDER BY published_at DESC LIMIT 5",
        (f'%"{symbol}"%', (as_of - timedelta(days=days)).isoformat(), as_of.isoformat()))]


def run_research(app: App, as_of: date, namespace: str = "RESEARCH", specs: list[StrategySpec] | None = None,
                 persist: bool = True, pit: PointInTime | None = None, include_signals: bool = True) -> ResearchRun:
    specs = specs or load_specs()
    pit = pit or PointInTime(app.db, as_of)
    universe = build_universe(app.db, pit, app.settings)
    eligible = [m for m in universe if m.eligible]
    regime = detect_regime(app.db, pit, [m.symbol for m in eligible])
    run = ResearchRun(new_id("RUN"), as_of, namespace, regime, universe)
    tick = to_paisa(app.settings.get("portfolio", "tick_size_pkr", "0.01"))
    by_id = {s.id: s for s in specs}

    for m in eligible:
        feats = pit.features(m.symbol)
        last_close = float(feats["close"].iloc[-1])
        ctx = SymbolContext(m.symbol, m.sector, as_of.isoformat(), feats, regime, tick,
                            recent_news=_recent_news(app, m.symbol, as_of))
        for spec in specs:
            if spec.id == "stockify-eval":
                continue
            if spec.id == "medium-trend-fund" and ctx.fundamentals is None:
                ctx.fundamentals = view_as_of(app.db, m.symbol, as_of, last_close)
            prop = RULES[spec.id](ctx, spec)
            if prop is not None:
                run.proposals.append(prop)

    if include_signals and "stockify-eval" in by_id:
        spec = by_id["stockify-eval"]
        members = {m.symbol: m for m in universe}
        for r in app.db.all("SELECT signal_id FROM signals WHERE state IN ('ACTIVE','PENDING_REVIEW') AND side='LONG'"
                            " AND published_at <= ?", (as_of.isoformat(),)):
            sig = signal_current(app.db, r["signal_id"])
            use = trade_eligibility(app.db, sig["signal_id"])
            sig["use_reasons"] = list(use.reasons)
            mem = members.get(sig["symbol"])
            if mem is None:
                run.proposals.append(Proposal("NO_TRADE", spec, sig["symbol"], "Stockify call for a symbol with no price data.",
                                              reason_codes=sig["use_reasons"] + ["NO_PRICE_DATA"], signal_id=sig["signal_id"]))
                continue
            sig["use_reasons"] += mem.reasons
            feats = pit.features(sig["symbol"])
            if feats.empty:
                continue
            ctx = SymbolContext(sig["symbol"], mem.sector, as_of.isoformat(), feats, regime, tick,
                                recent_news=_recent_news(app, sig["symbol"], as_of), signal=sig)
            prop = RULES[spec.id](ctx, spec)
            if prop is not None:
                run.proposals.append(prop)
    if persist:
        register_specs(app, specs)
        persist_run(app, run)
    return run


def persist_run(app: App, run: ResearchRun) -> None:
    db = app.db
    summarizer = get_summarizer(app.settings)
    as_of = run.as_of
    latest = run.universe and max((m.last_session or "") for m in run.universe)
    with db.tx():
        for p in run.proposals:
            sh, sh_ev = status_on(db, p.symbol, as_of)
            dq = "INSUFFICIENT" if "INSUFFICIENT_HISTORY" in p.reason_codes else (
                "OK" if p.snapshot.get("session_date") == latest else "STALE" if p.snapshot else "INSUFFICIENT")
            did = new_id("DEC")
            run.decision_ids[id(p)] = did
            snapshot = dict(p.snapshot, params_hash=p.strategy.params_hash, regime=run.regime.to_dict(),
                            shariah_evidence=[{k: e[k] for k in ("list_name", "status", "effective_from", "evidence")} for e in sh_ev])
            db.execute(
                "INSERT INTO decisions(decision_id, run_id, namespace, as_of_date, created_at, symbol, mode, action, strategy_id, strategy_version,"
                " bucket, horizon_sessions, entry_low, entry_high, stop, target, score, thesis, counter_evidence_json, missing_data_json,"
                " shariah_status, data_quality_status, guard_result, reason_codes_json, input_snapshot_json, signal_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (did, run.run_id, run.namespace, as_of.isoformat(), now_iso(), p.symbol, str(app.settings.mode), p.action,
                 p.strategy.id, p.strategy.version, p.strategy.bucket, p.strategy.horizon_sessions, p.entry_low, p.entry_high,
                 p.stop, p.target, p.score, p.thesis, json.dumps(p.counter_evidence), json.dumps(p.missing_data), str(sh), dq,
                 "NOT_CHECKED", json.dumps(p.reason_codes), json.dumps(snapshot, default=str), p.signal_id),
            )
            for et, ref, detail in p.evidence:
                db.execute("INSERT OR IGNORE INTO decision_evidence(decision_id, evidence_type, evidence_ref, detail) VALUES (?,?,?,?)",
                           (did, et, ref, detail))
            if p.action == "BUY_CANDIDATE" and not run.namespace.startswith("BT:"):
                body = summarizer.summarize({"symbol": p.symbol, "action": p.action, "strategy": p.strategy.id,
                                             "thesis": p.thesis, "counter_evidence": p.counter_evidence, "missing_data": p.missing_data})
                index_text(db, "decision", did, p.symbol, as_of.isoformat(), f"{p.strategy.id} {p.action}", body)
        # one baseline record per run: holding cash is always an option, and the comparison benchmark
        n_c = len(run.candidates)
        db.execute(
            "INSERT INTO decisions(decision_id, run_id, namespace, as_of_date, created_at, symbol, mode, action, strategy_id, strategy_version,"
            " bucket, horizon_sessions, thesis, shariah_status, data_quality_status, guard_result, reason_codes_json, input_snapshot_json)"
            " VALUES (?,?,?,?,?,NULL,?,'NO_TRADE',?,?,'CASH',0,?,'N/A','OK','NOT_CHECKED',?,?)",
            (new_id("DEC"), run.run_id, run.namespace, as_of.isoformat(), now_iso(), str(app.settings.mode), BASELINE.id,
             BASELINE.version, f"Baseline: hold cash. {n_c} candidate(s) from {sum(m.eligible for m in run.universe)} eligible symbols.",
             json.dumps([] if n_c else ["NO_OPPORTUNITIES"]),
             json.dumps({"regime": run.regime.to_dict(),
                         "universe": [{"symbol": m.symbol, "eligible": m.eligible, "reasons": m.reasons} for m in run.universe]})),
        )
