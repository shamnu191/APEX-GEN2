"""Physical stock report calculations; no inventory state changes."""
from datetime import date
from decimal import Decimal


def shelf_life_fraction(mfg, exp, as_of):
    """Numeric Excel fraction, using one server business date for the report."""
    if not all(isinstance(value, date) for value in (mfg, exp, as_of)):
        return Decimal(0)
    total = (exp - mfg).days
    if total <= 0:
        return Decimal(0)
    return max(Decimal(0), min(Decimal(1), Decimal((exp - as_of).days) / Decimal(total)))
