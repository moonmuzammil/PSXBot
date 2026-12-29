"""Practice fills during market hours.

Every few minutes while the PSX market is open: read today's prices so far for up to 10 stocks from StockIntel (the
read-only client in scripts/stockintel_probe.py, which can only log in and read candles), then apply the paper fill rules
(execution.paper.intraday_fills). Stocks are chosen in this order: shares held, waiting practice orders, then the
newest picks. Today's part-day prices are never stored as market data; only the fills they cause are recorded, with
the prices that caused them.

Limits: at most `max_symbols` stocks per round, at most `max_distinct_30d` different stocks in any 30 days, and the
client's own pacing for the plan's requests per minute. A missing emailed code stops the watcher: it never asks for
one. It runs only in PAPER mode and only when [live_watch] enabled = true.
"""

from __future__ import annotations

import os
import time as _time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from ..core.clock import PKT, now_iso
from ..core.context import App
from ..core.lock import AlreadyRunning, ProcessLock
from ..core.modes import Mode
from ..core.money import to_paisa
from ..execution.paper import intraday_fills
from ..market.calendar import SessionStatus, active_calendar
from ..portfolio.ledger import OPEN_ORDER_STATES, portfolio_id, positions
from ..ui.prices_now import CodeNeeded  # raised by the client when StockIntel wants the weekly emailed code

STATUS_KEY = "intraday_watch:status"
PID_FILE = "watch.pid"                     # written by scripts/watch_start.sh
SYMBOLS_KEY = "intraday_watch:symbols"     # {symbol: last day watched}, for the 30-day limit


@dataclass(frozen=True)
class WatchSettings:
    enabled: bool
    poll_seconds: int
    max_symbols: int
    max_distinct_30d: int


def watch_settings(app: App) -> WatchSettings:
    g = app.settings.get
    return WatchSettings(bool(g("live_watch", "enabled", False)), int(g("live_watch", "poll_seconds", 120)),
                         int(g("live_watch", "max_symbols", 10)), int(g("live_watch", "max_distinct_30d", 30)))


@dataclass
class Round:
    at: str
    market_open: bool
    watched: list[str] = field(default_factory=list)
    prices: dict[str, dict] = field(default_factory=dict)
    fills: list[str] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)
    problem: str | None = None


def market_is_open(app: App, now: datetime) -> bool:
    cal = active_calendar(app.db, now.astimezone(PKT).date())
    return cal is not None and cal.status_at(now) == SessionStatus.OPEN


def choose(app: App, pid: str, today: date, ws: WatchSettings) -> tuple[list[str], list[str]]:
    """(stocks to watch now, stocks left out because of the limits). Held shares first, then waiting orders, then picks."""
    db = app.db
    held = [s for s, p in positions(db, pid, today).items() if p.qty > 0]
    waiting = [r["symbol"] for r in db.all(f"SELECT symbol FROM orders WHERE portfolio_id=? AND state IN {OPEN_ORDER_STATES}"
                                           " ORDER BY created_at", (pid,))]
    picks = [r["symbol"] for r in db.all(
        "SELECT symbol FROM decisions WHERE namespace='PAPER' AND action='BUY_CANDIDATE' AND as_of_date ="
        " (SELECT MAX(as_of_date) FROM decisions WHERE namespace='PAPER' AND action='BUY_CANDIDATE') ORDER BY score DESC")]
    needed = list(dict.fromkeys(held + waiting))
    wanted = list(dict.fromkeys(needed + picks))
    used = {s: d for s, d in (db.get_state(SYMBOLS_KEY, {}) or {}).items() if d > (today - timedelta(days=30)).isoformat()}
    out, left = [], []
    for s in wanted:
        fits = len(out) < ws.max_symbols and (s in used or len(used) < ws.max_distinct_30d)
        if fits:
            out.append(s)
            used.setdefault(s, today.isoformat())
        elif s in needed:
            left.append(s)
    return out, left


def _bar(candles, today: date) -> dict | None:
    """Today's candle so far as integer paisa (plus the previous close, for the dashboard), or None if not traded today."""
    earlier = sorted((c for c in candles if c.session_date < today.isoformat() and c.close > 0), key=lambda c: c.session_date)
    for c in candles:
        if c.session_date == today.isoformat() and c.close > 0 and c.open > 0:
            return {"open": to_paisa(round(c.open, 2)), "high": to_paisa(round(c.high, 2)), "low": to_paisa(round(c.low, 2)),
                    "close": to_paisa(round(c.close, 2)), "volume": int(c.volume),
                    "prev_close": to_paisa(round(earlier[-1].close, 2)) if earlier else None}
    return None


def run_round(app: App, connect: Callable[[], object], now: datetime | None = None) -> Round:
    """One round: fetch prices for the chosen stocks and record any practice fills. Safe to call at any time."""
    if app.settings.mode is not Mode.PAPER:
        raise PermissionError("practice fills during market hours run only in PAPER mode")
    now = now or datetime.now(PKT)
    today = now.astimezone(PKT).date()
    rnd = Round(now.astimezone(PKT).isoformat(timespec="seconds"), market_is_open(app, now))
    db, ws = app.db, watch_settings(app)
    pid = portfolio_id(db, "PAPER")
    if not rnd.market_open or not pid:
        _save(app, rnd)
        return rnd
    rnd.watched, rnd.left_out = choose(app, pid, today, ws)
    if not rnd.watched:
        _save(app, rnd)
        return rnd
    client = connect()
    bars = {}
    try:
        for s in rnd.watched:
            bar = _bar(client.history(s, today - timedelta(days=5), today).candles, today)
            if bar:
                bars[s] = bar
                rnd.prices[s] = bar
    finally:
        client.close()
    try:  # the evening run holds the same lock; never fill while it works
        with ProcessLock(app.settings.lock_path), db.tx():
            got = intraday_fills(db, app.settings, pid, today, bars, rnd.at)
            used = db.get_state(SYMBOLS_KEY, {}) or {}
            db.set_state(SYMBOLS_KEY, used | {s: today.isoformat() for s in rnd.watched})
    except AlreadyRunning:
        rnd.problem = "the evening run is working; this round was skipped"
        _save(app, rnd)
        return rnd
    rnd.fills = [f"{f.side} {f.qty} {f.symbol} @ {f.price} ({f.reason})" for f in got.fills]
    _save(app, rnd)
    return rnd


def _save(app: App, rnd: Round) -> None:
    app.db.set_state(STATUS_KEY, {"at": rnd.at, "market_open": rnd.market_open, "watched": rnd.watched, "prices": rnd.prices,
                                  "fills": rnd.fills, "left_out": rnd.left_out, "problem": rnd.problem, "saved_at": now_iso()})


def shared_prices(app: App, now: datetime | None = None) -> dict | None:
    """The watcher's latest prices while it is running in market hours, else None.

    StockIntel allows one session per key, so the dashboard shows these instead of opening a second connection.
    """
    pid_file = Path(app.settings.home) / PID_FILE
    try:
        os.kill(int(pid_file.read_text().strip()), 0)
    except (OSError, ValueError):
        return None
    now = now or datetime.now(PKT)
    if not market_is_open(app, now):
        return None
    s = app.db.get_state(STATUS_KEY) or {}
    return {"at": s.get("at"), "prices": s.get("prices") or {}, "watched": s.get("watched") or [], "problem": s.get("problem")}


def run(app: App, connect: Callable[[], object], stop: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], None] = _time.sleep, log: Callable[[str], None] = print) -> int:
    """Keep running rounds until stopped. Returns 0 when stopped, 3 when StockIntel needs the emailed code."""
    ws = watch_settings(app)
    while not stop():
        started = _time.monotonic()
        try:
            rnd = run_round(app, connect)
        except CodeNeeded:
            _save(app, Round(datetime.now(PKT).isoformat(timespec="seconds"), True, problem="code"))
            log("StockIntel needs the emailed code. Type it in Terminal with the daily price script, then start the watcher again.")
            return 3
        except Exception as e:  # noqa: BLE001 - a network hiccup must not stop the day; try again next round
            rnd = Round(datetime.now(PKT).isoformat(timespec="seconds"), True, problem=str(e) or type(e).__name__)
            _save(app, rnd)
        if rnd.fills or rnd.problem:
            log(f"{rnd.at} {'; '.join(rnd.fills) or ''} {rnd.problem or ''}".strip())
        wait = (ws.poll_seconds if rnd.market_open else 300) - (_time.monotonic() - started)
        sleep(max(5.0, wait))
    return 0
