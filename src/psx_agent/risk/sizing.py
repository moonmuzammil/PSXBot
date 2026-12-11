"""Position sizing (spec §7.3): the largest whole-lot quantity meeting ALL constraints; never rounds up."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..core.config import FeeSchedule, RiskPolicy
from ..core.money import pct_of
from .fees import slip_buy, slip_sell, trade_costs


@dataclass
class SizingInputs:
    equity: int                 # reconciled equity, paisa
    available_cash: int         # settled cash minus reservations
    entry: int                  # limit price
    stop: int
    target: int
    lot_size: int = 1
    stock_exposure: int = 0     # existing exposure in this symbol (cost)
    sector_exposure: int = 0
    open_risk: int = 0          # planned risk of open positions + pending orders
    avg_daily_volume: float | None = None
    max_participation: float = 0.05  # at most 5% of 20-day average volume


@dataclass
class SizingResult:
    qty: int
    binding: list[str] = field(default_factory=list)  # constraints that stopped a larger size
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate_qty(qty: int, x: SizingInputs, policy: RiskPolicy, fees: FeeSchedule) -> tuple[list[str], dict]:
    """Return failed constraint codes and the numbers behind them for a given quantity."""
    fill_in = slip_buy(fees, x.entry)
    fill_stop = slip_sell(fees, x.stop)
    fill_tgt = slip_sell(fees, x.target)
    buy_c = trade_costs(fees, qty, fill_in).total
    cost_basis = qty * fill_in + buy_c
    loss_at_stop = cost_basis - (qty * fill_stop - trade_costs(fees, qty, fill_stop).total)
    profit_at_tgt = (qty * fill_tgt - trade_costs(fees, qty, fill_tgt).total) - cost_basis
    allowed_risk = pct_of(x.equity, policy.trade_risk_bps)
    reserve = pct_of(x.equity, policy.min_cash_reserve_bps)
    fails = []
    if loss_at_stop > allowed_risk:
        fails.append("TRADE_RISK_LIMIT")
    if cost_basis > x.available_cash - reserve:
        fails.append("CASH_RESERVE")
    if x.stock_exposure + cost_basis > pct_of(x.equity, policy.max_stock_exposure_bps):
        fails.append("STOCK_EXPOSURE_CAP")
    if x.sector_exposure + cost_basis > pct_of(x.equity, policy.max_sector_exposure_bps):
        fails.append("SECTOR_EXPOSURE_CAP")
    if x.open_risk + loss_at_stop > pct_of(x.equity, policy.max_open_risk_bps):
        fails.append("OPEN_RISK_LIMIT")
    if loss_at_stop <= 0 or profit_at_tgt * 100 < loss_at_stop * policy.min_reward_risk_x100:
        fails.append("REWARD_RISK_BELOW_MIN")
    if x.avg_daily_volume is not None and qty > x.avg_daily_volume * x.max_participation:
        fails.append("LIQUIDITY")
    detail = {"qty": qty, "fill_entry": fill_in, "fill_stop": fill_stop, "fill_target": fill_tgt, "buy_costs": buy_c,
              "cost_basis": cost_basis, "net_loss_at_stop": loss_at_stop, "net_profit_at_target": profit_at_tgt,
              "allowed_risk": allowed_risk, "cash_reserve": reserve,
              "net_reward_risk": round(profit_at_tgt / loss_at_stop, 3) if loss_at_stop > 0 else None}
    return fails, detail


def size_position(x: SizingInputs, policy: RiskPolicy, fees: FeeSchedule) -> SizingResult:
    if not (0 < x.stop < x.entry < x.target):
        return SizingResult(0, ["INVALID_LEVELS"], {})
    if x.equity <= 0:
        return SizingResult(0, ["NO_EQUITY"], {})
    lot = max(1, x.lot_size)
    per_share_risk = max(1, x.entry - x.stop)
    upper = pct_of(x.equity, policy.trade_risk_bps) // per_share_risk  # price risk alone bounds quantity
    upper = min(upper, max(0, x.available_cash) // max(1, x.entry))
    upper -= upper % lot
    first_fail: list[str] | None = None
    q = upper
    while q >= lot:
        fails, detail = evaluate_qty(q, x, policy, fees)
        if not fails:
            return SizingResult(q, first_fail or [], detail)
        if first_fail is None:
            first_fail = fails
        q -= lot
    _, detail = evaluate_qty(lot, x, policy, fees)
    fails, _ = evaluate_qty(lot, x, policy, fees)
    return SizingResult(0, fails or first_fail or ["TOO_SMALL"], detail)
