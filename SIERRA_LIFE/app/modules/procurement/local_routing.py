"""One Sierra routing rule, based on the current canonical Supplier name."""
from __future__ import annotations


def is_sierra_supplier(supplier) -> bool:
    """Supplier identity and name decide routing; product text is irrelevant.

    Active status, user membership and PO lifecycle are separate authorization
    checks. The retained legacy ``is_sierra_factory`` flag is not a prerequisite.
    """
    from SIERRA_LIFE.app.independent.database import target
    from SIERRA_LIFE.app.independent.ownership import factory_context
    if target() == "life" and not factory_context(): return False
    return supplier is not None and "sierra" in str(getattr(supplier, "name", "") or "").casefold()


def sierra_supplier_condition(name_column=None):
    """SQL equivalent for bounded, permission-scoped PostgreSQL queries."""
    from SIERRA_LIFE.app.independent.database import target
    from SIERRA_LIFE.app.independent.ownership import factory_context, factory_projection_active
    if target() == "life" and not (factory_context() or factory_projection_active()):
        from sqlalchemy import false
        return false()
    if name_column is None:
        from SIERRA_LIFE.app.modules.suppliers.models import Supplier
        name_column = Supplier.name
    return name_column.ilike("%sierra%")


def route_for_item(item, supplier) -> str:
    # Keep the established call signature. PO/item eligibility is validated by
    # the caller; it must not become an extra manufacturer-based routing rule.
    from SIERRA_LIFE.app.independent.database import target
    if target() == "life": return "INTERNATIONAL"
    return "LOCAL_FACTORY" if is_sierra_supplier(supplier) else "INTERNATIONAL"


def is_placed(po) -> bool:
    return int(getattr(po, "issued_version", 0) or 0) > 0 or str(po.email_status) == "SENT"
