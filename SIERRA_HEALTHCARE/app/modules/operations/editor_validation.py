"""Editor input rules only; no new quantity/availability calculations."""
import re

MAX_QUANTITY = 9223372036854775807
_WHOLE = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.0{1,3})?\Z")

def normalize_quantity(value):
    """Return an exact int, accepting correctly grouped display quantities.

    Blank is never zero. Fractional units, malformed grouping, bool/NaN and
    out-of-BIGINT values are rejected before they can reach SQLAlchemy.
    """
    if value is None or isinstance(value, bool) or not str(value).strip():
        raise ValueError("Quantity is required. Enter a whole number; blank is not zero.")
    raw = str(value).strip()
    if len(raw) > 40 or not _WHOLE.fullmatch(raw):
        raise ValueError("Enter a valid whole quantity, for example 1500 or 1,500. Fractional quantities are not supported.")
    number = int(raw.replace(",", "").split(".")[0])
    if number > MAX_QUANTITY:
        raise ValueError("Quantity exceeds the supported whole-number range.")
    return number


def error_field(message):
    text = str(message).lower()
    if "po type" in text:
        return "po_type_id"
    if "asn po" in text:
        return "marketplace_asn_po"
    if any(word in text for word in ("quantity", "invoic", "commitment", "booked", "on-hold")):
        return "quantity"
    if "price" in text or "vat" in text:
        return "price_wo_vat"
    if "schedule" in text:
        return "schedule_date"
    if "delivery location" in text:
        return "delivery_location"
    return None
