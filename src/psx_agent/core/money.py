"""Money and price handling in integer paisa (1 PKR = 100 paisa). Never use float for money."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

PAISA_PER_PKR = 100


class MoneyError(ValueError):
    pass


def to_paisa(value: str | int | Decimal | float) -> int:
    """Parse a PKR amount ("1,234.56", Decimal, int PKR) into integer paisa.

    Floats are accepted only for convenience at I/O boundaries (e.g. pandas cells) and are
    converted via their shortest repr, never used in arithmetic.
    """
    if isinstance(value, bool):
        raise MoneyError("bool is not money")
    if isinstance(value, int):
        return value * PAISA_PER_PKR
    if isinstance(value, float):
        if value != value:  # NaN
            raise MoneyError("NaN is not money")
        value = repr(value)
    if isinstance(value, str):
        value = value.strip().replace(",", "")
        if value == "" or value == "-":
            raise MoneyError("empty amount")
    try:
        d = Decimal(value)
    except InvalidOperation as e:
        raise MoneyError(f"not a number: {value!r}") from e
    if not d.is_finite():
        raise MoneyError(f"not finite: {value!r}")
    return int((d * PAISA_PER_PKR).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_decimal(paisa: int) -> Decimal:
    return Decimal(paisa) / PAISA_PER_PKR


def fmt(paisa: int | None, sign: bool = False) -> str:
    """Format paisa as 'PKR 1,234.56'."""
    if paisa is None:
        return "—"
    s = "-" if paisa < 0 else ("+" if sign and paisa > 0 else "")
    a = abs(paisa)
    return f"{s}PKR {a // 100:,}.{a % 100:02d}"


def pct_of(paisa: int, bps: int) -> int:
    """Return bps (1/100 of a percent) of an amount, rounded half up, in paisa."""
    return int((Decimal(paisa) * bps / 10000).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def mul_rate(paisa: int, rate: Decimal) -> int:
    """Multiply amount by a decimal rate (e.g. Decimal('0.0015')), rounding half up."""
    return int((Decimal(paisa) * rate).quantize(Decimal(1), rounding=ROUND_HALF_UP))
