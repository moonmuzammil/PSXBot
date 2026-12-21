"""Plain-language wording for the dashboard: turns internal codes into sentences a non-trader can read."""

from __future__ import annotations

import json
from datetime import date, timedelta

REASONS = {
    # why the safety rules blocked a buy
    "OPEN_RISK_LIMIT": "Total risk limit already used",
    "TRADE_RISK_LIMIT": "Even a small purchase would risk more than the limit for one trade",
    "REWARD_RISK_BELOW_MIN": "The possible gain was too small compared with the possible loss",
    "STOCK_EXPOSURE_CAP": "Too much money would sit in this one stock",
    "SECTOR_EXPOSURE_CAP": "Too much money would sit in this one industry",
    "CASH_RESERVE": "It would use cash the bot must keep aside",
    "POSITION_EXISTS": "You already hold this stock",
    "AVERAGING_DOWN": "The bot never buys more of a stock that is losing money",
    "DUPLICATE_OPEN_ORDER": "There is already an order waiting for this stock",
    "MAX_NEW_ORDERS_PER_SESSION": "The bot reached its limit of new orders for the day",
    "ORDER_RATE_LIMIT": "The bot reached its limit of orders for the day",
    "TOO_SMALL": "The account is too small to buy even one share within the limits",
    "HALT_ACTIVE": "Trading was stopped at the time",
    "STALE_DATA": "The newest price for this stock was missing",
    "INSUFFICIENT_HISTORY": "There was not enough price history",
    "BELOW_STOP_ALREADY": "The price had already fallen below the safety exit",
    "ENTRY_MISSED": "The price had already moved past the buying range",
    "INVALID_LEVELS": "The buy, exit and target prices did not make sense together",
    "MISSING_TARGET": "There was no target price",
    "CALENDAR_UNKNOWN": "The bot did not know the next trading day",
    "RECONCILIATION_MISMATCH": "The account records did not add up, so the bot refused to trade",
    "MODE_DOES_NOT_ALLOW_ORDERS": "The bot was in a mode that does not place orders",
    "BAD_LOT": "The number of shares was not allowed for this stock",
    "BAD_TICK": "The price was not a valid trading price",
    "SHARIAH_UNKNOWN": "The bot has no Shariah status for it",
    "SHARIAH_NON_COMPLIANT": "It is not on the Shariah-compliant list",
    "NOT_IN_POSSESSION": "The shares had not arrived in the account yet",
    # why the research did not pick a stock
    "NO_PRIOR_MOMENTUM": "It had not risen strongly beforehand",
    "NOT_NEAR_EMA20": "The price was not close to its recent average",
    "RSI_OUT_OF_RANGE": "It was rising or falling too fast",
    "WEAK_CLOSE": "It finished the day weakly",
    "LOW_VOLUME_BREAKOUT": "Too few shares were traded to trust the move",
    "EXTENDED": "The price had already run up too far",
    "EXTENDED_ABOVE_SMA50": "The price had already run up too far",
    "BELOW_SMA50": "The price was below its average of the last 50 days",
    "BEAR_REGIME": "The overall market was falling",
    "WEAK_FUNDAMENTALS": "The company's results were not strong enough",
    "MISSING_FUNDAMENTALS": "The bot has no company results for it",
    "NO_OPPORTUNITIES": "Nothing passed the rules that day",
}

# The four stages a trade can be in: label, colour, icon, what it means. Used on every screen.
STAGES = {
    "waiting": ("Waiting", "orange", ":material/hourglass_top:", "Order placed. Nothing bought or sold yet."),
    "holding": ("Bought", "green", ":material/check_circle:", "The buy went through. You hold these shares."),
    "finished": ("Sold", "blue", ":material/flag:", "Bought and sold again. The profit or loss is final."),
    "missed": ("Did not happen", "gray", ":material/cancel:", "The order ended without a trade."),
}
STAGE_DOTS = {"waiting": "🟠", "holding": "🟢", "finished": "🔵", "missed": "⚪"}

HALTS = {
    "KILL_SWITCH": "You pressed the emergency stop",
    "DAILY_LOSS": "The account lost too much in one day",
    "WEEKLY_LOSS": "The account lost too much in one week",
    "INCIDENT": "The account records did not add up",
    "DRAWDOWN": "The account fell too far from its highest value",
}

STRATEGIES = {
    "swing-pullback": ("Dip in a rising stock", "This stock has been rising and has dipped back close to its recent average price."),
    "swing-breakout": ("New high", "This stock has just moved above its recent high with more trading than usual."),
    "medium-trend-fund": ("Strong company, rising price", "The price has been rising for months and the company's results look sound."),
    "stockify-eval": ("Stockify call", "This came from a Stockify call that passed the bot's checks."),
}


def plain_code(code: str) -> str:
    """Known codes get a sentence. Unknown ones stay readable instead of being hidden."""
    code = code.removeprefix("WARN:")
    return REASONS.get(code) or code.replace("_", " ").capitalize()


def plain_reasons(codes: str | list[str] | None) -> str:
    items = json.loads(codes) if isinstance(codes, str) else (codes or [])
    seen = dict.fromkeys(plain_code(c) for c in items if not c.startswith("WARN:"))
    return ". ".join(seen)


def nice_date(d: str | date | None, year: bool = False) -> str:
    if not d:
        return "—"
    d = date.fromisoformat(d[:10]) if isinstance(d, str) else d
    return f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if year else "")


def shares(n: int) -> str:
    return f"{n:,} share" + ("" if n == 1 else "s")


def count(n: int, noun: str) -> str:
    return f"{n:,} {noun}" + ("" if n == 1 else "s")


def missed_weekdays(latest: date, today: date) -> int:
    """Weekdays strictly between the newest prices and today. Today's prices only arrive after the close."""
    n, d = 0, latest + timedelta(days=1)
    while d < today:
        n += d.weekday() < 5
        d += timedelta(days=1)
    return n
