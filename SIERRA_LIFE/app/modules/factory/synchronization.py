"""Local mapping and durable outbox status for customer-facing Factory decisions.

This module never calls Healthcare or opens its database. Customer notifications
are created by Healthcare's authenticated inbox transaction after delivery.
"""
from sqlalchemy import func, select

from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.independent.models import (
    IntercompanyMapping, IntercompanyOutbox, IntercompanyPeer, LifeCustomer, LifeCustomerOrder,
)
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrderLine


def intercompany_customer_order(po_id):
    return db.session.scalar(select(LifeCustomerOrder).join(LifeCustomer).where(
        LifeCustomerOrder.purchase_order_id == int(po_id), LifeCustomer.intercompany.is_(True)))


def require_customer_identity(po, line_ids=()):
    """Resolve explicit imported IDs; display references are never primary keys."""
    customer = intercompany_customer_order(po.id)
    if customer is None:
        return None
    peer = db.session.get(IntercompanyPeer, 'healthcare')
    mapping = db.session.scalar(select(IntercompanyMapping).where(
        IntercompanyMapping.table_name == 'purchase_orders', IntercompanyMapping.local_id == po.id,
        IntercompanyMapping.origin_instance == customer.source_instance))
    if (not peer or peer.instance_id != customer.source_instance or mapping is None
            or not str(customer.customer_order_reference or '').strip()):
        raise ConfirmationConflictError('The original customer order mapping is incomplete. Ask an administrator to reconcile the signed integration before saving a decision.')
    ids = {int(value) for value in line_ids}
    if ids:
        owned = set(db.session.scalars(select(PurchaseOrderLine.id).where(
            PurchaseOrderLine.purchase_order_id == po.id, PurchaseOrderLine.id.in_(ids))))
        mapped = set(db.session.scalars(select(IntercompanyMapping.local_id).where(
            IntercompanyMapping.table_name == 'purchase_order_lines',
            IntercompanyMapping.origin_instance == customer.source_instance,
            IntercompanyMapping.local_id.in_(ids))))
        if owned != ids or mapped != ids:
            raise ConfirmationConflictError('A selected customer PO line has no verified canonical integration mapping. Nothing was saved; ask an administrator to reconcile the order.')
    return customer, mapping


def synchronization_state(po_id):
    """Report actual acknowledgement; saving a local action is not delivery."""
    customer = intercompany_customer_order(po_id)
    if customer is None:
        return {'state': 'not_required', 'pending': False, 'event_id': None}
    mapping = db.session.scalar(select(IntercompanyMapping).where(
        IntercompanyMapping.table_name == 'purchase_orders', IntercompanyMapping.local_id == int(po_id),
        IntercompanyMapping.origin_instance == customer.source_instance))
    if mapping is None:
        return {'state': 'mapping_required', 'pending': True, 'event_id': None}
    stream = f'{mapping.origin_instance}:po:{mapping.external_id}'
    latest = db.session.scalar(select(IntercompanyOutbox).where(IntercompanyOutbox.stream == stream)
        .order_by(IntercompanyOutbox.revision.desc()).limit(1))
    pending = bool(db.session.scalar(select(func.count()).select_from(IntercompanyOutbox).where(
        IntercompanyOutbox.stream == stream, IntercompanyOutbox.acknowledged_at.is_(None))))
    return {'state': 'pending' if pending else 'acknowledged' if latest else 'not_queued',
        'pending': pending, 'event_id': latest.event_id if latest else None,
        'revision': int(latest.revision) if latest else None,
        'acknowledged_at': latest.acknowledged_at.isoformat() if latest and latest.acknowledged_at else None}


def decision_sync_message(sync):
    if sync['state'] == 'pending':
        return 'Decision saved — Healthcare synchronization pending.'
    if sync['state'] == 'acknowledged':
        return 'Healthcare has acknowledged the saved decision.'
    return ''
