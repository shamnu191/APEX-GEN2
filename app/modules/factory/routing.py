"""Canonical, line-scoped local Factory eligibility and authorization."""
from __future__ import annotations

from sqlalchemy import exists, false, select

from app.core.security import module_permissions
from app.extensions import db
from app.modules.items.models import Item
from app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine
from app.modules.procurement.local_routing import sierra_supplier_condition
from app.modules.procurement.confirmation_rules import exact_qty
from app.modules.suppliers.models import Supplier
from .models import FactorySupplierAccess

FACTORY_PERMISSION = "factory_order_requests"
CONFIRMED_PERMISSION = "factory_confirmed_orders"
LOCAL_FACTORY_ROUTE = "LOCAL_FACTORY"


def require_factory_actor(actor, *, edit=False, permission_key=FACTORY_PERMISSION):
    if (not actor or not getattr(actor, "is_active", False)
            or getattr(actor, "access_status", "ACTIVE") != "ACTIVE"
            or not getattr(module_permissions(actor, permission_key), "edit" if edit else "view")):
        raise PermissionError("Factory order access is not authorized.")


def supplier_scope(actor, supplier_id=PurchaseOrder.supplier_id):
    """Use a normalized supplier membership in every Factory query."""
    if not actor or not getattr(actor, "is_active", False):
        return false()
    if getattr(actor, "is_admin", False):
        return sierra_supplier_condition()
    return exists(select(FactorySupplierAccess.id).where(
        FactorySupplierAccess.user_id == int(actor.id),
        FactorySupplierAccess.supplier_id == supplier_id,
        FactorySupplierAccess.is_active.is_(True),
    ))


def factory_line_conditions(*, issued=True):
    conditions = [
        sierra_supplier_condition(),
        Supplier.is_active.is_(True),
    ]
    if issued:
        conditions.extend((PurchaseOrder.issued_version > 0,
                           PurchaseOrderLine.added_version <= PurchaseOrder.issued_version))
    return tuple(conditions)


def factory_lines_statement(actor=None, *, po_ids=None, issued=True):
    stmt = (select(PurchaseOrderLine)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .join(Item, Item.id == PurchaseOrderLine.item_id)
            .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
            .where(*factory_line_conditions(issued=issued)))
    if actor is not None:
        stmt = stmt.where(supplier_scope(actor))
    if po_ids is not None:
        stmt = stmt.where(PurchaseOrderLine.purchase_order_id.in_(tuple(po_ids)))
    return stmt


def authorized_factory_po(actor, po_id, *, edit=False, lock=False, permission_key=FACTORY_PERMISSION):
    require_factory_actor(actor, edit=edit, permission_key=permission_key)
    try:
        identifier = exact_qty(po_id, "Purchase Order", positive=True)
    except ValueError as exc:
        raise LookupError("Purchase Order was not found.") from exc
    eligible = factory_lines_statement(actor, po_ids=(identifier,)).with_only_columns(PurchaseOrderLine.id)
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == identifier, exists(eligible))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    po = db.session.execute(stmt).scalar_one_or_none()
    if po is None:
        if db.session.execute(select(PurchaseOrder.id).where(PurchaseOrder.id == identifier)).scalar_one_or_none() is None:
            raise LookupError("Purchase Order was not found.")
        raise PermissionError("This Purchase Order is not available in your Factory scope.")
    return po
