from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest

from psx_agent.backtest.engine import BacktestConfig, CachedPIT, FeatureCache, run_backtest
from psx_agent.backtest.validation import (
    HoldoutLocked,
    cost_stress,
    make_splits,
    run_split,
    validate_experiment,
    walk_forward,
)
from psx_agent.core.clock import Clock
from psx_agent.core.context import App
from psx_agent.research.pit import PointInTime


def _dates(db):
    return [date.fromisoformat(r[0]) for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY 1")]


def test_cached_features_match_point_in_time(demo_app):
    ds = _dates(demo_app.db)
    cache = FeatureCache(demo_app.db)
    for d in (ds[150], ds[299], ds[300], ds[319]):  # FX_CEMA bonus issue is at session 300
        for sym in ("FX_CEMA", "FX_FERTA", "FX_TECHA"):
            a = CachedPIT(demo_app.db, d, cache).features(sym)
            b = PointInTime(demo_app.db, d).features(sym)
            pd.testing.assert_frame_equal(a[b.columns], b, rtol=1e-9)


def test_backtest_reproducible_and_isolated(demo_app):
    db = demo_app.db
    ds = _dates(db)
    before = {t: db.scalar(f"SELECT COUNT(*) FROM {t}") for t in ("decisions", "orders", "fills", "portfolios")}
    cfg = BacktestConfig("t", ds[220], ds[319])
    r1 = run_backtest(demo_app, cfg)
    r2 = run_backtest(demo_app, cfg)
    assert r1.result_hash == r2.result_hash and r1.data_hash == r2.data_hash
    assert {t: db.scalar(f"SELECT COUNT(*) FROM {t}") for t in before} == before  # owner's journal untouched
    assert db.scalar("SELECT COUNT(*) FROM backtest_runs") == 2
    assert r1.trades and all(t["side"] in ("BUY", "SELL") for t in r1.trades)
    assert "buy_hold_index" in r1.benchmarks and r1.benchmarks["cash"]["net_return"] == 0.0
    # a stricter universe or higher costs change the result and hash
    r3 = run_backtest(demo_app, replace(cfg, fee_factor="2"))
    assert r3.result_hash != r1.result_hash
    # higher costs make each trade dearer; they can also cut the number of trades (fewer pass the cost-aware
    # reward/risk check), so compare the fee per trade, not the total
    assert r3.metrics["fees_total"] / len(r3.trades) > r1.metrics["fees_total"] / len(r1.trades)


def test_backtest_ignores_owner_kill_switch_but_keeps_it(demo_app):
    from psx_agent.risk.halts import kill_switch

    kill_switch(demo_app.db, "owner stop")
    ds = _dates(demo_app.db)
    r = run_backtest(demo_app, BacktestConfig("k", ds[220], ds[319]))
    assert r.trades
    assert demo_app.db.scalar("SELECT COUNT(*) FROM halt_events WHERE active=1 AND kind='KILL_SWITCH'") == 1


def test_splits_and_holdout_lock(demo_app):
    ds = _dates(demo_app.db)
    sp = make_splits(demo_app, ds[0], ds[-1])
    assert sp.train[0] == ds[200] and sp.train[1] < sp.validation[0] <= sp.validation[1] < sp.holdout[0] <= sp.holdout[1] == ds[-1]
    cfg = BacktestConfig("h", ds[0], ds[-1])
    run_split(demo_app, cfg, sp, "VALIDATION")
    run_split(demo_app, cfg, sp, "VALIDATION")  # non-holdout splits can be rerun freely
    run_split(demo_app, cfg, sp, "HOLDOUT")
    with pytest.raises(HoldoutLocked):
        run_split(demo_app, replace(cfg, label="renamed"), sp, "HOLDOUT")  # the label does not change the config
    assert demo_app.db.scalar("SELECT COUNT(*) FROM holdout_access WHERE run_id IS NOT NULL") == 1


def test_walk_forward_and_stress(demo_app):
    ds = _dates(demo_app.db)
    cfg = BacktestConfig("w", ds[0], ds[-1])
    wf = walk_forward(demo_app, cfg, ds[0], ds[-1], window=40)
    assert wf["n_windows"] >= 2 and 0 <= wf["consistency"] <= 1
    s = cost_stress(demo_app, replace(cfg, start=ds[240], end=ds[319]))
    assert s["2"]["cost_drag"] >= s["1.5"]["cost_drag"] >= s["1"]["cost_drag"]


def test_experiment_validation_sets_status_never_touches_holdout(demo_app):
    from psx_agent.learning.proposals import decide_experiment, propose

    eid = propose(demo_app, "swing-pullback", {"reward_risk": 2.8}, "test", "tradeoff")
    ds = _dates(demo_app.db)
    res = validate_experiment(demo_app, eid, ds[0], ds[-1])
    status = demo_app.db.scalar("SELECT status FROM experiments WHERE exp_id=?", (eid,))
    assert status == ("VALIDATED_PASS" if res["passed"] else "VALIDATED_FAIL")
    assert set(res["checks"]) == {"enough_trades", "better_expectancy", "drawdown_ok", "survives_costs"}
    assert demo_app.db.scalar("SELECT COUNT(*) FROM holdout_access") == 0
    assert demo_app.db.scalar("SELECT COUNT(*) FROM backtest_runs WHERE split='HOLDOUT'") == 0
    if not res["passed"]:
        with pytest.raises(PermissionError):
            decide_experiment(demo_app, eid, "APPROVED_PAPER", "owner")


def test_reports_written(demo_app):
    from psx_agent.execution.runner import run_session
    from psx_agent.reports.build import daily_report, weekly_report

    ds = _dates(demo_app.db)
    for d in ds[290:300]:
        run_session(demo_app, d)
    p = daily_report(demo_app, ds[299])
    text = p.read_text()
    assert "PAPER / RESEARCH ONLY" in text and "## Portfolio" in text and "## Candidates" in text
    w = weekly_report(demo_app, ds[299])
    assert "Strategy outcomes" in w.read_text()
    assert demo_app.db.scalar("SELECT COUNT(*) FROM report_runs") == 2
    daily_report(demo_app, ds[299])
    assert demo_app.db.scalar("SELECT COUNT(*) FROM report_runs") == 2  # same period/path is not duplicated


def _pkt(d: date, h: int, m: int = 0) -> datetime:
    from psx_agent.core.clock import PKT

    return datetime(d.year, d.month, d.day, h, m, tzinfo=PKT)


def test_scheduler_idempotent_catch_up_and_missing_data(demo_app, tmp_path):
    from psx_agent.scheduler.jobs import tick

    db = demo_app.db
    ds = _dates(db)
    # first ever run processes only the latest session
    r1 = tick(demo_app, _pkt(ds[-1], 18))
    assert f"eod:{ds[-1].isoformat()}" in r1.ran
    assert f"backup:{ds[-1].isoformat()}" in r1.ran
    r2 = tick(demo_app, _pkt(ds[-1], 18, 15))
    assert not [k for k in r2.ran if k.startswith(("eod", "backup"))]  # idempotent
    # new prices for three sessions arrive via the inbox -> processed in order
    inbox = demo_app.settings.inbox / "prices"
    inbox.mkdir(parents=True, exist_ok=True)
    last = db.one("SELECT * FROM market_bars WHERE symbol='FX_TECHA' ORDER BY session_date DESC LIMIT 1")
    lines = ["symbol,date,open,high,low,close,volume"]
    new_days = [date(2025, 11, 24), date(2025, 11, 25), date(2025, 11, 26)] if ds[-1] < date(2025, 11, 24) else []
    assert new_days, ds[-1]
    for d in new_days:
        c = last["close"] / 100
        lines.append(f"FX_TECHA,{d.isoformat()},{c:.2f},{c * 1.01:.2f},{c * 0.99:.2f},{c:.2f},500000")
    (inbox / "prices.csv").write_text("\n".join(lines) + "\n")
    # not yet allowed: the file is set aside with an incident instead of blocking every later run
    tick(demo_app, _pkt(new_days[-1], 18, 30))
    assert not list(inbox.iterdir())
    assert db.scalar("SELECT COUNT(*) FROM incidents WHERE kind='INBOX_FILE_REJECTED'") == 1
    from psx_agent.ingestion.sources import enable_source

    enable_source(db, "owner_psx_prices", "end-of-day files I download myself (test)")
    (inbox / "prices.csv").write_text("\n".join(lines) + "\n")
    r3 = tick(demo_app, _pkt(new_days[-1], 19))
    eods = [k for k in r3.ran if k.startswith("eod:")]
    assert eods == [f"eod:{d.isoformat()}" for d in new_days]
    assert not list(inbox.iterdir())
    # a trading evening with no prices raises one warning
    r4 = tick(demo_app, _pkt(date(2025, 11, 27), 21))
    assert "today's prices are missing" in r4.notes
    r5 = tick(demo_app, _pkt(date(2025, 11, 27), 21, 30))
    assert "today's prices are missing" not in r5.notes
    assert db.scalar("SELECT COUNT(*) FROM incidents WHERE kind='DATA_MISSING'") == 1
    assert db.scalar("SELECT at FROM heartbeats WHERE name='scheduler'")


def test_scheduler_failed_job_retries(demo_app, monkeypatch):
    from psx_agent.scheduler import jobs

    ds = _dates(demo_app.db)
    calls = {"n": 0}
    orig = jobs._eod

    def flaky(app, d):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("disk hiccup")
        return orig(app, d)

    monkeypatch.setattr(jobs, "_eod", flaky)
    r1 = jobs.tick(demo_app, _pkt(ds[-1], 18))
    assert r1.failed == [f"eod:{ds[-1].isoformat()}"]
    assert demo_app.db.scalar("SELECT COUNT(*) FROM incidents WHERE kind='JOB_FAILED'") == 1
    r2 = jobs.tick(demo_app, _pkt(ds[-1], 18, 10))
    assert f"eod:{ds[-1].isoformat()}" in r2.ran


def test_dashboard_renders_every_screen(demo_app):
    pytest.importorskip("streamlit")
    import os

    from streamlit.testing.v1 import AppTest

    from psx_agent.execution.runner import run_session

    ds = _dates(demo_app.db)
    for d in ds[300:305]:
        run_session(demo_app, d)
    os.environ["PSX_AGENT_HOME"] = str(demo_app.settings.home)
    try:
        path = Path(__file__).parents[1] / "src" / "psx_agent" / "ui" / "app.py"
        at = AppTest.from_file(str(path), default_timeout=60).run()
        assert not at.exception, at.exception
        assert any("Practice mode" in e.value and "No real money" in e.value for e in at.info)
        assert [m.label for m in at.metric][:2] == ["Account value", "Profit or loss so far"]
        at.sidebar.radio[0].set_value("Stock picks").run()
        at.sidebar.toggle(key="advanced").set_value(True).run()
        assert at.title[0].value == "Stock picks"  # showing more screens must not move you
        for page in ["Home", "Prices now", "Stock picks", "My trades", "Safety", "Help", "Stockify calls", "Backtests", "Decision history",
                     "Learning", "Reports", "Settings"]:
            at.sidebar.radio[0].set_value(page).run()
            assert not at.exception, (page, at.exception)
            assert at.title[0].value == page

        from psx_agent.portfolio.ledger import portfolio_id, positions
        from psx_agent.ui.words import STAGES

        at.sidebar.radio[0].set_value("My trades").run()
        heads = [h.value for h in at.subheader]
        assert [any(f"[{label}]" in h for h in heads) for label, *_ in STAGES.values()] == [True] * 4
        pid = portfolio_id(demo_app.db, "PAPER")
        waiting = demo_app.db.scalar("SELECT COUNT(*) FROM orders WHERE portfolio_id=? AND state IN ('ACKNOWLEDGED','PARTIAL')", (pid,))
        held = sum(p.qty > 0 for p in positions(demo_app.db, pid, ds[-1]).values())
        assert [m.value for m in at.metric[:2]] == [str(waiting), str(held)]

        at.sidebar.radio[0].set_value("Safety").run()
        next(b for b in at.button if b.label == "Stop all new buying").click().run()
        assert demo_app.db.scalar("SELECT COUNT(*) FROM halt_events WHERE active=1 AND kind='KILL_SWITCH'") == 1
        assert any("New buying is stopped" in e.value for e in at.error)
        next(b for b in at.button if b.label == "Start again").click().run()
        assert demo_app.db.scalar("SELECT COUNT(*) FROM halt_events WHERE active=1") == 1  # a reason is required
        at.text_input[0].set_value("checked").run()
        next(b for b in at.button if b.label == "Start again").click().run()
        assert demo_app.db.scalar("SELECT COUNT(*) FROM halt_events WHERE active=1") == 0
    finally:
        os.environ.pop("PSX_AGENT_HOME", None)


def test_end_to_end_paper_demo_and_restore(tmp_path):
    """Fresh install -> demo data -> scheduled paper days -> learning -> reports -> backup -> restore."""
    from psx_agent.fixtures import load_into
    from psx_agent.market.calendar import ensure_default_calendar
    from psx_agent.memory.backup import backup, restore
    from psx_agent.scheduler.jobs import tick

    home = tmp_path / "home"
    app = App.open(home, clock=Clock(datetime(2026, 12, 11, 6, 0, tzinfo=UTC)))
    ensure_default_calendar(app.db)
    load_into(app, sessions=300)
    ds = _dates(app.db)
    app.db.execute("INSERT INTO job_runs(job_key, job_name, period, status, started_at, finished_at) VALUES (?,?,?,?,?,?)",
                   (f"eod:{ds[259].isoformat()}", "eod", ds[259].isoformat(), "OK", "x", "x"))
    for _ in range(5):  # catch up 40 sessions, 10 per tick
        tick(app, _pkt(ds[-1], 18))
    assert app.db.scalar("SELECT COUNT(*) FROM job_runs WHERE job_name='eod' AND status='OK'") == 41
    assert app.db.scalar("SELECT COUNT(*) FROM reconciliations WHERE status != 'OK'") == 0
    assert app.db.scalar("SELECT COUNT(*) FROM report_runs WHERE kind='daily'") == 40
    assert app.db.scalar("SELECT COUNT(*) FROM fills WHERE source='PAPER_SIM'") > 0
    eq = app.db.scalar("SELECT equity FROM equity_snapshots ORDER BY session_date DESC LIMIT 1")
    b = backup(app.db.conn, app.settings.backups_dir)
    app.db.execute("DELETE FROM equity_snapshots")
    app.close()
    restore(b, home / "psx_agent.db")
    c = sqlite3.connect(home / "psx_agent.db")
    assert c.execute("SELECT equity FROM equity_snapshots ORDER BY session_date DESC LIMIT 1").fetchone()[0] == eq
    c.close()
