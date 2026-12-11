"""Transaction cost model (spec §7.3). Integer paisa only. Schedule comes from config and is flagged if unverified."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..core.config import FeeSchedule
from ..core.money import mul_rate


@dataclass(frozen=True)
class Costs:
    commission: int
    sales_tax: int
    cdc: int
    levies: int

    @property
    def total(self) -> int:
        return self.commission + self.sales_tax + self.cdc + self.levies

    def to_dict(self) -> dict:
        return asdict(self) | {"total": self.total}


def trade_costs(fees: FeeSchedule, qty: int, price: int) -> Costs:
    """Charges for one side of a trade (buy or sell) at a given fill price."""
    if qty <= 0:
        return Costs(0, 0, 0, 0)
    value = qty * price
    commission = max(mul_rate(value, fees.commission_rate), fees.commission_min_per_share * qty, fees.commission_min_per_trade)
    sales_tax = mul_rate(commission, fees.sales_tax_on_commission)
    cdc = mul_rate(value, fees.cdc_rate)
    levies = mul_rate(value, fees.exchange_levy_rate)
    return Costs(commission, sales_tax, cdc, levies)


def slip_buy(fees: FeeSchedule, price: int) -> int:
    """Worst-case buy fill after slippage (rounded up)."""
    return price + (price * fees.slippage_bps + 9999) // 10000


def slip_sell(fees: FeeSchedule, price: int) -> int:
    return price - (price * fees.slippage_bps + 9999) // 10000


def cgt_estimate(fees: FeeSchedule, realized_gain: int) -> int:
    """Capital-gains tax estimate, shown separately from transaction charges; never netted into trade P&L twice."""
    return mul_rate(max(0, realized_gain), fees.cgt_rate_estimate)
