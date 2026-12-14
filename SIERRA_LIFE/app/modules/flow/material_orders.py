"""Page-bounded Life purchasing views for batches measured in stock units."""
from sqlalchemy import select, func

from ...extensions import db
from .material_routes import _raw_lines
from .materials import Receipt, Line, PO, Response


def incoming_totals(order_ids):
    """The raw receiving route uses inventory receipts, not shipping containers."""
    if not order_ids:
        return {}
    ids = tuple(order_ids)
    active = _raw_lines().with_only_columns(
        Line.purchase_order_id.label('po_id'), Line.id.label('line_id'), PO.status.label('status')
    ).where(PO.id.in_(ids)).subquery()
    received = (select(Receipt.purchase_order_line_id.label('line_id'),
                       func.sum(Receipt.received_qty).label('qty'))
                .where(Receipt.purchase_order_id.in_(ids))
                .group_by(Receipt.purchase_order_line_id).subquery())
    stmt = (select(active.c.po_id, active.c.status, func.count(active.c.line_id),
                  func.sum(Response.approved_qty), func.coalesce(func.sum(received.c.qty), 0))
        .select_from(active)
        .join(Response, (Response.purchase_order_line_id == active.c.line_id)
                        & Response.response_recorded.is_(True))
        .outerjoin(received, received.c.line_id == active.c.line_id)
        .group_by(active.c.po_id, active.c.status))
    return {po_id: dict(line_count=count, confirmed=str(confirmed), received=str(actual),
            remaining=str(confirmed-actual), dispatched='0', ready='0', in_transit='0',
            under_production='0', status=status, status_label=po.status_label)
            for po_id, status, count, confirmed, actual in db.session.execute(stmt)
            for po in (order_ids[po_id],)}
