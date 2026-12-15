from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload
from SIERRA_HEALTHCARE.app.core.workflow_actionability import filter_workflow_status, action_first_order

from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, SupplierResponse
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentActivity, ShipmentLine, ShipmentLineBatch


def supplier_reference_match(pattern):
    """Keep the page at shipment granularity. Never join matching POs into the register."""
    return or_(
        exists(select(1).select_from(ShipmentLine).join(SupplierResponse,
            SupplierResponse.purchase_order_id == ShipmentLine.purchase_order_id).where(
            ShipmentLine.shipment_id == Shipment.id,
            SupplierResponse.supplier_reference.ilike(pattern)).correlate(Shipment)),
        exists(select(1).select_from(SupplierResponse).where(
            SupplierResponse.purchase_order_id == Shipment.purchase_order_id,
            ~exists(select(1).select_from(ShipmentLine).where(
                ShipmentLine.shipment_id == Shipment.id).correlate(Shipment)),
            SupplierResponse.supplier_reference.ilike(pattern)).correlate(Shipment)))


def supplier_references(po_ids):
    """Resolve the unique linked response for each actual PO in a bounded page."""
    from ...extensions import db
    ids = {int(pk) for pk in po_ids if pk}
    if not ids:
        return {}
    return {pk: (ref or '').strip() or '—' for pk,ref in db.session.execute(
        select(SupplierResponse.purchase_order_id,SupplierResponse.supplier_reference)
        .where(SupplierResponse.purchase_order_id.in_(ids)))}


def shipment_references(shipment, lines):
    orders = {line.purchase_order_id:line.purchase_order.po_ref for line in lines if line.purchase_order}
    if not orders and shipment.purchase_order:
        orders[shipment.purchase_order.id] = shipment.purchase_order.po_ref
    references = supplier_references(orders)
    pairs = [{'po_id':str(pk), 'po_ref':po, 'supplier_reference':references.get(pk,'—')}
             for pk,po in orders.items()]
    display = ' · '.join((value['po_ref']+' / ' if len(pairs)>1 else '')+
                           value['supplier_reference'] for value in pairs)
    return references, pairs, display or '—'


def _batch_reference_match(pattern):
    # Permanent references remain searchable after a batch version is archived.
    return exists(select(1).select_from(ShipmentLineBatch).join(ShipmentLine,
        ShipmentLine.id == ShipmentLineBatch.shipment_line_id).where(
        ShipmentLine.shipment_id == Shipment.id, ShipmentLineBatch.batch_ref.ilike(pattern)).correlate(Shipment))


def _correction_reference_match(pattern):
    return exists(select(1).select_from(ShipmentActivity).where(
        ShipmentActivity.shipment_id == Shipment.id,
        ShipmentActivity.activity_type == "BATCH_DETAILS_CORRECTED",
        ShipmentActivity.activity_ref.ilike(pattern)).correlate(Shipment))


def _with_relations(stmt):
    return stmt.options(
        joinedload(Shipment.purchase_order).joinedload(PurchaseOrder.supplier),
        joinedload(Shipment.dispatch),
        joinedload(Shipment.item),
        selectinload(Shipment.lines).joinedload(ShipmentLine.item),
        selectinload(Shipment.lines).joinedload(ShipmentLine.purchase_order).joinedload(PurchaseOrder.supplier),
        selectinload(Shipment.lines).selectinload(ShipmentLine.batches),
        selectinload(Shipment.warehouse_receipts),
        selectinload(Shipment.activities).joinedload(ShipmentActivity.actor),
    )


def upcoming_shipments_statement(search: str = "", *, status: str = "", transport: str = "", include_details: bool = True):
    stmt = select(Shipment).join(Shipment.dispatch).where(
        Shipment.is_active.is_(True),
        PurchaseOrderDispatch.is_active.is_(True),
    )
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        identifier_prefix = q.casefold() + "%"
        line_match = exists(
            select(1).select_from(ShipmentLine)
            .join(Item, Item.id == ShipmentLine.item_id)
            .join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id)
            .where(
                ShipmentLine.shipment_id == Shipment.id,
                or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern), PurchaseOrder.po_ref.ilike(pattern)),
            )
        )
        stmt = stmt.where(or_(
            Shipment.shipment_ref.ilike(pattern), PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
            Shipment.transport_mode.ilike(pattern), Shipment.status.ilike(pattern), line_match,
            Shipment.purchase_order.has(PurchaseOrder.po_ref.ilike(pattern)),
            supplier_reference_match(pattern), _batch_reference_match(pattern),
            _correction_reference_match(pattern),
            func.lower(Shipment.bl_number).like(identifier_prefix),
            func.lower(Shipment.container_number).like(identifier_prefix),
        ))
    stmt = filter_workflow_status(stmt, "shipments", Shipment.status, status)
    if transport:
        stmt = stmt.where(Shipment.transport_mode == transport)
    stmt = (_with_relations(stmt) if include_details else stmt.options(
        joinedload(Shipment.purchase_order).joinedload(PurchaseOrder.supplier),
        joinedload(Shipment.dispatch), joinedload(Shipment.item)))
    return action_destination(stmt.order_by(*action_first_order("shipments", Shipment.status, Shipment.created_at, Shipment.id)), 'shipment', Shipment.id)



def prepare_shipment_cards(shipments):
    """Only the selected parents' PO labels and product counts are required."""
    from SIERRA_HEALTHCARE.app.extensions import db
    ids = [shipment.id for shipment in shipments]
    if not ids:
        return
    summaries = {value: {'po_refs': [], 'supplier_refs': [], 'suppliers': [], 'product_count': 0} for value in ids}
    rows = db.session.execute(select(ShipmentLine.shipment_id, PurchaseOrder.id,
        PurchaseOrder.po_ref, SupplierResponse.supplier_reference, Supplier.name.label('supplier_name'), func.count().label('product_count'))
        .join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id)
        .outerjoin(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
        .where(ShipmentLine.shipment_id.in_(ids))
        .group_by(ShipmentLine.shipment_id, PurchaseOrder.id, PurchaseOrder.po_ref, Supplier.name, SupplierResponse.supplier_reference)
        .order_by(ShipmentLine.shipment_id, func.min(ShipmentLine.id)))
    for row in rows:
        summary = summaries[row.shipment_id]
        summary['po_refs'].append(row.po_ref)
        summary['supplier_refs'].append((row.supplier_reference or '').strip() or '—')
        if row.supplier_name is not None and row.supplier_name not in summary['suppliers']:
            summary['suppliers'].append(row.supplier_name)
        summary['product_count'] += int(row.product_count)
    historical = supplier_references(s.purchase_order_id for s in shipments if not summaries[s.id]['po_refs'])
    for shipment in shipments:
        summary=summaries[shipment.id]
        if not summary['po_refs'] and shipment.purchase_order:
            summary['po_refs'].append(shipment.purchase_order.po_ref)
            summary['supplier_refs'].append(historical.get(shipment.purchase_order_id,'—'))
        shipment.card_summary = summaries[shipment.id]
        if not shipment.card_summary['product_count'] and shipment.item_id:
            shipment.card_summary['product_count'] = 1

def shipment_by_id_statement(shipment_id: int):
    return _with_relations(select(Shipment).where(
        Shipment.id == shipment_id,
        Shipment.is_active.is_(True),
    ).limit(1))


def shipment_export_statement(search: str = "", *, status: str = "", transport: str = ""):
    stmt = (
        select(Shipment.shipment_ref, PurchaseOrder.po_ref, SupplierResponse.supplier_reference, PurchaseOrderDispatch.dispatch_ref,
               Shipment.bl_number, Shipment.container_number,
               Item.item_code, Item.item_name,
               func.coalesce(ShipmentLine.shipped_qty, Shipment.shipped_qty).label("shipped_qty"), Shipment.transport_mode,
               Shipment.dispatch_date, Shipment.expected_arrival_date, Shipment.actual_port_arrival_date,
               Shipment.actual_warehouse_arrival_date, Shipment.status, Supplier.name.label("supplier_name"),
               PurchaseOrder.id.label("purchase_order_id"), ShipmentLine.purchase_order_line_id.label("purchase_order_line_id"))
        # A pre-line shipment contributes one legacy header, never an extra total
        # beside normalized lines on a current shipment.
        .select_from(Shipment)
        .outerjoin(ShipmentLine, Shipment.id == ShipmentLine.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == func.coalesce(ShipmentLine.purchase_order_id, Shipment.purchase_order_id))
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == Shipment.dispatch_id)
        .outerjoin(Item, Item.id == func.coalesce(ShipmentLine.item_id, Shipment.item_id))
        .where(
            Shipment.is_active.is_(True),
            PurchaseOrderDispatch.is_active.is_(True),
        )
    )
    q = (search or "").strip()
    if q:
        pattern=f"%{q}%"
        identifier_prefix=q.casefold()+"%"
        stmt=stmt.where(or_(Shipment.shipment_ref.ilike(pattern),PurchaseOrder.po_ref.ilike(pattern), SupplierResponse.supplier_reference.ilike(pattern),
            PurchaseOrderDispatch.dispatch_ref.ilike(pattern),Item.item_code.ilike(pattern),Item.item_name.ilike(pattern),
            Item.nupco_code.ilike(pattern),Shipment.transport_mode.ilike(pattern),Shipment.status.ilike(pattern),_batch_reference_match(pattern),
            _correction_reference_match(pattern),
            func.lower(Shipment.bl_number).like(identifier_prefix),func.lower(Shipment.container_number).like(identifier_prefix)))
    stmt = filter_workflow_status(stmt, "shipments", Shipment.status, status)
    if transport: stmt=stmt.where(Shipment.transport_mode==transport)
    return stmt.order_by(Shipment.created_at.desc(),Shipment.id.desc(),ShipmentLine.id.asc())

