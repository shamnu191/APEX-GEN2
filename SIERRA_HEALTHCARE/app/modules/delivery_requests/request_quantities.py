"""Remaining original request need across controlled delivery cycles.

The first requested quantities and Celiac denomination snapshot are historical
facts.  A fresh response may prepare only the part not already physically
fulfilled in a previous cycle; this is separate from invoice quantities.
"""
from sqlalchemy import case, func, select
from SIERRA_HEALTHCARE.app.extensions import db


def prior_delivered_quantities(row):
    row = getattr(row, 'request', row)
    cycle = int(row.workflow_cycle or 1)
    if cycle <= 1:
        return {}
    cache = getattr(row, '_prior_delivered_cycle_quantities', None)
    if cache and cache[0] == cycle:
        return cache[1]
    from .models import DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    if row.is_private:
        amounts = db.session.execute(select(DeliveryRequestOfferLine.delivery_request_line_id,
            func.sum(DeliveryRequestOfferLine.delivered_coverage_qty))
            .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
            .where(DeliveryRequestOffer.delivery_request_id == row.id,
                   DeliveryRequestOffer.workflow_cycle < cycle)
            .group_by(DeliveryRequestOfferLine.delivery_request_line_id))
    else:
        amounts = db.session.execute(select(OperationsBooking.source_delivery_request_line_id,
            func.sum(case((OperationsBooking.status.in_(('DELIVERED', 'RETURNED')), OperationsBooking.booked_qty),
                else_=OperationsBooking.delivered_coverage_qty)))
            .join(DeliveryRequestLine, DeliveryRequestLine.id == OperationsBooking.source_delivery_request_line_id)
            .where(DeliveryRequestLine.delivery_request_id == row.id,
                   OperationsBooking.source_workflow_cycle < cycle)
            .group_by(OperationsBooking.source_delivery_request_line_id))
    values = {int(identity): int(quantity or 0) for identity, quantity in amounts}
    row._prior_delivered_cycle_quantities = (cycle, values)
    return values


def response_requested_quantity(line):
    parent = getattr(line, 'delivery_request', None)
    if parent is None:
        return int(line.requested_qty)
    delivered = prior_delivered_quantities(parent)
    return max(0, int(line.requested_qty) - delivered.get(int(line.id), 0))
