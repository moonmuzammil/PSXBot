"""Today's prices for the dashboard, for display only.

Uses the read-only client in scripts/stockintel_probe.py, which can log in and read candles and refuses anything else.
While the market is open, today's daily candle holds the latest traded price. Those part-day prices stay in memory:
they are never written to the database, because the bot must only decide on final end-of-day prices.
"""

from __future__ import annotations

import importlib.util
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..core.money import to_paisa

PKT = ZoneInfo("Asia/Karachi")
SCRIPT = Path(__file__).parents[3] / "scripts" / "stockintel_probe.py"
MAX_SYMBOLS = 10          # the plan allows 20 requests a minute; leave room for the daily download
OPEN_TTL = 120            # seconds between refreshes while the market is open
CLOSED_TTL = 1800
ERROR_WAIT = 300


class CodeNeeded(RuntimeError):
    pass


@dataclass(frozen=True)
class PriceNow:
    symbol: str
    price: int                    # paisa
    day: date
    checked_at: datetime          # when it was fetched; StockIntel stamps today's candle with the scheduled close, not the last trade
    high: int
    low: int
    prev_close: int | None

    @property
    def change(self) -> int | None:
        return None if self.prev_close is None else self.price - self.prev_close


def from_candles(symbol: str, candles: list) -> PriceNow | None:
    good = sorted((c for c in candles if c.close > 0), key=lambda c: c.session_date)
    if not good:
        return None
    c = good[-1]
    prev = to_paisa(round(good[-2].close, 2)) if len(good) > 1 else None
    return PriceNow(symbol, to_paisa(round(c.close, 2)), date.fromisoformat(c.session_date), datetime.now(PKT),
                    to_paisa(round(c.high, 2)), to_paisa(round(c.low, 2)), prev)


def _script():
    if "psx_price_script" not in sys.modules:
        spec = importlib.util.spec_from_file_location("psx_price_script", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["psx_price_script"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["psx_price_script"]


def open_client(token_file: Path):
    p = _script()

    def no_code(_msg: str) -> str:
        raise CodeNeeded  # the dashboard never asks for or handles the emailed code

    client = p.HistoryClient(p.WebSocketTransport(p.read_token(token_file)), ask_code=no_code)
    try:
        client.start()
    except BaseException:
        client.close()
        raise
    return client


class PriceBoard:
    """Fetches in one background thread so screens never wait for the network. Screens read whatever has arrived."""

    def __init__(self, connect: Callable[[], object], clock: Callable[[], float] = time.monotonic):
        self._connect, self._clock = connect, clock
        self._lock = threading.Lock()
        self._prices: dict[str, PriceNow] = {}
        self._asked: dict[str, float] = {}
        self._thread: threading.Thread | None = None
        self._retry_at = 0.0
        self.problem: str | None = None      # "code" or a plain message

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def get(self, symbol: str) -> PriceNow | None:
        return self._prices.get(symbol)

    def was_asked(self, symbol: str) -> bool:
        return symbol in self._asked

    def retry(self) -> None:
        self.problem, self._retry_at = None, 0.0

    def request(self, symbols: list[str], market_open: bool) -> None:
        """Start a refresh for stocks whose price is missing or old. Does nothing if one is already running."""
        with self._lock:
            now = self._clock()
            if self.busy or now < self._retry_at or self.problem == "code":
                return  # a missing code is never retried by itself: each login attempt may send another email
            ttl = OPEN_TTL if market_open else CLOSED_TTL
            due = [s for s in dict.fromkeys(symbols) if s not in self._asked or now - self._asked[s] >= ttl][:MAX_SYMBOLS]
            if due:
                self._thread = threading.Thread(target=self._fetch, args=(due,), daemon=True)
                self._thread.start()

    def _fetch(self, symbols: list[str]) -> None:
        client = None
        try:
            client = self._connect()
            today = datetime.now(PKT).date()
            for s in symbols:
                got = from_candles(s, client.history(s, today - timedelta(days=5), today).candles)
                if got:
                    self._prices[s] = got
                self._asked[s] = self._clock()
            self.problem = None
        except CodeNeeded:
            self.problem = "code"
        except Exception as e:  # noqa: BLE001 - show it on screen; the script's messages never contain the token
            self.problem = str(e) or type(e).__name__
            self._retry_at = self._clock() + ERROR_WAIT
        finally:
            if client is not None:
                client.close()
