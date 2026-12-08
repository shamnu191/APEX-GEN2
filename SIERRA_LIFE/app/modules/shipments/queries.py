from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import defer, joinedload, selectinload
from SIERRA_LIFE.app.core.workflow_actionability import filter_workflow_status, action_first_order

from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from SIERRA_LIFE.app.modules.shipments.models import Shipment, ShipmentActivity, ShipmentLine


def _with_relations(stmt):
    return stmt.options(
        joinedload(Shipment.purchase_order).joinedload(PurchaseOrder.supplier),
        joinedload(Shipment.dispatch),
        joinedload(Shipment.item),
        selectinload(Shipment.lines).joinedload(ShipmentLine.item),
        selectinload(Shipment.lines).joinedload(ShipmentLine.purchase_order).joinedload(PurchaseOrder.supplier),
        selectinload(Shipment.lines).selectinload(ShipmentLine.batches),
        selectinload(Shipment.activities).joinedload(ShipmentActivity.actor),
    )


def _arrival_filters(stmt, arrival_workspace="", receiving_readiness=""):
    if arrival_workspace in {"life", "healthcare"}:
        stmt = stmt.where(Shipment.arrival_workspace == arrival_workspace)
    if receiving_readiness == "pending":
        stmt = stmt.where(Shipment.arrival_workspace == "healthcare", Shipment.arrival_verification_status != "ALL_ITEMS_VERIFIED")
    elif receiving_readiness == "ready":
        stmt = stmt.where(Shipment.status == "CLEARED_FROM_PORT", Shipment.arrival_routing_status == "ACTIVE",
            Shipment.arrival_verification_status.in_({"ALL_ITEMS_VERIFIED", "NOT_REQUIRED"}))
    elif receiving_readiness == "routingpending":
        stmt = stmt.where(Shipment.arrival_routing_status.in_({"PENDING", "FAILED", "SYNC_PENDING"}))
    return stmt


def upcoming_shipments_statement(search: str = "", *, status: str = "", transport: str = "", include_details: bool = True,
                                arrival_workspace: str = "", receiving_readiness: str = ""):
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
            func.lower(Shipment.bl_number).like(identifier_prefix),
            func.lower(Shipment.container_number).like(identifier_prefix),
        ))
    stmt = filter_workflow_status(stmt, "shipments", Shipment.status, status)
    if transport:
        stmt = stmt.where(Shipment.transport_mode == transport)
    stmt = _arrival_filters(stmt, arrival_workspace, receiving_readiness)
    stmt = (_with_relations(stmt) if include_details else stmt.options(
        defer(Shipment.arrival_verification_summary),
        joinedload(Shipment.purchase_order).joinedload(PurchaseOrder.supplier),
        joinedload(Shipment.dispatch), joinedload(Shipment.item)))
    return action_destination(stmt.order_by(*action_first_order("shipments", Shipment.status, Shipment.created_at, Shipment.id)), 'shipment', Shipment.id)



def prepare_shipment_cards(shipments):
    """Only the selected parents' PO labels and product counts are required."""
    from SIERRA_LIFE.app.extensions import db
    ids = [shipment.id for shipment in shipments]
    if not ids:
        return
    summaries = {value: {'po_refs': [], 'suppliers': [], 'product_count': 0} for value in ids}
    rows = db.session.execute(select(ShipmentLine.shipment_id, PurchaseOrder.id,
        PurchaseOrder.po_ref, Supplier.name.label('supplier_name'), func.count().label('product_count'))
        .join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id)
        .outerjoin(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(ShipmentLine.shipment_id.in_(ids))
        .group_by(ShipmentLine.shipment_id, PurchaseOrder.id, PurchaseOrder.po_ref, Supplier.name)
        .order_by(ShipmentLine.shipment_id, func.min(ShipmentLine.id)))
    for row in rows:
        summary = summaries[row.shipment_id]
        summary['po_refs'].append(row.po_ref)
        if row.supplier_name is not None and row.supplier_name not in summary['suppliers']:
            summary['suppliers'].append(row.supplier_name)
        summary['product_count'] += int(row.product_count)
    for shipment in shipments:
        shipment.card_summary = summaries[shipment.id]
        if not shipment.card_summary['product_count'] and shipment.item_id:
            shipment.card_summary['product_count'] = 1

def shipment_by_id_statement(shipment_id: int):
    return _with_relations(select(Shipment).where(
        Shipment.id == shipment_id,
        Shipment.is_active.is_(True),
    ).limit(1))


def shipment_export_statement(search: str = "", *, status: str = "", transport: str = "", arrival_workspace: str = "", receiving_readiness: str = ""):
    stmt = (
        select(Shipment.shipment_ref, PurchaseOrder.po_ref, PurchaseOrderDispatch.dispatch_ref,
               Shipment.bl_number, Shipment.container_number,
               Item.item_code, Item.item_name, ShipmentLine.shipped_qty, Shipment.transport_mode,
               Shipment.dispatch_date, Shipment.expected_arrival_date, Shipment.actual_port_arrival_date,
               Shipment.actual_warehouse_arrival_date, Shipment.status, Supplier.name.label("supplier_name"),
               Shipment.arrival_workspace, Shipment.arrival_verification_status, Shipment.arrival_routing_status)
        .select_from(ShipmentLine)
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == Shipment.dispatch_id)
        .join(Item, Item.id == ShipmentLine.item_id)
        .where(
            Shipment.is_active.is_(True),
            PurchaseOrderDispatch.is_active.is_(True),
        )
    )
    q = (search or "").strip()
    if q:
        pattern=f"%{q}%"
        identifier_prefix=q.casefold()+"%"
        stmt=stmt.where(or_(Shipment.shipment_ref.ilike(pattern),PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrderDispatch.dispatch_ref.ilike(pattern),Item.item_code.ilike(pattern),Item.item_name.ilike(pattern),
            Item.nupco_code.ilike(pattern),Shipment.transport_mode.ilike(pattern),Shipment.status.ilike(pattern),
            func.lower(Shipment.bl_number).like(identifier_prefix),func.lower(Shipment.container_number).like(identifier_prefix)))
    stmt = filter_workflow_status(stmt, "shipments", Shipment.status, status)
    if transport: stmt=stmt.where(Shipment.transport_mode==transport)
    stmt = _arrival_filters(stmt, arrival_workspace, receiving_readiness)
    return stmt.order_by(Shipment.created_at.desc(),Shipment.id.desc(),ShipmentLine.id.asc())

