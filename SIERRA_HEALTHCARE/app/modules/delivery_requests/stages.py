"""One stage predicate for the three Healthcare request registers."""
from flask import request
from .models import DeliveryRequest as D
from .lifecycle import lifecycle_status_expression

GROUPS = {
    'response': ('PENDING', 'PENDING_DELIVERY_APPROVAL', 'RETURNED_FOR_EDIT',
                 'PENDING_WAREHOUSE_REVIEW', 'AWAITING_REQUESTER_RESPONSE',
                 'AWAITING_WAREHOUSE_REVISION', 'REVIEW', 'FULFILLMENT_REVIEW'),
    'delivery': ('ACCEPTED', 'AWAITING_DELIVERY', 'PARTIALLY_DELIVERED',
                 'APPROVED', 'CONVERTED_TO_BOOKING', 'PENDING_DELIVERY'),
    'delivered': ('COMPLETED', 'DELIVERED', 'RETURNED', 'PARTIALLY_RETURNED'),
    'cancelled': ('CANCELLED', 'REJECTED', 'REJECTED_BY_WAREHOUSE','EXPIRED',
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
    # Only current-cycle accepted/completed requests need the booking/physical
    # delivery calculation. Previous offers cannot override the current state.
    effective = lifecycle_status_expression(booking_cte_name='register_stage_bookings')
    return stmt.where(effective.in_(GROUPS[selected_stage()])).order_by(None).order_by(
        D.created_at.desc(), D.id.desc())

