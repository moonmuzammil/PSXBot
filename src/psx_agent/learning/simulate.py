"""Hypothetical trade simulation for outcome labelling (shared by decisions, Stockify calls and learning).

Conservative rules: entry only if the low trades through the entry price (or opens below it) within the entry window;
stop assumed before target when both fall in one bar (labelled AMBIGUOUS); costs from the fee model on a notional size.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..core.config import FeeSchedule
from ..memory.db import Database
from ..risk.fees import slip_buy, slip_sell, trade_costs


@dataclass
class SimOutcome:
    status: str            # PENDING | WIN | LOSS | FLAT | NOT_TRIGGERED | AMBIGUOUS | NO_DATA
    exit_reason: str | None = None
    entry_price: int | None = None
    exit_price: int | None = None
    sessions_held: int | None = None
    gross_bps: int | None = None
    net_bps: int | None = None
    r_x100: int | None = None
    mfe_bps: int | None = None
    mae_bps: int | None = None
    horizon_end: str | None = None
    entry_date: str | None = None
    exit_date: str | None = None


def simulate(db: Database, fees: FeeSchedule, symbol: str, start: date, entry_high: int, stop: int, target: int,
             horizon: int, as_of: date, notional: int, entry_window: int = 2, tick: int = 1) -> SimOutcome:
    bars = db.all("SELECT session_date, open, high, low, close FROM market_bars WHERE symbol=? AND session_date > ? ORDER BY session_date"
                  " LIMIT ?", (symbol, start.isoformat(), entry_window + horizon + 1))
    bars = [b for b in bars if b["session_date"] <= as_of.isoformat()]
    if not bars:
        return SimOutcome("PENDING" if as_of <= start else "NO_DATA")
    entry_i, entry_px = None, None
    for i, b in enumerate(bars[:entry_window]):
        if b["open"] <= entry_high:
            entry_i, entry_px = i, min(entry_high, slip_buy(fees, b["open"]))
            break
        if b["low"] <= entry_high - tick:
            entry_i, entry_px = i, entry_high
            break
    if entry_i is None:
        return SimOutcome("PENDING" if len(bars) < entry_window else "NOT_TRIGGERED")
    qty = max(1, notional // entry_px)
    buy_cost = trade_costs(fees, qty, entry_px).total
    basis = qty * entry_px + buy_cost
    mfe = mae = 0
    exit_px = exit_reason = None
    held = 0
    exit_date = None
    for j, b in enumerate(bars[entry_i + 1: entry_i + 1 + horizon], start=1):
        held = j
        mfe = max(mfe, (b["high"] - entry_px) * 10000 // entry_px)
        mae = min(mae, (b["low"] - entry_px) * 10000 // entry_px)
        hit_s, hit_t = b["low"] <= stop, b["high"] >= target + tick or b["open"] >= target
        if hit_s and hit_t and b["open"] < target:
            exit_px, exit_reason = slip_sell(fees, min(b["open"], stop)), "AMBIGUOUS_BAR"
        elif hit_s:
            exit_px, exit_reason = slip_sell(fees, min(b["open"], stop)), "STOP"
        elif hit_t:
            exit_px, exit_reason = slip_sell(fees, max(b["open"], target)), "TARGET"
        if exit_px is not None:
            exit_date = b["session_date"]
            break
    remaining = bars[entry_i + 1: entry_i + 1 + horizon]
    if exit_px is None:
        if len(remaining) < horizon:
            return SimOutcome("PENDING", entry_price=entry_px, entry_date=bars[entry_i]["session_date"])
        last = remaining[-1]
        exit_px, exit_reason, exit_date = slip_sell(fees, last["close"]), "HORIZON", last["session_date"]
    proceeds = qty * exit_px - trade_costs(fees, qty, exit_px).total
    net = proceeds - basis
    planned_loss = basis - (qty * slip_sell(fees, stop) - trade_costs(fees, qty, slip_sell(fees, stop)).total)
    gross_bps = (exit_px - entry_px) * 10000 // entry_px
    net_bps = net * 10000 // basis
    status = "AMBIGUOUS" if exit_reason == "AMBIGUOUS_BAR" else "WIN" if net > 0 else "LOSS" if net < 0 else "FLAT"
    return SimOutcome(status, exit_reason, entry_px, exit_px, held, gross_bps, net_bps,
                      net * 100 // planned_loss if planned_loss > 0 else None, mfe, mae, exit_date, bars[entry_i]["session_date"], exit_date)
