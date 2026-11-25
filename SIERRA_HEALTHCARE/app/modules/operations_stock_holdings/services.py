"""Quantity-first validation around the existing atomic Holding service."""
from collections import defaultdict
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import HoldingError, whole
from .models import OperationsStockHoldingOrigin
from .rules import normalize_draft, validate_fefo
from .queries import source_rows


def require_origin(holding_id):
    row = db.session.get(OperationsStockHoldingOrigin, whole(holding_id, "Holding"))
    if row is None:
        raise HoldingError("Operations Stock Holding was not found.")
    return row


def validate_selection(warehouse_id, targets, entries, *, complete=True):
    warehouse = db.session.get(Warehouse, warehouse_id)
    if not warehouse or not warehouse.is_active:
        raise HoldingError("Select an active Warehouse.")
    ids = set(db.session.scalars(select(Item.id).where(Item.id.in_(targets), Item.is_active.is_(True))))
    if ids != set(targets):
        raise HoldingError("One or more Items are missing or inactive. Review the prepared Items.")
    grouped = defaultdict(list)
    for row in source_rows(warehouse_id, tuple(targets)):
        grouped[int(row["item_id"])].append(row)
    return validate_fefo(grouped, targets, entries, complete=complete)


def check_draft(*, warehouse_id, items, lines, complete=False):
    targets, entries = normalize_draft(items, lines)
    selected = validate_selection(whole(warehouse_id, "Warehouse"), targets, entries, complete=complete)
    return {str(iid): {"required": str(qty), "selected": str(selected[iid]), "remaining": str(qty-selected[iid])}
            for iid, qty in targets.items()}
