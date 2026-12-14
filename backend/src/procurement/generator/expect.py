"""The generator's own calculations of expected outcomes for planted cases.

Deliberately separate from the Stage 3 rules engine, so tests compare two
implementations rather than one implementation with itself.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

CENT = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def price(unit_price: Decimal, quantity_kg: Decimal, rate: Decimal) -> dict[str, str]:
    total = money(unit_price * quantity_kg)
    commission = money(total * rate)
    return {
        "unit_price_usd": str(unit_price),
        "quantity_kg": str(quantity_kg),
        "total_usd": str(total),
        "commission_rate": str(rate),
        "commission_usd": str(commission),
    }


def is_half_cent_tie(raw: Decimal) -> bool:
    """True when raw has exactly a half cent and HALF_UP differs from HALF_EVEN."""
    thousandths = raw * 1000
    if thousandths != thousandths.to_integral_value():
        return False
    return int(thousandths) % 20 == 5


def remaining_months(total: int, age: Decimal, transit_days: int) -> Fraction:
    # Months are the unit; transit days convert at 30 days per month, exactly.
    return Fraction(total) - Fraction(age) - Fraction(transit_days, 30)


def shelf_life(total: int, age: Decimal, transit_days: int, min_years: int) -> dict:
    remaining = remaining_months(total, age, transit_days)
    min_months = min_years * 12
    two_thirds_ok = 3 * remaining >= 2 * total
    min_ok_remaining = remaining >= min_months
    min_ok_total = total >= min_months
    fails = []
    if not two_thirds_ok:
        fails.append("two_thirds")
    if not min_ok_remaining:
        fails.append("minimum")
    as_dec = Decimal(remaining.numerator) / Decimal(remaining.denominator)
    return {
        "remaining_months": str(money(as_dec)),
        "two_thirds_of_total_months": str(money(Decimal(2 * total) / 3)),
        "minimum_months": min_months,
        "fails": fails,
        "result": "pass" if not fails else "fail",
        "result_if_min_basis_total": "pass" if (two_thirds_ok and min_ok_total) else "fail",
    }


def two_years_before(d: date) -> date:
    try:
        return d.replace(year=d.year - 2)
    except ValueError:  # 29 February
        return d.replace(year=d.year - 2, day=28)


def waiver_applies(history: list, material_key: str, manufacturer_id: str, closing: date) -> bool:
    start = two_years_before(closing)
    return any(
        h.material_key == material_key
        and h.manufacturer_id == manufacturer_id
        and h.outcome == "satisfactory"
        and start <= h.delivered_on < closing
        for h in history
    )
