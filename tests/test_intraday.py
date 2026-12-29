"""Practice fills during market hours: same rules as the evening, never twice, paper only, inside the plan's limits."""

import dataclasses
import json
from datetime import date, datetime, time
from types import SimpleNamespace as NS

import pytest

from psx_agent.core.clock import PKT
from psx_agent.core.modes import Mode
from psx_agent.execution.paper import check_intraday, create_order, intraday_fills, process_session
from psx_agent.intraday import watcher as w
from psx_agent.portfolio.ledger import ensure_portfolio, positions, reconcile

PLAN = {"stop": 9500, "target": 11000, "bucket": "SWING", "horizon_sessions": 15}


@pytest.fixture
def pf(demo_app):
    db = demo_app.db
    dates = [r[0] for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY session_date")]
    d = date.fromisoformat(dates[250])
    pid = ensure_portfolio(db, "PAPER", demo_app.settings.initial_capital, d)
    return demo_app, pid, d, [date.fromisoformat(x) for x in dates]


def bar(o, h, lo, c, v=100000):
    return {"open": o, "high": h, "low": lo, "close": c, "volume": v}


def set_bar(db, sym, d, b):
    db.execute("UPDATE market_bars SET open=?, high=?, low=?, close=?, volume=? WHERE symbol=? AND session_date=?",
               (b["open"], b["high"], b["low"], b["close"], b["volume"], sym, d.isoformat()))


def fills(db):
    return db.all("SELECT side, qty, price, session_date, fee_detail_json FROM fills ORDER BY at")


def test_buy_fills_during_the_day_once_and_matches_the_evening(pf):
    app, pid, d, days = pf
    db, st = app.db, app.settings
    d1 = days[251]
    oid, _ = create_order(db, st, pid, "FX_TECHA", "BUY", 2, 10000, d, 2, PLAN, None, "PAPER")
    assert intraday_fills(db, st, pid, d1, {"FX_TECHA": bar(10200, 10300, 10000, 10100)}, "11:00").fills == []  # touched only
    got = intraday_fills(db, st, pid, d1, {"FX_TECHA": bar(10200, 10300, 9950, 10050)}, "11:02").fills
    assert [(f.side, f.qty, f.price, f.reason) for f in got] == [("BUY", 2, 10000, "LIMIT_BUY_INTRADAY")]
    detail = json.loads(fills(db)[0]["fee_detail_json"])
    assert detail["intraday"] and detail["seen_at"] == "11:02" and detail["seen"]["low"] == 9950
    # repeated rounds and the evening run on the final bar never fill it again
    assert intraday_fills(db, st, pid, d1, {"FX_TECHA": bar(10200, 10300, 9900, 9950)}, "11:04").fills == []
    set_bar(db, "FX_TECHA", d1, bar(10200, 10400, 9800, 10000))
    assert process_session(db, st, pid, d1).fills == []
    assert len(fills(db)) == 1 and positions(db, pid, d1)["FX_TECHA"].qty == 2
    assert db.scalar("SELECT state FROM orders WHERE order_id=?", (oid,)) == "FILLED"
    assert check_intraday(db, pid, d1) == [] and reconcile(db, pid, d1)["status"] == "OK"


def test_open_below_the_limit_fills_at_the_open_like_the_evening(pf):
    app, pid, d, days = pf
    db, st = app.db, app.settings
    create_order(db, st, pid, "FX_TECHA", "BUY", 1, 10000, d, 2, PLAN, None, "PAPER")
    got = intraday_fills(db, st, pid, days[251], {"FX_TECHA": bar(9800, 9900, 9800, 9850)}, "09:31").fills
    assert got and 9800 <= got[0].price <= 10000


def test_thin_volume_waits_for_the_evening(pf):
    app, pid, d, days = pf
    db, st = app.db, app.settings
    create_order(db, st, pid, "FX_TECHA", "BUY", 5, 10000, d, 3, PLAN, None, "PAPER")
    assert intraday_fills(db, st, pid, days[251], {"FX_TECHA": bar(9900, 10000, 9800, 9900, v=20)}, "10:00").fills == []
    set_bar(db, "FX_TECHA", days[251], bar(9900, 10000, 9800, 9900, v=20))
    assert [f.qty for f in process_session(db, st, pid, days[251]).fills] == [2]


def test_nothing_expires_before_the_close(pf):
    app, pid, d, days = pf
    db, st = app.db, app.settings
    oid, _ = create_order(db, st, pid, "FX_TECHA", "BUY", 1, 10000, d, 1, PLAN, None, "PAPER")
    assert db.scalar("SELECT valid_until FROM orders") == days[251].isoformat()
    r = intraday_fills(db, st, pid, days[251], {"FX_TECHA": bar(10500, 10600, 10400, 10500)}, "15:00")
    assert r.expired == [] and db.scalar("SELECT state FROM orders WHERE order_id=?", (oid,)) == "ACKNOWLEDGED"
    set_bar(db, "FX_TECHA", days[251], bar(10500, 10600, 10400, 10500))
    assert process_session(db, st, pid, days[251]).expired == [oid]


def _hold(pf, buy_day_index=251):
    app, pid, d, days = pf
    db, st = app.db, app.settings
    create_order(db, st, pid, "FX_TECHA", "BUY", 2, 10000, d, 2, PLAN, None, "PAPER")
    set_bar(db, "FX_TECHA", days[buy_day_index], bar(10000, 10100, 9950, 10050))
    assert process_session(db, st, pid, days[buy_day_index]).fills
    return app, pid, days


def test_stop_sells_during_the_day_only_settled_shares(pf):
    app, pid, days = _hold(pf)
    db, st = app.db, app.settings
    # the day after buying the shares are not settled: no sale during the day, even below the stop
    assert intraday_fills(db, st, pid, days[252], {"FX_TECHA": bar(9600, 9700, 9400, 9450)}, "10:00").fills == []
    set_bar(db, "FX_TECHA", days[252], bar(9600, 9700, 9550, 9650))
    process_session(db, st, pid, days[252])
    set_bar(db, "FX_TECHA", days[253], bar(9700, 9800, 9600, 9700))
    process_session(db, st, pid, days[253])
    assert positions(db, pid, days[254])["FX_TECHA"].settled_qty == 2
    got = intraday_fills(db, st, pid, days[254], {"FX_TECHA": bar(9700, 9750, 9450, 9480)}, "13:15").fills
    assert [(f.side, f.qty, f.reason) for f in got] == [("SELL", 2, "STOP_INTRADAY")] and got[0].price <= 9500
    set_bar(db, "FX_TECHA", days[254], bar(9700, 11500, 9000, 9100))  # later in the day it hit the target too
    assert process_session(db, st, pid, days[254]).fills == []
    assert positions(db, pid, days[254])["FX_TECHA"].qty == 0
    assert db.scalar("SELECT COUNT(*) FROM fills WHERE side='SELL'") == 1
    assert check_intraday(db, pid, days[254]) == [] and reconcile(db, pid, days[254])["status"] == "OK"


def test_prices_the_final_bar_does_not_support_are_flagged(pf):
    app, pid, d, days = pf
    db, st = app.db, app.settings
    create_order(db, st, pid, "FX_TECHA", "BUY", 1, 10000, d, 2, PLAN, None, "PAPER")
    intraday_fills(db, st, pid, days[251], {"FX_TECHA": bar(10100, 10200, 9900, 9950)}, "2026-01-01T11:00:00+05:00")
    set_bar(db, "FX_TECHA", days[251], bar(10100, 10200, 9990, 10050))  # final low never went that low
    problems = check_intraday(db, pid, days[251])
    assert len(problems) == 1 and "FX_TECHA" in problems[0]


# ---------------------------------------------------------------- watcher
def ws(**k):
    return w.WatchSettings(**({"enabled": True, "poll_seconds": 120, "max_symbols": 10, "max_distinct_30d": 30} | k))


def test_choice_puts_held_and_waiting_first_and_keeps_the_limits(pf, monkeypatch):
    app, pid, days = _hold(pf)
    db, st = app.db, app.settings
    create_order(db, st, pid, "FX_TECHB", "BUY", 1, 10000, days[251], 2, PLAN, None, "PAPER")
    monkeypatch.setattr(db, "all", _with_picks(db.all, ["FX_P1", "FX_P2", "FX_P3"]))
    chosen, left = w.choose(app, pid, days[252], ws(max_symbols=3))
    assert chosen == ["FX_TECHA", "FX_TECHB", "FX_P1"] and left == []
    chosen, left = w.choose(app, pid, days[252], ws(max_symbols=1))
    assert chosen == ["FX_TECHA"] and left == ["FX_TECHB"]
    db.set_state(w.SYMBOLS_KEY, {f"OLD{i}": days[252].isoformat() for i in range(29)})
    chosen, left = w.choose(app, pid, days[252], ws())
    assert chosen == ["FX_TECHA"] and left == ["FX_TECHB"]  # one new stock fits in the 30-day limit
    db.set_state(w.SYMBOLS_KEY, {f"OLD{i}": "2000-01-01" for i in range(29)} | {"FX_TECHB": days[252].isoformat()})
    assert w.choose(app, pid, days[252], ws())[0][:2] == ["FX_TECHA", "FX_TECHB"]  # stale stocks no longer count


def _with_picks(real, picks):
    def fake(sql, params=()):
        if "BUY_CANDIDATE" in sql and "ORDER BY score" in sql:
            return [{"symbol": s} for s in picks]
        return real(sql, params)
    return fake


class FakeClient:
    def __init__(self, candles):
        self.candles, self.asked, self.closed = candles, [], False

    def history(self, s, start, end):
        self.asked.append(s)
        return NS(candles=self.candles.get(s, []))

    def close(self):
        self.closed = True


def candle(d, o, h, lo, c, v=100000):
    return NS(session_date=d.isoformat(), open=o, high=h, low=lo, close=c, volume=v)


def test_market_hours_follow_the_calendar(app):
    mon = date(2026, 12, 28)
    assert w.market_is_open(app, datetime.combine(mon, time(11, 0), PKT))
    assert not w.market_is_open(app, datetime.combine(mon, time(9, 0), PKT))
    assert not w.market_is_open(app, datetime.combine(mon, time(15, 30), PKT))
    assert not w.market_is_open(app, datetime.combine(date(2026, 12, 26), time(11, 0), PKT))  # Saturday
    assert not w.market_is_open(app, datetime.combine(date(2028, 1, 4), time(11, 0), PKT))   # no calendar: treated as closed


@pytest.fixture
def open_hours(monkeypatch):
    """The demo prices are from 2025, before the 2026 calendar; treat 09:30-15:30 on weekdays as open."""
    monkeypatch.setattr(w, "market_is_open", lambda app, now: now.weekday() < 5 and time(9, 30) <= now.time() < time(15, 30))


def test_round_fills_only_while_open_and_records_status(pf, open_hours):
    app, pid, d, days = pf
    db, st = app.db, app.settings
    create_order(db, st, pid, "FX_TECHA", "BUY", 2, 10000, d, 2, PLAN, None, "PAPER")
    day = days[251]
    client = FakeClient({"FX_TECHA": [candle(d, 101, 102, 99, 100), candle(day, 102.0, 103.0, 99.5, 100.5)]})
    closed = w.run_round(app, lambda: pytest.fail("no fetch while closed"), datetime.combine(day, time(8, 0), PKT))
    assert not closed.market_open and closed.fills == [] and not fills(db)
    r = w.run_round(app, lambda: client, datetime.combine(day, time(11, 0), PKT))
    assert r.market_open and r.watched == ["FX_TECHA"] and client.closed
    assert [f.split(" (")[0] for f in r.fills] == ["BUY 2 FX_TECHA @ 10000"]
    s = db.get_state(w.STATUS_KEY)
    assert s["watched"] == ["FX_TECHA"] and s["fills"] == r.fills and s["prices"]["FX_TECHA"]["low"] == 9950
    assert day.isoformat() in db.get_state(w.SYMBOLS_KEY).values()
    assert not db.scalar("SELECT COUNT(*) FROM market_bars WHERE symbol='FX_TECHA' AND session_date=? AND low=9950",
                         (day.isoformat(),))  # part-day prices are never stored as market data


def test_yesterdays_candle_is_never_used_as_today(pf, open_hours):
    app, pid, d, days = pf
    create_order(app.db, app.settings, pid, "FX_TECHA", "BUY", 2, 10000, d, 2, PLAN, None, "PAPER")
    client = FakeClient({"FX_TECHA": [candle(d, 99, 99, 98, 98)]})  # no trade yet today
    r = w.run_round(app, lambda: client, datetime.combine(days[251], time(9, 45), PKT))
    assert r.fills == [] and r.prices == {}


def test_round_refuses_outside_paper_mode(pf, monkeypatch):
    app = pf[0]
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, mode=Mode.MANUAL))
    with pytest.raises(PermissionError):
        w.run_round(app, lambda: pytest.fail("no fetch"))


def test_off_by_default_and_the_command_refuses(app, capsys):
    from psx_agent.cli_intraday import cmd_watch

    assert w.watch_settings(app).enabled is False
    assert cmd_watch(NS(home=str(app.settings.home), once=True)) == 2
    assert "off" in capsys.readouterr().out


def test_code_request_stops_the_watcher_without_asking(pf, monkeypatch):
    app = pf[0]

    def boom(*_a, **_k):
        raise w.CodeNeeded

    monkeypatch.setattr(w, "run_round", boom)
    assert w.run(app, lambda: None, sleep=lambda s: pytest.fail("must stop, not wait"), log=lambda m: None) == 3
    assert app.db.get_state(w.STATUS_KEY)["problem"] == "code"


def test_one_round_reports_a_code_request_cleanly(app, monkeypatch, capsys):
    from psx_agent import cli_intraday

    (app.settings.home / "config.toml").write_text("[live_watch]\nenabled = true\n")
    (app.settings.home / "stockintel.token").write_text("x")
    app.db.execute("UPDATE sources SET enabled=1, entitlement_note='test' WHERE source_id='stockintel_api'")

    def boom(*_a, **_k):
        raise w.CodeNeeded

    monkeypatch.setattr(w, "run_round", boom)
    assert cli_intraday.cmd_watch(NS(home=str(app.settings.home), once=True)) == 3
    assert "emailed code" in capsys.readouterr().out


def test_a_waiting_sale_with_no_shares_left_is_cancelled(pf):
    app, pid, days = _hold(pf)
    db, st = app.db, app.settings
    for d in days[252:254]:
        set_bar(db, "FX_TECHA", d, bar(10000, 10100, 9990, 10050))
        process_session(db, st, pid, d)
    oid, _ = create_order(db, st, pid, "FX_TECHA", "SELL", 2, 1, days[253], 3, {"exit_type": "STOP_WHILE_UNSETTLED"}, None, "PAPER")
    sell = db.one("SELECT * FROM orders WHERE order_id=?", (oid,))
    from psx_agent.execution.paper import record_fill
    record_fill(db, st, dict(sell), 2, 9400, days[254], "PAPER_SIM", "STOP")  # the shares went another way
    db.execute("UPDATE orders SET state='ACKNOWLEDGED', filled_qty=0 WHERE order_id=?", (oid,))  # a leftover like DOL's
    assert positions(db, pid, days[255])["FX_TECHA"].qty == 0
    set_bar(db, "FX_TECHA", days[255], bar(9500, 9600, 9400, 9500))
    r = process_session(db, st, pid, days[255])
    assert db.scalar("SELECT state FROM orders WHERE order_id=?", (oid,)) == "CANCELLED"
    assert r.fills == [] and any("already sold" in n for n in r.notes)


def test_a_sale_for_shares_still_held_is_kept(pf):
    app, pid, days = _hold(pf)
    db, st = app.db, app.settings
    oid, _ = create_order(db, st, pid, "FX_TECHA", "SELL", 2, 1, days[251], 3, {"exit_type": "TREND_EXIT"}, None, "PAPER")
    intraday_fills(db, st, pid, days[252], {}, "10:00")
    assert db.scalar("SELECT state FROM orders WHERE order_id=?", (oid,)) == "ACKNOWLEDGED"


def test_dashboard_reuses_the_watchers_prices_only_while_it_runs(app, monkeypatch):
    import os

    monkeypatch.setattr(w, "market_is_open", lambda a, now: True)
    app.db.set_state(w.STATUS_KEY, {"at": "2026-12-29T10:14:44+05:00", "watched": ["GAMON"], "problem": None,
                                    "prices": {"GAMON": {"open": 2544, "high": 2544, "low": 2410, "close": 2412, "volume": 5, "prev_close": 2500}}})
    pid_file = app.settings.home / w.PID_FILE
    assert w.shared_prices(app) is None                      # not running
    pid_file.write_text(str(os.getpid()))
    s = w.shared_prices(app)
    assert s["prices"]["GAMON"]["close"] == 2412 and s["watched"] == ["GAMON"]
    pid_file.write_text("999999")                            # stale pid file
    assert w.shared_prices(app) is None
    pid_file.write_text(str(os.getpid()))
    monkeypatch.setattr(w, "market_is_open", lambda a, now: False)
    assert w.shared_prices(app) is None                      # closed: the watcher is idle, the dashboard may fetch


def test_watcher_keeps_the_previous_close_for_the_dashboard():
    today = date(2026, 12, 29)
    b = w._bar([candle(date(2026, 12, 28), 24, 25, 23, 25.0), candle(today, 25.44, 25.44, 24.10, 24.12)], today)
    assert b["prev_close"] == 2500 and b["close"] == 2412
