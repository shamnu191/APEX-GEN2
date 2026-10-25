"""Date-only Order/PO departure plans; never inferred from Shipment dates."""
from datetime import date, datetime
import re


def parse_planned_etd(value) -> date | None:
    """Optional ISO date without timezone conversion or invented defaults."""
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ValueError("Planned ETD must be a valid date in YYYY-MM-DD format.")
    value = value.strip()
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Planned ETD must be a valid date in YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("Planned ETD must be a valid calendar date.") from None


def resolve_order_planned_etd(po):
    """Return the saved order-level date and its explicit provenance.

    A requester/PO plan takes precedence. Older orders can already have a
    supplier-communicated order ETD on their canonical, one-to-one response.
    Read it without copying/backfilling historical data or querying Shipments.
    """
    planned = getattr(po, "planned_etd", None)
    if planned is not None:
        return planned, "ORDER_PLANNED_ETD"
    response = getattr(po, "supplier_response", None)
    supplier_etd = getattr(response, "etd", None) if response is not None else None
    if supplier_etd is not None:
        return supplier_etd, "SUPPLIER_RESPONSE_ETD"
    return None, "NOT_SET"


ORDER_ETD_SOURCE_LABELS = {
    "ORDER_PLANNED_ETD": "Order-level Planned ETD",
    "SUPPLIER_RESPONSE_ETD": "Supplier Response ETD (order-level)",
    "NOT_SET": "Order-level ETD not set",
}
