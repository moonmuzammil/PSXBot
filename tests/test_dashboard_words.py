"""Plain-language dashboard wording."""

import ast
import re
from datetime import date
from pathlib import Path

import pytest

from psx_agent.ui.words import REASONS, missed_weekdays, nice_date, plain_reasons, shares

SRC = Path(__file__).parents[1] / "src" / "psx_agent"


def test_every_guard_and_strategy_code_has_a_sentence():
    guard = set(re.findall(r'add\("[a-z_]+", .*?"([A-Z][A-Z_]+)"', (SRC / "risk" / "guard.py").read_text()))
    rules = set(re.findall(r'"([A-Z]+(?:_[A-Z0-9]+)+)"', (SRC / "strategies" / "rules.py").read_text())) - {"BUY_CANDIDATE", "NO_TRADE"}
    guard -= {"COMPLIANT"}  # a status, not a reason
    assert guard and rules
    assert not {c for c in guard | rules if not c.endswith("_UNVERIFIED")} - REASONS.keys()


def test_reasons_are_readable_and_never_hidden():
    assert plain_reasons('["OPEN_RISK_LIMIT", "WARN:FEES_UNVERIFIED"]') == REASONS["OPEN_RISK_LIMIT"]
    assert plain_reasons(["SOMETHING_NEW"]) == "Something new"
    assert plain_reasons("[]") == plain_reasons(None) == ""


def test_dates_and_counts():
    assert nice_date("2026-12-18", True) == "Fri 18 Dec 2026"
    assert (shares(1), shares(13)) == ("1 share", "13 shares")
    assert missed_weekdays(date(2026, 12, 18), date(2026, 12, 21)) == 0  # weekend only
    assert missed_weekdays(date(2026, 12, 18), date(2026, 12, 23)) == 2


def test_finished_trades_match_the_ledger(demo_app):
    pytest.importorskip("streamlit")
    from psx_agent.execution.runner import run_session
    from psx_agent.portfolio.ledger import portfolio_id, positions

    db = demo_app.db
    days = [date.fromisoformat(r["session_date"]) for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY 1")]
    for d in days[-45:]:
        run_session(demo_app, d)
    pid = portfolio_id(db, "PAPER")
    fills = db.all("SELECT * FROM fills WHERE portfolio_id=? ORDER BY session_date, at", (pid,))
    trades = _load("finished_trades")(fills)
    assert trades and len(trades) == sum(f["side"] == "SELL" for f in fills)
    assert sum(t["result"] for t in trades) == sum(p.realized for p in positions(db, pid, days[-1]).values())


def _load(name):
    """app.py runs the whole dashboard on import, so take just the one function from it."""
    tree = ast.parse((SRC / "ui" / "app.py").read_text())
    ns = {}
    exec(compile(ast.Module([n for n in tree.body if getattr(n, "name", "") == name], []), "app.py", "exec"), ns)
    return ns[name]
