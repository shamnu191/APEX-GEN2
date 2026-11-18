"""Department scope is a second authorization fence, never a confirmation.

An explicit item mapping supplies the department on new/unassigned PO lines.
Existing line assignments and canonical confirmation quantities are preserved.
All functions use the caller's Life session and leave transaction ownership to
the established Factory or signed integration service.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.security import module_permissions
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.independent.database import target
from SIERRA_LIFE.app.independent.models import LifeCustomerOrder
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, exact_qty
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine
from .department_models import FactoryDepartmentAccess, FactoryItemDepartment, FactoryLineDepartment
from .routing import FACTORY_PERMISSION, CONFIRMED_PERMISSION, authorized_factory_po, require_factory_actor

DEPARTMENTS = {"BAKERY": "Bakery", "LIQUID_FORMULA": "Liquid Formula", "POWDER": "Powder"}


def _require_life():
    if target() != "life":
        raise PermissionError("Factory department decisions belong to Sierra Life.")


def require_department_administrator(actor):
    _require_life()
    require_factory_actor(actor, edit=True)
    if not getattr(actor, "is_admin", False):
        raise PermissionError("A Factory Administrator must configure departments and team access.")


def _ids(values):
    try:
        result = sorted({exact_qty(v, "PO Line", positive=True) for v in values})
    except (TypeError, ValueError):
        raise ConfirmationValidationError("Select valid Factory PO lines.") from None
    if not result or len(result) > 10000:
        raise ConfirmationValidationError("Select at least one valid Factory PO line.")
    return result


def _editable(actor):
    return any(module_permissions(actor, key).edit for key in (FACTORY_PERMISSION, CONFIRMED_PERMISSION))


def _grants(actor, *, lock=False):
    stmt = select(FactoryDepartmentAccess).where(FactoryDepartmentAccess.user_id == actor.id).order_by(FactoryDepartmentAccess.department_code)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return {r.department_code for r in db.session.scalars(stmt) if r.is_active}


def department_context(actor, line_ids):
    """Display-only context; mutation authorization is always repeated below."""
    identifiers = sorted({int(v) for v in line_ids})
    if not identifiers:
        return {}
    _require_life()
    rows = {r.purchase_order_line_id: r for r in db.session.scalars(select(FactoryLineDepartment).where(FactoryLineDepartment.purchase_order_line_id.in_(identifiers)))}
    editable = bool(actor and _editable(actor))
    admin = bool(editable and getattr(actor, "is_admin", False))
    grants = _grants(actor) if editable and not admin else set()
    return {identifier: {
        "department_code": rows[identifier].department_code if identifier in rows else None,
        "department_label": DEPARTMENTS[rows[identifier].department_code] if identifier in rows else "Unassigned",
        "can_respond": bool(editable and identifier in rows and (admin or rows[identifier].department_code in grants)),
        "assignment_version": int(rows[identifier].version) if identifier in rows else 0,
    } for identifier in identifiers}


def require_department_lines(actor, po_id, line_ids):
    """Lock and authorize exactly the selected canonical lines of one parent."""
    _require_life()
    identifiers = _ids(line_ids)
    permission = FACTORY_PERMISSION if module_permissions(actor, FACTORY_PERMISSION).edit else CONFIRMED_PERMISSION
    po = authorized_factory_po(actor, po_id, edit=True, lock=True, permission_key=permission)
    lines = list(db.session.scalars(select(PurchaseOrderLine).where(
        PurchaseOrderLine.purchase_order_id == po.id,
        PurchaseOrderLine.id.in_(identifiers),
        PurchaseOrderLine.added_version <= po.issued_version,
    ).order_by(PurchaseOrderLine.id).with_for_update().execution_options(populate_existing=True)))
    if {r.id for r in lines} != set(identifiers):
        raise ConfirmationValidationError("One or more selected lines do not belong to this issued Factory order.")
    assignments = list(db.session.scalars(select(FactoryLineDepartment).where(
        FactoryLineDepartment.purchase_order_line_id.in_(identifiers)
    ).order_by(FactoryLineDepartment.purchase_order_line_id).with_for_update().execution_options(populate_existing=True)))
    if {r.purchase_order_line_id for r in assignments} != set(identifiers):
        raise ConfirmationValidationError("Assign a department to every selected line in Department Routing before submitting a Factory response.")
    if not getattr(actor, "is_admin", False):
        grants = _grants(actor, lock=True)
        if any(r.department_code not in grants for r in assignments):
            raise PermissionError("You may respond only to lines assigned to your authorized Factory departments.")
    return assignments


def require_parent_decision_scope(actor, po, action):
    """Existing parent review remains administrative; it confirms no quantity.

An administrator can review an unassigned order. A team member needs every
department on the parent before performing an order-wide Accept/Reject/Edit.
"""
    _require_life()
    require_factory_actor(actor, edit=True)
    if getattr(actor, "is_admin", False):
        return
    line_ids = list(db.session.scalars(select(PurchaseOrderLine.id).where(
        PurchaseOrderLine.purchase_order_id == po.id,
        PurchaseOrderLine.added_version <= po.issued_version,
    ).order_by(PurchaseOrderLine.id)))
    require_department_lines(actor, po.id, line_ids)


def route_order_lines(po_id, actor_id=None, *, lock=True):
    """Snapshot configured product departments onto previously unassigned lines.

No guessing from product names, historical backfill, parent duplication or
confirmation is performed. A master change affects future assignments only.
"""
    _require_life()
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    po = db.session.scalar(stmt)
    if po is None or db.session.scalar(select(LifeCustomerOrder.id).where(LifeCustomerOrder.purchase_order_id == po.id)) is None:
        raise LookupError("The canonical Sierra Life customer order was not found.")
    line_stmt = select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id).order_by(PurchaseOrderLine.id)
    if lock:
        line_stmt = line_stmt.with_for_update().execution_options(populate_existing=True)
    lines = list(db.session.scalars(line_stmt))
    existing = set(db.session.scalars(select(FactoryLineDepartment.purchase_order_line_id).where(
        FactoryLineDepartment.purchase_order_line_id.in_([line.id for line in lines])))) if lines else set()
    item_ids = {line.item_id for line in lines if line.id not in existing}
    configured = {r.item_id: r.department_code for r in db.session.scalars(select(FactoryItemDepartment).where(FactoryItemDepartment.item_id.in_(item_ids)))} if item_ids else {}
    added = []
    for line in lines:
        if line.id not in existing and line.item_id in configured:
            row = FactoryLineDepartment(purchase_order_line_id=line.id, department_code=configured[line.item_id], created_by=actor_id)
            db.session.add(row)
            added.append({"purchase_order_line_id": str(line.id), "department_code": row.department_code})
    if added:
        db.session.flush()
        from .references import factory_order_references
        add_audit_event(module="factory", action="factory_departments_routed",
            summary=f"Departments assigned to {len(added)} line(s) of {po.po_ref}.",
            entity_type="purchase_order", entity_id=po.id, reference=po.po_ref, actor_id=actor_id,
            metadata={**factory_order_references(po), "lines": added})
    return added


def _reason(value):
    value = str(value or "").strip()
    if not value or len(value) > 1000:
        raise ConfirmationValidationError("Enter a reason of 1 to 1,000 characters.")
    return value


def configure_item(actor, item_id, department_code, expected_version, reason):
    require_department_administrator(actor)
    reason = _reason(reason)
    if department_code not in DEPARTMENTS:
        raise ConfirmationValidationError("Select Bakery, Liquid Formula or Powder.")
    # Configuration locks the item only; routing obtains PO/line locks in its
    # own transaction, avoiding a configuration/decision lock-order inversion.
    item = db.session.scalar(select(Item).where(Item.id == item_id).with_for_update())
    if item is None or not item.is_active:
        raise LookupError("The active Factory item was not found.")
    row = db.session.scalar(select(FactoryItemDepartment).where(FactoryItemDepartment.item_id == item.id).with_for_update().execution_options(populate_existing=True))
    if str(expected_version) != str(int(row.version) if row else 0):
        raise ConfirmationConflictError("This product's department changed. Refresh Department Routing before editing it.")
    before = row.department_code if row else None
    if before == department_code:
        return row
    if row is None:
        row = FactoryItemDepartment(item_id=item.id, department_code=department_code, created_by=actor.id, updated_by=actor.id)
        db.session.add(row)
    else:
        row.department_code = department_code
        row.version += 1
        row.updated_by = actor.id
        row.updated_at = utcnow()
    db.session.flush()
    add_audit_event(module="factory", action="factory_item_department_updated",
        summary=f"{item.item_code} assigned to {DEPARTMENTS[department_code]} for future line routing.",
        entity_type="item", entity_id=item.id, reference=item.item_ref, actor_id=actor.id,
        metadata={"before": before, "after": department_code, "version": int(row.version), "reason": reason})
    return row


def access_snapshot(rows):
    values = sorted((r.department_code, bool(r.is_active), int(r.version)) for r in rows)
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def configure_access(actor, user_id, department_codes, expected_version, reason):
    require_department_administrator(actor)
    reason = _reason(reason)
    if not isinstance(department_codes, (list, tuple, set)) or not set(department_codes) <= set(DEPARTMENTS):
        raise ConfirmationValidationError("Select valid Factory departments.")
    # FOR NO KEY UPDATE serializes grant configuration without blocking the
    # actor's FK KEY SHARE acquired by a concurrent decision/audit insertion.
    subject = db.session.scalar(select(User).where(User.id == user_id).with_for_update(key_share=True))
    if subject is None or not subject.is_active or subject.access_status != "ACTIVE" or not subject.is_factory_account:
        raise LookupError("An active Sierra Life Factory user is required.")
    rows = list(db.session.scalars(select(FactoryDepartmentAccess).where(FactoryDepartmentAccess.user_id == subject.id)
        .order_by(FactoryDepartmentAccess.department_code).with_for_update().execution_options(populate_existing=True)))
    if expected_version != access_snapshot(rows):
        raise ConfirmationConflictError("This user's department access changed. Refresh Department Routing before editing it.")
    before = sorted(r.department_code for r in rows if r.is_active)
    requested = set(department_codes)
    if requested and not any(module_permissions(subject, key).edit for key in (FACTORY_PERMISSION, CONFIRMED_PERMISSION)):
        raise ConfirmationValidationError("Grant the user Factory edit permission in centralized administration before assigning department access.")
    if set(before) == requested:
        return rows
    current = {r.department_code: r for r in rows}
    for code in sorted(set(current) | requested):
        row = current.get(code)
        if row is None:
            row = FactoryDepartmentAccess(user_id=subject.id, department_code=code, is_active=True, created_by=actor.id, updated_by=actor.id)
            db.session.add(row)
        elif row.is_active != (code in requested):
            row.is_active = code in requested
            row.version += 1
            row.updated_by = actor.id
            row.updated_at = utcnow()
    add_audit_event(module="factory", action="factory_department_access_updated",
        summary=f"Factory department access updated for {subject.username}.",
        entity_type="user", entity_id=subject.id, actor_id=actor.id,
        metadata={"before": before, "after": sorted(requested), "reason": reason})
    return rows
