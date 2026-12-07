"""One bounded receiving queue over canonical Shipments and Factory Dispatch lines.

This is a presentation projection, not a receipt or stock transaction. Both sources
are filtered and paginated in PostgreSQL before their existing details are loaded.
"""
from math import ceil

from sqlalchemy import func, literal, or_, select, union_all

from SIERRA_HEALTHCARE.app.core.list_pagination import pagination
from SIERRA_HEALTHCARE.app.core.pagination import Page
from SIERRA_HEALTHCARE.app.core.queue_sort import current_order, priority_prefix
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderDispatch
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment
from .local_factory import incoming_dispatch_statement
from .queries import warehouse_receipt_queue_statement, shipment_card_rows


FACTORY_PENDING_FILTERS = frozenset({'', 'ACTION_REQUIRED', 'AWAITING_RECEIPT'})


def receiving_queue_match_statement(search='', *, status=''):
    sources = [warehouse_receipt_queue_statement(search, status=status).order_by(None).exists()]
    if status in FACTORY_PENDING_FILTERS:
        sources.append(incoming_dispatch_statement(search).order_by(None).exists())
    return select(literal(True)).where(or_(*sources))


def receiving_queue_page(search='', *, status='', page=1, open_shipment=None, _retry_on_change=True):
    shipments = warehouse_receipt_queue_statement(search, status=status, include_details=False)
    if open_shipment:
        shipments = shipments.where(Shipment.id == open_shipment)
        page = 1
    priorities = priority_prefix(shipments)
    priority = priorities[0].element if priorities else literal(0)
    shipment_keys = shipments.with_only_columns(
        literal('shipment').label('kind'), Shipment.id.label('record_id'),
        Shipment.created_at.label('created_at'), priority.label('priority'),
    ).order_by(None)

    incoming = None
    projections = [shipment_keys]
    if not open_shipment and status in FACTORY_PENDING_FILTERS:
        incoming = incoming_dispatch_statement(search).order_by(None).subquery('receiving_factory_lines')
        projections.append(select(
            literal('factory').label('kind'), incoming.c.dispatch_line_id.label('record_id'),
            PurchaseOrderDispatch.created_at.label('created_at'), literal(0).label('priority'),
        ).select_from(incoming).join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == incoming.c.dispatch_id))
    keys = (union_all(*projections) if len(projections) > 1 else projections[0]).subquery('receiving_queue_keys')
    from apex_runtime.action_registry import destination_union
    keys = destination_union(select(keys), {'shipment': 'shipment'}, keys.c.kind, keys.c.record_id).subquery('action_receiving_keys')
    total = int(db.session.scalar(select(func.count()).select_from(keys)) or 0)
    size = min(pagination.maximum(), max(1, pagination.size()))
    pages = max(1, ceil(total / size))
    try:
        number = max(1, int(page or 1))
    except (TypeError, ValueError):
        number = 1
    number = number if number <= pages else 1
    oldest = current_order() == 'oldest'
    date_order = keys.c.created_at.asc().nullslast() if oldest else keys.c.created_at.desc().nullslast()
    id_order = keys.c.record_id.asc() if oldest else keys.c.record_id.desc()
    selected = list(db.session.execute(select(keys).order_by(
        keys.c.priority, date_order, keys.c.kind, id_order,
    ).limit(size).offset((number - 1) * size)).mappings())
    shipment_ids = [row['record_id'] for row in selected if row['kind'] == 'shipment']
    dispatch_ids = [row['record_id'] for row in selected if row['kind'] == 'factory']
    current_ids = list(db.session.scalars(shipments.with_only_columns(Shipment.id)
        .where(Shipment.id.in_(shipment_ids)).order_by(None))) if shipment_ids else []
    shipment_rows = shipment_card_rows(current_ids)
    factory_rows = {row['dispatch_line_id']: row for row in db.session.execute(
        select(incoming).where(incoming.c.dispatch_line_id.in_(dispatch_ids))
    ).mappings()} if dispatch_ids else {}
    # A receipt committed by another user can remove a pending record between
    # the bounded key query and hydration under READ COMMITTED. Refresh once,
    # then omit any further departed records instead of rendering a null source.
    present = [row for row in selected if row['record_id'] in
               (shipment_rows if row['kind'] == 'shipment' else factory_rows)]
    if len(present) != len(selected) and _retry_on_change:
        return receiving_queue_page(search, status=status, page=number,
                                    open_shipment=open_shipment, _retry_on_change=False)
    items = [dict(kind=row['kind'], record_id=row['record_id'],
                  shipment=shipment_rows.get(row['record_id']) if row['kind'] == 'shipment' else None,
                  dispatch=factory_rows.get(row['record_id']) if row['kind'] == 'factory' else None)
             for row in present]
    return Page(items=items, page=number, per_page=size, total=total)
