"""Submission eligibility; pending requests do not reserve or allocate stock."""
from collections import defaultdict

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement


def require_original_stock(requested_items, *, user=None):
    """Validate the complete request against one fresh shared-stock snapshot.

    Rows are (canonical Item, requested quantity, line label). Repeated PO lines
    for one Item consume the same shared pool. Lock Item IDs in the same order
    used by stock transfers and Warehouse proposals, then recalculate. This is
    an eligibility check, not a new reservation or a historical-request gate.
    """
    from .services import DeliveryRequestValidationError
    quantities = defaultdict(int)
    items = {}
    labels = defaultdict(list)
    for item, quantity, label in requested_items:
        item_id = int(item.id)
        items[item_id] = item
        quantities[item_id] += int(quantity)
        labels[item_id].append(str(label))
    if not quantities:
        return
    from ..items.stock_match import resolve
    aliases = resolve(quantities, lock=True)
    # Count once per distinct pool, keeping each PO line's labels for errors.
    demand = defaultdict(int)
    grouped = defaultdict(list)
    for key, qty in quantities.items():
        owner = min(aliases[key].intersection(quantities), default=key)
        demand[owner] += qty
        grouped[owner].extend(labels[key])
    labels = grouped
    quantities = demand
    available = {int(row.item_id): int(row.available_qty or 0)
                 for row in db.session.execute(available_by_item_statement(list(quantities), user=user))}
    failures = []
    unavailable = False
    for item_id, required in quantities.items():
        eligible = max(available.get(item_id, 0), 0)
        if required > eligible:
            unavailable = unavailable or eligible == 0
            item = items[item_id]
            failures.append(f"{item.item_code} · {item.item_name} ({', '.join(labels[item_id])}): "
                            f"Requested Quantity {required:,}; Eligible Available Quantity {eligible:,}.")
    if failures:
        # Keep the same locked snapshot and full/shared-pool validation for all
        # accounts. Only the explanation changes for Sales; quantities stay on
        # the server, including on failed/forged direct POSTs.
        from .stock_visibility import (
            can_view_request_stock, ORIGINAL_STOCK_UNAVAILABLE, ORIGINAL_STOCK_INSUFFICIENT,
        )
        if user is not None and not can_view_request_stock(user):
            raise DeliveryRequestValidationError(
                ORIGINAL_STOCK_UNAVAILABLE if unavailable else ORIGINAL_STOCK_INSUFFICIENT)
        raise DeliveryRequestValidationError(
            "Delivery Request cannot proceed. The requested item is unavailable or insufficient in stock "
            "and replacement is not allowed. " + " ".join(failures) +
            " Reduce the requested quantities to eligible amounts or allow replacement where applicable.")
