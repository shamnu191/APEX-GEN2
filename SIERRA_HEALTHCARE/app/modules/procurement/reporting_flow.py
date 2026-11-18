"""Read-only Procurement fulfilment projection, scoped to authorized PO/line IDs.

This is NOT a stock ledger. Receipts use the existing canonical physical receipt
lineage; only an exact dispatch relationship consumes that dispatch's transit.
Direct receipts remain physical receipts without inventing a shipment match.
The existing confirmation query supplies the canonical uncancelled PO quantity.
"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select, union_all, literal
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    Shipment, ShipmentLine, ShipmentLineBatch, WarehouseReceipt,
)
from .models import PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch, PurchaseOrderDispatchLine
from .confirmation_queries import confirmation_lines_statement
from .receiving_balance import receipt_lineage_statement

ZERO = Decimal(0)
REMAINING_BASIS = 'Canonical Procurement: ordered less effective approved cancellations (not a receipt balance).'


def _amount(value):
    value = Decimal(str(value or 0))
    if not value.is_finite():
        raise ValueError('A Procurement quantity is not finite. Review its source record.')
    return value


def report_line_identities(po_ids, line_ids):
    """One row per authorized canonical line; never identify a line by product."""
    quantities = confirmation_lines_statement(po_ids).where(
        PurchaseOrderLine.id.in_(line_ids)).subquery('report_canonical_po_quantity')
    stmt = (select(
        PurchaseOrderLine.id.label('line_id'), PurchaseOrderLine.purchase_order_id.label('po_id'),
        PurchaseOrder.po_ref, PurchaseOrderLine.line_number, PurchaseOrderLine.item_id,
        Item.item_code, Item.nupco_code, Item.item_name,
        Supplier.name.label('supplier_name'), PurchaseOrderLine.ordered_qty.label('ordered_qty'),
        quantities.c.ordered.label('remaining_po_qty'))
        .select_from(PurchaseOrderLine)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .join(Item, Item.id == PurchaseOrderLine.item_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(quantities, quantities.c.line_id == PurchaseOrderLine.id)
        .where(PurchaseOrderLine.id.in_(line_ids), PurchaseOrder.id.in_(po_ids)))
    return {int(row['line_id']): dict(row) for row in db.session.execute(stmt).mappings()}


def report_dispatch_statement(line_ids):
    """Canonical child rows, or one legacy header only when no children exist."""
    shipment_exists = select(Shipment.id).where(Shipment.dispatch_id == PurchaseOrderDispatch.id).exists()
    active_shipment = select(Shipment.id).where(Shipment.dispatch_id == PurchaseOrderDispatch.id,
        Shipment.is_active.is_(True)).exists()
    effective_active = PurchaseOrderDispatch.is_active.is_(True) & (~shipment_exists | active_shipment)
    normalized = (select(
        PurchaseOrderDispatchLine.dispatch_id.label('dispatch_id'),
        PurchaseOrderDispatchLine.purchase_order_line_id.label('line_id'),
        PurchaseOrderDispatchLine.purchase_order_id.label('po_id'),
        PurchaseOrderDispatchLine.item_id.label('item_id'),
        PurchaseOrderDispatchLine.id.label('dispatch_line_id'),
        PurchaseOrderDispatch.dispatch_ref,
        PurchaseOrderDispatchLine.dispatched_qty.label('quantity'),
        effective_active.label('is_active'))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(PurchaseOrderDispatchLine.purchase_order_line_id.in_(line_ids)))
    legacy = (select(
        PurchaseOrderDispatch.id.label('dispatch_id'),
        PurchaseOrderDispatch.purchase_order_line_id.label('line_id'),
        PurchaseOrderDispatch.purchase_order_id.label('po_id'),
        PurchaseOrderLine.item_id.label('item_id'), literal(None).label('dispatch_line_id'),
        PurchaseOrderDispatch.dispatch_ref, PurchaseOrderDispatch.dispatched_qty.label('quantity'),
        effective_active.label('is_active'))
        .join(PurchaseOrderLine, PurchaseOrderLine.id == PurchaseOrderDispatch.purchase_order_line_id)
        .where(PurchaseOrderDispatch.purchase_order_line_id.in_(line_ids),
            ~select(PurchaseOrderDispatchLine.id).where(
                PurchaseOrderDispatchLine.dispatch_id == PurchaseOrderDispatch.id).exists()))
    return union_all(normalized, legacy)


def report_receipt_statement(po_ids, line_ids=None):
    # WarehouseReceipt is the confirmed physical event. Awaiting/draft receiving
    # candidates and Inventory location placements are deliberately not joined.
    source = receipt_lineage_statement(po_ids=po_ids, trace=True).subquery('report_receipt_source')
    scope = select(source)
    if line_ids is not None:
        scope = scope.where(source.c.line_id.in_(line_ids) | source.c.line_id.is_(None))
    lineage = scope.subquery('report_physical_lineage')
    batch_source = aliased(ShipmentLine, name='report_receipt_batch_source')
    return (select(lineage,
        WarehouseReceipt.purchase_order_line_id.label('explicit_line_id'),
        WarehouseReceipt.missing_qty, WarehouseReceipt.accepted_qty,
        Shipment.dispatch_id.label('shipment_header_dispatch_id'),
        PurchaseOrderDispatchLine.purchase_order_line_id.label('dispatch_source_line_id'),
        PurchaseOrderDispatchLine.purchase_order_id.label('dispatch_source_po_id'),
        PurchaseOrderDispatchLine.dispatch_id.label('exact_dispatch_id'),
        ShipmentLine.purchase_order_line_id.label('shipment_source_line_id'),
        ShipmentLine.purchase_order_id.label('shipment_source_po_id'),
        ShipmentLine.dispatch_line_id.label('shipment_dispatch_line_id'),
        batch_source.purchase_order_line_id.label('batch_source_line_id'),
        batch_source.purchase_order_id.label('batch_source_po_id'),
        batch_source.dispatch_line_id.label('batch_dispatch_line_id'))
        .select_from(lineage)
        .join(WarehouseReceipt, WarehouseReceipt.id == lineage.c.receipt_id)
        .outerjoin(Shipment, Shipment.id == WarehouseReceipt.shipment_id)
        .outerjoin(PurchaseOrderDispatchLine, PurchaseOrderDispatchLine.id == WarehouseReceipt.dispatch_line_id)
        .outerjoin(ShipmentLine, ShipmentLine.id == WarehouseReceipt.shipment_line_id)
        .outerjoin(ShipmentLineBatch, ShipmentLineBatch.id == WarehouseReceipt.shipment_line_batch_id)
        .outerjoin(batch_source, batch_source.id == ShipmentLineBatch.shipment_line_id))


def reconcile_fulfilment(identities, dispatch_rows, receipt_rows):
    """Pure reconciliation of separately fetched records; no multiplicative join.

    Indeterminate measures are None, with a readable same-row discrepancy. Known
    physical receipts stay distinct from dispatch-linked receipts. No guessing,
    negative transit, or reuse of one receipt against multiple dispatches.
    """
    identities = {int(k): dict(v) for k, v in identities.items()}
    result = {line_id: {**identity, 'dispatched_qty': ZERO, 'in_transit_qty': ZERO,
        'already_received_qty': ZERO, 'direct_received_qty': ZERO, 'reconciliation_notes': '',
        'remaining_basis': REMAINING_BASIS} for line_id, identity in identities.items()}
    notes, uncertain_transit, uncertain_received = defaultdict(list), set(), set()
    dispatches, seen_receipts, received_against = {}, {}, defaultdict(lambda: ZERO)

    def issue(line_id, text, *, transit=False, received=False):
        if line_id not in result:
            return
        if text not in notes[line_id]:
            notes[line_id].append(text)
        if transit:
            uncertain_transit.add(line_id)
        if received:
            uncertain_received.add(line_id)

    for raw in dispatch_rows:
        row = dict(raw)
        line_id = int(row['line_id'])
        if line_id not in result:
            continue
        identity = identities[line_id]
        if int(row['po_id'] or 0) != int(identity['po_id']) or int(row['item_id'] or 0) != int(identity['item_id']):
            issue(line_id, 'Review required: dispatch PO/line/item identity is inconsistent.', transit=True)
            result[line_id]['dispatched_qty'] = None
            continue
        if not row['is_active']:
            continue
        key = (int(row['dispatch_id']), line_id)
        quantity = _amount(row['quantity'])
        if quantity <= 0:
            issue(line_id, 'Review required: active dispatch quantity is not positive.', transit=True)
            result[line_id]['dispatched_qty'] = None
            continue
        if key in dispatches:
            if dispatches[key] != row:
                issue(line_id, 'Review required: conflicting duplicate dispatch lineage.', transit=True)
                result[line_id]['dispatched_qty'] = None
            continue
        dispatches[key] = row
        if result[line_id]['dispatched_qty'] is not None:
            result[line_id]['dispatched_qty'] += quantity

    child_dispatches = {int(row['dispatch_line_id']): key for key,row in dispatches.items()
                        if row.get('dispatch_line_id') is not None}

    for raw in receipt_rows:
        row = dict(raw)
        receipt_id = int(row['receipt_id'])
        line_id = int(row['line_id']) if row.get('line_id') is not None else None
        if receipt_id in seen_receipts:
            if seen_receipts[receipt_id] != row:
                issue(line_id, 'Review required: receipt resolves to more than one lineage.', transit=True, received=True)
                prior_line = seen_receipts[receipt_id].get('line_id')
                issue(int(prior_line) if prior_line is not None else None,
                      'Review required: receipt resolves to more than one lineage.', transit=True, received=True)
            continue
        seen_receipts[receipt_id] = row
        if line_id is None:
            for candidate, identity in identities.items():
                if int(identity['po_id']) == int(row['po_id']):
                    issue(candidate, 'Review required: a confirmed PO receipt has no resolved canonical PO line.', transit=True, received=True)
            continue
        if line_id not in result:
            continue
        identity = identities[line_id]
        conflicting = int(row['po_id']) != int(identity['po_id'])
        conflicting |= any(row.get(field) is not None and int(row[field]) != line_id for field in (
            'explicit_line_id', 'dispatch_source_line_id', 'shipment_source_line_id', 'batch_source_line_id'))
        conflicting |= any(row.get(field) is not None and int(row[field]) != int(identity['po_id']) for field in (
            'dispatch_source_po_id', 'shipment_source_po_id', 'batch_source_po_id'))
        if conflicting:
            involved = {line_id} | {int(row[field]) for field in ('explicit_line_id',
                'dispatch_source_line_id', 'shipment_source_line_id', 'batch_source_line_id')
                if row.get(field) is not None}
            for affected in involved:
                issue(affected, 'Review required: receipt PO/line source references conflict.', transit=True, received=True)
            continue
        physical, accounted = _amount(row['received']), _amount(row['accounted'])
        good = _amount(row.get('good', row.get('accepted_qty')))
        missing = _amount(row.get('missing_qty'))
        if min(physical, accounted, good, missing) < 0 or physical > accounted or good > physical or accounted - missing != physical:
            issue(line_id, 'Review required: confirmed receipt quantities do not reconcile.', transit=True, received=True)
            continue
        result[line_id]['already_received_qty'] += physical
        # Older receipts can have an exact Shipment/Dispatch-Line link without
        # duplicating the dispatch header ID on WarehouseReceipt. Resolve only
        # those real links; never guess by product, date or display reference.
        source_ids = [row.get(field) for field in ('dispatch_line_id', 'shipment_dispatch_line_id', 'batch_dispatch_line_id')]
        headers = {int(row[field]) for field in ('dispatch_id', 'exact_dispatch_id', 'shipment_header_dispatch_id')
                   if row.get(field) is not None}
        child_keys = {child_dispatches[int(value)] for value in source_ids
                      if value is not None and int(value) in child_dispatches}
        missing_child = any(value is not None and int(value) not in child_dispatches for value in source_ids)
        headers.update(key[0] for key in child_keys)
        if missing_child or len(headers) > 1 or any(key[1] != line_id for key in child_keys):
            issue(line_id, 'Review required: receipt dispatch references conflict or are inactive/missing.', transit=True)
            continue
        if not headers:
            result[line_id]['direct_received_qty'] += physical
            if physical:
                issue(line_id, 'Direct PO receipts are included in Already Received Quantity, not deducted from unrelated dispatch transit.')
            continue
        key = (next(iter(headers)), line_id)
        dispatch = dispatches.get(key)
        if dispatch is None:
            issue(line_id, 'Review required: confirmed receipt links to an inactive, missing or different-line dispatch.', transit=True)
            continue
        received_against[key] += physical

    for key, dispatch in dispatches.items():
        line_id = key[1]
        balance = _amount(dispatch['quantity']) - received_against[key]
        if balance < 0:
            issue(line_id, 'Review required: confirmed receipts exceed the linked dispatch quantity.', transit=True)
        else:
            result[line_id]['in_transit_qty'] += balance
    for line_id, values in result.items():
        if line_id in uncertain_transit:
            values['in_transit_qty'] = None
        if line_id in uncertain_received:
            values['already_received_qty'] = None
        values['reconciliation_notes'] = '\n'.join(notes[line_id])
    return result


def fulfilment_by_identity(po_ids, *, line_ids=()):
    po_ids = tuple(sorted({int(v) for v in po_ids if v is not None}))
    line_ids = tuple(sorted({int(v) for v in line_ids if v is not None}))
    if not po_ids or not line_ids:
        return {}
    identities = report_line_identities(po_ids, line_ids)
    if not identities:
        return {}
    # The caller already authorizes the exported POs. Re-fence returned lines
    # here to stop accidental cross-PO associations in a report integration.
    actual_ids = tuple(identities)
    dispatches = db.session.execute(report_dispatch_statement(actual_ids)).mappings()
    receipts = db.session.execute(report_receipt_statement(po_ids, actual_ids)).mappings()
    return reconcile_fulfilment(identities, dispatches, receipts)
