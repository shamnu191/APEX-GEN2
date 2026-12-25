"""Direct-entry history, projected from existing receipts and creation evidence.

This register never reads a remaining balance or creates an inventory record.
Inbound DIRECT parents retain their identity. Older manual receipts and Excel
receipt blocks retain their InventoryReceipt identity where no parent exists.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, String, and_, case, cast, column, exists, func, literal, or_, select, union_all
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date, to_business_tz
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.expired_return.models import ExpiredReturnLine
from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InboundReceiptBatch, InboundReceiptLine, InventoryReceipt, StockActivity
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location


def _integer(value):
    # Historical JSON is not assumed to have today's shape. Guard before casting.
    valid = and_(value.op('~')(r'^[0-9]{1,19}$'),
                 or_(func.length(value) < 19, value <= '9223372036854775807'))
    return case((valid, cast(value, BigInteger)), else_=None)


def creation_sources(receipt_ids=None):
    audit = select(
        AuditEvent.entity_id.label('receipt_id'), AuditEvent.id.label('source_id'),
        AuditEvent.event_metadata.label('metadata'),
        _integer(AuditEvent.event_metadata['received_qty'].astext).label('quantity'),
        literal(0).label('priority'),
    ).where(
        AuditEvent.module == 'inventory', AuditEvent.entity_type == 'inventory_receipt',
        AuditEvent.action.in_(('inventory_receipt_created', 'inventory_receipt_imported')),
        AuditEvent.entity_id.in_(receipt_ids) if receipt_ids is not None else True,
    )
    # Some older direct-placement movements predate complete creation audits.
    # Only an explicit DIRECT origin qualifies; a generic RECEIVED movement does not.
    movement = select(
        StockActivity.inventory_receipt_id.label('receipt_id'), StockActivity.id.label('source_id'),
        StockActivity.activity_metadata.label('metadata'),
        func.coalesce(func.nullif(StockActivity.quantity_in, 0), StockActivity.new_quantity).label('quantity'),
        literal(1).label('priority'),
    ).where(
        StockActivity.activity_type == 'RECEIVED', StockActivity.inventory_receipt_id.is_not(None),
        StockActivity.inventory_receipt_id.in_(receipt_ids) if receipt_ids is not None else True,
        or_(StockActivity.activity_metadata['source_type'].astext == 'DIRECT',
            func.nullif(StockActivity.activity_metadata['direct_receipt_ref'].astext, '').is_not(None)),
    )
    candidates = union_all(audit, movement).subquery('entry_creation_candidates')
    return (select(candidates).where(candidates.c.quantity.is_not(None))
            .distinct(candidates.c.receipt_id)
            .order_by(candidates.c.receipt_id, candidates.c.priority, candidates.c.source_id)
            .subquery('entry_creation'))


def _original_warehouse(metadata, warehouse_id):
    allocations = metadata['allocations']
    array = case((func.jsonb_typeof(allocations) == 'array', allocations),
                 else_=cast(literal('[]'), JSONB))
    placement = func.jsonb_array_elements(array).table_valued(column('value', JSONB)).alias('entry_placement')
    return exists(select(1).select_from(placement.outerjoin(
        Location, Location.id == _integer(placement.c.value['location_id'].astext)))
        .where(func.coalesce(_integer(placement.c.value['warehouse_id'].astext), Location.warehouse_id) == warehouse_id))


def _text_pattern(value):
    return '%' + str(value or '').strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def _item_matches(pattern):
    return or_(Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)))


def entries(filters=None,*,include_totals=True,inbound_ids=None,receipt_ids=None):
    filters = filters or {}
    source_ids=receipt_ids
    if source_ids is None and not _positive_id(filters.get('warehouse_id')):
        # Structured inbound entries cannot also be legacy parents. Eliminate
        # those identities before choosing each legacy receipt's first evidence.
        source_ids=(select(InventoryReceipt.id).where(InventoryReceipt.purchase_order_id.is_(None),
            InventoryReceipt.purchase_order_line_id.is_(None),InventoryReceipt.shipment_id.is_(None),
            InventoryReceipt.dispatch_id.is_(None),InventoryReceipt.warehouse_receipt_id.is_(None),
            ~exists(select(1).where(InboundReceiptBatch.inventory_receipt_id==InventoryReceipt.id)),
            ~exists(select(1).where(ExpiredReturnLine.inventory_receipt_id==InventoryReceipt.id)))
            .cte('entry_legacy_candidates').prefix_with('MATERIALIZED'))
        source_ids=select(source_ids.c.id)
    source = creation_sources(source_ids)
    stats = select(
        InboundReceiptLine.inbound_receipt_id.label('parent_id'),
        func.sum(InboundReceiptLine.good_qty).label('entered_qty'),
        func.count(func.distinct(InboundReceiptLine.item_id)).label('item_count'),
    ).where(InboundReceiptLine.inbound_receipt_id.in_(inbound_ids) if inbound_ids is not None else True).group_by(InboundReceiptLine.inbound_receipt_id).subquery('direct_entry_totals')
    direct = select(
        literal('inbound').label('kind'), InboundReceipt.id.label('id'),
        InboundReceipt.receipt_ref.label('entry_reference'), InboundReceipt.created_at.label('created_at'),
        InboundReceipt.created_by.label('created_by'), InboundReceipt.status.label('status'),
        stats.c.entered_qty if include_totals else cast(literal(None),BigInteger).label('entered_qty'),
        stats.c.item_count if include_totals else cast(literal(None),BigInteger).label('item_count'),
    ).where(InboundReceipt.source_type == 'DIRECT',InboundReceipt.id.in_(inbound_ids) if inbound_ids is not None else True)
    if include_totals:direct=direct.join(stats,stats.c.parent_id==InboundReceipt.id)
    else:direct=direct.where(exists(select(InboundReceiptLine.id).where(InboundReceiptLine.inbound_receipt_id==InboundReceipt.id)))
    legacy = select(
        literal('inventory').label('kind'), InventoryReceipt.id.label('id'),
        InventoryReceipt.inventory_ref.label('entry_reference'), InventoryReceipt.created_at.label('created_at'),
        InventoryReceipt.created_by.label('created_by'), literal('ENTERED').label('status'),
        source.c.quantity.label('entered_qty'), literal(1).label('item_count'),
    ).join(source, source.c.receipt_id == InventoryReceipt.id).where(
        # Creation evidence plus complete transaction lineage establishes origin.
        # PO NULL alone also matches returns and is deliberately insufficient.
        InventoryReceipt.purchase_order_id.is_(None), InventoryReceipt.purchase_order_line_id.is_(None),
        InventoryReceipt.shipment_id.is_(None), InventoryReceipt.dispatch_id.is_(None),
        InventoryReceipt.warehouse_receipt_id.is_(None),
        ~exists(select(1).where(InboundReceiptBatch.inventory_receipt_id == InventoryReceipt.id)),
        ~exists(select(1).where(ExpiredReturnLine.inventory_receipt_id == InventoryReceipt.id)),
        func.coalesce(source.c.metadata['source_type'].astext, 'DIRECT') == 'DIRECT',
        source.c.metadata['purchase_order_id'].astext.is_(None),
        source.c.metadata['purchase_order_line_id'].astext.is_(None),
        source.c.metadata['shipment_id'].astext.is_(None), source.c.metadata['dispatch_id'].astext.is_(None),
        source.c.metadata['warehouse_receipt_id'].astext.is_(None),
        InventoryReceipt.id.in_(receipt_ids) if receipt_ids is not None else True,
    )
    query = str(filters.get('q') or '').strip()
    if query:
        pattern = _text_pattern(query)
        direct_items = exists(select(1).select_from(InboundReceiptLine).join(Item)
            .outerjoin(InboundReceiptBatch, InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id)
            .where(InboundReceiptLine.inbound_receipt_id == InboundReceipt.id,
                   or_(_item_matches(pattern), InboundReceiptBatch.batch.ilike(pattern))))
        direct = direct.where(or_(InboundReceipt.receipt_ref.ilike(pattern), direct_items))
        legacy = legacy.where(or_(InventoryReceipt.inventory_ref.ilike(pattern), InventoryReceipt.batch.ilike(pattern),
            source.c.metadata['batch'].astext.ilike(pattern),
            exists(select(1).where(Item.id == InventoryReceipt.item_id, _item_matches(pattern)))))
    warehouse_id = _positive_id(filters.get('warehouse_id'))
    if warehouse_id:
        direct = direct.where(exists(select(1).select_from(InboundReceiptLine)
            .join(InboundReceiptBatch, InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id)
            .join(source, source.c.receipt_id == InboundReceiptBatch.inventory_receipt_id)
            .where(InboundReceiptLine.inbound_receipt_id == InboundReceipt.id,
                   _original_warehouse(source.c.metadata, warehouse_id))))
        legacy = legacy.where(_original_warehouse(source.c.metadata, warehouse_id))
    registry = union_all(direct, legacy).subquery('direct_entries')
    statement = select(registry, User.username.label('entered_by')).outerjoin(User, User.id == registry.c.created_by)
    actor_id = _positive_id(filters.get('entered_by'))
    if actor_id:
        statement = statement.where(registry.c.created_by == actor_id)
    for key, inclusive_end in (('date_from', False), ('date_to', True)):
        raw = str(filters.get(key) or '').strip()
        if not raw:
            continue
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            raise ValueError('Choose a valid entry date.') from None
        boundary = datetime.combine(day + timedelta(days=int(inclusive_end)), time.min, ZoneInfo('Asia/Riyadh'))
        statement = statement.where(registry.c.created_at < boundary if inclusive_end else registry.c.created_at >= boundary)
    return statement, registry


def ordered(statement, registry, filters=None):
    oldest = (filters or {}).get('order') == 'oldest'
    order = (registry.c.created_at, registry.c.id, registry.c.kind)
    return statement.order_by(*(value.asc() if oldest else value.desc() for value in order))


def _positive_id(value):
    raw = str(value or '')
    return int(raw) if len(raw) <= 19 and raw.isascii() and raw.isdigit() and 0 < int(raw) <= 9223372036854775807 else None


def _stored_date(value, fallback):
    try:
        return date.fromisoformat(str(value)) if value else fallback
    except ValueError:
        return fallback


def _placements(quantity, metadata, locations, pending=False):
    """Partition the original quantity once; never substitute current balances."""
    result = []
    allocations = metadata.get('allocations')
    for allocation in allocations if isinstance(allocations, list) else []:
        if not isinstance(allocation, dict):
            continue
        amount = _positive_id(allocation.get('quantity'))
        if not amount:
            continue
        location_id = _positive_id(allocation.get('location_id'))
        location = locations.get(location_id)
        result.append(dict(location_id=location_id,
            warehouse=str(allocation.get('warehouse') or (location.warehouse_code if location else 'Not recorded')),
            location=str(allocation.get('location') or (location.display_name if location else 'Not recorded')),
            entered_qty=amount))
    recorded = sum(row['entered_qty'] for row in result)
    if recorded > quantity:
        # Inconsistent legacy placement cannot be safely attributed to locations.
        result, recorded = [], 0
    if recorded < quantity or not result:
        result.append(dict(location_id=None, warehouse='Pending placement' if pending else 'Not recorded',
            location='Pending placement' if pending else 'Original placement not recorded', entered_qty=quantity-recorded))
    return result


def cards(rows,fields):
    """Page card quantities/selected text only; previews retain full provenance."""
    rows=[dict(row) for row in rows]
    if not rows:return []
    fields=set(fields)
    inbound_ids=[row['id'] for row in rows if row['kind']=='inbound']
    receipt_ids=[row['id'] for row in rows if row['kind']=='inventory']
    totals={}
    if inbound_ids:
        columns=[InboundReceiptLine.inbound_receipt_id,
                 func.sum(InboundReceiptLine.good_qty).label('entered_qty'),
                 func.count(func.distinct(InboundReceiptLine.item_id)).label('item_count')]
        if 'item_name' in fields:columns.append(func.array_agg(aggregate_order_by(Item.item_name,InboundReceiptLine.id)).label('item_names'))
        stmt=select(*columns).where(InboundReceiptLine.inbound_receipt_id.in_(inbound_ids))
        if 'item_name' in fields:stmt=stmt.join(Item,Item.id==InboundReceiptLine.item_id)
        totals={row.inbound_receipt_id:row for row in db.session.execute(stmt.group_by(InboundReceiptLine.inbound_receipt_id)).mappings()}
    batches={}
    if inbound_ids and 'batch_number' in fields:
        batches=dict(db.session.execute(select(InboundReceiptLine.inbound_receipt_id,
            func.array_agg(aggregate_order_by(InboundReceiptBatch.batch,InboundReceiptLine.id,InboundReceiptBatch.id))).join(InboundReceiptBatch,
                InboundReceiptBatch.inbound_receipt_line_id==InboundReceiptLine.id)
            .where(InboundReceiptLine.inbound_receipt_id.in_(inbound_ids),InboundReceiptBatch.batch!='')
            .group_by(InboundReceiptLine.inbound_receipt_id)).all())
    legacy={}
    if receipt_ids and fields.intersection({'item_name','batch_number'}):
        source=creation_sources(receipt_ids)
        legacy={row.id:row for row in db.session.execute(select(InventoryReceipt.id,Item.item_name,
            func.coalesce(func.nullif(source.c.metadata['batch'].astext,''),InventoryReceipt.batch).label('batch'))
            .join(Item,Item.id==InventoryReceipt.item_id).outerjoin(source,source.c.receipt_id==InventoryReceipt.id)
            .where(InventoryReceipt.id.in_(receipt_ids))).mappings()}
    for row in rows:
        if row['kind']=='inbound':
            values=totals[row['id']]
            row['entered_qty']=int(values['entered_qty'] or 0);row['item_count']=int(values['item_count'] or 0)
            item_name=', '.join(dict.fromkeys(name for name in values.get('item_names') or [] if name))
            batch=', '.join(dict.fromkeys(batches.get(row['id']) or []))
        else:
            row['entered_qty']=int(row['entered_qty'] or 0)
            values=legacy.get(row['id'],{})
            item_name=values.get('item_name') or '';batch=values.get('batch') or ''
        row['key']=f"{row['kind']}-{row['id']}"
        row['entry_date']=format_business_date(row['created_at'])
        row['entered_by']=row.get('entered_by') or 'System'
        row['status_label']={'AWAITING_ALLOCATION':'Pending placement','PARTIALLY_ALLOCATED':'Partly placed',
            'ALLOCATED':'Placed','ENTERED':'Entered'}.get(row['status'],row['status'])
        row['card_values']=dict(entry_reference=row['entry_reference'],entry_date=to_business_tz(row['created_at']).date().isoformat(),
            entered_qty=str(row['entered_qty']),entered_by=row['entered_by'],item_count=str(row['item_count']),
            item_name=item_name,batch_number=batch)
    # Only a configured Warehouse card needs recorded placement explanation.
    return details(rows) if 'warehouse' in fields else rows


def details(rows):
    """Hydrate only one server page (or bounded export batch), using batched reads."""
    rows = [dict(row) for row in rows]
    if not rows:
        return []
    inbound_ids = [row['id'] for row in rows if row['kind'] == 'inbound']
    receipt_ids = {row['id'] for row in rows if row['kind'] == 'inventory'}
    parents = {parent.id: parent for parent in db.session.scalars(select(InboundReceipt)
        .where(InboundReceipt.id.in_(inbound_ids))
        .options(selectinload(InboundReceipt.lines).joinedload(InboundReceiptLine.item),
                 selectinload(InboundReceipt.lines).selectinload(InboundReceiptLine.batches)))} if inbound_ids else {}
    for parent in parents.values():
        receipt_ids.update(batch.inventory_receipt_id for line in parent.lines for batch in line.batches if batch.inventory_receipt_id)
    receipts = {receipt.id: receipt for receipt in db.session.scalars(select(InventoryReceipt)
        .where(InventoryReceipt.id.in_(receipt_ids)).options(joinedload(InventoryReceipt.item)))} if receipt_ids else {}
    source = creation_sources(receipt_ids)
    snapshots = {row.receipt_id: dict(row.metadata or {}) for row in db.session.execute(
        select(source).where(source.c.receipt_id.in_(receipt_ids)))} if receipt_ids else {}
    location_ids = set()
    for metadata in snapshots.values():
        allocations = metadata.get('allocations')
        for allocation in allocations if isinstance(allocations, list) else []:
            if isinstance(allocation, dict) and _positive_id(allocation.get('location_id')):
                location_ids.add(_positive_id(allocation['location_id']))
    locations = {location.id: location for location in db.session.scalars(select(Location)
        .where(Location.id.in_(location_ids)).options(joinedload(Location.warehouse)))} if location_ids else {}
    for row in rows:
        row['key'] = f"{row['kind']}-{row['id']}"
        row['entered_qty'] = int(row['entered_qty'] or 0)
        row['entered_by'] = row.get('entered_by') or 'System'
        row['entry_date'] = format_business_date(row['created_at'])
        row['entry_date_iso'] = to_business_tz(row['created_at']).date().isoformat()
        row['items'], remarks = [], []
        batch_numbers = []
        def add(item, line_id, batch_id, receipt_id, batch, mfg, exp, quantity, pending=False):
            # Collect recorded batch numbers before expanding placement rows.
            if batch:
                batch_numbers.append(batch)
            metadata = snapshots.get(receipt_id, {})
            for index, placement in enumerate(_placements(quantity, metadata, locations, pending)):
                source_key = f'line-{line_id}-batch-{batch_id or "pending"}' if line_id else f'inventory-{receipt_id}'
                row['items'].append(dict(placement, key=f"{row['key']}-{source_key}-placement-{placement['location_id'] or index}",
                    line_id=line_id, batch_id=batch_id, inventory_receipt_id=receipt_id,
                    item_id=item.id, item_name=item.item_name, item_code=item.item_code, nupco_code=item.nupco_code,
                    batch=batch or 'Pending batch', mfg=mfg, exp=exp))
        if row['kind'] == 'inbound':
            parent = parents[row['id']]
            for line in parent.lines:
                if line.damage_remarks:
                    remarks.append(line.damage_remarks)
                for batch in line.batches:
                    add(line.item, line.id, batch.id, batch.inventory_receipt_id, batch.batch,
                        batch.mfg_date, batch.exp_date, int(batch.quantity), not batch.inventory_receipt_id)
                remaining = int(line.good_qty) - sum(int(batch.quantity) for batch in line.batches)
                if remaining > 0 or not line.batches:
                    add(line.item, line.id, None, None, None, None, None, max(0, remaining), True)
        else:
            receipt = receipts[row['id']]
            metadata = snapshots.get(receipt.id, {})
            # Old receipt blocks have no separate inbound line/batch IDs. Keep
            # those absent; their InventoryReceipt ID is the actual identity.
            add(receipt.item, None, None, receipt.id, metadata.get('batch') or receipt.batch,
                _stored_date(metadata.get('mfg_date'), receipt.mfg_date),
                _stored_date(metadata.get('exp_date'), receipt.exp_date), row['entered_qty'])
            if metadata.get('remarks'):
                remarks.append(str(metadata['remarks']))
        row['remarks'] = '\n'.join(dict.fromkeys(remarks))
        row['warehouse'] = ', '.join(dict.fromkeys(item['warehouse'] for item in row['items'])) or 'Pending placement'
        row['status_label'] = {'AWAITING_ALLOCATION': 'Pending placement', 'PARTIALLY_ALLOCATED': 'Partly placed',
                               'ALLOCATED': 'Placed', 'ENTERED': 'Entered'}.get(row['status'], row['status'])
        row['card_values'] = dict(entry_reference=row['entry_reference'], entry_date=row['entry_date_iso'],
            entered_qty=str(row['entered_qty']), entered_by=row['entered_by'], warehouse=row['warehouse'],
            item_count=str(row['item_count']),
            item_name=', '.join(dict.fromkeys(item['item_name'] for item in row['items'] if item['item_name'])),
            batch_number=', '.join(dict.fromkeys(batch_numbers)))
    return rows
