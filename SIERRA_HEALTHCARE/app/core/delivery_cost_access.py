"""Read/access policy for the existing Delivery Cost representation.

No prices or quantities are changed. An Item named exactly Delivery Cost, or
an itemless historical SERVICE line explicitly marked Delivery Cost, is an
internal Staff record. Callers must still enforce their existing module/action
permissions; Staff identity alone does not grant access to any endpoint.
"""
from __future__ import annotations

import re

from sqlalchemy import and_, func, or_, true


_ITEM_LABEL = re.compile(r"\s*delivery\s+cost\s*", re.IGNORECASE)
_SERVICE_MARKER = re.compile(r"(?<!\w)delivery\s+cost(?!\w)", re.IGNORECASE)
_ITEM_SQL_PATTERN = r"^[[:space:]]*delivery[[:space:]]+cost[[:space:]]*$"
_SERVICE_SQL_PATTERN = r"(^|[^[:alnum:]_])delivery[[:space:]]+cost([^[:alnum:]_]|$)"


def delivery_cost_allowed(user) -> bool:
    """Staff/Admin identity gate, additional to established View/Edit rights."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "access_status", "ACTIVE") == "ACTIVE"
        and (getattr(user, "is_admin", False) or getattr(user, "staff_access", False))
    )


def is_delivery_cost_label(value) -> bool:
    return bool(_ITEM_LABEL.fullmatch(str(value or "")))


def is_delivery_cost_item(item) -> bool:
    return bool(item is not None and is_delivery_cost_label(getattr(item, "item_name", "")))


def is_delivery_cost_operations_line(line) -> bool:
    if getattr(line, "item_id", None) is not None:
        return is_delivery_cost_item(getattr(line, "item", None))
    return bool(
        str(getattr(line, "item_type", "") or "").strip().upper() == "SERVICE"
        and _SERVICE_MARKER.search(str(getattr(line, "product_description", "") or ""))
    )


def delivery_cost_item_predicate(item_model=None):
    """SQL equivalent of the exact canonical Item label test; alias-safe."""
    if item_model is None:
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        item_model = Item
    return func.coalesce(item_model.item_name, "").op("~*")(_ITEM_SQL_PATTERN)


def delivery_cost_operations_line_predicate(line_model=None):
    if line_model is None:
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        line_model = OperationsOrderLine
    return or_(
        line_model.item.has(delivery_cost_item_predicate()),
        and_(
            line_model.item_id.is_(None),
            func.upper(func.trim(func.coalesce(line_model.item_type, ""))) == "SERVICE",
            func.coalesce(line_model.product_description, "").op("~*")(_SERVICE_SQL_PATTERN),
        ),
    )


def item_cost_visibility_predicate(user, item_model=None):
    return true() if delivery_cost_allowed(user) else ~delivery_cost_item_predicate(item_model)


def operations_cost_visibility_predicate(user, line_model=None):
    return true() if delivery_cost_allowed(user) else ~delivery_cost_operations_line_predicate(line_model)
