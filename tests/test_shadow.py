"""Skipped picks are followed once each and never touch the practice account."""

import json
from datetime import date

from psx_agent.execution.runner import run_session
from psx_agent.learning.outcomes import label_outcomes
from psx_agent.learning.shadow import shadow_picks, shadow_stats
from psx_agent.portfolio.ledger import portfolio_id


def _pick(app, did, symbol, day, guard="REJECTED", status=None, exit_date=None, ns="PAPER", score=1.0, net=None):
    db = app.db
    cols = {r["name"]: r for r in db.all("PRAGMA table_info(decisions)")}
    row = {"decision_id": did, "symbol": symbol, "as_of_date": day, "guard_result": guard, "namespace": ns, "score": score,
           "action": "BUY_CANDIDATE", "strategy_id": "swing-pullback", "entry_high": 10000, "stop": 9000, "target": 12500,
           "reason_codes_json": '["OPEN_RISK_LIMIT", "WARN:FEES_UNVERIFIED"]', "horizon_sessions": 15, "created_at": day}
    for name, c in cols.items():
        if c["notnull"] and c["dflt_value"] is None and name not in row:
            row[name] = 0 if "INT" in c["type"] or "REAL" in c["type"] else "{}"
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute(f"INSERT INTO decisions({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
    if status:
        db.execute("INSERT INTO outcomes(outcome_id, decision_id, status, net_return_bps, detail_json, labelled_at) VALUES (?,?,?,?,?,?)",
                   ("O" + did, did, status, net, json.dumps({"exit_date": exit_date}), day))


def _ids(app):
    return [p.decision_id for p in shadow_picks(app.db)]


def test_repeats_are_not_counted_while_the_first_pick_is_open(app):
    _pick(app, "A1", "AAA", "2026-01-05", status="WIN", exit_date="2026-01-09", net=300)
    _pick(app, "A2", "AAA", "2026-01-07", status="WIN", exit_date="2026-01-09", net=300)   # same move again
    _pick(app, "A3", "AAA", "2026-01-09")                                                  # first one is over: new pick, now open
    _pick(app, "A4", "AAA", "2026-01-12")                                                  # A3 still open
    _pick(app, "B1", "BBB", "2026-01-07")
    assert _ids(app) == ["A1", "B1", "A3"]
    s = shadow_stats(shadow_picks(app.db))
    assert (s.n, s.resolved, s.pending, s.wins, s.sufficient_sample) == (3, 1, 2, 1, False)


def test_same_day_reruns_and_unchecked_or_other_picks_are_left_out(app):
    _pick(app, "A1", "AAA", "2026-01-05", score=2)
    _pick(app, "A2", "AAA", "2026-01-05", score=1)
    _pick(app, "C1", "CCC", "2026-01-05", guard="NOT_CHECKED")
    _pick(app, "D1", "DDD", "2026-01-05", ns="BT:x")
    assert _ids(app) == ["A1"]
    assert shadow_picks(app.db)[0].reasons == ["OPEN_RISK_LIMIT"]


def test_never_bought_pick_blocks_repeats_only_for_its_waiting_days(app):
    app.db.execute("PRAGMA foreign_keys=OFF")
    for d in ("06", "07", "08"):
        app.db.execute("INSERT INTO market_bars(" + ",".join(_bar(app, d)) + ") VALUES (" + ",".join("?" * len(_bar(app, d))) + ")",
                       tuple(_bar(app, d).values()))
    _pick(app, "A1", "AAA", "2026-01-05", status="NOT_TRIGGERED")
    _pick(app, "A2", "AAA", "2026-01-06")
    _pick(app, "A3", "AAA", "2026-01-07")
    assert _ids(app) == ["A1", "A3"]


def _bar(app, d):
    row = {"symbol": "AAA", "session_date": f"2026-01-{d}", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
    for c in app.db.all("PRAGMA table_info(market_bars)"):
        if c["notnull"] and c["dflt_value"] is None and c["name"] not in row:
            row[c["name"]] = 0 if "INT" in c["type"] or "REAL" in c["type"] else "x"
    return row


def test_real_sessions_do_not_overlap_and_leave_the_account_alone(demo_app):
    db = demo_app.db
    days = [date.fromisoformat(r["session_date"]) for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY 1")]
    for d in days[-45:]:
        run_session(demo_app, d, max_new=1)
        label_outcomes(demo_app, d)
    pid = portfolio_id(db, "PAPER")
    before = [tuple(r) for t in ("orders", "fills", "cash_ledger") for r in db.all(f"SELECT * FROM {t}")]
    picks = shadow_picks(db)
    assert pid and picks and any(p.closed for p in picks)
    assert before == [tuple(r) for t in ("orders", "fills", "cash_ledger") for r in db.all(f"SELECT * FROM {t}")]
    ordered = {r["decision_id"] for r in db.all("SELECT decision_id FROM orders WHERE decision_id IS NOT NULL")}
    assert not ordered & {p.decision_id for p in picks}
    for sym in {p.symbol for p in picks}:
        mine = [p for p in picks if p.symbol == sym]
        for a, b in zip(mine, mine[1:], strict=False):
            assert a.status not in ("PENDING", "NO_DATA") and b.picked_on >= (a.exit_date or a.picked_on)
