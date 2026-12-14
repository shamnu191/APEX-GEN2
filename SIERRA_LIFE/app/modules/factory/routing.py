"""Canonical, line-scoped local Factory eligibility and authorization."""
from __future__ import annotations

from sqlalchemy import and_, exists, false, or_, select

from SIERRA_LIFE.app.core.security import administrator_user_condition, module_permissions
from SIERRA_LIFE.app.core.models import User, UserModulePermission
from SIERRA_LIFE.app.core.workspaces import LIFE, access_state, workspace_entitled
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine
from SIERRA_LIFE.app.modules.procurement.local_routing import sierra_supplier_condition
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import exact_qty
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from .models import FactorySupplierAccess

FACTORY_PERMISSION = "factory_order_requests"
CONFIRMED_PERMISSION = "factory_confirmed_orders"
LOCAL_FACTORY_ROUTE = "LOCAL_FACTORY"


def require_factory_actor(actor, *, edit=False, permission_key=FACTORY_PERMISSION):
    if (not actor or not getattr(actor, "is_active", False)
            or getattr(actor, "access_status", "ACTIVE") != "ACTIVE"
            or not workspace_entitled(actor, LIFE)
            or not getattr(module_permissions(actor, permission_key), "edit" if edit else "view")):
        raise PermissionError("Factory order access is not authorized.")


def _membership_scope(user_id, supplier_id):
    """An explicit supplier configuration narrows the user's Factory role.

    Factory module permission is the default Sierra role. Historically the
    module could be granted without this optional second configuration, leaving
    its lists empty. Once scope has been configured, even revoked rows retain
    that explicit boundary; removing the final active grant must never broaden
    the account back to every Sierra supplier.
    """
    configured = exists(select(FactorySupplierAccess.id).where(
        FactorySupplierAccess.user_id == user_id,
    ).correlate_except(FactorySupplierAccess))
    assigned = exists(select(FactorySupplierAccess.id).where(
        FactorySupplierAccess.user_id == user_id,
        FactorySupplierAccess.supplier_id == supplier_id,
        FactorySupplierAccess.is_active.is_(True),
    ).correlate_except(FactorySupplierAccess))
    from SIERRA_LIFE.app.independent.database import target
    if target() == 'life':
        from SIERRA_LIFE.app.independent.models import LifeFactoryScope, IntercompanyMapping
        from SIERRA_LIFE.app.federation.models import LifeFactoryAccessPolicy
        policy = exists(select(LifeFactoryAccessPolicy.user_id).where(
            LifeFactoryAccessPolicy.user_id == user_id).correlate_except(LifeFactoryAccessPolicy))
        unrestricted = exists(select(LifeFactoryAccessPolicy.user_id).where(
            LifeFactoryAccessPolicy.user_id == user_id, LifeFactoryAccessPolicy.restricted.is_(False))
            .correlate_except(LifeFactoryAccessPolicy))
        old_boundary = exists(select(LifeFactoryScope.id).where(LifeFactoryScope.user_id == user_id).correlate_except(LifeFactoryScope))
        old_grant = exists(select(LifeFactoryScope.id).join(IntercompanyMapping,
            and_(IntercompanyMapping.origin_instance == LifeFactoryScope.source_instance,
                 IntercompanyMapping.table_name == 'suppliers',
                 IntercompanyMapping.external_id == LifeFactoryScope.external_supplier_id)).where(
            LifeFactoryScope.user_id == user_id, LifeFactoryScope.active.is_(True),
            IntercompanyMapping.local_id == supplier_id).correlate_except(LifeFactoryScope, IntercompanyMapping))
        return or_(and_(policy, or_(unrestricted, assigned)), and_(~policy, or_(and_(~configured, ~old_boundary), assigned, old_grant)))
    return or_(~configured, assigned)


def _active_sierra_scope(supplier_id):
    # A self-contained expression is safe when callers use another PO alias or
    # a literal Supplier ID, without requiring an implicit Supplier table join.
    return exists(select(Supplier.id).where(
        Supplier.id == supplier_id, Supplier.is_active.is_(True),
        sierra_supplier_condition(),
    ).correlate_except(Supplier))


def supplier_scope(actor, supplier_id=PurchaseOrder.supplier_id):
    """Current Factory role plus optional explicit canonical Supplier scope."""
    if (not actor or not getattr(actor, "is_active", False)
            or getattr(actor, "access_status", "ACTIVE") != "ACTIVE"
            or not workspace_entitled(actor, LIFE)):
        return false()
    eligible = _active_sierra_scope(supplier_id)
    from SIERRA_LIFE.app.independent.database import target
    if (actor.is_admin if target() == "life" else access_state(actor)["admin"]):
        return eligible
    if not any(module_permissions(actor, key).view for key in (FACTORY_PERMISSION, CONFIRMED_PERMISSION)):
        return false()
    return and_(eligible, _membership_scope(int(actor.id), supplier_id))


def factory_recipient_ids(supplier_id, *, po_id=None, permission_key=FACTORY_PERMISSION, permission_keys=None):
    """One SQL query; notification recipients obey the same live record scope.

    Callers requiring either Factory list permission can supply permission_keys;
    otherwise the established event's single permission remains authoritative.
    """
    keys = tuple(permission_keys) if permission_keys is not None else (permission_key,)
    if not keys or any(key not in (FACTORY_PERMISSION, CONFIRMED_PERMISSION) for key in keys):
        return ()
    from apex_runtime.submodule_access import activity_user_condition, filter_life_recipients
    permitted = or_(*(activity_user_condition('life', key, 'view') for key in keys))
    statement = select(User.id).where(User.is_active.is_(True), User.access_status == "ACTIVE",
        or_(administrator_user_condition(),permitted)).order_by(User.id)
    from SIERRA_LIFE.app.independent.database import target
    if target()=='life':
        # Historical notices can contain the entire PO's quantities or reply.
        # Their audience must see every issued line; administrators obey the
        # same active production-staff boundary as other users.
        if po_id is None:
            return ()
        from ..flow.common import factory_line_scope, po_scope
        issued=select(PurchaseOrderLine.id).where(
            PurchaseOrderLine.purchase_order_id==PurchaseOrder.id,
            PurchaseOrderLine.added_version<=PurchaseOrder.issued_version).correlate(PurchaseOrder,User)
        visible=factory_line_scope(PurchaseOrderLine.id,PurchaseOrderLine.item_id,User.id)
        permitted_order=select(PurchaseOrder.id).where(PurchaseOrder.id==po_id,
            PurchaseOrder.supplier_id==supplier_id,PurchaseOrder.id.in_(po_scope(User.id)),
            issued.where(visible).exists(),~issued.where(~visible).exists()).correlate(User)
        statement=statement.where(permitted_order.exists())
    else:
        statement=statement.where(_active_sierra_scope(int(supplier_id)),
            or_(administrator_user_condition(),_membership_scope(User.id,int(supplier_id))))
    candidates = tuple(int(value) for value in db.session.scalars(statement))
    return filter_life_recipients(candidates, keys, capability='view')


def factory_line_conditions(*, issued=True):
    conditions = [
        sierra_supplier_condition(),
        Supplier.is_active.is_(True),
    ]
    from SIERRA_LIFE.app.independent.database import target
    if target() == "life":
        from SIERRA_LIFE.app.independent.ownership import customer_order_ids
        from SIERRA_LIFE.app.independent.models import LifeCustomerOrder
        from ..flow.common import verified_healthcare_order
        verified=exists(select(LifeCustomerOrder.id).where(
            LifeCustomerOrder.purchase_order_id==PurchaseOrder.id,
            verified_healthcare_order(PurchaseOrder.id,LifeCustomerOrder.source_instance,
                                      LifeCustomerOrder.customer_id)).correlate(PurchaseOrder))
        conditions=[or_(verified,and_(*conditions))]
        conditions.append(PurchaseOrder.id.in_(customer_order_ids()))
    if issued:
        conditions.extend((PurchaseOrder.issued_version > 0,
                           PurchaseOrderLine.added_version <= PurchaseOrder.issued_version))
    return tuple(conditions)


def factory_parent_conditions(actor):
    """Equivalent issued-parent scope without multiplying or hydrating PO lines."""
    conditions = [PurchaseOrder.issued_version > 0]
    from SIERRA_LIFE.app.independent.database import target
    if target() == "life":
        if (not actor or not getattr(actor,'is_active',False) or
                getattr(actor,'access_status','ACTIVE')!='ACTIVE' or not workspace_entitled(actor,LIFE) or
                not any(module_permissions(actor,key).view for key in (FACTORY_PERMISSION,CONFIRMED_PERMISSION))):
            return [false()]
        from ..flow.common import factory_line_scope, po_scope
        visible = factory_line_scope(PurchaseOrderLine.id,PurchaseOrderLine.item_id,actor.id)
        issued = select(PurchaseOrderLine.id).where(
            PurchaseOrderLine.purchase_order_id==PurchaseOrder.id,
            PurchaseOrderLine.added_version<=PurchaseOrder.issued_version).correlate(PurchaseOrder)
        # Legacy parent pages contain complete historical replies/documents.
        # Keep them out when any issued line belongs to a different team.
        conditions.extend((PurchaseOrder.id.in_(po_scope(actor.id)),
                           issued.where(visible).exists(),~issued.where(~visible).exists()))
    else:
        conditions.append(supplier_scope(actor).is_(True))
    return tuple(conditions)


def factory_lines_statement(actor=None, *, po_ids=None, issued=True):
    stmt = (select(PurchaseOrderLine)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .join(Item, Item.id == PurchaseOrderLine.item_id)
            .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
            .where(*factory_line_conditions(issued=issued)))
    if actor is not None:
        from SIERRA_LIFE.app.independent.database import target
        if target()=='life':
            from ..flow.common import factory_line_scope, po_scope
            if (not getattr(actor,'is_active',False) or getattr(actor,'access_status','ACTIVE')!='ACTIVE' or
                    not workspace_entitled(actor,LIFE) or not any(module_permissions(actor,key).view
                        for key in (FACTORY_PERMISSION,CONFIRMED_PERMISSION))):
                return stmt.where(false())
            stmt = stmt.where(PurchaseOrder.id.in_(po_scope(actor.id)),
                factory_line_scope(PurchaseOrderLine.id,PurchaseOrderLine.item_id,actor.id))
        else:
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
    from ..flow.common import require_parent_visibility
    require_parent_visibility(actor,identifier)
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
