from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InboundReceiptLine
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.intercompany_models import IncomingShipment, IncomingShipmentLine, IncomingShipmentBatch


def _with_relations(stmt):
    return stmt.options(
        joinedload(WarehouseDamageReport.purchase_order),
        joinedload(WarehouseDamageReport.dispatch),
        joinedload(WarehouseDamageReport.shipment),
        joinedload(WarehouseDamageReport.warehouse_receipt).joinedload(WarehouseReceipt.inventory_receipt),
        joinedload(WarehouseDamageReport.warehouse_receipt).joinedload(WarehouseReceipt.shipment_line),
        joinedload(WarehouseDamageReport.warehouse_receipt).joinedload(WarehouseReceipt.incoming_batch)
            .load_only(IncomingShipmentBatch.id, IncomingShipmentBatch.line_id, IncomingShipmentBatch.quantity)
            .joinedload(IncomingShipmentBatch.line)
            .load_only(IncomingShipmentLine.id, IncomingShipmentLine.handover_id, IncomingShipmentLine.source_po_reference)
            .joinedload(IncomingShipmentLine.handover)
            .load_only(IncomingShipment.id, IncomingShipment.source_reference, IncomingShipment.source_shipment_id, IncomingShipment.dispatch_reference),
        joinedload(WarehouseDamageReport.inbound_receipt_line).joinedload(InboundReceiptLine.receipt),
        joinedload(WarehouseDamageReport.item),
        joinedload(WarehouseDamageReport.reporter),
    )


def damage_report_statement(search: str = ""):
    stmt = select(WarehouseDamageReport)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = (
            stmt
            .outerjoin(PurchaseOrder, PurchaseOrder.id == WarehouseDamageReport.purchase_order_id)
            .outerjoin(PurchaseOrderDispatch, PurchaseOrderDispatch.id == WarehouseDamageReport.dispatch_id)
            .outerjoin(Shipment, Shipment.id == WarehouseDamageReport.shipment_id)
            .outerjoin(WarehouseReceipt, WarehouseReceipt.id == WarehouseDamageReport.warehouse_receipt_id)
            .outerjoin(InboundReceiptLine, InboundReceiptLine.id == WarehouseDamageReport.inbound_receipt_line_id)
            .outerjoin(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
            .outerjoin(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id)
            .outerjoin(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
            .outerjoin(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
            .join(Item, Item.id == WarehouseDamageReport.item_id)
            .where(or_(
                WarehouseDamageReport.damage_ref.ilike(pattern),
                PurchaseOrder.po_ref.ilike(pattern),
                PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
                Shipment.shipment_ref.ilike(pattern),
                IncomingShipment.source_reference.ilike(pattern), IncomingShipment.dispatch_reference.ilike(pattern),
                IncomingShipmentLine.source_po_reference.ilike(pattern),
                WarehouseReceipt.receipt_ref.ilike(pattern),
                InboundReceipt.receipt_ref.ilike(pattern),
                Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern),
            ))
        )
    return _with_relations(stmt).order_by(WarehouseDamageReport.created_at.desc(), WarehouseDamageReport.id.desc())


def damage_report_by_id_statement(report_id: int):
    return _with_relations(select(WarehouseDamageReport).where(WarehouseDamageReport.id == report_id).limit(1))


def damage_report_export_statement(search: str = ""):
    stmt = (
        select(
            WarehouseDamageReport.damage_ref,
            func.coalesce(PurchaseOrder.po_ref, IncomingShipmentLine.source_po_reference).label("po_ref"),
            func.coalesce(PurchaseOrderDispatch.dispatch_ref, IncomingShipment.dispatch_reference).label("dispatch_ref"),
            func.coalesce(Shipment.shipment_ref, IncomingShipment.source_reference).label("shipment_ref"),
            WarehouseReceipt.receipt_ref.label("warehouse_receipt_ref"),
            InboundReceipt.receipt_ref.label("direct_receipt_ref"),
            func.coalesce(PurchaseOrder.supplier_name_snapshot, Item.manufacturer).label("supplier_name"),
            Item.item_code,
            Item.nupco_code,
            Item.item_name,
            WarehouseDamageReport.damage_qty,
            WarehouseDamageReport.remarks,
            User.username.label("reported_by"),
            WarehouseDamageReport.reported_at,
        )
        .select_from(WarehouseDamageReport)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == WarehouseDamageReport.purchase_order_id)
        .outerjoin(PurchaseOrderDispatch, PurchaseOrderDispatch.id == WarehouseDamageReport.dispatch_id)
        .outerjoin(Shipment, Shipment.id == WarehouseDamageReport.shipment_id)
        .outerjoin(WarehouseReceipt, WarehouseReceipt.id == WarehouseDamageReport.warehouse_receipt_id)
        .outerjoin(InboundReceiptLine, InboundReceiptLine.id == WarehouseDamageReport.inbound_receipt_line_id)
        .outerjoin(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .outerjoin(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id)
        .outerjoin(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
        .outerjoin(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
        .join(Item, Item.id == WarehouseDamageReport.item_id)
        .outerjoin(User, User.id == WarehouseDamageReport.reported_by)
    )
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            WarehouseDamageReport.damage_ref.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
            Shipment.shipment_ref.ilike(pattern),
            IncomingShipment.source_reference.ilike(pattern), IncomingShipment.dispatch_reference.ilike(pattern),
            IncomingShipmentLine.source_po_reference.ilike(pattern),
            WarehouseReceipt.receipt_ref.ilike(pattern),
            InboundReceipt.receipt_ref.ilike(pattern),
            Item.item_code.ilike(pattern),
            Item.item_name.ilike(pattern),
        ))
    return stmt.order_by(WarehouseDamageReport.created_at.desc(), WarehouseDamageReport.id.desc())
