"""Lessons and experiment proposals from recurring evidence (spec §9.1 steps 3-5).

Proposals are saved only. Nothing here changes a strategy, risk limit or Shariah rule; promotion needs validation + owner approval.
"""

from __future__ import annotations

import hashlib
import json

from ..core.clock import now_iso
from ..core.context import App
from ..core.ids import new_id
from ..memory.search import index_text
from ..strategies.base import StrategySpec
from .metrics import MIN_SAMPLE, outcome_stats

SPEC_FILES = {"swing-pullback": "swing_pullback", "swing-breakout": "swing_breakout", "medium-trend-fund": "medium_trend_fund"}


def _fp(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:20]


def upsert_lesson(app: App, category: str, scope: str, title: str, body: str, n: int, evidence: list) -> str:
    db = app.db
    fp = _fp(category, scope, title)
    existing = db.scalar("SELECT lesson_id FROM lessons WHERE fingerprint=?", (fp,))
    now = now_iso()
    if existing:
        db.execute("UPDATE lessons SET body=?, sample_size=?, evidence_json=?, updated_at=? WHERE lesson_id=?",
                   (body, n, json.dumps(evidence), now, existing))
        lid = existing
    else:
        lid = new_id("LES")
        db.execute("INSERT INTO lessons(lesson_id, fingerprint, category, scope, title, body, sample_size, evidence_json, created_at, updated_at)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)", (lid, fp, category, scope, title, body, n, json.dumps(evidence), now, now))
    index_text(db, "lesson", lid, None, now[:10], title, body)
    return lid


def propose(app: App, strategy_id: str, changes: dict, rationale: str, tradeoffs: str) -> str | None:
    if strategy_id not in SPEC_FILES:
        return None
    base = StrategySpec.load(SPEC_FILES[strategy_id])
    params = dict(base.params) | changes
    fp = _fp(strategy_id, base.version, params)
    if app.db.scalar("SELECT 1 FROM experiments WHERE fingerprint=?", (fp,)):
        return None
    eid = new_id("EXP")
    app.db.execute(
        "INSERT INTO experiments(exp_id, fingerprint, strategy_id, base_version, proposed_params_json, rationale, expected_tradeoffs, status, created_at)"
        " VALUES (?,?,?,?,?,?,?,'PROPOSED',?)", (eid, fp, strategy_id, base.version, json.dumps(params, sort_keys=True), rationale, tradeoffs, now_iso()))
    return eid


def generate(app: App, namespace_like: str = "%") -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"lessons": [], "experiments": []}
    with app.db.tx():
        for st in outcome_stats(app.db, "strategy_id", namespace_like):
            if st.n == 0:
                continue
            scope = f"strategy:{st.group}"
            enough = st.sufficient_sample
            sample_note = f"{st.resolved} resolved of {st.n} (pending {st.pending}, not triggered {st.not_triggered})."
            if not enough:
                out["lessons"].append(upsert_lesson(
                    app, "INSUFFICIENT_EVIDENCE", scope, f"{st.group}: not enough outcomes yet",
                    f"{sample_note} At least {MIN_SAMPLE} resolved outcomes are needed before drawing conclusions.", st.n, []))
                continue
            if st.expectancy_bps is not None and st.expectancy_bps < 0:
                out["lessons"].append(upsert_lesson(
                    app, "NEGATIVE_EXPECTANCY", scope, f"{st.group}: negative expectancy after costs",
                    f"Average net result {st.expectancy_bps:.0f} bps per trade (±{st.expectancy_se_bps or 0:.0f} SE). {sample_note}",
                    st.resolved, [st.to_dict()]))
                e = propose(app, st.group, {"reward_risk": 3.0}, "negative expectancy: test a wider target",
                            "fewer targets reached; larger winners")
                if e:
                    out["experiments"].append(e)
            if st.n and st.not_triggered / st.n > 0.5:
                out["lessons"].append(upsert_lesson(
                    app, "ENTRIES_MISSED", scope, f"{st.group}: most entries never filled",
                    f"{st.not_triggered} of {st.n} candidates did not reach the entry price within the entry window.", st.n, []))
                e = propose(app, st.group, {"entry_band": 0.02}, "many untriggered entries: test a wider entry band",
                            "more fills, slightly worse average entry")
                if e:
                    out["experiments"].append(e)
            if st.losses and st.avg_loss_bps is not None and st.resolved and st.losses / st.resolved > 0.6:
                e = propose(app, st.group, {"atr_stop_mult": 2.5 if st.group != "swing-breakout" else 1.5},
                            "most trades stopped out: test a wider ATR stop", "fewer stop-outs, smaller positions for the same risk")
                if e:
                    out["experiments"].append(e)
            if st.ambiguous and st.resolved and st.ambiguous / st.resolved > 0.15:
                out["lessons"].append(upsert_lesson(
                    app, "AMBIGUOUS_BARS", scope, f"{st.group}: stop and target often inside one daily bar",
                    f"{st.ambiguous} of {st.resolved} outcomes were ambiguous on daily bars and counted as losses. "
                    "Intraday data would be needed to resolve them.", st.resolved, []))
        # cost dominance on small accounts
        r = app.db.one("SELECT AVG(gross_return_bps - net_return_bps) AS drag, COUNT(*) n FROM outcomes WHERE net_return_bps IS NOT NULL")
        if r and r["n"] and r["drag"] and r["drag"] > 60:
            out["lessons"].append(upsert_lesson(
                app, "COST_DRAG", "portfolio", "Costs take a large share of each trade",
                f"Simulated costs average {r['drag']:.0f} bps per round trip at this account size (fee schedule "
                f"{'verified' if app.settings.fees.verified else 'UNVERIFIED'}). Favour fewer, larger-edge trades.", r["n"], []))
        dq = app.db.scalar("SELECT COUNT(*) FROM data_quality_issues WHERE severity='ERROR'")
        if dq and dq > 20:
            out["lessons"].append(upsert_lesson(app, "DATA_QUALITY", "data", "Many rejected data rows",
                                                f"{dq} rows were rejected on import; check the source files (psx-agent dq).", dq, []))
    return out


def decide_experiment(app: App, exp_id: str, decision: str, by: str) -> None:
    """Owner decision. APPROVED_PAPER requires a passing validation result; live changes are out of scope."""
    e = app.db.one("SELECT * FROM experiments WHERE exp_id=?", (exp_id,))
    if e is None:
        raise KeyError(exp_id)
    if decision == "APPROVED_PAPER" and e["status"] != "VALIDATED_PASS":
        raise PermissionError("only experiments that passed out-of-sample validation can be approved for paper testing")
    if decision not in ("APPROVED_PAPER", "REJECTED"):
        raise ValueError(decision)
    app.db.execute("UPDATE experiments SET status=?, decided_by=?, decided_at=? WHERE exp_id=?", (decision, by, now_iso(), exp_id))
