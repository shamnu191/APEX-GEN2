"""One bounded receiving queue over canonical Shipments and Factory Dispatch lines.

This is a presentation projection, not a receipt or stock transaction. Both sources
are filtered and paginated in PostgreSQL before their existing details are loaded.
"""
from math import ceil

from sqlalchemy import and_, exists, func, literal, or_, select, union_all

from SIERRA_HEALTHCARE.app.core.list_pagination import pagination
from SIERRA_HEALTHCARE.app.core.pagination import Page
from SIERRA_HEALTHCARE.app.core.queue_sort import current_order, priority_prefix
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderDispatch
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, WarehouseReceipt
from .intercompany_models import IncomingShipment, IncomingShipmentLine, IncomingShipmentBatch
from .local_factory import incoming_dispatch_statement
from .queries import warehouse_receipt_queue_statement, shipment_card_rows


FACTORY_PENDING_FILTERS = frozenset({'', 'ACTION_REQUIRED', 'AWAITING_RECEIPT'})


def incoming_shipment_statement(search='', *, status=''):
    """Local, indexed handovers only. Rendering never calls the source workspace."""
    stmt = select(IncomingShipment).where(IncomingShipment.status == 'ACTIVE')
    if status in {'ACTION_REQUIRED', 'AWAITING_WAREHOUSE_ARRIVAL'}:
        if status == 'ACTION_REQUIRED':
            stmt = stmt.where(or_(IncomingShipment.physical_status == 'ARRIVED_AT_WAREHOUSE',
                and_(IncomingShipment.physical_status == 'CLEARED_FROM_PORT', IncomingShipment.verification['ready'].as_boolean().is_(True))))
        else:
            stmt = stmt.where(IncomingShipment.physical_status == 'CLEARED_FROM_PORT')
    elif status == 'AWAITING_RECEIPT':
        stmt = stmt.where(IncomingShipment.physical_status == 'ARRIVED_AT_WAREHOUSE')
    elif status in {'AWAITING_ALLOCATION', 'ALLOCATED'}:
        # Query the same authoritative Pending Allocation projection only when
        # the user explicitly filters completed receipts by placement status.
        from SIERRA_HEALTHCARE.app.modules.inventory.queries import pending_allocation_lines_statement
        from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt
        pending = pending_allocation_lines_statement().order_by(None).subquery('incoming_queue_pending_lines')
        placement = exists(select(1).select_from(pending).join(InboundReceipt,
            InboundReceipt.id == pending.c.inbound_receipt_id).where(InboundReceipt.incoming_handover_id == IncomingShipment.id))
        stmt = stmt.where(IncomingShipment.physical_status == 'RECEIVED_IN_WAREHOUSE',
            placement if status == 'AWAITING_ALLOCATION' else ~placement)
    q = (search or '').strip()
    if q:
        pattern = f'%{q}%'
        line_match = exists(select(1).where(IncomingShipmentLine.handover_id == IncomingShipment.id,
            or_(IncomingShipmentLine.source_po_reference.ilike(pattern),
                IncomingShipmentLine.source_snapshot['code'].astext.ilike(pattern),
                IncomingShipmentLine.source_snapshot['name'].astext.ilike(pattern))))
        from ..inventory.models import InventoryReceipt
        from ..items.models import ItemFlavour
        flavour_match = exists(select(1).select_from(IncomingShipmentLine)
            .join(IncomingShipmentBatch, IncomingShipmentBatch.line_id == IncomingShipmentLine.id)
            .join(WarehouseReceipt, WarehouseReceipt.incoming_batch_id == IncomingShipmentBatch.id)
            .join(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
            .join(ItemFlavour, ItemFlavour.id == InventoryReceipt.flavour_id)
            .where(IncomingShipmentLine.handover_id == IncomingShipment.id,
                   or_(ItemFlavour.code.ilike(pattern), ItemFlavour.name.ilike(pattern))))
        stmt = stmt.where(or_(IncomingShipment.source_reference.ilike(pattern),
            IncomingShipment.dispatch_reference.ilike(pattern), IncomingShipment.bl_number.ilike(pattern),
            line_match, flavour_match))
    return stmt


def incoming_shipment_cards(ids):
    if not ids:
        return {}
    from flask_login import current_user
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    from .services import current_unallocated_by_inventory
    rows = list(db.session.execute(select(IncomingShipment.id, IncomingShipment.source_reference,
        IncomingShipment.dispatch_reference, IncomingShipment.bl_number, IncomingShipment.arrival_date,
        IncomingShipment.physical_status, IncomingShipment.verification['ready'].as_boolean().label('verified'))
        .where(IncomingShipment.id.in_(ids), IncomingShipment.status == 'ACTIVE')))
    line_summary = {value.handover_id: value for value in db.session.execute(select(
        IncomingShipmentLine.handover_id, func.count(IncomingShipmentLine.id).label('line_count'),
        func.sum(IncomingShipmentLine.quantity).label('quantity'),
        func.count(func.distinct(IncomingShipmentLine.source_item_id)).label('item_count'),
        func.min(IncomingShipmentLine.source_snapshot['name'].astext).label('item_name'),
        func.string_agg(func.distinct(IncomingShipmentLine.source_po_reference), ' · ').label('po_refs'),
    ).where(IncomingShipmentLine.handover_id.in_(ids)).group_by(IncomingShipmentLine.handover_id))}
    receipt_rows = list(db.session.execute(select(WarehouseReceipt, IncomingShipmentLine.handover_id)
        .join(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id)
        .join(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
        .where(IncomingShipmentLine.handover_id.in_(ids))))
    pending = current_unallocated_by_inventory([value[0] for value in receipt_rows])
    summaries = {}
    for receipt, handover_id in receipt_rows:
        saved = summaries.setdefault(handover_id, {'accounted': 0, 'unallocated': 0})
        saved['accounted'] += int(receipt.received_qty)
        saved['unallocated'] += int(pending.get(receipt.inventory_receipt_id, 0))
    can_edit = bool(getattr(current_user, 'is_authenticated', False) and module_permissions(current_user, 'warehouse_receipt').edit)
    result = {}
    for row in rows:
        lines = line_summary.get(row.id)
        if lines is None:
            continue
        quantity = int(lines.quantity or 0)
        summary = summaries.get(row.id, {'accounted': 0, 'unallocated': 0})
        arrival_pending = row.physical_status == 'CLEARED_FROM_PORT'
        label = ('Awaiting Warehouse Arrival' if arrival_pending else 'Awaiting Receipt' if summary['accounted'] < quantity
            else 'Awaiting Allocation' if summary['unallocated'] else 'Allocated')
        verified = bool(row.verified)
        result[row.id] = {'id': str(row.id), 'shipment_ref': row.source_reference,
            'source_po_refs': lines.po_refs,
            'dispatch_ref': row.dispatch_reference,
            'item_name': lines.item_name if lines.item_count == 1 else f'{lines.item_name} · {lines.item_count - 1} additional items',
            'line_count': int(lines.line_count), 'shipped_qty': quantity, 'accounted_qty': summary['accounted'],
            'bl_number': row.bl_number, 'actual_warehouse_arrival_date': row.arrival_date,
            'receiving_status_label': label, 'verification_status_label': 'All Items Verified' if verified else 'Pending Item Mapping',
            'arrival_pending': arrival_pending, 'can_confirm_arrival': bool(can_edit and arrival_pending and verified),
            'details_url': f'/warehouse-receipts/intercompany/{row.id}/details'}
    return result


def receiving_queue_match_statement(search='', *, status=''):
    sources = [warehouse_receipt_queue_statement(search, status=status).order_by(None).exists()]
    sources.append(incoming_shipment_statement(search, status=status).order_by(None).exists())
    if status in FACTORY_PENDING_FILTERS:
        sources.append(incoming_dispatch_statement(search).order_by(None).exists())
    return select(literal(True)).where(or_(*sources))


def _receiving_source(search, status, open_shipment, open_incoming):
    shipments = warehouse_receipt_queue_statement(search, status=status, include_details=False)
    if open_incoming:
        shipments = shipments.where(literal(False))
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
    if not open_shipment and not open_incoming and status in FACTORY_PENDING_FILTERS:
        incoming = incoming_dispatch_statement(search).order_by(None).subquery('receiving_factory_lines')
        projections.append(select(
            literal('factory').label('kind'), incoming.c.dispatch_line_id.label('record_id'),
            PurchaseOrderDispatch.created_at.label('created_at'), literal(0).label('priority'),
        ).select_from(incoming).join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == incoming.c.dispatch_id))
    if not open_shipment:
        handovers = incoming_shipment_statement(search, status=status)
        if open_incoming:
            handovers = handovers.where(IncomingShipment.id == open_incoming)
        projections.append(handovers.with_only_columns(literal('intercompany').label('kind'),
            IncomingShipment.id.label('record_id'), IncomingShipment.created_at.label('created_at'), literal(0).label('priority')))
    keys = (union_all(*projections) if len(projections) > 1 else projections[0]).subquery('receiving_queue_keys')
    from apex_runtime.action_registry import destination_union
    keys = destination_union(select(keys), {'shipment': 'shipment', 'intercompany': 'incoming_shipment'}, keys.c.kind, keys.c.record_id).subquery('action_receiving_keys')
    return keys, shipments, incoming


def _ordered_keys(keys, oldest):
    date_order = keys.c.created_at.asc().nullslast() if oldest else keys.c.created_at.desc().nullslast()
    id_order = keys.c.record_id.asc() if oldest else keys.c.record_id.desc()
    return select(keys).order_by(keys.c.priority, date_order, keys.c.kind, id_order)


def receiving_queue_page(search='', *, status='', page=1, open_shipment=None, open_incoming=None, _retry_on_change=True):
    if open_shipment or open_incoming:
        page = 1
    keys, shipments, incoming = _receiving_source(search, status, open_shipment, open_incoming)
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
    handover_ids = [row['record_id'] for row in selected if row['kind'] == 'intercompany']
    current_ids = list(db.session.scalars(shipments.with_only_columns(Shipment.id)
        .where(Shipment.id.in_(shipment_ids)).order_by(None))) if shipment_ids else []
    shipment_rows = shipment_card_rows(current_ids)
    factory_rows = {row['dispatch_line_id']: dict(row) for row in db.session.execute(
        select(incoming).where(incoming.c.dispatch_line_id.in_(dispatch_ids))
    ).mappings()} if dispatch_ids else {}
    if factory_rows:
        from ..procurement.factory_progress import life_line_references
        refs = life_line_references([row["line_id"] for row in factory_rows.values()])
        for row in factory_rows.values():
            row["life_line_reference"] = refs.get(row["line_id"])
    handover_rows = incoming_shipment_cards(handover_ids)
    # A receipt committed by another user can remove a pending record between
    # the bounded key query and hydration under READ COMMITTED. Refresh once,
    # then omit any further departed records instead of rendering a null source.
    sources = {'shipment': shipment_rows, 'factory': factory_rows, 'intercompany': handover_rows}
    present = [row for row in selected if row['record_id'] in sources[row['kind']]]
    if len(present) != len(selected) and _retry_on_change:
        return receiving_queue_page(search, status=status, page=number,
                                    open_shipment=open_shipment, open_incoming=open_incoming, _retry_on_change=False)
    items = [dict(kind=row['kind'], record_id=row['record_id'],
                  shipment=shipment_rows.get(row['record_id']) if row['kind'] == 'shipment' else None,
                  dispatch=factory_rows.get(row['record_id']) if row['kind'] == 'factory' else None,
                  incoming=handover_rows.get(row['record_id']) if row['kind'] == 'intercompany' else None)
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

    keys, _, incoming = _receiving_source(search, status, request.args.get('open_shipment', type=int),
        request.args.get('open_incoming', type=int))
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
        if ids['intercompany']:
            cards = incoming_shipment_cards(ids['intercompany'])
            from ..inventory.models import InventoryReceipt
            from ..items.models import ItemFlavour
            lines = (select(IncomingShipmentLine, IncomingShipmentBatch, WarehouseReceipt, ItemFlavour)
                .outerjoin(IncomingShipmentBatch, IncomingShipmentBatch.line_id == IncomingShipmentLine.id)
                .outerjoin(WarehouseReceipt, WarehouseReceipt.incoming_batch_id == IncomingShipmentBatch.id)
                .outerjoin(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
                .outerjoin(ItemFlavour, ItemFlavour.id == InventoryReceipt.flavour_id)
                .where(IncomingShipmentLine.handover_id.in_(ids['intercompany']))
                .order_by(IncomingShipmentLine.id, IncomingShipmentBatch.id, WarehouseReceipt.id))
            for line, batch, receipt, flavour in db.session.execute(lines):
                card = cards.get(line.handover_id)
                if not card:
                    continue
                item = line.source_snapshot or {}
                records['intercompany', line.handover_id].append(row(
                    po_ref=line.source_po_reference, dispatch_ref=card['dispatch_ref'],
                    shipment_ref=card['shipment_ref'], bl_number=card['bl_number'],
                    item_name=f"{item.get('name')} — {flavour.name}" if flavour else item.get('name'),
                    item_code=flavour.code if flavour else item.get('code'), nupco_code=item.get('nupco_code'),
                    shipment_qty=batch.quantity if batch else line.quantity,
                    batch=batch.batch_number if batch else None, mfg_date=batch.mfg_date if batch else None,
                    exp_date=batch.exp_date if batch else None, receiving_status=card['receiving_status_label'],
                    receipt_ref=receipt.receipt_ref if receipt else None,
                    accepted_qty=receipt.accepted_qty if receipt else None,
                    damage_qty=receipt.received_qty-receipt.accepted_qty-receipt.missing_qty if receipt else None,
                    missing_qty=receipt.missing_qty if receipt else None,
                    accounted_qty=receipt.received_qty if receipt else None,
                    created_at=receipt.created_at if receipt else None,
                    sfda_status=receipt.sfda_status if receipt else None))
        for key in group:
            yield from records[key.kind, key.record_id]
