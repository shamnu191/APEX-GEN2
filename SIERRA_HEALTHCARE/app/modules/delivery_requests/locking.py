"""Canonical PO prefix for request mutations that create/release commitments."""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from .models import DeliveryRequest, DeliveryRequestLine


def lock_request_po_scope(request_ids, *, extra_line_ids=(), extra_po_ids=()):
    """Lock PO parents and lines before any DRQ/offer/header/stock row.

    Discovery is read-only. The existing mutation loaders still authorize and
    reload their own records under lock. Private requests without a PO add no
    new locks. Expiry callers pass the whole batch to preserve global ordering.
    """
    if isinstance(request_ids, (str, int)):
        request_ids = [request_ids]
    requests = sorted({int(value) for value in request_ids})
    lines = {int(value) for value in extra_line_ids}
    parents = {int(value) for value in extra_po_ids if value not in (None, '')}
    with db.session.no_autoflush:
        if requests:
            lines.update(int(value) for value in db.session.scalars(select(DeliveryRequestLine.operations_entry_id)
                .where(DeliveryRequestLine.delivery_request_id.in_(requests), DeliveryRequestLine.operations_entry_id.is_not(None))))
            parents.update(int(value) for value in db.session.scalars(select(DeliveryRequest.operations_order_id)
                .where(DeliveryRequest.id.in_(requests), DeliveryRequest.operations_order_id.is_not(None))))
        if lines:
            parents.update(int(value) for value in db.session.scalars(select(OperationsOrderLine.operations_order_id)
                .where(OperationsOrderLine.id.in_(lines))))
        if parents:
            list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.id.in_(sorted(parents)))
                .order_by(OperationsOrder.id).with_for_update()))
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
        _lock_po_lines(lines)
