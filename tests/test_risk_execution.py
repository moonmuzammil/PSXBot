import json
import pkgutil
from datetime import date
from pathlib import Path

import pytest

import psx_agent
from psx_agent.core.clock import Clock
from psx_agent.core.context import App
from psx_agent.core.modes import LiveTradingDisabled, Mode
from psx_agent.execution.base import get_adapter_caps
from psx_agent.execution.manual import report_fill
from psx_agent.execution.paper import create_order, process_session
from psx_agent.execution.runner import run_session
from psx_agent.execution.states import IllegalTransition, OrderState, transition
from psx_agent.portfolio.ledger import ensure_portfolio, mark, positions, reconcile
from psx_agent.risk.fees import trade_costs
from psx_agent.risk.guard import OrderIntent, check
from psx_agent.risk.halts import active_halts, clear_halt, evaluate_loss_halts, kill_switch
from psx_agent.risk.sizing import SizingInputs, evaluate_qty, size_position


def test_spec_sizing_example(app):
    # spec §7.3: entry 100, stop 97, target 110, PKR 50 risk, PKR 1,500 cap -> at most 15 before costs
    s = app.settings
    no_cost = s.fees.__class__(**{**s.fees.__dict__, "commission_rate": type(s.fees.commission_rate)("0"),
                                  "commission_min_per_share": 0, "cdc_rate": type(s.fees.cdc_rate)("0"),
                                  "exchange_levy_rate": type(s.fees.cdc_rate)("0"), "slippage_bps": 0})
    x = SizingInputs(1_000_000, 1_000_000, 10000, 9700, 11000)
    assert size_position(x, s.risk, no_cost).qty == 15
    with_costs = size_position(x, s.risk, s.fees)
    assert 0 < with_costs.qty < 15  # fees and slippage reduce size, never round up
    fails, d = evaluate_qty(with_costs.qty + 1, x, s.risk, s.fees)
    assert fails  # one more share breaks a limit
    assert d["net_loss_at_stop"] > 0


def test_sizing_zero_when_too_small(app):
    x = SizingInputs(1_000_000, 1_000_000, 500000, 450000, 650000)  # PKR 5,000 share, PKR 500 risk/share
    r = size_position(x, app.settings.risk, app.settings.fees)
    assert r.qty == 0 and r.binding


def test_fees_minimums(app):
    c = trade_costs(app.settings.fees, 1, 1000)  # 1 share @ PKR 10: per-share minimum dominates
    assert c.commission == 3 and c.total >= 3


@pytest.fixture
def pf(demo_app):
    db = demo_app.db
    dates = [r[0] for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY session_date")]
    d = date.fromisoformat(dates[250])
    pid = ensure_portfolio(db, "PAPER", demo_app.settings.initial_capital, d)
    return demo_app, pid, d, dates


def _intent(app, pid, d, sym="FX_TECHA", qty=1, side="BUY"):
    px = app.db.scalar("SELECT close FROM market_bars WHERE symbol=? AND session_date=?", (sym, d.isoformat()))
    return OrderIntent(pid, sym, side, qty, px, int(px * 0.97), int(px * 1.10))


def test_guard_scenarios(pf):
    app, pid, d, dates = pf
    db, st = app.db, app.settings
    snap = mark(db, pid, d)
    ok = check(db, st, _intent(app, pid, d), snap, d, Mode.PAPER, d.isoformat())
    assert ok.approved, ok.reason_codes
    assert "FEES_UNVERIFIED" in ok.warnings
    assert "SHARIAH_UNKNOWN" in check(db, st, _intent(app, pid, d, "FX_PHARMA"), snap, d, Mode.PAPER, d.isoformat()).reason_codes
    assert "SHARIAH_NON_COMPLIANT" in check(db, st, _intent(app, pid, d, "FX_BANKB"), snap, d, Mode.PAPER, d.isoformat()).reason_codes
    stale = check(db, st, _intent(app, pid, d), snap, d, Mode.PAPER, dates[249])
    assert "STALE_DATA" in stale.reason_codes
    big = _intent(app, pid, d, qty=500)
    r = check(db, st, big, snap, d, Mode.PAPER, d.isoformat())
    assert {"TRADE_RISK_LIMIT", "CASH_RESERVE"} & set(r.reason_codes)
    sell = check(db, st, _intent(app, pid, d, side="SELL"), snap, d, Mode.PAPER, d.isoformat())
    assert "NOT_IN_POSSESSION" in sell.reason_codes  # no shorting
    assert "MODE_DOES_NOT_ALLOW_ORDERS" in check(db, st, _intent(app, pid, d), snap, d, Mode.RESEARCH_ONLY, d.isoformat()).reason_codes
    kill_switch(db, "test")
    halted = check(db, st, _intent(app, pid, d), snap, d, Mode.PAPER, d.isoformat())
    assert "HALT_ACTIVE" in halted.reason_codes


def test_state_machine_and_idempotency(pf):
    app, pid, d, _ = pf
    db = app.db
    oid, new = create_order(db, app.settings, pid, "FX_TECHA", "BUY", 1, 10000, d, 2, {"stop": 9000, "target": 12000}, "DEC-x", "PAPER")
    again, new2 = create_order(db, app.settings, pid, "FX_TECHA", "BUY", 1, 10000, d, 2, {"stop": 9000, "target": 12000}, "DEC-x", "PAPER")
    assert new and not new2 and oid == again
    with pytest.raises(IllegalTransition):
        transition(db, oid, OrderState.PROPOSED)
    transition(db, oid, OrderState.UNKNOWN, "network timeout")
    assert db.scalar("SELECT state FROM orders WHERE order_id=?", (oid,)) == "UNKNOWN"
    assert db.scalar("SELECT COUNT(*) FROM fills") == 0  # unknown is never a fill


def _set_bar(db, sym, d, o, h, lo, c, v=1_000_000):
    db.execute("UPDATE market_bars SET open=?, high=?, low=?, close=?, volume=? WHERE symbol=? AND session_date=?", (o, h, lo, c, v, sym, d))


def test_paper_fills_are_conservative(pf):
    app, pid, d, dates = pf
    db, st = app.db, app.settings
    d1, d2, d3, d4, d5 = (date.fromisoformat(x) for x in dates[251:256])
    oid, _ = create_order(db, st, pid, "FX_TECHA", "BUY", 2, 10000, d, 2,
                          {"stop": 9500, "target": 11000, "bucket": "SWING", "horizon_sessions": 15}, None, "PAPER")
    # same session: nothing fills
    assert process_session(db, st, pid, d).fills == []
    _set_bar(db, "FX_TECHA", dates[251], 10200, 10300, 10000, 10100)  # low touches limit but doesn't trade through
    assert process_session(db, st, pid, d1).fills == []
    _set_bar(db, "FX_TECHA", dates[252], 10100, 10150, 9950, 10050)
    f = process_session(db, st, pid, d2).fills
    assert [(x.side, x.qty, x.price) for x in f] == [("BUY", 2, 10000)]
    # stop and target inside one bar after settlement -> stop assumed first
    for x in dates[253:256]:
        _set_bar(db, "FX_TECHA", x, 10000, 10100, 9900, 10000)
    process_session(db, st, pid, d3)
    process_session(db, st, pid, d4)
    _set_bar(db, "FX_TECHA", dates[255], 10000, 11500, 9000, 10000)
    ex = process_session(db, st, pid, d5).fills
    assert ex and ex[0].reason.startswith("STOP") and ex[0].price < 9500
    assert positions(db, pid, d5)["FX_TECHA"].qty == 0
    assert reconcile(db, pid, d5)["status"] == "OK"


def test_partial_fill_on_thin_volume(pf):
    app, pid, d, dates = pf
    db, st = app.db, app.settings
    create_order(db, st, pid, "FX_TECHA", "BUY", 5, 10000, d, 3, {"stop": 9000, "target": 12000}, None, "PAPER")
    _set_bar(db, "FX_TECHA", dates[251], 9900, 10000, 9800, 9900, v=20)  # 10% participation -> 2 shares
    f = process_session(db, st, pid, date.fromisoformat(dates[251])).fills
    assert f[0].qty == 2
    assert db.scalar("SELECT state FROM orders") == "PARTIAL"


def test_halts_persist_and_need_a_note(tmp_path):
    home = tmp_path / "h"
    a = App.open(home, clock=Clock())
    pid = ensure_portfolio(a.db, "PAPER", 1_000_000, date(2026, 1, 1))
    a.db.execute("INSERT INTO equity_snapshots(portfolio_id, session_date, cash, settled_cash, reserved_cash, market_value, equity, hwm,"
                 " realized_pnl, unrealized_pnl, fees_total, at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, "2026-01-01", 0, 0, 0, 0, 1_000_000, 1_000_000, 0, 0, 0, "x"))
    a.db.execute("INSERT INTO equity_snapshots(portfolio_id, session_date, cash, settled_cash, reserved_cash, market_value, equity, hwm,"
                 " realized_pnl, unrealized_pnl, fees_total, at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, "2026-01-02", 0, 0, 0, 0, 980_000, 1_000_000, 0, 0, 0, "x"))
    assert evaluate_loss_halts(a.db, pid, date(2026, 1, 2), a.settings.risk)  # -2% > 1.5% daily halt
    a.close()
    b = App.open(home, clock=Clock())  # restart
    halts = active_halts(b.db, pid)
    assert halts and halts[0]["kind"] == "DAILY_LOSS"
    with pytest.raises(ValueError):
        clear_halt(b.db, halts[0]["halt_id"], "owner", " ")
    clear_halt(b.db, halts[0]["halt_id"], "owner", "reviewed: simulated loss, resuming paper")
    assert not active_halts(b.db, pid)


def test_kill_switch_blocks_new_orders(demo_app):
    db = demo_app.db
    dates = [r[0] for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY session_date")]
    kill_switch(db, "test")
    for d in dates[250:300]:
        run_session(demo_app, date.fromisoformat(d))
    assert db.scalar("SELECT COUNT(*) FROM orders WHERE side='BUY'") == 0
    assert db.scalar("SELECT COUNT(*) FROM decisions WHERE guard_result='APPROVED'") == 0


def test_paper_session_end_to_end_reproducible(demo_app, tmp_path):
    db = demo_app.db
    dates = [r[0] for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY session_date")]
    for d in dates[240:320]:
        rep = run_session(demo_app, date.fromisoformat(d))
        assert rep.reconciliation["status"] == "OK"
    pid = db.scalar("SELECT portfolio_id FROM portfolios WHERE namespace='PAPER'")
    end = date.fromisoformat(dates[319])
    eq1 = mark(db, pid, end).equity
    # every approved decision has an order; every order has a guard event
    assert db.scalar("SELECT COUNT(*) FROM decisions WHERE guard_result='APPROVED' AND order_id IS NULL") == 0
    assert db.scalar("SELECT COUNT(*) FROM orders o WHERE side='BUY' AND NOT EXISTS (SELECT 1 FROM guard_events g WHERE g.order_id=o.order_id)") == 0
    for f in db.all("SELECT fee_detail_json FROM fills"):
        assert json.loads(f["fee_detail_json"])["fee_schedule_verified"] is False
    assert db.scalar("SELECT COUNT(*) FROM fills WHERE source != 'PAPER_SIM'") == 0
    # rerunning a session is idempotent for orders
    n_orders = db.scalar("SELECT COUNT(*) FROM orders")
    run_session(demo_app, end)
    assert db.scalar("SELECT COUNT(*) FROM orders") == n_orders
    assert mark(db, pid, end).equity == eq1


def test_manual_fill_import(pf):
    app, _, d, _ = pf
    db, st = app.db, app.settings
    mpid = ensure_portfolio(db, "MANUAL", 1_000_000, d)
    oid, _ = create_order(db, st, mpid, "FX_TECHA", "BUY", 3, 10000, d, 2, {"stop": 9000, "target": 12000}, None, "MANUAL",
                          OrderState.GUARD_APPROVED)
    report_fill(db, st, oid, 3, 9990, d, None)
    assert positions(db, mpid, d)["FX_TECHA"].qty == 3
    assert db.scalar("SELECT source FROM fills") == "MANUAL_IMPORT"
    assert db.scalar("SELECT COUNT(*) FROM fills f JOIN portfolios p USING(portfolio_id) WHERE p.namespace='PAPER'") == 0


def test_live_trading_physically_absent():
    for m in (Mode.LIVE_APPROVAL, Mode.LIVE_BOUNDED):
        with pytest.raises(LiveTradingDisabled):
            get_adapter_caps(m)
    names = {m.name for m in pkgutil.walk_packages(psx_agent.__path__, "psx_agent.")}
    assert not any(k in n for n in names for k in ("live", "broker_api", "stockintel", "mmk"))
    src = Path(psx_agent.__file__).parent / "execution"
    for f in src.glob("*.py"):
        text = f.read_text()
        for banned in ("import requests", "import socket", "urllib", "http.client", "websocket"):
            assert banned not in text, f"{f.name} must not do network I/O"
