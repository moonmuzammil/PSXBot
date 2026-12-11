from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from psx_agent.core.context import App
from psx_agent.learning.metrics import MIN_SAMPLE, stats_from_rows, wilson
from psx_agent.learning.outcomes import label_outcomes
from psx_agent.learning.proposals import decide_experiment, generate, propose
from psx_agent.learning.simulate import simulate
from psx_agent.memory.backup import backup, restore, verify
from psx_agent.memory.context import build_context
from psx_agent.strategies.engine import run_research


def _dates(db):
    return [r[0] for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY session_date")]


def _bar(db, sym, d, o, h, lo, c, v=100000):
    db.execute("INSERT INTO market_bars(symbol, session_date, open, high, low, close, volume, ingested_at)"
               " VALUES (?,?,?,?,?,?,?, '2026-01-01')", (sym, d, o, h, lo, c, v))


@pytest.fixture
def bars_app(app):
    db = app.db
    db.execute("INSERT INTO instruments(symbol, is_synthetic, updated_at) VALUES ('FX_T',1,'x')")
    return app


def test_simulate_win_loss_ambiguous_not_triggered(bars_app):
    db, fees = bars_app.db, bars_app.settings.fees
    days = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07", "2025-01-08"]
    for d, (o, h, lo, c) in zip(days, [(10000, 10100, 9950, 10050), (10050, 10200, 9990, 10100), (10100, 11200, 10050, 11100),
                                       (11100, 11200, 11000, 11100), (11100, 11200, 11000, 11100)], strict=True):
        _bar(db, "FX_T", d, o, h, lo, c)
    start = date(2025, 1, 1)
    win = simulate(db, fees, "FX_T", start, 10000, 9500, 11000, 5, date(2025, 1, 8), 1_000_000)
    assert win.status == "WIN" and win.exit_reason == "TARGET" and win.net_bps < win.gross_bps
    nt = simulate(db, fees, "FX_T", start, 9000, 8500, 11000, 5, date(2025, 1, 8), 1_000_000)
    assert nt.status == "NOT_TRIGGERED"
    pend = simulate(db, fees, "FX_T", start, 10000, 9500, 13000, 10, date(2025, 1, 8), 1_000_000)
    assert pend.status == "PENDING"
    # one bar touching both stop and target -> ambiguous, counted as a loss in stats
    amb = simulate(db, fees, "FX_T", start, 10000, 10060, 10150, 5, date(2025, 1, 8), 1_000_000)
    assert amb.status == "AMBIGUOUS" and amb.net_bps < 0
    st = stats_from_rows("x", [{"status": "AMBIGUOUS", "net_return_bps": amb.net_bps, "r_multiple_x100": amb.r_x100}])
    assert st.wins == 0 and st.losses == 1


def test_wilson_and_small_sample_flag():
    lo, hi = wilson(6, 10)
    assert 0.3 < lo < 0.6 < hi < 0.9
    rows = [{"status": "WIN", "net_return_bps": 100, "r_multiple_x100": 100}] * 5
    s = stats_from_rows("g", rows)
    assert not s.sufficient_sample and s.n == 5 < MIN_SAMPLE


def _labelled(demo_app):
    db = demo_app.db
    ds = _dates(db)
    for d in ds[200:300:5]:
        run_research(demo_app, date.fromisoformat(d), namespace="RESEARCH")
    return ds


def test_outcome_labelling_idempotent_and_resolved_frozen(demo_app):
    db = demo_app.db
    ds = _labelled(demo_app)
    n_dec = db.scalar("SELECT COUNT(*) FROM decisions WHERE action='BUY_CANDIDATE'")
    assert n_dec > 0
    mid = date.fromisoformat(ds[260])
    s1 = label_outcomes(demo_app, mid)
    assert sum(s1.values()) > 0
    resolved = {r["decision_id"]: (r["status"], r["net_return_bps"], r["labelled_at"])
                for r in db.all("SELECT * FROM outcomes WHERE status != 'PENDING'")}
    end = date.fromisoformat(ds[319])
    label_outcomes(demo_app, end)
    label_outcomes(demo_app, end)
    for did, v in resolved.items():
        r = db.one("SELECT status, net_return_bps, labelled_at FROM outcomes WHERE decision_id=?", (did,))
        assert (r["status"], r["net_return_bps"], r["labelled_at"]) == v
    assert db.scalar("SELECT COUNT(*) FROM outcomes") == db.scalar(
        "SELECT COUNT(*) FROM decisions WHERE action='BUY_CANDIDATE' AND as_of_date < ?", (end.isoformat(),))
    # decisions are never modified by labelling
    assert db.scalar("SELECT COUNT(*) FROM decisions WHERE action='BUY_CANDIDATE'") == n_dec


def test_proposals_never_change_config_and_approval_needs_validation(demo_app, tmp_path):
    from psx_agent.strategies.base import StrategySpec

    before = {s: StrategySpec.load(s).params for s in ("swing_pullback", "swing_breakout", "medium_trend_fund")}
    risk_before = demo_app.settings.risk
    _labelled(demo_app)
    label_outcomes(demo_app, date.fromisoformat(_dates(demo_app.db)[319]))
    out = generate(demo_app)
    assert out["lessons"]
    out2 = generate(demo_app)  # idempotent: same fingerprints, no duplicates
    assert out2["experiments"] == []
    assert demo_app.db.scalar("SELECT COUNT(*) FROM lessons") == len(set(out["lessons"]))
    after = {s: StrategySpec.load(s).params for s in before}
    assert after == before and demo_app.settings.risk == risk_before
    eid = propose(demo_app, "swing-pullback", {"reward_risk": 2.7}, "test", "tradeoff")
    assert eid and propose(demo_app, "swing-pullback", {"reward_risk": 2.7}, "test", "tradeoff") is None
    with pytest.raises(PermissionError):
        decide_experiment(demo_app, eid, "APPROVED_PAPER", "owner")
    demo_app.db.execute("UPDATE experiments SET status='VALIDATED_PASS' WHERE exp_id=?", (eid,))
    decide_experiment(demo_app, eid, "APPROVED_PAPER", "owner")
    assert demo_app.db.scalar("SELECT status FROM experiments WHERE exp_id=?", (eid,)) == "APPROVED_PAPER"


def test_source_scoring_counts_every_call(demo_app):
    from datetime import datetime, time

    from psx_agent.core.clock import PKT
    from psx_agent.ingestion.sources import enable_source
    from psx_agent.ingestion.stockify.importer import ingest_message
    from psx_agent.learning.sources import score_source

    enable_source(demo_app.db, "stockify_group", "owner's own group membership (test)")
    ds = _dates(demo_app.db)
    px = demo_app.db.one("SELECT close FROM market_bars WHERE symbol='FX_TECHA' AND session_date=?", (ds[250],))["close"] / 100

    def at(i):
        return datetime.combine(date.fromisoformat(ds[i]), time(10, 0), PKT)

    ingest_message(demo_app, f"Buy FX_TECHA at {px:.2f} SL {px * 0.95:.2f} TP {px * 1.08:.2f}", "GROUP", at(250), "S")
    ingest_message(demo_app, "Buy FX_CEMA at 1.00 SL 0.90 TP 1.20", "GROUP", at(251), "S")
    ingest_message(demo_app, "FX_FERTA looks interesting", "GROUP", at(252), "S")
    res = score_source(demo_app, date.fromisoformat(ds[319]))
    assert res["calls_total"] >= 2
    assert res["calls_scored"] >= 2
    assert res["overall"]["not_triggered"] >= 1  # the far-below entry for FX_CEMA never fills, and still counts


def test_context_packet_pins_policy(demo_app):
    from psx_agent.execution.runner import run_session

    ds = _dates(demo_app.db)
    for d in ds[280:290]:
        run_session(demo_app, date.fromisoformat(d))
    p = build_context(demo_app, date.fromisoformat(ds[289]), "FX_TECHA")
    assert list(p)[0] == "pinned_policy" and p["pinned_policy"]["live_trading"] == "NOT AVAILABLE"
    assert p["state"]["equity"] > 0 and p["facts"]["last_bar"]["symbol"] == "FX_TECHA"


def test_backup_restore_roundtrip(demo_app, tmp_path):
    db = demo_app.db
    n = db.scalar("SELECT COUNT(*) FROM market_bars")
    b = backup(db.conn, tmp_path / "bk")
    assert verify(b) == {"integrity": "ok", "sha256_matches_manifest": True}
    db.execute("DELETE FROM market_bars WHERE symbol='FX_TECHA'")
    path = demo_app.settings.db_path
    demo_app.close()
    res = restore(b, path)
    assert res["previous_saved_as"]
    c = sqlite3.connect(path)
    assert c.execute("SELECT COUNT(*) FROM market_bars").fetchone()[0] == n
    c.close()
    # a tampered backup is refused
    with open(b, "r+b") as f:
        f.seek(200)
        f.write(b"\x00garbage\x00")
    with pytest.raises(ValueError):
        restore(b, path)


def test_crash_mid_session_recovers(demo_app, monkeypatch):
    """A crash inside a session rolls back atomically; rerunning gives the same result as an uninterrupted run."""
    from psx_agent.execution import runner
    from psx_agent.portfolio.ledger import mark

    ds = _dates(demo_app.db)
    for d in ds[240:270]:
        runner.run_session(demo_app, date.fromisoformat(d))
    home = demo_app.settings.home
    target = date.fromisoformat(ds[270])
    counts_before = {t: demo_app.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in ("orders", "fills", "cash_ledger", "equity_snapshots")}
    orig = runner.mark

    def boom(*a, **k):
        raise RuntimeError("simulated crash")

    monkeypatch.setattr(runner, "mark", boom)
    with pytest.raises(RuntimeError):
        runner.run_session(demo_app, target)
    monkeypatch.setattr(runner, "mark", orig)
    counts_after = {t: demo_app.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in counts_before}
    assert counts_after == counts_before
    demo_app.close()
    app2 = App.open(home, clock=demo_app.clock)
    rep = runner.run_session(app2, target)
    assert rep.reconciliation["status"] == "OK"
    pid = app2.db.scalar("SELECT portfolio_id FROM portfolios WHERE namespace='PAPER'")
    assert mark(app2.db, pid, target).equity > 0
    app2.close()
