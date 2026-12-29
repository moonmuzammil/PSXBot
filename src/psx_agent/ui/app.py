"""Local dashboard (spec §12). Run with `psx-agent ui` (binds to 127.0.0.1 only).

Reads the local database. The few actions it offers are safe ones: kill switch, clearing a halt with a note,
confirming or cancelling a Stockify call, rejecting/approving experiments (approval only after validation), and
running a backtest. It cannot place live orders; there is no live adapter in this build.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import altair as alt
import pandas as pd
import streamlit as st

from psx_agent.core.context import App
from psx_agent.core.money import fmt, pct_of
from psx_agent.ui.prices_now import MAX_SYMBOLS, SCRIPT, PriceBoard, PriceNow, open_client
from psx_agent.ui.words import (
    HALTS,
    STAGE_DOTS,
    STAGES,
    STRATEGIES,
    count,
    missed_weekdays,
    nice_date,
    plain_code,
    plain_reasons,
    shares,
)

MAIN_PAGES = ["Home", "Prices now", "Stock picks", "My trades", "Safety", "Help"]
ADVANCED_PAGES = ["Stockify calls", "Backtests", "Decision history", "Learning", "Reports", "Settings"]
ICONS = {"Home": "home", "Prices now": "monitoring", "Stock picks": "search", "My trades": "account_balance_wallet", "Safety": "shield", "Help": "help",
         "Stockify calls": "chat", "Backtests": "history", "Decision history": "menu_book", "Learning": "school",
         "Reports": "description", "Settings": "settings"}
REFRESH_SECONDS = 15
WAITING_NOTE = ("The bot checks these when the next day's prices are loaded. An order fills only if the price reaches the level shown."
                " A sudden price fall can lose more than the estimate.")

# Lets big numbers wrap and shrink instead of being cut off as "PKR 1...".
CSS = """<style>
[data-testid="stMetricValue"], [data-testid="stMetricValue"] * {font-size: 1.45rem; white-space: normal; overflow: visible;}
.block-container {padding-top: 4rem; max-width: 1080px;}
[data-testid="stSidebar"] [role="radiogroup"] label {padding: .3rem 0;}
</style>"""


def get_app(home: str) -> App:
    """One App per browser tab. A shared SQLite connection breaks when two tabs refresh at the same moment."""
    key = f"app:{home}"
    if key not in st.session_state:
        st.session_state[key] = App.open(Path(home) if home else None)
    return st.session_state[key]


@st.cache_resource
def get_board(home: str) -> PriceBoard:
    token = Path(home) / "stockintel.token"
    return PriceBoard(lambda: open_client(token))


def price_board(app: App) -> PriceBoard | None:
    """None unless the owner enabled the StockIntel source and its token file is in the data folder."""
    home = Path(app.settings.home)
    enabled = app.db.scalar("SELECT enabled FROM sources WHERE source_id='stockintel_api'")
    if not enabled or not SCRIPT.exists() or not (home / "stockintel.token").exists():
        return None
    return get_board(str(home))


def market_open(app: App) -> bool:
    from psx_agent.market.calendar import SessionStatus, active_calendar

    cal = active_calendar(app.db, date.today())
    return cal is not None and cal.status_at(datetime.now(UTC)) == SessionStatus.OPEN


def price_age(p: PriceNow) -> str:
    if p.day != date.today():
        return f"closing price, {nice_date(p.day)}"
    return f"checked at {p.checked_at:%H:%M}"


def change_text(p: PriceNow) -> str | None:
    if not p.change:
        return None if p.change is None else "no change"
    return f"{fmt(p.change, True)} ({p.change / p.prev_close:+.1%})"


def price_problem(app: App, board: PriceBoard, where: str) -> None:
    if not board.problem:
        return
    if board.problem == "code":
        st.warning("StockIntel wants its weekly code before it shares prices. Run this in Terminal, type the emailed code there, then press Try again.")
        st.code(f"'{sys.executable}' '{SCRIPT}' HUBC --token '{Path(app.settings.home) / 'stockintel.token'}'", language="bash")
    else:
        st.warning(f"Could not get current prices: {board.problem}. The dashboard tries again in a few minutes.")
    if st.button("Try again", key=f"retry-{where}"):
        board.retry()
        st.rerun()


def df(rows) -> pd.DataFrame:
    return pd.DataFrame([dict(r) for r in rows])


def money_cols(frame: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for c in cols:
        if c in frame:
            frame[c] = frame[c].map(lambda v: fmt(int(v)) if pd.notna(v) else "—")
    return frame


def latest(app: App) -> date | None:
    d = app.db.scalar("SELECT MAX(session_date) FROM market_bars")
    return date.fromisoformat(d) if d else None


def stock_name(app: App, symbol: str) -> str:
    name = app.db.scalar("SELECT name FROM instruments WHERE symbol=?", (symbol,))
    return name if name and name not in ("-", symbol) else symbol


def banner(app: App) -> None:
    db = app.db
    st.info("**Practice mode.** No real money is used, and this bot cannot place real orders.", icon=":material/science:")
    synthetic = db.scalar("SELECT COUNT(*) FROM instruments WHERE is_synthetic=1")
    if synthetic:
        st.warning(f"This is the demo: {count(synthetic, 'made-up stock')} (names starting FX_) with made-up prices.")
    halts = db.all("SELECT kind, reason FROM halt_events WHERE active=1")
    if halts:
        why = "; ".join(HALTS.get(h["kind"], plain_code(h["kind"])) for h in halts)
        st.error(f"**New buying is stopped.** {why}. Open **Safety** to see details or start again.", icon=":material/block:")


def freshness(app: App, d: date | None) -> None:
    from psx_agent.scheduler.jobs import status

    if not d:
        st.warning("No prices are loaded yet, so the bot has nothing to work with.")
        return
    missed = missed_weekdays(d, date.today())
    line = f"The bot's prices are up to **{nice_date(d, True)}**. The bot decides on end-of-day prices, so these change once a day, after the market closes."
    if missed:
        st.warning(f"{line} About {count(missed, 'trading day')} may be missing (market holidays count too).")
    else:
        st.caption(line)
    sch = status(app)
    if not sch["last_heartbeat"]:
        st.caption("Automatic daily updates are not running on this Mac, so new prices have to be loaded by hand.")
    elif sch["last_eod"]:
        st.caption(f"Last automatic daily update: {nice_date(sch['last_eod'])}.")
    if sch["failed"]:
        st.warning(f"{count(len(sch['failed']), 'automatic job')} failed recently. Ask Claude to check the bot.")


def waiting_orders(app: App, pid: str) -> list[dict]:
    from psx_agent.portfolio.ledger import OPEN_ORDER_STATES

    return [dict(r) for r in app.db.all(
        "SELECT o.*, d.sizing_json FROM orders o LEFT JOIN decisions d ON d.decision_id=o.decision_id"
        f" WHERE o.portfolio_id=? AND o.state IN {OPEN_ORDER_STATES} ORDER BY o.created_at", (pid,))]


def outcome_amounts(o: dict) -> tuple[int, int, bool] | None:
    """(loss at the safety exit, gain at the target, fees included) for a waiting buy order."""
    plan = json.loads(o["plan_json"] or "{}")
    if not plan.get("stop") or not plan.get("target"):
        return None
    detail = json.loads(o["sizing_json"] or "{}").get("detail", {})
    if detail.get("qty") == o["qty"] and "net_loss_at_stop" in detail and "net_profit_at_target" in detail:
        return detail["net_loss_at_stop"], detail["net_profit_at_target"], True
    return o["qty"] * (o["limit_price"] - plan["stop"]), o["qty"] * (plan["target"] - o["limit_price"]), False


def card_title(app: App, symbol: str, stage: str, label: str) -> None:
    _, color, icon, _ = STAGES[stage]
    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(label, icon=icon, color=color)
        st.markdown(f"**{stock_name(app, symbol)}** ({symbol})")


def price_line(app: App, symbol: str, limit: int | None = None) -> None:
    from psx_agent.intraday.watcher import shared_prices

    shared = shared_prices(app)
    if shared is not None:
        bar = shared["prices"].get(symbol)
        p = watcher_price(symbol, bar, shared["at"]) if bar else None
    else:
        board = price_board(app)
        p = board.get(symbol) if board else None
    if not p:
        return
    line = f":material/monitoring: **Price now:** {fmt(p.price)}, {price_age(p)}"
    if limit is not None:
        gap = p.price - limit
        line += f". {fmt(gap)} above the buying price" if gap > 0 else ". At or below the buying price (tonight's check decides whether it fills)"
    st.markdown(line + ".")


def order_card(app: App, o: dict) -> None:
    plan = json.loads(o["plan_json"] or "{}")
    with st.container(border=True):
        left = o["qty"] - o["filled_qty"]
        card_title(app, o["symbol"], "waiting", "Waiting to buy" if o["side"] == "BUY" else "Waiting to sell")
        if o["filled_qty"]:
            st.write(f"Partly done: {o['filled_qty']:,} of {shares(o['qty'])} so far.")
        if o["side"] == "SELL":
            st.write(f"Not sold yet. The bot will try to sell {shares(left)} on the next trading day.")
            price_line(app, o["symbol"])
            return
        st.write(f"Not bought yet. The order is for **{shares(left)}** at **{fmt(o['limit_price'])} or less** each, about {fmt(left * o['limit_price'])} in total.")
        price_line(app, o["symbol"], o["limit_price"])
        amounts = outcome_amounts(o)
        if amounts:
            loss, gain, fees_in = amounts
            a, b = st.columns(2)
            a.markdown(f":material/trending_down: **Safety exit:** {fmt(plan['stop'])}  \nLoses about {fmt(loss)}")
            b.markdown(f":material/trending_up: **Target:** {fmt(plan['target'])}  \nGains about {fmt(gain)}")
            st.caption(f"Estimates {'after' if fees_in else 'before'} fees. Cancelled if not filled by {nice_date(o['valid_until'])}.")


def holding_card(app: App, pid: str, p, d: date) -> None:
    from psx_agent.portfolio.ledger import last_close

    px, px_date = last_close(app.db, p.symbol, d)
    plan = app.db.one("SELECT stop, target, exit_by FROM position_plans WHERE portfolio_id=? AND symbol=?", (pid, p.symbol))
    with st.container(border=True):
        card_title(app, p.symbol, "holding", "Bought, you hold it")
        a, b, c = st.columns(3)
        a.metric("You hold", shares(p.qty))
        b.metric("Average cost, with fees", fmt(p.avg_cost))
        if px is None:
            c.metric("Latest price", "not available")
        else:
            c.metric("Latest price", fmt(px), f"{fmt(p.qty * px - p.cost, True)} in total")
            if px_date != d.isoformat():
                st.caption(f"This price is from {nice_date(px_date)}, not the latest day.")
        price_line(app, p.symbol)
        if plan:
            line = f"The bot sells if the price falls to {fmt(plan['stop'])} or rises to {fmt(plan['target'])}"
            st.caption(line + (f", or by {nice_date(plan['exit_by'])}." if plan["exit_by"] else "."))


def headline(held: int, waiting: list[dict]) -> str:
    buys = sum(o["side"] == "BUY" for o in waiting)
    sells = len(waiting) - buys
    parts = [f"You hold {count(held, 'stock')} in the practice account." if held else "You don't hold any shares yet."]
    if buys:
        parts.append(f"The bot has {count(buys, 'practice buy order')} waiting.")
    if sells:
        parts.append(f"The bot has {count(sells, 'practice sell order')} waiting.")
    if not waiting:
        parts.append("No orders are waiting.")
    return " ".join(parts)


def page_home(app: App) -> None:
    from psx_agent.portfolio.ledger import mark, portfolio_id, positions

    db, d = app.db, latest(app)
    pid = portfolio_id(db, "PAPER")
    if not pid or not d:
        st.write("The practice account has not started yet. It starts with the first practice session.")
        freshness(app, d)
        return
    s = mark(db, pid, d)
    held = {k: p for k, p in positions(db, pid, d).items() if p.qty}
    waiting = waiting_orders(app, pid)
    st.subheader(headline(len(held), waiting))

    deposits = db.scalar("SELECT COALESCE(SUM(amount),0) FROM cash_ledger WHERE portfolio_id=? AND kind IN ('DEPOSIT','WITHDRAWAL')"
                         " AND session_date <= ?", (pid, d.isoformat()))
    a, b, c, e = st.columns(4)
    a.metric("Account value", fmt(s.equity), help="Practice cash plus the value of any practice shares, at the latest prices.")
    b.metric("Profit or loss so far", fmt(s.equity - deposits, True), help="Account value now, compared with the practice money put in. Fees are included.")
    c.metric("Cash free to use", fmt(s.available_cash), help="Cash not already set aside for waiting orders or still being settled.")
    e.metric("Set aside for orders", fmt(s.reserved_cash), help="Cash held back in case the waiting orders are filled.")
    freshness(app, d)
    from psx_agent.intraday.watcher import shared_prices

    board = None if shared_prices(app) is not None else price_board(app)  # never a second session while the watcher runs
    if board and (waiting or held):
        board.request([o["symbol"] for o in waiting] + list(held), market_open(app))
        price_problem(app, board, "home")

    if waiting:
        st.subheader(f"Waiting, not bought or sold yet ({len(waiting)})")
        st.caption(WAITING_NOTE)
        for o in waiting:
            order_card(app, o)
    if held:
        st.subheader(f"Bought, you hold these ({len(held)})")
        for p in held.values():
            holding_card(app, pid, p, d)

    st.subheader("Account value over time")
    eq = df(db.all("SELECT session_date, equity FROM equity_snapshots WHERE portfolio_id=? ORDER BY session_date", (pid,)))
    if len(eq) < 5:
        st.caption(f"The chart appears after 5 practice days. So far: {len(eq)}.")
    else:
        eq["Date"], eq["Account value (PKR)"] = pd.to_datetime(eq["session_date"]), eq["equity"] / 100
        st.altair_chart(alt.Chart(eq).mark_line().encode(
            x=alt.X("Date:T", title=None), y=alt.Y("Account value (PKR):Q", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("Date:T"), alt.Tooltip("Account value (PKR):Q", format=",.2f")]).properties(height=260))
        st.caption("The left-hand scale does not start at zero, so small moves look bigger than they are.")
    inc = db.all("SELECT severity, kind, detail, at FROM incidents WHERE resolved_at IS NULL ORDER BY at DESC")
    if inc:
        st.subheader("Problems to look at")
        for i in inc:
            st.warning(f"{plain_code(i['kind'])}: {i['detail']} ({nice_date(i['at'])})")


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


def watch_panel(app: App) -> None:
    """What the watcher is doing during market hours, and the practice fills it made today."""
    from psx_agent.intraday.watcher import STATUS_KEY, watch_settings

    ws, s = watch_settings(app), app.db.get_state(STATUS_KEY)
    with st.container(border=True):
        st.markdown("**Watching during market hours**")
        if not ws.enabled:
            st.caption("Off. When it's on, the bot checks prices for up to 10 of your stocks about every 2 minutes while the"
                       " market is open, and makes practice buys and sells as soon as a price reaches its level. It stays off"
                       " until StockIntel confirms this kind of frequent fetching is allowed on your plan.")
            return
        if not s:
            st.caption("On, but it hasn't checked yet. Start it with scripts/watch_start.sh.")
            return
        when = datetime.fromisoformat(s["at"])
        if s.get("problem") == "code":
            st.warning("Stopped: StockIntel wants the weekly emailed code. Enter it in Terminal, then start the watcher again.")
        elif s.get("problem"):
            st.caption(f"Last check at {when:%H:%M} had a problem: {s['problem']}. It tries again next round.")
        elif not s["market_open"]:
            st.caption(f"The market is closed, so it's waiting. Last check at {when:%H:%M} on {when:%a %d %b}.")
        else:
            st.caption(f"Last check at {when:%H:%M}. Watching: {', '.join(s['watched']) or 'nothing'}.")
        if s.get("left_out"):
            st.caption(f"Not watched because of the plan's limits: {', '.join(s['left_out'])}. The evening run still checks them.")
        today = datetime.now(UTC).astimezone(ZoneInfo("Asia/Karachi")).date().isoformat()
        rows = [r for r in app.db.all("SELECT symbol, side, qty, price, fee_detail_json FROM fills WHERE session_date=?"
                                      " ORDER BY at", (today,)) if json.loads(r["fee_detail_json"] or "{}").get("intraday")]
        for r in rows:
            at = datetime.fromisoformat(json.loads(r["fee_detail_json"])["seen_at"])
            verb = "Bought" if r["side"] == "BUY" else "Sold"
            st.write(f"{'🟢' if r['side'] == 'BUY' else '🔵'} {verb} {shares(r['qty'])} of {stock_name(app, r['symbol'])}"
                     f" at {fmt(r['price'])} (practice), seen at {at:%H:%M}.")


def page_prices(app: App) -> None:
    from psx_agent.portfolio.ledger import portfolio_id, positions

    db, d = app.db, latest(app)
    watch_panel(app)
    board = price_board(app)
    if not board:
        st.write("Current prices are not set up. They need a StockIntel token in the bot's data folder, and the StockIntel source switched on.")
        return
    is_open = market_open(app)
    st.caption(("The market is **open**. Prices refresh about every 2 minutes while this page is open." if is_open else
                "The market is **closed**, so these are the last traded prices.")
               + " They are for you to look at: the bot still decides on final end-of-day prices.")
    pid = portfolio_id(db, "PAPER")
    mine = [o["symbol"] for o in waiting_orders(app, pid)] if pid else []
    if pid and d:
        mine += [s for s, p in positions(db, pid, d).items() if p.qty]
    names = {r["symbol"]: f"{r['name']} ({r['symbol']})" if r["name"] not in (None, "", "-") else r["symbol"]
             for r in db.all("SELECT symbol, name FROM instruments WHERE kind='EQUITY' AND is_synthetic=0 ORDER BY name")}
    chosen = st.multiselect("Stocks to show", list(names), default=[s for s in dict.fromkeys(mine) if s in names][:MAX_SYMBOLS],
                            format_func=names.get, max_selections=MAX_SYMBOLS, key="price_symbols",
                            placeholder="Type a company name or code", help=f"Up to {MAX_SYMBOLS} at a time.")
    if not chosen:
        st.write("Choose a stock above to see its price.")
        return
    prices_table(app, chosen, names)


@st.fragment(run_every=5)
def watcher_price(symbol: str, bar: dict, at: str) -> PriceNow:
    when = datetime.fromisoformat(at)
    return PriceNow(symbol, bar["close"], when.date(), when, bar["high"], bar["low"], bar.get("prev_close"))


def prices_table(app: App, chosen: list[str], names: dict[str, str]) -> None:
    from psx_agent.intraday.watcher import shared_prices

    shared = shared_prices(app)
    if shared is not None:  # the watcher holds the one StockIntel session: show its prices, open no second connection
        for s in chosen:
            with st.container(border=True):
                st.markdown(f"**{names.get(s, s)}**")
                bar = shared["prices"].get(s)
                if not bar:
                    st.write("The watcher isn't following this stock right now." if s not in shared["watched"] else
                             "No trades yet today." if not shared["problem"] else "No price yet: the last check had a problem.")
                    continue
                p = watcher_price(s, bar, shared["at"])
                a, b, c = st.columns(3)
                a.metric("Price now", fmt(p.price), change_text(p), delta_color="normal" if p.change else "off",
                         delta_arrow="auto" if p.change else "off", help="The change is measured from the previous trading day's close.")
                b.metric("Highest today", fmt(p.high))
                c.metric("Lowest today", fmt(p.low))
                st.caption(f"Checked by the watcher at {p.checked_at:%H:%M}. Source: StockIntel.")
        return
    board = price_board(app)
    if not board:
        return
    board.request(chosen, market_open(app))
    price_problem(app, board, "prices")
    for s in chosen:
        p = board.get(s)
        with st.container(border=True):
            st.markdown(f"**{names.get(s, s)}**")
            if not p:
                waiting = not board.was_asked(s) and not board.problem
                st.write("Getting the price…" if waiting else "No recent trades found." if board.was_asked(s) else "No price yet.")
                continue
            a, b, c = st.columns(3)
            a.metric("Price now" if p.day == date.today() else "Last price", fmt(p.price), change_text(p),
                     delta_color="normal" if p.change else "off", delta_arrow="auto" if p.change else "off",
                     help="The change is measured from the previous trading day's close.")
            b.metric("Highest that day", fmt(p.high))
            c.metric("Lowest that day", fmt(p.low))
            st.caption(f"{price_age(p).capitalize()}. Source: StockIntel. It may be slightly delayed.")


def picks_for(app: App, day: str) -> tuple[list[dict], list[dict]]:
    """One row per stock for a day. Research can run several times a day, so repeats are merged.

    A pick the practice session already ruled on keeps that answer even if research ran again later.
    """
    rows = [dict(r) for r in app.db.all(
        "SELECT d.*, o.state AS order_state, o.filled_qty AS order_filled FROM decisions d LEFT JOIN orders o ON o.decision_id=d.decision_id"
        " WHERE d.as_of_date=? AND d.namespace NOT LIKE 'BT:%' AND d.symbol IS NOT NULL ORDER BY d.created_at, d.rowid", (day,))]
    newest = rows[-1]["run_id"] if rows else None
    picks: dict[tuple, dict] = {}
    for r in rows:
        if r["action"] != "BUY_CANDIDATE":
            continue
        key = (r["symbol"], r["strategy_id"])
        if r["guard_result"] != "NOT_CHECKED":
            picks[key] = r
        elif r["run_id"] == newest:
            picks.setdefault(key, r)
    chosen = {k[0] for k in picks}
    passed = {r["symbol"]: r for r in rows if r["action"] == "NO_TRADE" and r["run_id"] == newest and r["symbol"] not in chosen}
    return sorted(picks.values(), key=lambda r: -(r["score"] or 0)), list(passed.values())


def pick_status(r: dict) -> tuple[str, str]:
    if r["order_state"]:
        state = r["order_state"]
        if state in ("CANCELLED", "REJECTED", "EXPIRED"):
            return f"{STAGE_DOTS['missed']} Did not happen", "The order ended without buying" if not r["order_filled"] else "Only partly bought"
        if state == "FILLED":
            return f"{STAGE_DOTS['holding']} Bought", "The practice order went through. See My trades"
        return f"{STAGE_DOTS['waiting']} Waiting to buy", "Practice order placed, nothing bought yet"
    if r["guard_result"] == "REJECTED":
        return "Skipped", plain_reasons(r["reason_codes_json"]) or "Blocked by the safety rules"
    if r["guard_result"] == "APPROVED":
        return "Passed safety checks", "No order was placed"
    return "Not decided", "Found by research; the bot has not run its safety checks on it"


def price_chart(app: App, r: dict) -> None:
    from psx_agent.market.corporate_actions import adjusted_bars

    bars = adjusted_bars(app.db, r["symbol"], as_of=date.fromisoformat(r["as_of_date"])).tail(90)
    if bars.empty:
        st.caption("No price history for this stock.")
        return
    bars = pd.DataFrame({"Date": pd.to_datetime(bars["session_date"]), "Price": bars["close"]})
    line = alt.Chart(bars).mark_line().encode(
        x=alt.X("Date:T", title=None), y=alt.Y("Price:Q", title="Price (PKR)", scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("Date:T"), alt.Tooltip("Price:Q", format=",.2f")])
    names, colors = ["Target", "Buy at or below", "Safety exit"], ["#2e9e6b", "#8a8f98", "#d9534f"]
    levels = pd.DataFrame({"Level": names, "Price": [r[c] / 100 if r[c] else None for c in ("target", "entry_high", "stop")]}).dropna()
    rules = alt.Chart(levels).mark_rule(strokeDash=[6, 4], strokeWidth=2).encode(
        y="Price:Q", color=alt.Color("Level:N", scale=alt.Scale(domain=names, range=colors), legend=alt.Legend(orient="top", title=None)),
        tooltip=["Level:N", alt.Tooltip("Price:Q", format=",.2f")])
    st.altair_chart((line + rules).properties(height=300))
    st.caption("Daily closing prices, adjusted for dividends and share splits that are on record.")


def page_picks(app: App) -> None:
    days = [r["as_of_date"] for r in app.db.all(
        "SELECT DISTINCT as_of_date FROM decisions WHERE namespace NOT LIKE 'BT:%' ORDER BY as_of_date DESC LIMIT 120")]
    if not days:
        st.write("The bot has not researched any stocks yet.")
        return
    day = st.selectbox("Prices from", days, format_func=lambda x: nice_date(x, True))
    picks, passed = picks_for(app, day)
    ordered = [r for r in picks if r["order_state"]]
    if not picks:
        st.subheader("No stocks passed the bot's rules on this day.")
    else:
        st.subheader(f"{count(len(picks), 'stock')} passed the bot's rules. It placed practice orders for {len(ordered)}.")
        st.caption("These are results of a practice system that has not been proven yet. They are not advice to buy.")
        table = []
        for r in picks:
            status, why = pick_status(r)
            table.append({"Stock": f"{stock_name(app, r['symbol'])} ({r['symbol']})", "Result": status, "Buy at or below": fmt(r["entry_high"]), "Why": why})
        later = {"Passed safety checks": 1, "Not decided": 2, "Skipped": 3}  # stocks with an order come first
        table.sort(key=lambda x: later.get(x["Result"], 0))
        st.dataframe(pd.DataFrame(table), hide_index=True, column_config={"Why": st.column_config.TextColumn(width="large")})

        st.subheader("Look at one stock")
        by_key = {f"{stock_name(app, r['symbol'])} ({r['symbol']})" + (f", {STRATEGIES.get(r['strategy_id'], (r['strategy_id'],))[0]}"
                  if sum(x["symbol"] == r["symbol"] for x in picks) > 1 else ""): r for r in ordered + [p for p in picks if not p["order_state"]]}
        r = by_key[st.selectbox("Stock", list(by_key))]
        status, why = pick_status(r)
        title, meaning = STRATEGIES.get(r["strategy_id"], (r["strategy_id"], ""))
        st.markdown(f"**Why it was picked: {title}.** {meaning}")
        st.markdown(f"**What happened: {status}.** {why}.")
        for col, name, key in zip(st.columns(3), ("Buy at or below", "Safety exit", "Target"), ("entry_high", "stop", "target"), strict=True):
            col.metric(name, fmt(r[key]))
        price_chart(app, r)
        with st.expander("Technical details"):
            st.write(r["thesis"])
            st.caption(f"Ranking score {r['score']} (highest is looked at first; it is not a chance of profit). Shariah status: {r['shariah_status']}.")
    if passed:
        with st.expander(f"{count(len(passed), 'stock')} looked at but not picked"):
            st.dataframe(pd.DataFrame([{"Stock": stock_name(app, r["symbol"]), "Code": r["symbol"], "Why not": plain_reasons(r["reason_codes_json"]) or "Did not match the rules"}
                                       for r in passed]), hide_index=True, column_config={"Why not": st.column_config.TextColumn(width="large")})


def finished_trades(fills: list) -> list[dict]:
    """Match each sale with the shares bought first (same rule as the ledger), so a trade shows as one line."""
    lots: dict[str, list[list]] = {}
    out = []
    for f in fills:
        queue = lots.setdefault(f["symbol"], [])
        if f["side"] == "BUY":
            queue.append([f["qty"], f["qty"] * f["price"] + f["fees"], f["session_date"]])
            continue
        left, cost, bought = f["qty"], 0, queue[0][2] if queue else None
        while left and queue:
            lot = queue[0]
            take = min(left, lot[0])
            part = lot[1] * take // lot[0]
            lot[0], lot[1], left, cost = lot[0] - take, lot[1] - part, left - take, cost + part
            if lot[0] == 0:
                queue.pop(0)
        got = f["qty"] * f["price"] - f["fees"]
        out.append({"symbol": f["symbol"], "qty": f["qty"], "bought": bought, "sold": f["session_date"], "cost": cost, "got": got, "result": got - cost})
    return out


def stage_heading(stage: str, n: int) -> None:
    label, color, icon, meaning = STAGES[stage]
    st.subheader(f"{icon} :{color}[{label}] ({n})", divider=color)
    st.caption(meaning + (f" {WAITING_NOTE}" if stage == "waiting" and n else ""))


def page_trades(app: App) -> None:
    from psx_agent.portfolio.ledger import portfolio_id, positions

    db, d = app.db, latest(app)
    label = st.radio("Which account?", ["Practice account", "My own trades"], horizontal=True,
                     help="'My own trades' is for real trades you made yourself and entered by hand. The bot never places those.")
    pid = portfolio_id(db, "PAPER" if label == "Practice account" else "MANUAL")
    if not pid or not d:
        st.write("Nothing recorded in this account yet.")
        return
    waiting = waiting_orders(app, pid)
    held = [p for p in positions(db, pid, d).values() if p.qty]
    finished = finished_trades(db.all("SELECT session_date, symbol, side, qty, price, fees FROM fills WHERE portfolio_id=? AND session_date <= ?"
                                      " ORDER BY session_date, at", (pid, d.isoformat())))
    missed = db.all("SELECT created_session, symbol, side, qty, filled_qty, limit_price, state FROM orders WHERE portfolio_id=?"
                    " AND state IN ('CANCELLED','REJECTED','EXPIRED') AND filled_qty < qty ORDER BY created_at DESC", (pid,))
    counts = {"waiting": len(waiting), "holding": len(held), "finished": len(finished), "missed": len(missed)}
    for col, (stage, n) in zip(st.columns(4), counts.items(), strict=True):
        name, color, icon, meaning = STAGES[stage]
        with col.container(border=True):
            st.badge(name, icon=icon, color=color)
            st.metric(name, n, help=meaning, label_visibility="collapsed")

    stage_heading("waiting", len(waiting))
    if not waiting:
        st.write("No orders are waiting.")
    for o in waiting:
        order_card(app, o)

    stage_heading("holding", len(held))
    if not held:
        st.write("Nothing has been bought yet." if not finished else "You don't hold any shares right now.")
    for p in held:
        holding_card(app, pid, p, d)

    stage_heading("finished", len(finished))
    if finished:
        won = sum(t["result"] > 0 for t in finished)
        st.write(f"Total result after fees: **{fmt(sum(t['result'] for t in finished), True)}**. {won} of {len(finished)} made money.")
        st.dataframe(pd.DataFrame([{"Stock": f"{stock_name(app, t['symbol'])} ({t['symbol']})", "Profit or loss": fmt(t["result"], True),
                                    "Shares": t["qty"], "Bought": nice_date(t["bought"], True),
                                    "Sold": nice_date(t["sold"], True), "Paid": fmt(t["cost"]), "Received": fmt(t["got"])} for t in reversed(finished)]), hide_index=True)
    else:
        st.write("No trades are finished yet.")

    stage_heading("missed", len(missed))
    if missed:
        reasons = {"EXPIRED": "The price never reached the level in time", "CANCELLED": "Cancelled", "REJECTED": "Refused"}
        st.dataframe(pd.DataFrame([{"Stock": f"{stock_name(app, o['symbol'])} ({o['symbol']})", "Order": "Buy" if o["side"] == "BUY" else "Sell",
                                    "Shares": o["qty"] - o["filled_qty"], "Price": fmt(o["limit_price"]), "Placed": nice_date(o["created_session"], True),
                                    "Why": reasons[o["state"]]} for o in missed]), hide_index=True)
    else:
        st.write("None.")
    if label == "Practice account":
        skipped_picks(app)


def skipped_picks(app: App) -> None:
    """Picks the practice account could not take. Kept apart from the four trade stages: no order and no money involved."""
    from psx_agent.learning.metrics import MIN_SAMPLE
    from psx_agent.learning.shadow import shadow_picks, shadow_stats

    picks = shadow_picks(app.db)
    st.divider()
    st.subheader(f"Skipped picks the bot is following ({len(picks)})")
    st.caption("The bot liked these stocks but did not order them. It follows them as if it had, to learn sooner whether its rules work."
               " They are not trades and are not counted in the numbers above. Each pick is counted once.")
    if not picks:
        st.write("None yet.")
        return
    s = shadow_stats(picks)
    a, b, c = st.columns(3)
    a.metric("Still following", s.pending + sum(p.status == "NO_DATA" for p in picks))
    b.metric("Finished", s.resolved, help=f"At least {MIN_SAMPLE} are needed before the result means much.")
    c.metric("Would have made money", f"{s.wins} of {s.resolved}" if s.resolved else "-")
    if s.expectancy_bps is not None:
        st.write(f"Average result after estimated fees: **{s.expectancy_bps / 100:+.1f}%** per pick."
                 + ("" if s.sufficient_sample else f" Too few to judge yet ({s.resolved} of {MIN_SAMPLE})."))
    st.dataframe(pd.DataFrame([{
        "Stock": f"{stock_name(app, p.symbol)} ({p.symbol})", "What would have happened": shadow_status(p),
        "Result": f"{p.net_return_bps / 100:+.1f}%" if p.closed else "", "Picked": nice_date(p.picked_on, True),
        "Buy at or below": fmt(p.entry_limit), "Why it was skipped": plain_reasons(p.reasons)} for p in reversed(picks)]), hide_index=True)


def shadow_status(p) -> str:
    if p.closed:
        return "Bought, then sold"
    if p.status == "NOT_TRIGGERED":
        return "Never reached the buying price"
    if p.status == "NO_DATA":
        return "No prices to check yet"
    return "Bought, still held" if p.entry_price else "Waiting for the buying price"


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
    from psx_agent.portfolio.ledger import mark, portfolio_id
    from psx_agent.risk.halts import clear_halt, kill_switch

    db, d, risk = app.db, latest(app), app.settings.risk
    halts = db.all("SELECT halt_id, kind, reason, at FROM halt_events WHERE active=1 ORDER BY at DESC")
    st.subheader("Emergency stop")
    if any(h["kind"] == "KILL_SWITCH" for h in halts):
        st.write("The emergency stop is **on**. The bot will not place new buy orders.")
    else:
        st.write("This stops all new buy orders straight away. Orders that are already waiting can still go through, and shares you hold can still be sold.")
        if st.button("Stop all new buying", type="primary", icon=":material/block:"):
            kill_switch(db, "owner stop (dashboard)")
            st.rerun()
    for h in halts:
        with st.container(border=True):
            st.markdown(f"**{HALTS.get(h['kind'], plain_code(h['kind']))}** ({nice_date(h['at'])})")
            st.caption(h["reason"])
            note = st.text_input("Why is it safe to start again?", key=f"note-{h['halt_id']}")
            if st.button("Start again", key=f"clear-{h['halt_id']}"):
                if note.strip():
                    clear_halt(db, h["halt_id"], "owner (dashboard)", note)
                    st.rerun()
                else:
                    st.error("Write a short reason first.")

    st.subheader("Limits the bot must follow")
    pid = portfolio_id(db, "PAPER")
    equity = mark(db, pid, d).equity if pid and d else None

    def limit(bps: int) -> str:
        return f"{bps / 100:g}%" + (f" ({fmt(pct_of(equity, bps))})" if equity else "")

    st.markdown("\n".join([
        f"- Plan to lose at most **{limit(risk.trade_risk_bps)}** of the account on one trade",
        f"- Plan to lose at most **{limit(risk.max_open_risk_bps)}** across all open trades together",
        f"- Put at most **{limit(risk.max_stock_exposure_bps)}** into one stock, and **{limit(risk.max_sector_exposure_bps)}** into one industry",
        f"- Always keep at least **{limit(risk.min_cash_reserve_bps)}** in cash",
        f"- Only buy if the possible gain is at least **{risk.min_reward_risk_x100 / 100:g} times** the possible loss",
        f"- Stop buying after losing **{limit(risk.daily_loss_halt_bps)}** in a day, **{limit(risk.weekly_loss_halt_bps)}** in a week,"
        f" or **{limit(risk.drawdown_halt_bps)}** from the highest value",
        *(["- Only buy stocks on the Shariah-compliant list"] if risk.require_verified_shariah else []),
        "- Never borrow money to trade, and never bet on prices falling",
    ]))
    st.caption("PKR amounts use the practice account's current value. Losses can be bigger than planned if a price drops suddenly."
               " Waiting orders count towards the total before fees, so the estimates on Home can add up to slightly more.")

    blocked = db.all("SELECT g.session_date, d.symbol, g.reason_codes_json FROM guard_events g LEFT JOIN decisions d ON d.decision_id=g.decision_id"
                     " WHERE g.result='REJECTED' ORDER BY g.id DESC LIMIT 50")
    with st.expander("Orders the limits blocked recently"):
        if blocked:
            st.dataframe(pd.DataFrame([{"Date": nice_date(b["session_date"], True), "Stock": stock_name(app, b["symbol"]) if b["symbol"] else "—",
                                        "Why": plain_reasons(b["reason_codes_json"])} for b in blocked]), hide_index=True,
                         column_config={"Why": st.column_config.TextColumn(width="large")})
        else:
            st.write("None recorded. Stocks skipped because the risk limit was already used are listed under **Stock picks**.")


def page_help(app: App) -> None:
    st.subheader("What the bot does each trading day")
    st.markdown("1. After the market closes, the day's prices are loaded.\n"
                "2. The bot checks whether waiting orders would have been filled, and whether any shares should be sold.\n"
                "3. It looks through the stocks and picks the ones that fit its rules.\n"
                "4. It places practice orders for the next day, within the limits on the **Safety** screen.")
    st.subheader("Where to look")
    st.markdown("- **Home:** how the practice account is doing, and what is waiting\n"
                "- **Prices now:** the latest price of any stock you choose\n"
                "- **Stock picks:** what the bot found, and why it bought or skipped each one\n"
                "- **My trades:** shares held, orders and past trades\n"
                "- **Safety:** the emergency stop and the bot's limits")
    st.subheader("Words used here")
    st.markdown("- **Practice order:** a pretend order. It uses real past prices but no real money.\n"
                "- **Buy at or below:** the most the bot will pay for one share.\n"
                "- **Safety exit** (also called stop-loss): if the price falls to this level, the bot sells to limit the loss.\n"
                "- **Target:** if the price rises to this level, the bot sells and takes the gain.\n"
                "- 🟠 **Waiting:** the order is placed, but nothing has been bought or sold yet.\n"
                "- 🟢 **Bought:** the buy went through and you hold the shares.\n"
                "- 🔵 **Sold:** the shares were bought and sold again, so the profit or loss is final.\n"
                "- ⚪ **Did not happen:** the order ended without a trade, usually because the price never got there.\n"
                "- **Settled:** in Pakistan, money and shares take a few days to change hands after a trade.")
    fees = app.settings.fees
    if not fees.verified:
        st.caption(f"Some fee rates are still estimates. Source: {fees.source}.")


PAGES = {"Home": page_home, "Prices now": page_prices, "Stock picks": page_picks, "My trades": page_trades, "Safety": page_safety, "Help": page_help,
         "Stockify calls": page_inbox, "Backtests": page_backtests, "Decision history": page_memory, "Learning": page_learning,
         "Reports": page_reports, "Settings": page_settings}
ADVANCED_NOTES = {
    "Stockify calls": "Buy and sell calls received from Stockify.",
    "Backtests": "Tests of the bot's rules on past prices. Good past results do not promise future profit.",
    "Decision history": "Every decision the bot has recorded, for checking its work.",
    "Learning": "How past decisions turned out, and changes the bot suggests. Nothing changes without your approval.",
    "Reports": "Daily and weekly written summaries.",
    "Settings": "The bot's exact settings. They can only be viewed here.",
}


@st.fragment(run_every=REFRESH_SECONDS)
def show_home(app: App) -> None:
    """Home redraws itself, so new prices appear without refreshing the browser."""
    page_home(app)


def main() -> None:
    st.set_page_config(page_title="PSX Bot (practice)", page_icon=":material/candlestick_chart:", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    app = get_app(os.environ.get("PSX_AGENT_HOME", ""))
    with st.sidebar:
        st.markdown("### PSX Bot")
        advanced = st.session_state.get("advanced", False)
        page = st.radio("Screen", MAIN_PAGES + (ADVANCED_PAGES if advanced else []), label_visibility="collapsed", key="screen",
                        format_func=lambda p: f":material/{ICONS[p]}: {p}")
        st.divider()
        st.toggle("Show advanced screens", key="advanced")
    banner(app)
    st.title(page)
    if page in ADVANCED_NOTES:
        st.caption(ADVANCED_NOTES[page])
    if page == "Home":
        show_home(app)
    else:
        PAGES[page](app)


main()
