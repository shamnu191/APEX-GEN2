"""Workspace projection of the existing central notification records.

The controlled action identifies its destination; no duplicate notification or
business entity is created. Personal Tasks/System messages remain shared where
the canonical record has no workspace association.
"""
from sqlalchemy import and_, false, or_, select

from SIERRA_LIFE.app.core.workspaces import HEALTHCARE, LIFE, current_workspace, workspace_entitled
from .models import Notification

LIFE_ACTIONS = frozenset({"FACTORY_ORDER","FACTORY_DELIVERY"})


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
    delivery = Notification.source_type == "DELIVERY_REQUEST" if workspace == current_workspace() else false()
    return or_(managed, shared, delivery, and_(factory, Notification.source_id.in_(eligible_orders)))


def notification_open_predicate(user):
    """Old exact-record links can open either currently authorized workspace."""
    return or_(notification_workspace_predicate(user, HEALTHCARE),
               notification_workspace_predicate(user, LIFE))
