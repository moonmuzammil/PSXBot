from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from psx_agent.core.clock import PKT
from psx_agent.ingestion.sources import enable_source
from psx_agent.ingestion.stockify.importer import ingest_message
from psx_agent.research import indicators as ind
from psx_agent.research.fundamentals import view_as_of
from psx_agent.research.llm import DeterministicSummarizer, OllamaSummarizer
from psx_agent.research.pit import PointInTime
from psx_agent.strategies.engine import run_research


def test_indicators_match_hand_calculation():
    s = pd.Series([1.0, 2, 3, 4, 5])
    assert ind.sma(s, 3).tolist()[2:] == [2.0, 3.0, 4.0]
    e = ind.ema(s, 3)  # alpha = 0.5, seeded with first value
    assert e.iloc[-1] == pytest.approx(4.0625)
    up = pd.Series([float(x) for x in range(1, 30)])
    assert ind.rsi(up, 14).iloc[-1] == 100.0
    h, lo, c = pd.Series([10.0] * 20), pd.Series([8.0] * 20), pd.Series([9.0] * 20)
    assert ind.atr(h, lo, c, 14).iloc[-1] == pytest.approx(2.0)
    v = pd.Series([100.0] * 20 + [300.0])
    assert ind.relative_volume(v, 20).iloc[-1] == pytest.approx(3.0)
    hi = pd.Series([1.0, 5, 2, 3])
    assert ind.prior_high(hi, 2).iloc[-1] == 5  # excludes today


def test_no_lookahead(demo_app):
    db = demo_app.db
    dates = [r[0] for r in db.all("SELECT DISTINCT session_date FROM market_bars ORDER BY session_date")]
    as_of = date.fromisoformat(dates[200])
    before = PointInTime(db, as_of).features("FX_CEMA").copy()
    # a later bar exists and must not be visible
    assert before["session_date"].max() == dates[200]
    db.execute("UPDATE market_bars SET close = close * 2, high = high * 2 WHERE symbol='FX_CEMA' AND session_date > ?", (dates[200],))
    after = PointInTime(db, as_of).features("FX_CEMA")
    pd.testing.assert_frame_equal(before, after)


def test_research_is_deterministic_and_journaled(demo_app):
    db = demo_app.db
    as_of = date.fromisoformat(db.scalar("SELECT MAX(session_date) FROM market_bars"))
    a = run_research(demo_app, as_of, persist=False)
    b = run_research(demo_app, as_of, persist=False)
    key = lambda r: [(p.symbol, p.strategy.id, p.action, p.entry_low, p.stop, p.target, tuple(p.reason_codes)) for p in r.proposals]  # noqa: E731
    assert key(a) == key(b)
    run_research(demo_app, as_of)
    n = db.scalar("SELECT COUNT(*) FROM decisions")
    assert n == len(a.proposals) + 1  # plus one cash-baseline record
    assert db.scalar("SELECT COUNT(*) FROM decisions WHERE strategy_id='no-trade-baseline'") == 1
    for d in db.all("SELECT * FROM decisions WHERE action='BUY_CANDIDATE'"):
        assert d["stop"] < d["entry_low"] <= d["entry_high"] < d["target"]
        assert d["shariah_status"] == "COMPLIANT"
        assert d["guard_result"] == "NOT_CHECKED"


def test_universe_excludes_non_compliant_and_unknown(demo_app):
    as_of = date.fromisoformat(demo_app.db.scalar("SELECT MAX(session_date) FROM market_bars"))
    run = run_research(demo_app, as_of, persist=False)
    ex = {m.symbol: m.reasons for m in run.universe if not m.eligible}
    assert "SHARIAH_NON_COMPLIANT" in ex["FX_BANKB"]
    assert "SHARIAH_UNKNOWN" in ex["FX_PHARMA"]
    assert all(p.symbol not in ("FX_BANKB", "FX_PHARMA") for p in run.proposals)


def test_fundamentals_point_in_time(demo_app):
    v_early = view_as_of(demo_app.db, "FX_CEMA", date(2023, 5, 1))  # before first publication
    assert v_early.score is None and "eps_growth_yoy" in v_early.missing
    v_late = view_as_of(demo_app.db, "FX_CEMA", date(2026, 7, 1), 100.0)
    assert v_late.score is not None
    assert all(f[2] <= "2026-07-01" for f in v_late.facts.values())


def test_stockify_call_evaluated_independently(demo_app):
    db = demo_app.db
    enable_source(db, "stockify_group", "own membership")
    as_of = date.fromisoformat(db.scalar("SELECT MAX(session_date) FROM market_bars"))
    close = db.scalar("SELECT close FROM market_bars WHERE symbol='FX_TECHA' AND session_date=?", (as_of.isoformat(),)) / 100
    t = datetime(as_of.year, as_of.month, as_of.day, 9, tzinfo=PKT) - timedelta(days=1)
    ingest_message(demo_app, f"Buy FX_TECHA at {close * 0.8:.2f}-{close * 0.82:.2f} TP {close * 1.2:.2f} SL {close * 0.7:.2f}", "GROUP", t)
    ingest_message(demo_app, "Buy FX_BANKB at 10 TP 12 SL 9", "GROUP", t)
    run = run_research(demo_app, as_of, persist=False)
    sp = {p.symbol: p for p in run.proposals if p.strategy.id == "stockify-eval"}
    assert sp["FX_TECHA"].action == "NO_TRADE" and "ENTRY_MISSED" in sp["FX_TECHA"].reason_codes
    assert "SHARIAH_NON_COMPLIANT" in sp["FX_BANKB"].reason_codes


def test_llm_fallback_and_loopback_only():
    s = OllamaSummarizer("http://127.0.0.1:9", "none", timeout=0.2)
    out = s.summarize({"symbol": "X", "action": "NO_TRADE", "strategy": "s", "thesis": "t"})
    assert out == DeterministicSummarizer().summarize({"symbol": "X", "action": "NO_TRADE", "strategy": "s", "thesis": "t"})
    with pytest.raises(ValueError):
        OllamaSummarizer("https://api.example.com", "m")


_ = UTC
