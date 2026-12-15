"""Workspace projection of the existing central notification records.

The controlled action identifies its destination; no duplicate notification or
business entity is created. Personal Tasks/System messages remain shared where
the canonical record has no workspace association.
"""
from sqlalchemy import and_, false, func, or_, select

from SIERRA_LIFE.app.core.workspaces import HEALTHCARE, LIFE, current_workspace, workspace_entitled
from .models import Notification

LIFE_ACTIONS = frozenset({"FACTORY_ORDER","FACTORY_DELIVERY","FACTORY_DISPATCH_REQUEST"})


def _warehouse_notice_scope(user):
    """Positively scope warehouse targets without changing purchasing routing.

    Generic notification routes normally exclude customer orders through the
    independent ORM ownership fence. These nested identity-only reads must use
    the local tables so that fence does not contradict the warehouse's explicit
    customer-order scope. The verified peer, supplier and customer conditions
    are the same as ``warehouse_work_scope``; no broad ORM exemption is added.
    """
    from SIERRA_LIFE.app.core.security import module_permissions
    from SIERRA_LIFE.app.independent.models import LifeCustomerOrder
    from SIERRA_LIFE.app.modules.factory.routing import _membership_scope
    from SIERRA_LIFE.app.modules.flow.common import customer_scope, verified_healthcare_order
    from SIERRA_LIFE.app.modules.flow.delivery import FactoryDeliveryRequest
    from SIERRA_LIFE.app.modules.flow.models import Work
    from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder

    shipping = module_permissions(user, 'flow_shipping').view
    requests = module_permissions(user, 'flow_dispatch_requests').view
    if not shipping and not requests:
        return false()
    po = PurchaseOrder.__table__.c
    order = LifeCustomerOrder.__table__.c
    work = Work.__table__.c
    delivery = FactoryDeliveryRequest.__table__.c
    customer = customer_scope(order.customer_id, user.id)
    allowed = select(po.id).join(LifeCustomerOrder.__table__, order.purchase_order_id == po.id).where(
        customer,
        or_(verified_healthcare_order(po.id, order.source_instance, order.customer_id),
            and_(_membership_scope(user.id, po.supplier_id), customer)),
    ).distinct().correlate(None)
    legal_work = select(work.id).where(work.po_id.in_(allowed)).correlate(None)
    legal_orders = select(work.po_id).where(work.po_id.in_(allowed)).correlate(None)
    legal_requests = select(delivery.id).where(delivery.work_id.in_(legal_work)).correlate(None)
    return or_(
        and_(Notification.target_action == 'FACTORY_DELIVERY', Notification.source_id.in_(legal_orders))
            if shipping else false(),
        and_(Notification.target_action == 'FACTORY_DISPATCH_REQUEST', Notification.source_id.in_(legal_requests))
            if requests else false(),
    )


def notification_destination_workspace(row):
    if getattr(row, "action_provider", None):
        return current_workspace()
    # Delivery records and their IDs belong to this independent business DB.
    if row.source_type == "DELIVERY_REQUEST" or str(row.target_action or "").startswith("DELIVERY_"):
        return current_workspace()
    if row.target_action in LIFE_ACTIONS:
        return LIFE
    if row.source_type in {"TASK", "SYSTEM"} or row.target_action == "TASK_DETAIL":
        return None
    return HEALTHCARE


def notification_workspace_predicate(user, workspace=None):
    workspace = workspace or current_workspace()
    if not workspace_entitled(user, workspace):
        return false()
    managed = Notification.action_provider.is_not(None) if workspace == current_workspace() else false()
    factory = Notification.target_action.in_(tuple(sorted(LIFE_ACTIONS)))
    if workspace == HEALTHCARE:
        return or_(managed, ~factory)
    if workspace != LIFE:
        return false()
    from SIERRA_LIFE.app.modules.factory.routing import factory_parent_conditions
    from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
    # Stored legacy messages may include parent totals or another team's reply.
    # Recheck their complete parent scope on every list/open after revocation.
    eligible_orders = select(PurchaseOrder.id).where(*factory_parent_conditions(user))
    shared = and_(~factory, or_(Notification.source_type.in_(("TASK", "SYSTEM")),
                               Notification.target_action == "TASK_DETAIL"))
    # Retain historical legacy Delivery Request messages in PostgreSQL while
    # removing that retired Life operational feed and duplicate reminders.
    retired = or_(Notification.source_type == 'DELIVERY_REQUEST',
        func.coalesce(Notification.target_action, '').startswith('DELIVERY_'),
        func.coalesce(Notification.action_provider, '').in_(
            ('delivery_requests.sales','delivery_requests.approval','delivery_requests.warehouse')))
    warehouse_notice = _warehouse_notice_scope(user)
    return and_(~retired, or_(managed, shared, warehouse_notice,
        and_(Notification.target_action == 'FACTORY_ORDER', Notification.source_id.in_(eligible_orders))))


def notification_open_predicate(user):
    """Old exact-record links can open either currently authorized workspace."""
    return or_(notification_workspace_predicate(user, HEALTHCARE),
               notification_workspace_predicate(user, LIFE))
