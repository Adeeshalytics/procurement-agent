"""Bid price: exact decimals only, rounded half up to the cent on the line total and commission."""

from decimal import ROUND_HALF_UP, Decimal

from procurement.rules.models import PriceLine

CENT = Decimal("0.01")


def _exact(name: str, value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise TypeError(f"{name} must be a Decimal (got {type(value).__name__}); floats are not exact")
    d = Decimal(value)
    if not d.is_finite() or d < 0:
        raise ValueError(f"{name} must be a finite, non-negative amount")
    return d


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def price_line(unit_price_usd: Decimal, quantity_kg: Decimal, commission_rate: Decimal) -> PriceLine:
    """C&F total = unit price x quantity. Commission is a share of that total, kept separate."""
    unit = _exact("unit_price_usd", unit_price_usd)
    qty = _exact("quantity_kg", quantity_kg)
    rate = _exact("commission_rate", commission_rate)
    if rate >= 1:
        raise ValueError("commission_rate is a fraction, e.g. 0.03 for 3%")
    total = money(unit * qty)
    return PriceLine(
        unit_price_usd=unit,
        quantity_kg=qty,
        total_usd=total,
        commission_rate=rate,
        commission_usd=money(total * rate),
    )
