"""Exact amounts. Pounds have 2 decimal places, units and prices have 4. In the file they are whole numbers of the smallest part,
so nothing is ever rounded by the computer. Halves are rounded up."""
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

PENNY, PART = Decimal("0.01"), Decimal("0.0001")


class NotExact(ValueError):
    pass


def nearest_penny(amount):
    return amount.quantize(PENNY, ROUND_HALF_UP)


def down_to_a_penny(amount):
    """For charges: in the client's favour."""
    return amount.quantize(PENNY, ROUND_DOWN)


def units_for(pounds, price):
    return (pounds / price).quantize(PART, ROUND_HALF_UP)


def _whole(amount, smallest):
    if not isinstance(amount, (Decimal, int)) or isinstance(amount, bool):
        raise NotExact(f"{amount!r} is not an exact number")
    count = Decimal(amount) / smallest
    if count != count.to_integral_value():
        raise NotExact(f"{amount} has too many decimal places")
    return int(count)


def to_pence(pounds):
    return _whole(pounds, PENNY)


def to_parts(units):
    return _whole(units, PART)


def from_pence(pence):
    return Decimal(pence) * PENNY


def from_parts(parts):
    return Decimal(parts) * PART
