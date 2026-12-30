"""One stage predicate for the three Healthcare request registers."""
from flask import request
from .models import DeliveryRequest as D

GROUPS = {
    'response': ('PENDING_ASN_BOOKING', 'ASN_EDIT_REQUIRED', 'PENDING', 'PENDING_DELIVERY_APPROVAL', 'RETURNED_FOR_EDIT',
                 'PENDING_WAREHOUSE_REVIEW', 'AWAITING_REQUESTER_RESPONSE',
                 'AWAITING_WAREHOUSE_REVISION', 'REVIEW', 'FULFILLMENT_REVIEW'),
    'delivery': ('ASN_DIRECT_SENT','ASN_RESPONDED','ACCEPTED', 'AWAITING_DELIVERY', 'PARTIALLY_DELIVERED',
                 'APPROVED', 'CONVERTED_TO_BOOKING', 'PENDING_DELIVERY'),
    'delivered': ('COMPLETED', 'DELIVERED', 'RETURNED', 'PARTIALLY_RETURNED'),
    'cancelled': ('ASN_DECLINED','CANCELLED', 'REJECTED', 'REJECTED_BY_WAREHOUSE','EXPIRED',
                  'RELEASED','CLOSED','NOT_DELIVERED','UNABLE_TO_SUPPLY'),
}

def selected_stage():
    stage = request.args.get('request_stage')
    if stage in GROUPS:
        return stage
    # Legacy detail-filter links should open the matching group.
    raw = request.args.get('status', '').upper()
    if request.endpoint == 'delivery_requests.list_requests' and raw == 'APPROVED':
        return 'delivery'
    if request.endpoint != 'delivery_requests.approval_list':
        return next((key for key, statuses in GROUPS.items() if raw in statuses), 'response')
    return 'cancelled' if raw == 'REJECTED' else 'response'

def staged(stmt):
    # Facets, lookups and report filters use the same set-wise status rules.
    # Keep the original joins so callers may still project approval fields.
    from .register_page import _filtered
    from ...extensions import db
    from sqlalchemy import select
    db.session.connection().exec_driver_sql('SET LOCAL jit = off')
    matches = _filtered(stmt, '', False, '').subquery()
    return stmt.where(D.id.in_(select(matches.c.id))).order_by(None).order_by(
        D.created_at.desc(), D.id.desc())

