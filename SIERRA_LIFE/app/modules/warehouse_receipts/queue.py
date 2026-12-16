"""One bounded receiving queue for shipments, local dispatches and Healthcare raw materials.

This is a presentation projection, not a receipt or stock transaction. All sources
are filtered and paginated in PostgreSQL before their existing details are loaded.
"""
from math import ceil

from sqlalchemy import column, table, func, literal, or_, select, union_all

from SIERRA_LIFE.app.core.list_pagination import pagination
from SIERRA_LIFE.app.core.pagination import Page
from SIERRA_LIFE.app.core.queue_sort import current_order, priority_prefix
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrderDispatch
from SIERRA_LIFE.app.modules.shipments.models import Shipment
from .local_factory import incoming_dispatch_statement
from .queries import warehouse_receipt_queue_statement, shipment_card_rows


FACTORY_PENDING_FILTERS = frozenset({'', 'ACTION_REQUIRED', 'AWAITING_RECEIPT'})


# The signed transfer ledger is written by the raw material module. Use
# read-only SQL projections here so a receipt view cannot create mappings.
_dispatch = table('raw_dispatches', column('id'), column('request_id'), column('reference'), column('created_at'))
_request = table('raw_requests', column('id'), column('reference'))
_line = table('raw_lines', *(column(k) for k in ('id','request_id','item_code','item_name','unit_code')))
_lot = table('raw_lots', *(column(k) for k in (
    'id','dispatch_id','line_id','qty','received','damaged','missing','batch','mfg_date','exp_date')))


def _raw_keys(search):
    d, r, l, b = _dispatch.c, _request.c, _line.c, _lot.c
    pending = select(b.id).where(b.dispatch_id == d.id, b.received + b.missing < b.qty)
    query = (select(literal('raw').label('kind'), d.id.label('record_id'), d.created_at,
                    literal(0).label('priority'))
             .select_from(_dispatch.join(_request, d.request_id == r.id))
             .where(pending.exists()))
    if search and search.casefold() not in 'sierra healthcare':
        pattern = '%' + search + '%'
        matches = (select(b.id).select_from(_lot.join(_line, l.id == b.line_id))
                   .where(b.dispatch_id == d.id, l.request_id == d.request_id,
                          or_(l.item_code.ilike(pattern), l.item_name.ilike(pattern), b.batch.ilike(pattern))))
        query = query.where(or_(d.reference.ilike(pattern), r.reference.ilike(pattern), matches.exists()))
    return query


def _raw_receipts(ids):
    if not ids:
        return {}
    d, r, l, b = _dispatch.c, _request.c, _line.c, _lot.c
    rows = db.session.execute(
        select(d.id, d.reference, r.reference.label('request_ref'), d.created_at, l.item_name,
               l.item_code, l.unit_code, b.id.label('lot_id'), b.batch, b.mfg_date, b.exp_date,
               b.qty, b.received, b.damaged, b.missing)
        .select_from(_dispatch.join(_request, r.id == d.request_id)
                     .join(_lot, b.dispatch_id == d.id).join(_line, l.id == b.line_id))
        .where(l.request_id == d.request_id, d.id.in_(ids)).order_by(d.id, l.id, b.id))
    results = {}
    for row in rows:
        group = results.setdefault(row.id, dict(id=row.id, reference=row.reference,
            request_ref=row.request_ref, created_at=row.created_at, products={}, lots=[],
            units={}, pending=0, accounted=0))
        group['products'][row.item_code] = row.item_name
        group['lots'].append(row)
        group['units'][row.unit_code] = group['units'].get(row.unit_code, 0) + row.qty
        group['pending'] += row.qty - row.received - row.missing
        group['accounted'] += row.received + row.missing
    return {key: row for key, row in results.items() if row['pending'] > 0}


def receiving_queue_match_statement(search='', *, status=''):
    sources = [warehouse_receipt_queue_statement(search, status=status).order_by(None).exists()]
    if status in FACTORY_PENDING_FILTERS:
        sources.append(incoming_dispatch_statement(search).order_by(None).exists())
        sources.append(_raw_keys(search).exists())
    return select(literal(True)).where(or_(*sources))


def _receiving_source(search, status, open_shipment):
    shipments = warehouse_receipt_queue_statement(search, status=status, include_details=False)
    if open_shipment:
        shipments = shipments.where(Shipment.id == open_shipment)
    priorities = priority_prefix(shipments)
    priority = priorities[0].element if priorities else literal(0)
    shipment_keys = shipments.with_only_columns(
        literal('shipment').label('kind'), Shipment.id.label('record_id'),
        Shipment.created_at.label('created_at'), priority.label('priority'),
    ).order_by(None)

    incoming = None
    projections = [shipment_keys]
    if not open_shipment and status in FACTORY_PENDING_FILTERS:
        projections.append(_raw_keys(search))
        incoming = incoming_dispatch_statement(search).order_by(None).subquery('receiving_factory_lines')
        projections.append(select(
            literal('factory').label('kind'), incoming.c.dispatch_line_id.label('record_id'),
            PurchaseOrderDispatch.created_at.label('created_at'), literal(0).label('priority'),
        ).select_from(incoming).join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == incoming.c.dispatch_id))
    keys = (union_all(*projections) if len(projections) > 1 else projections[0]).subquery('receiving_queue_keys')
    from apex_runtime.action_registry import destination_union
    keys = destination_union(select(keys), {'shipment': 'shipment'}, keys.c.kind, keys.c.record_id).subquery('action_receiving_keys')
    return keys, shipments, incoming


def _ordered_keys(keys, oldest):
    date_order = keys.c.created_at.asc().nullslast() if oldest else keys.c.created_at.desc().nullslast()
    id_order = keys.c.record_id.asc() if oldest else keys.c.record_id.desc()
    return select(keys).order_by(keys.c.priority, date_order, keys.c.kind, id_order)


def receiving_queue_page(search='', *, status='', page=1, open_shipment=None, _retry_on_change=True):
    if open_shipment:
        page = 1
    keys, shipments, incoming = _receiving_source(search, status, open_shipment)
    total = int(db.session.scalar(select(func.count()).select_from(keys)) or 0)
    size = min(pagination.maximum(), max(1, pagination.size()))
    pages = max(1, ceil(total / size))
    try:
        number = max(1, int(page or 1))
    except (TypeError, ValueError):
        number = 1
    number = number if number <= pages else 1
    selected = list(db.session.execute(_ordered_keys(keys, current_order() == 'oldest')
        .limit(size).offset((number - 1) * size)).mappings())
    shipment_ids = [row['record_id'] for row in selected if row['kind'] == 'shipment']
    dispatch_ids = [row['record_id'] for row in selected if row['kind'] == 'factory']
    raw_rows = _raw_receipts([row['record_id'] for row in selected if row['kind'] == 'raw'])
    current_ids = list(db.session.scalars(shipments.with_only_columns(Shipment.id)
        .where(Shipment.id.in_(shipment_ids)).order_by(None))) if shipment_ids else []
    shipment_rows = shipment_card_rows(current_ids)
    factory_rows = {row['dispatch_line_id']: row for row in db.session.execute(
        select(incoming).where(incoming.c.dispatch_line_id.in_(dispatch_ids))
    ).mappings()} if dispatch_ids else {}
    # A receipt committed by another user can remove a pending record between
    # the bounded key query and hydration under READ COMMITTED. Refresh once,
    # then omit any further departed records instead of rendering a null source.
    hydrated = {'shipment': shipment_rows, 'factory': factory_rows, 'raw': raw_rows}
    present = [row for row in selected if row['record_id'] in hydrated[row['kind']]]
    if len(present) != len(selected) and _retry_on_change:
        return receiving_queue_page(search, status=status, page=number,
                                    open_shipment=open_shipment, _retry_on_change=False)
    items = [dict(kind=row['kind'], record_id=row['record_id'],
                  raw=raw_rows.get(row['record_id']) if row['kind'] == 'raw' else None,
                  shipment=shipment_rows.get(row['record_id']) if row['kind'] == 'shipment' else None,
                  dispatch=factory_rows.get(row['record_id']) if row['kind'] == 'factory' else None)
             for row in present]
    return Page(items=items, page=number, per_page=size, total=total)


def receiving_export_rows(search, status):
    """Expand the very same ordered, scoped queue into workbook columns in bounded batches."""
    from collections import defaultdict
    from types import SimpleNamespace
    from flask import request
    from apex_runtime.report_filters import queue_order
    from ...core.queue_sort import preference
    from .queries import warehouse_receipt_export_statement

    keys, _, incoming = _receiving_source(search, status, request.args.get('open_shipment', type=int))
    oldest = queue_order(preference, 'warehouse_receipts.list_receipts') == 'oldest'
    statement = _ordered_keys(keys, oldest).execution_options(yield_per=250)
    details = warehouse_receipt_export_statement().add_columns(Shipment.id.label('shipment_id'))
    blank = dict.fromkeys(details.selected_columns.keys())
    blank.update(canonical_purchase_order_id=None, canonical_purchase_order_line_id=None,
        received_by='—', receipt_allocation_status='', receiving_status='Awaiting Receipt')

    def row(**values):
        return SimpleNamespace(**{**blank, **values})

    for group in db.session.execute(statement).mappings().partitions(250):
        ids = defaultdict(list)
        records = defaultdict(list)
        for key in group:
            ids[key.kind].append(key.record_id)
        if ids['shipment']:
            for record in db.session.execute(details.where(Shipment.id.in_(ids['shipment']))):
                records['shipment', record.shipment_id].append(record)
        if ids['factory']:
            for line in db.session.execute(select(incoming).where(
                    incoming.c.dispatch_line_id.in_(ids['factory']))).mappings():
                records['factory', line.dispatch_line_id].append(row(
                    po_ref=line.po_ref, dispatch_ref=line.dispatch_ref, shipment_ref='',
                    canonical_purchase_order_id=line.po_id, canonical_purchase_order_line_id=line.line_id,
                    item_code=line.item_code, item_name=line.item_name, shipment_qty=line.dispatched,
                    accepted_qty=line.good, accounted_qty=line.received))
        if ids['raw']:
            for identity, raw in _raw_receipts(ids['raw']).items():
                for lot in raw['lots']:
                    records['raw', identity].append(row(
                        po_ref=raw['request_ref'], dispatch_ref=raw['reference'], shipment_ref='',
                        item_name=lot.item_name, item_code=lot.item_code, shipment_qty=lot.qty,
                        batch=lot.batch, mfg_date=lot.mfg_date, exp_date=lot.exp_date,
                        accepted_qty=lot.received-lot.damaged, damage_qty=lot.damaged,
                        missing_qty=lot.missing, accounted_qty=lot.received+lot.missing))
        for key in group:
            yield from records[key.kind, key.record_id]
