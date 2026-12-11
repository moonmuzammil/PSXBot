"""Local dashboard (spec §12). Run with `psx-agent ui` (binds to 127.0.0.1 only).

Reads the local database. The few actions it offers are safe ones: kill switch, clearing a halt with a note,
confirming or cancelling a Stockify call, rejecting/approving experiments (approval only after validation), and
running a backtest. It cannot place live orders; there is no live adapter in this build.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from psx_agent.core.context import App
from psx_agent.core.money import fmt

PAGES = ["Overview", "Stockify inbox", "Opportunities", "Portfolio & orders", "Backtests", "Memory & journal",
         "Learning lab", "Reports", "Settings", "Safety"]


@st.cache_resource
def get_app(home: str) -> App:
    return App.open(Path(home) if home else None)


def df(rows) -> pd.DataFrame:
    return pd.DataFrame([dict(r) for r in rows])


def money_cols(frame: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for c in cols:
        if c in frame:
            frame[c] = frame[c].map(lambda v: fmt(int(v)) if pd.notna(v) else "—")
    return frame


def banner(app: App) -> None:
    db = app.db
    synthetic = db.scalar("SELECT COUNT(*) FROM instruments WHERE is_synthetic=1")
    st.error("**PAPER / RESEARCH ONLY** — live trading is not available in this build. "
             f"Mode: {app.settings.mode}. Fees: {'verified' if app.settings.fees.verified else 'UNVERIFIED placeholder'}.")
    if synthetic:
        st.warning(f"{synthetic} synthetic demo instruments (FX_*) are loaded. Their prices are not market data.")
    halts = db.all("SELECT kind, reason FROM halt_events WHERE active=1")
    if halts:
        st.error("⛔ Active halts: " + "; ".join(f"{h['kind']} ({h['reason']})" for h in halts))


def latest(app: App) -> date | None:
    d = app.db.scalar("SELECT MAX(session_date) FROM market_bars")
    return date.fromisoformat(d) if d else None


def page_overview(app: App) -> None:
    from psx_agent.portfolio.ledger import mark, portfolio_id
    from psx_agent.scheduler.jobs import status

    db, d = app.db, latest(app)
    c1, c2, c3, c4 = st.columns(4)
    pid = portfolio_id(db, "PAPER")
    if pid and d:
        s = mark(db, pid, d)
        c1.metric("Paper equity", fmt(s.equity))
        c2.metric("Available cash", fmt(s.available_cash))
        c3.metric("Unrealized P&L", fmt(s.unrealized_pnl, True))
    c4.metric("Latest prices", d.isoformat() if d else "none")
    sch = status(app)
    st.caption(f"Scheduler heartbeat: {sch['last_heartbeat'] or 'never'} · last end-of-day: {sch['last_eod'] or 'never'}")
    if pid:
        eq = df(db.all("SELECT session_date, equity/100.0 AS equity FROM equity_snapshots WHERE portfolio_id=? ORDER BY session_date", (pid,)))
        if not eq.empty:
            st.line_chart(eq.set_index("session_date"))
    inc = df(db.all("SELECT severity, kind, detail, at FROM incidents WHERE resolved_at IS NULL ORDER BY at DESC"))
    if not inc.empty:
        st.subheader("Open incidents")
        st.dataframe(inc, hide_index=True)


def page_inbox(app: App) -> None:
    from psx_agent.ingestion.stockify.lifecycle import cancel, confirm
    from psx_agent.ingestion.stockify.policy import trade_eligibility

    db = app.db
    sig = df(db.all("SELECT s.signal_id, s.symbol, s.side, s.state, s.confirmed, s.published_at, r.entry_low, r.entry_high, r.stop,"
                    " r.targets_json FROM signals s JOIN signal_revisions r ON r.signal_id=s.signal_id AND r.rev_no=s.current_rev"
                    " ORDER BY s.published_at DESC LIMIT 200"))
    if sig.empty:
        st.info("No Stockify calls yet. Paste messages with `psx-agent stockify paste` or drop an export in inbox/stockify.")
    else:
        sig["use"] = [", ".join(trade_eligibility(db, s).reasons) or "tradeable" for s in sig["signal_id"]]
        st.dataframe(money_cols(sig, ["entry_low", "entry_high", "stop"]), hide_index=True)
        sid = st.selectbox("Call", sig["signal_id"])
        a, b = st.columns(2)
        if a.button("Confirm levels as parsed"):
            confirm(db, sid)
            st.success("Confirmed")
        reason = b.text_input("Cancel reason")
        if b.button("Cancel call") and reason:
            cancel(db, sid, reason)
            st.success("Cancelled")
    st.subheader("Messages that did not become a call")
    st.dataframe(df(db.all("SELECT m.posted_at, m.classified_as, substr(m.raw_text,1,140) AS text FROM stockify_messages m"
                           " WHERE NOT EXISTS (SELECT 1 FROM signal_revisions r WHERE r.msg_id=m.msg_id)"
                           " ORDER BY m.posted_at DESC LIMIT 50")), hide_index=True)


def page_opps(app: App) -> None:
    db = app.db
    d = st.text_input("Date", (latest(app) or date.today()).isoformat())
    rows = df(db.all("SELECT symbol, strategy_id, action, guard_result, entry_low, entry_high, stop, target, score, thesis,"
                     " reason_codes_json AS reasons, shariah_status FROM decisions WHERE as_of_date=? AND namespace NOT LIKE 'BT:%'"
                     " ORDER BY action, score DESC", (d,)))
    if rows.empty:
        st.info("No research decisions on that date. Run `psx-agent research`.")
        return
    st.dataframe(money_cols(rows[rows.action == "BUY_CANDIDATE"].copy(), ["entry_low", "entry_high", "stop", "target"]), hide_index=True)
    with st.expander(f"No-trade decisions ({(rows.action == 'NO_TRADE').sum()})"):
        st.dataframe(rows[rows.action == "NO_TRADE"][["symbol", "strategy_id", "reasons"]], hide_index=True)


def page_portfolio(app: App) -> None:
    from psx_agent.portfolio.ledger import portfolio_id, positions

    db, d = app.db, latest(app)
    ns = st.radio("Portfolio", ["PAPER", "MANUAL"], horizontal=True)
    pid = portfolio_id(db, ns)
    if not pid or not d:
        st.info("No portfolio yet.")
        return
    pos = [{"symbol": s, "qty": p.qty, "settled": p.settled_qty, "avg_cost": fmt(p.avg_cost), "realized": fmt(p.realized, True)}
           for s, p in positions(db, pid, d).items() if p.qty]
    st.subheader("Positions")
    st.dataframe(pd.DataFrame(pos), hide_index=True)
    st.subheader("Orders")
    st.dataframe(money_cols(df(db.all("SELECT created_session, symbol, side, qty, filled_qty, limit_price, state, valid_until FROM orders"
                                      " WHERE portfolio_id=? ORDER BY created_at DESC LIMIT 100", (pid,))), ["limit_price"]), hide_index=True)
    st.subheader("Fills")
    st.dataframe(money_cols(df(db.all("SELECT session_date, symbol, side, qty, price, fees, source FROM fills WHERE portfolio_id=?"
                                      " ORDER BY session_date DESC LIMIT 100", (pid,))), ["price", "fees"]), hide_index=True)


def page_backtests(app: App) -> None:
    from psx_agent.backtest.engine import BacktestConfig, run_backtest

    db = app.db
    runs = df(db.all("SELECT run_id, label, split, created_at, json_extract(result_json,'$.metrics.net_return') AS net_return,"
                     " json_extract(result_json,'$.metrics.max_drawdown') AS max_dd,"
                     " json_extract(result_json,'$.benchmarks.buy_hold_index.net_return') AS index_return, result_hash"
                     " FROM backtest_runs ORDER BY created_at DESC LIMIT 50"))
    st.dataframe(runs, hide_index=True)
    d = latest(app)
    if d:
        with st.form("bt"):
            first = db.scalar("SELECT MIN(session_date) FROM market_bars")
            s = st.text_input("Start", first)
            e = st.text_input("End", d.isoformat())
            f = st.selectbox("Cost multiplier", ["1", "1.5", "2"])
            if st.form_submit_button("Run backtest"):
                r = run_backtest(app, BacktestConfig("dashboard", date.fromisoformat(s), date.fromisoformat(e), fee_factor=f))
                st.success(r.summary())
    if not runs.empty:
        rid = st.selectbox("Equity curve", runs["run_id"])
        res = json.loads(db.scalar("SELECT result_json FROM backtest_runs WHERE run_id=?", (rid,)))
        curve = pd.DataFrame(res["equity_curve"], columns=["session_date", "equity"]).set_index("session_date")
        st.line_chart(curve / 100)


def page_memory(app: App) -> None:
    from psx_agent.memory.search import search

    q = st.text_input("Search research, decisions, lessons and messages")
    if q:
        st.dataframe(pd.DataFrame(search(app.db, q)), hide_index=True)
    st.subheader("Recent decisions")
    st.dataframe(df(app.db.all("SELECT as_of_date, symbol, strategy_id, action, guard_result, thesis FROM decisions"
                               " WHERE namespace NOT LIKE 'BT:%' ORDER BY created_at DESC LIMIT 100")), hide_index=True)


def page_learning(app: App) -> None:
    from psx_agent.learning.metrics import outcome_stats
    from psx_agent.learning.proposals import decide_experiment

    db = app.db
    st.subheader("Outcomes by strategy (simulated, net of costs)")
    st.dataframe(pd.DataFrame([s.to_dict() for s in outcome_stats(db)]), hide_index=True)
    st.caption("Groups with fewer than 30 resolved outcomes are small samples, not evidence.")
    st.subheader("Lessons")
    st.dataframe(df(db.all("SELECT category, title, body, sample_size FROM lessons ORDER BY updated_at DESC")), hide_index=True)
    st.subheader("Experiments")
    exps = df(db.all("SELECT exp_id, strategy_id, status, rationale, expected_tradeoffs, proposed_params_json FROM experiments"
                     " ORDER BY created_at DESC"))
    st.dataframe(exps, hide_index=True)
    if not exps.empty:
        eid = st.selectbox("Experiment", exps["exp_id"])
        a, b = st.columns(2)
        if a.button("Approve for paper testing"):
            try:
                decide_experiment(app, eid, "APPROVED_PAPER", "owner (dashboard)")
                st.success("Approved for paper testing")
            except PermissionError as e:
                st.error(str(e))
        if b.button("Reject"):
            decide_experiment(app, eid, "REJECTED", "owner (dashboard)")
            st.success("Rejected")


def page_reports(app: App) -> None:
    rows = app.db.all("SELECT kind, period, path FROM report_runs ORDER BY created_at DESC LIMIT 30")
    if not rows:
        st.info("No reports yet. Run `psx-agent report daily`.")
        return
    choice = st.selectbox("Report", [f"{r['kind']} {r['period']}" for r in rows])
    path = Path(next(r["path"] for r in rows if f"{r['kind']} {r['period']}" == choice))
    if path.exists():
        st.markdown(path.read_text())


def page_settings(app: App) -> None:
    from dataclasses import asdict

    st.subheader("Risk policy (read-only here; edit risk_policy.toml in the data folder)")
    st.json(asdict(app.settings.risk))
    st.subheader("Fee schedule")
    st.json({k: str(v) for k, v in asdict(app.settings.fees).items()})
    st.subheader("Data sources")
    st.dataframe(df(app.db.all("SELECT source_id, kind, enabled, entitlement_note FROM sources")), hide_index=True)


def page_safety(app: App) -> None:
    from psx_agent.risk.halts import clear_halt, kill_switch

    db = app.db
    st.write("The kill switch blocks every new order immediately. Clearing it needs a note.")
    reason = st.text_input("Reason for kill switch", "owner stop")
    if st.button("ACTIVATE KILL SWITCH", type="primary"):
        kill_switch(db, reason)
        st.error("Kill switch active")
    halts = df(db.all("SELECT halt_id, kind, reason, at FROM halt_events WHERE active=1"))
    st.dataframe(halts, hide_index=True)
    if not halts.empty:
        hid = st.selectbox("Halt to clear", halts["halt_id"])
        note = st.text_input("Why is it safe to resume?")
        if st.button("Clear halt") and note.strip():
            clear_halt(db, hid, "owner (dashboard)", note)
            st.success("Cleared")
    st.subheader("Guard rejections (latest)")
    st.dataframe(df(db.all("SELECT session_date, action, result, reason_codes_json FROM guard_events ORDER BY id DESC LIMIT 50")),
                 hide_index=True)


def main() -> None:
    st.set_page_config(page_title="PSX Agent (paper)", layout="wide")
    app = get_app(os.environ.get("PSX_AGENT_HOME", ""))
    banner(app)
    page = st.sidebar.radio("Screen", PAGES)
    st.title(page)
    {"Overview": page_overview, "Stockify inbox": page_inbox, "Opportunities": page_opps, "Portfolio & orders": page_portfolio,
     "Backtests": page_backtests, "Memory & journal": page_memory, "Learning lab": page_learning, "Reports": page_reports,
     "Settings": page_settings, "Safety": page_safety}[page](app)


main()
