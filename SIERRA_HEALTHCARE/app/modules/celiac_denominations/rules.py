"""Exact decimal validation; no browser rounding or implicit UOM conversion."""
from decimal import Decimal, InvalidOperation

BOX_TYPES = {"BIG_BOX": "Big Box", "SMALL_BOX": "Small Box"}
MAX_QUANTITY = 9223372036854775807
CANONICAL_UOM = "PCS"


def box_type(value):
    if not isinstance(value, str) or value not in BOX_TYPES:
        raise ValueError("Please select Big Box or Small Box.")
    return value


def denomination_value(value, *, is_required=True, unit_of_measure=CANONICAL_UOM):
    # The current Item/Sales/Inventory model has no alternate UOM or conversion
    # master: canonical stock quantities are whole PCS. Do not invent a ratio.
    if unit_of_measure != CANONICAL_UOM:
        raise ValueError("Invalid Unit of Measure conversion. Celiac stock uses whole PCS.")
    if not isinstance(is_required, bool):
        raise ValueError("Choose whether this item is required for the selected box.")
    if value is None or isinstance(value, str) and not value.strip():
        if not is_required:
            raise ValueError("A non-required item must explicitly have denomination 0.")
        return None
    if isinstance(value, bool):
        raise ValueError("Enter a valid whole PCS denomination.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Enter a valid whole PCS denomination.") from None
    if not number.is_finite() or number < 0 or number > MAX_QUANTITY:
        raise ValueError("Denomination must be a non-negative quantity within the supported range.")
    if number != number.to_integral_value():
        raise ValueError("PCS requires whole quantities; decimal denominations cannot be converted or rounded.")
    if number == 0 and is_required:
        raise ValueError("Zero is permitted only when this item is explicitly marked Not Required for this box.")
    if number > 0 and not is_required:
        raise ValueError("A Not Required item must have denomination 0.")
    return number


def requested_quantity(denomination, multiplier, *, is_required=True, unit_of_measure=CANONICAL_UOM):
    number = denomination_value(denomination, is_required=is_required, unit_of_measure=unit_of_measure)
    if number is None:
        raise ValueError("Denomination is not configured.")
    if isinstance(multiplier, bool) or not str(multiplier).isdigit() or not 0 <= int(multiplier) <= MAX_QUANTITY:
        raise ValueError("The requested category count must be a non-negative whole number within the supported range.")
    result = number * int(multiplier)
    if result > MAX_QUANTITY:
        raise ValueError("Calculated Requested Quantity exceeds the supported quantity range.")
    # All checks occur before the exact conversion to the existing BIGINT engine.
    return int(result)
