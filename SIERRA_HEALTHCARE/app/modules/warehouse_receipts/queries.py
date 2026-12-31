from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from SIERRA_HEALTHCARE.app.core.reference_presentation import inventory_search
from sqlalchemy import case, exists, func, literal, or_, select
from sqlalchemy.orm import joinedload, selectinload
from SIERRA_HEALTHCARE.app.core.workflow_actionability import filter_workflow_status, action_first_order

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.items.models import Item, ItemFlavour
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch
from ..shipments.queries import supplier_reference_match
from SIERRA_HEALTHCARE.app.modules.shipments.models import SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_CLEARED_PORT, SHIPMENT_RECEIVED_WAREHOUSE, Shipment, ShipmentLine, ShipmentLineBatch, WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.services import (
    RECEIVING_ALLOCATED,
    RECEIVING_AWAITING,
    RECEIVING_AWAITING_ARRIVAL,
    RECEIVING_AWAITING_ALLOCATION,
)


def _received_totals_subquery():
    return (
        select(
            WarehouseReceipt.shipment_id.label("shipment_id"),
            func.sum(WarehouseReceipt.received_qty).label("accounted_qty"),
            func.sum(WarehouseReceipt.accepted_qty).label("accepted_qty"),
            func.sum(case(
                (
                    (WarehouseReceipt.inventory_receipt_id.is_(None)) & (WarehouseReceipt.accepted_qty > 0),
                    WarehouseReceipt.accepted_qty,
                ),
                else_=0,
            )).label("awaiting_allocation_qty"),
            func.sum(case(
                (WarehouseReceipt.inventory_receipt_id.is_not(None), WarehouseReceipt.accepted_qty),
                else_=0,
            )).label("allocated_qty"),
            func.max(WarehouseReceipt.id).label("latest_receipt_id"),
        )
        .group_by(WarehouseReceipt.shipment_id)
        .subquery("warehouse_received_totals")
    )


def _status_expression(accounted_qty, awaiting_allocation_qty, shipped_qty):
    return case(
        (Shipment.status == SHIPMENT_CLEARED_PORT, literal(RECEIVING_AWAITING_ARRIVAL)),
        (func.coalesce(accounted_qty, 0) < shipped_qty, literal(RECEIVING_AWAITING)),
        (func.coalesce(awaiting_allocation_qty, 0) > 0, literal(RECEIVING_AWAITING_ALLOCATION)),
        else_=literal(RECEIVING_ALLOCATED),
    )


def _with_receiving_relations(stmt):
    return stmt.options(
        joinedload(Shipment.purchase_order),
        joinedload(Shipment.dispatch),
        joinedload(Shipment.item),
        selectinload(Shipment.lines).joinedload(ShipmentLine.item),
        selectinload(Shipment.lines).joinedload(ShipmentLine.purchase_order),
        selectinload(Shipment.lines).selectinload(ShipmentLine.batches),
        selectinload(Shipment.warehouse_receipts).options(
            joinedload(WarehouseReceipt.actor),
            joinedload(WarehouseReceipt.purchase_order),
            joinedload(WarehouseReceipt.shipment_line).joinedload(ShipmentLine.item),
            joinedload(WarehouseReceipt.shipment_line_batch),
            joinedload(WarehouseReceipt.damage_report).joinedload(WarehouseDamageReport.reporter),
            joinedload(WarehouseReceipt.shortage_report),
            joinedload(WarehouseReceipt.inventory_receipt).options(
                selectinload(InventoryReceipt.allocations).joinedload(InventoryReceiptLocation.location),
            ),
        ),
    )


def warehouse_receipt_queue_statement(search: str = "", *, status: str = "", include_details: bool = True):
    totals = _received_totals_subquery()
    status_expr = _status_expression(totals.c.accounted_qty, totals.c.awaiting_allocation_qty, Shipment.shipped_qty)
    stmt = (
        select(Shipment)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == Shipment.dispatch_id)
        .outerjoin(totals, totals.c.shipment_id == Shipment.id)
        .where(Shipment.status.in_({SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}), Shipment.is_active.is_(True), PurchaseOrderDispatch.is_active.is_(True))
    )
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        identifier_prefix = q.casefold() + "%"
        receipt_match = exists(
            select(1)
            .select_from(WarehouseReceipt)
            .outerjoin(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
            .outerjoin(ItemFlavour, ItemFlavour.id == InventoryReceipt.flavour_id)
            .outerjoin(WarehouseDamageReport, WarehouseDamageReport.warehouse_receipt_id == WarehouseReceipt.id)
            .where(
                WarehouseReceipt.shipment_id == Shipment.id,
                or_(
                    WarehouseReceipt.receipt_ref.ilike(pattern),
                    ItemFlavour.code.ilike(pattern), ItemFlavour.name.ilike(pattern),
                    inventory_search(InventoryReceipt.inventory_ref, pattern),
                    WarehouseReceipt.batch.ilike(pattern),
                    WarehouseDamageReport.damage_ref.ilike(pattern),
                ),
            )
        )
        line_item_match = exists(
            select(1).select_from(ShipmentLine).join(Item, Item.id == ShipmentLine.item_id).where(
                ShipmentLine.shipment_id == Shipment.id,
                or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))),
            )
        )
        line_po_match = exists(
            select(1).select_from(ShipmentLine).join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id).where(
                ShipmentLine.shipment_id == Shipment.id, PurchaseOrder.po_ref.ilike(pattern)
            )
        )
        stmt = stmt.where(or_(
            line_po_match, supplier_reference_match(pattern), PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
            Shipment.shipment_ref.ilike(pattern), line_item_match, receipt_match,
            func.lower(Shipment.bl_number).like(identifier_prefix),
            func.lower(Shipment.container_number).like(identifier_prefix),
        ))
    stmt = filter_workflow_status(stmt, "warehouse_receiving", status_expr, status)
    if include_details:
        stmt = _with_receiving_relations(stmt)
    return action_destination((stmt.order_by(
        *action_first_order("warehouse_receiving", status_expr, Shipment.created_at, Shipment.id),
    )), 'shipment', Shipment.id)


def shipment_card_rows(shipment_ids):
    """One parent row plus compact page-only receipt/line summaries."""
    from sqlalchemy.dialects.postgresql import aggregate_order_by
    from SIERRA_HEALTHCARE.app.extensions import db
    ids = list(shipment_ids)
    if not ids:
        return {}
    receipts = {row.shipment_id: row for row in db.session.execute(select(
        WarehouseReceipt.shipment_id, func.sum(WarehouseReceipt.received_qty).label('accounted'),
        func.sum(WarehouseReceipt.accepted_qty).label('accepted'),
        func.sum(WarehouseReceipt.missing_qty).label('missing'))
        .where(WarehouseReceipt.shipment_id.in_(ids)).group_by(WarehouseReceipt.shipment_id))}
    counts = dict(db.session.execute(select(ShipmentLine.shipment_id, func.count())
        .where(ShipmentLine.shipment_id.in_(ids)).group_by(ShipmentLine.shipment_id)).all())
    first_items = dict(db.session.execute(select(ShipmentLine.shipment_id, Item.item_name)
        .join(Item, Item.id == ShipmentLine.item_id).where(ShipmentLine.shipment_id.in_(ids))
        .distinct(ShipmentLine.shipment_id).order_by(ShipmentLine.shipment_id, ShipmentLine.id)).all())
    po_lines = (select(ShipmentLine.shipment_id, PurchaseOrder.po_ref,
        func.min(ShipmentLine.id).label('first_id')).join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id)
        .where(ShipmentLine.shipment_id.in_(ids)).group_by(ShipmentLine.shipment_id, PurchaseOrder.id, PurchaseOrder.po_ref)
        .subquery('receiving_page_po_refs'))
    references = dict(db.session.execute(select(po_lines.c.shipment_id,
        func.array_agg(aggregate_order_by(po_lines.c.po_ref, po_lines.c.first_id)))
        .group_by(po_lines.c.shipment_id)).all())
    rows = list(db.session.scalars(select(Shipment).where(Shipment.id.in_(ids)).options(
        joinedload(Shipment.purchase_order), joinedload(Shipment.dispatch), joinedload(Shipment.item))))
    for shipment in rows:
        received = receipts.get(shipment.id)
        shipment.card_summary = dict(accounted=int(received.accounted or 0) if received else 0,
            accepted=int(received.accepted or 0) if received else 0,
            missing=int(received.missing or 0) if received else 0,
            po_refs=references.get(shipment.id, []), line_count=counts.get(shipment.id, 0),
            item_name=first_items.get(shipment.id) or (shipment.item.item_name if shipment.item else '—'))
    return {row.id: row for row in rows}


def warehouse_shipment_by_id_statement(shipment_id: int):
    return _with_receiving_relations(
        select(Shipment).where(Shipment.id == shipment_id).limit(1)
    )


def warehouse_receipt_export_statement(search: str = "", *, status: str = ""):
    totals = _received_totals_subquery()
    status_expr = _status_expression(totals.c.accounted_qty, totals.c.awaiting_allocation_qty, Shipment.shipped_qty)
    locations = (
        select(
            InventoryReceiptLocation.receipt_id.label("inventory_receipt_id"),
            func.string_agg(
                func.concat(
                    Location.main_location,
                    " - ",
                    Location.rack,
                    " (",
                    func.to_char(InventoryReceiptLocation.quantity, "FM999,999,999,999,999,990"),
                    ")",
                ),
                "; ",
            ).label("locations"),
        )
        .join(Location, Location.id == InventoryReceiptLocation.location_id)
        .group_by(InventoryReceiptLocation.receipt_id)
        .subquery("warehouse_receipt_location_summary")
    )
    stmt = (
        select(
            WarehouseReceipt.receipt_ref,
            PurchaseOrder.po_ref,
            PurchaseOrder.id.label('canonical_purchase_order_id'),
            ShipmentLine.purchase_order_line_id.label('canonical_purchase_order_line_id'),
            PurchaseOrderDispatch.dispatch_ref,
            Shipment.shipment_ref,
            Shipment.bl_number,
            Shipment.container_number,
            func.coalesce(ItemFlavour.code, Item.item_code).label("item_code"),
            Item.nupco_code,
            case((ItemFlavour.id.is_not(None), Item.item_name + " — " + ItemFlavour.name),
                 else_=Item.item_name).label("item_name"),
            func.coalesce(ShipmentLine.shipped_qty, Shipment.shipped_qty).label("shipment_qty"),
            WarehouseReceipt.accepted_qty,
            (WarehouseReceipt.received_qty - WarehouseReceipt.accepted_qty - WarehouseReceipt.missing_qty).label("damage_qty"),
            WarehouseReceipt.missing_qty.label("missing_qty"),
            WarehouseReceipt.received_qty.label("accounted_qty"),
            WarehouseReceipt.batch,
            WarehouseReceipt.mfg_date,
            WarehouseReceipt.exp_date,
            WarehouseReceipt.sfda_status,
            locations.c.locations,
            WarehouseDamageReport.damage_ref,
            WarehouseDamageReport.remarks.label("damage_remarks"),
            User.username.label("received_by"),
            WarehouseReceipt.created_at,
            status_expr.label("receiving_status"),
            case(
                (WarehouseReceipt.accepted_qty <= 0, literal(RECEIVING_ALLOCATED)),
                (WarehouseReceipt.inventory_receipt_id.is_(None), literal(RECEIVING_AWAITING_ALLOCATION)),
                else_=literal(RECEIVING_ALLOCATED),
            ).label("receipt_allocation_status"),
        )
        .select_from(Shipment)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == Shipment.dispatch_id)
        .outerjoin(totals, totals.c.shipment_id == Shipment.id)
        .outerjoin(WarehouseReceipt, WarehouseReceipt.shipment_id == Shipment.id)
        .outerjoin(ShipmentLine, ShipmentLine.id == WarehouseReceipt.shipment_line_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == func.coalesce(ShipmentLine.purchase_order_id, Shipment.purchase_order_id))
        .outerjoin(Item, Item.id == func.coalesce(ShipmentLine.item_id, Shipment.item_id))
        .outerjoin(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
        .outerjoin(ItemFlavour, ItemFlavour.id == InventoryReceipt.flavour_id)
        .outerjoin(WarehouseDamageReport, WarehouseDamageReport.warehouse_receipt_id == WarehouseReceipt.id)
        .outerjoin(User, User.id == WarehouseReceipt.created_by)
        .outerjoin(locations, locations.c.inventory_receipt_id == InventoryReceipt.id)
        .where(Shipment.status.in_({SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}), Shipment.is_active.is_(True), PurchaseOrderDispatch.is_active.is_(True))
    )
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        identifier_prefix = q.casefold() + "%"
        stmt = stmt.where(or_(
            WarehouseReceipt.receipt_ref.ilike(pattern),
            ItemFlavour.code.ilike(pattern), ItemFlavour.name.ilike(pattern),
            WarehouseDamageReport.damage_ref.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern), supplier_reference_match(pattern),
            PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
            Shipment.shipment_ref.ilike(pattern),
            func.lower(Shipment.bl_number).like(identifier_prefix),
            func.lower(Shipment.container_number).like(identifier_prefix),
            Item.item_code.ilike(pattern),
            Item.item_name.ilike(pattern),
            inventory_search(InventoryReceipt.inventory_ref, pattern),
            WarehouseReceipt.batch.ilike(pattern),
        ))
    stmt = filter_workflow_status(stmt, "warehouse_receiving", status_expr, status)
    return stmt.order_by(
        Shipment.actual_warehouse_arrival_date.desc().nullslast(),
        Shipment.cleared_from_port_date.desc().nullslast(),
        Shipment.id.desc(),
        WarehouseReceipt.created_at.desc().nullslast(),
        WarehouseReceipt.id.desc().nullslast(),
    )
