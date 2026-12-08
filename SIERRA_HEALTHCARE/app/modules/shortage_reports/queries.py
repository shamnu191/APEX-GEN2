from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.shortage_reports.models import WarehouseShortageReport
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.intercompany_models import IncomingShipment, IncomingShipmentLine, IncomingShipmentBatch


def _with_relations(stmt):
    return stmt.options(
        joinedload(WarehouseShortageReport.purchase_order),
        joinedload(WarehouseShortageReport.purchase_order_line),
        joinedload(WarehouseShortageReport.dispatch),
        joinedload(WarehouseShortageReport.shipment),
        joinedload(WarehouseShortageReport.shipment_line),
        joinedload(WarehouseShortageReport.warehouse_receipt),
        joinedload(WarehouseShortageReport.warehouse_receipt).joinedload(WarehouseReceipt.incoming_batch)
            .load_only(IncomingShipmentBatch.id, IncomingShipmentBatch.line_id)
            .joinedload(IncomingShipmentBatch.line)
            .load_only(IncomingShipmentLine.id, IncomingShipmentLine.source_po_reference),
        joinedload(WarehouseShortageReport.inbound_receipt),
        joinedload(WarehouseShortageReport.inbound_receipt).joinedload(InboundReceipt.incoming_handover)
            .load_only(IncomingShipment.id, IncomingShipment.source_reference, IncomingShipment.dispatch_reference),
        joinedload(WarehouseShortageReport.inbound_receipt_line),
        joinedload(WarehouseShortageReport.item),
        joinedload(WarehouseShortageReport.recorder),
    )


def shortage_report_statement(search: str = "", *, source_type: str = ""):
    stmt = select(WarehouseShortageReport)
    if source_type in {"PURCHASE", "DIRECT"}:
        stmt = stmt.where(WarehouseShortageReport.source_type == source_type)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = (
            stmt
            .outerjoin(PurchaseOrder, PurchaseOrder.id == WarehouseShortageReport.purchase_order_id)
            .outerjoin(PurchaseOrderDispatch, PurchaseOrderDispatch.id == WarehouseShortageReport.dispatch_id)
            .outerjoin(Shipment, Shipment.id == WarehouseShortageReport.shipment_id)
            .outerjoin(WarehouseReceipt, WarehouseReceipt.id == WarehouseShortageReport.warehouse_receipt_id)
            .join(InboundReceipt, InboundReceipt.id == WarehouseShortageReport.inbound_receipt_id)
            .outerjoin(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseShortageReport.incoming_batch_id)
            .outerjoin(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
            .outerjoin(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
            .join(Item, Item.id == WarehouseShortageReport.item_id)
            .where(or_(
                WarehouseShortageReport.shortage_ref.ilike(pattern),
                PurchaseOrder.po_ref.ilike(pattern),
                PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
                Shipment.shipment_ref.ilike(pattern),
                IncomingShipment.source_reference.ilike(pattern), IncomingShipment.dispatch_reference.ilike(pattern),
                IncomingShipmentLine.source_po_reference.ilike(pattern),
                WarehouseReceipt.receipt_ref.ilike(pattern),
                InboundReceipt.receipt_ref.ilike(pattern),
                Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern),
                Item.nupco_code.ilike(pattern),
            ))
        )
    return _with_relations(stmt).order_by(WarehouseShortageReport.created_at.desc(), WarehouseShortageReport.id.desc())


def shortage_report_by_id_statement(report_id: int):
    return _with_relations(
        select(WarehouseShortageReport).where(WarehouseShortageReport.id == int(report_id)).limit(1)
    )


def shortage_report_export_statement(search: str = "", *, source_type: str = ""):
    stmt = (
        select(
            WarehouseShortageReport.shortage_ref,
            WarehouseShortageReport.source_type,
            func.coalesce(PurchaseOrder.po_ref, IncomingShipmentLine.source_po_reference).label("po_ref"),
            func.coalesce(PurchaseOrderDispatch.dispatch_ref, IncomingShipment.dispatch_reference).label("dispatch_ref"),
            func.coalesce(Shipment.shipment_ref, IncomingShipment.source_reference).label("shipment_ref"),
            func.coalesce(WarehouseReceipt.receipt_ref, InboundReceipt.receipt_ref).label("receipt_ref"),
            func.coalesce(PurchaseOrder.supplier_name_snapshot, Item.manufacturer).label("supplier_name"),
            Item.item_code,
            Item.nupco_code,
            Item.item_name,
            WarehouseShortageReport.expected_qty,
            WarehouseShortageReport.good_qty,
            WarehouseShortageReport.damage_qty,
            WarehouseShortageReport.missing_qty,
            User.username.label("reported_by"),
            WarehouseShortageReport.recorded_at,
        )
        .select_from(WarehouseShortageReport)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == WarehouseShortageReport.purchase_order_id)
        .outerjoin(PurchaseOrderDispatch, PurchaseOrderDispatch.id == WarehouseShortageReport.dispatch_id)
        .outerjoin(Shipment, Shipment.id == WarehouseShortageReport.shipment_id)
        .outerjoin(WarehouseReceipt, WarehouseReceipt.id == WarehouseShortageReport.warehouse_receipt_id)
        .join(InboundReceipt, InboundReceipt.id == WarehouseShortageReport.inbound_receipt_id)
        .outerjoin(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseShortageReport.incoming_batch_id)
        .outerjoin(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
        .outerjoin(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
        .join(Item, Item.id == WarehouseShortageReport.item_id)
        .outerjoin(User, User.id == WarehouseShortageReport.recorded_by)
    )
    if source_type in {"PURCHASE", "DIRECT"}:
        stmt = stmt.where(WarehouseShortageReport.source_type == source_type)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            WarehouseShortageReport.shortage_ref.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
            Shipment.shipment_ref.ilike(pattern),
            IncomingShipment.source_reference.ilike(pattern), IncomingShipment.dispatch_reference.ilike(pattern),
            IncomingShipmentLine.source_po_reference.ilike(pattern),
            WarehouseReceipt.receipt_ref.ilike(pattern),
            InboundReceipt.receipt_ref.ilike(pattern),
            Item.item_code.ilike(pattern),
            Item.item_name.ilike(pattern),
            Item.nupco_code.ilike(pattern),
        ))
    return stmt.order_by(WarehouseShortageReport.created_at.desc(), WarehouseShortageReport.id.desc())
