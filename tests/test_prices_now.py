"""Current prices on the dashboard: display only, read-only, polite to the API."""

from datetime import date
from types import SimpleNamespace as NS

from psx_agent.ui import prices_now as pn


def candle(d, close, high=None, low=None):
    return NS(session_date=d, close=close, high=high or close, low=low or close)


class FakeClient:
    def __init__(self, fail=None):
        self.calls, self.closed, self.fail = [], False, fail

    def history(self, s, start, end):
        self.calls.append(s)
        if self.fail:
            raise self.fail
        return NS(candles=[candle("2026-12-21", 24.5, 25.0, 23.85), candle("2026-12-18", 24.1)])

    def close(self):
        self.closed = True


def run(board, symbols, is_open=True):
    board.request(symbols, is_open)
    if board._thread:
        board._thread.join(5)


def test_price_uses_newest_candle_and_integer_money():
    p = pn.from_candles("GAMON", [candle("2026-12-21", 24.5, 25.0, 23.85), candle("2026-12-18", 24.1)])
    assert (p.price, p.prev_close, p.change, p.high, p.low, p.day) == (2450, 2410, 40, 2500, 2385, date(2026, 12, 21))
    assert pn.from_candles("X", []) is None and pn.from_candles("X", [candle("2026-12-21", 0.0)]) is None


def test_refresh_waits_for_ttl_and_caps_requests():
    now, client = [0.0], FakeClient()
    board = pn.PriceBoard(lambda: client, clock=lambda: now[0])
    run(board, ["A", "B", "A"])
    assert client.calls == ["A", "B"] and client.closed and board.get("A").price == 2450
    now[0] = pn.OPEN_TTL - 1
    run(board, ["A", "B"])
    assert client.calls == ["A", "B"]
    now[0] = pn.OPEN_TTL
    run(board, ["A"], is_open=False)
    assert client.calls == ["A", "B"]  # closed market: far fewer refreshes
    run(board, [f"S{i}" for i in range(30)])
    assert len(client.calls) == 2 + pn.MAX_SYMBOLS


def test_missing_code_is_not_retried_until_asked():
    tries = []

    def connect():
        tries.append(1)
        raise pn.CodeNeeded

    now = [0.0]
    board = pn.PriceBoard(connect, clock=lambda: now[0])
    run(board, ["A"])
    now[0] = 1e6
    run(board, ["A"])
    assert board.problem == "code" and len(tries) == 1
    board.retry()
    run(board, ["A"])
    assert len(tries) == 2


def test_errors_back_off_and_old_price_stays():
    now, clients = [0.0], [FakeClient(), FakeClient(RuntimeError("down")), FakeClient()]
    board = pn.PriceBoard(lambda: clients.pop(0), clock=lambda: now[0])
    run(board, ["A"])
    now[0] = pn.OPEN_TTL
    run(board, ["A"])
    assert board.problem == "down" and board.get("A").price == 2450
    now[0] += pn.ERROR_WAIT - 1
    run(board, ["A"])
    assert len(clients) == 1
    now[0] += 1
    run(board, ["A"])
    assert board.problem is None and not clients


def test_price_script_can_only_log_in_and_read():
    p = pn._script()
    assert p.ALLOWED_COMMAND_TAGS == {16, 46}
