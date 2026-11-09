"""Read-only receipt lineage gate for Ready balances and Item Analysis.

The grouped commitment projection can only attribute quantities to known PO
lines. An unresolved historical receipt must therefore disqualify its PO from
staging rather than make those physical units look uncommitted. These four
predicates mirror ``require_resolved_receipt_lineage``; final write services
still run that canonical validator under the Purchase Order lock.
"""
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.modules.shipments.models import ShipmentLine, ShipmentLineBatch, WarehouseReceipt
from .models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderDispatchLine, PurchaseOrderLine
from .receiving_balance import receipt_lineage_statement


def resolved_receipt_scope(po_id=PurchaseOrder.id):
    """SQL predicate for one canonical PO, with no application-side row loop."""
    lineage = receipt_lineage_statement().subquery("ready_scope_receipt_lineage")
    source_line = aliased(PurchaseOrderLine, name="ready_scope_receipt_po_line")
    unresolved = exists(select(lineage.c.receipt_id).outerjoin(
        source_line, source_line.id == lineage.c.line_id).where(
        lineage.c.po_id == po_id,
        or_(lineage.c.line_id.is_(None), source_line.id.is_(None),
            source_line.purchase_order_id != lineage.c.po_id),
    ).correlate_except(lineage, source_line))

    receipt = aliased(WarehouseReceipt, name="ready_scope_shipment_receipt")
    shipment_line = aliased(ShipmentLine, name="ready_scope_shipment_line")
    shipment_mismatch = exists(select(receipt.id).join(
        shipment_line, shipment_line.id == receipt.shipment_line_id).where(
        receipt.purchase_order_id == po_id,
        or_(receipt.purchase_order_id != shipment_line.purchase_order_id,
            and_(receipt.purchase_order_line_id.is_not(None),
                 receipt.purchase_order_line_id != shipment_line.purchase_order_line_id)),
    ).correlate_except(receipt, shipment_line))

    batch_receipt = aliased(WarehouseReceipt, name="ready_scope_batch_receipt")
    batch = aliased(ShipmentLineBatch, name="ready_scope_shipment_batch")
    batch_line = aliased(ShipmentLine, name="ready_scope_batch_line")
    batch_mismatch = exists(select(batch_receipt.id).join(
        batch, batch.id == batch_receipt.shipment_line_batch_id).join(
        batch_line, batch_line.id == batch.shipment_line_id).where(
        batch_receipt.purchase_order_id == po_id,
        or_(batch_receipt.purchase_order_id != batch_line.purchase_order_id,
            and_(batch_receipt.shipment_line_id.is_not(None),
                 batch_receipt.shipment_line_id != batch_line.id),
            and_(batch_receipt.purchase_order_line_id.is_not(None),
                 batch_receipt.purchase_order_line_id != batch_line.purchase_order_line_id)),
    ).correlate_except(batch_receipt, batch, batch_line))

    dispatch_receipt = aliased(WarehouseReceipt, name="ready_scope_dispatch_receipt")
    dispatch_line = aliased(PurchaseOrderDispatchLine, name="ready_scope_dispatch_line")
    dispatch = aliased(PurchaseOrderDispatch, name="ready_scope_dispatch")
    dispatch_po_line = aliased(PurchaseOrderLine, name="ready_scope_dispatch_po_line")
    dispatch_mismatch = exists(select(dispatch_receipt.id).join(
        dispatch_line, dispatch_line.id == dispatch_receipt.dispatch_line_id).join(
        dispatch, dispatch.id == dispatch_line.dispatch_id).join(
        dispatch_po_line, dispatch_po_line.id == dispatch_line.purchase_order_line_id).where(
        dispatch_receipt.purchase_order_id == po_id,
        or_(dispatch_receipt.purchase_order_id != dispatch_line.purchase_order_id,
            dispatch_receipt.purchase_order_line_id != dispatch_line.purchase_order_line_id,
            dispatch_receipt.dispatch_id != dispatch_line.dispatch_id,
            dispatch_line.item_id != dispatch_po_line.item_id,
            and_(dispatch_receipt.shipment_id.is_(None), dispatch.transport_mode != "LOCAL")),
    ).correlate_except(dispatch_receipt, dispatch_line, dispatch, dispatch_po_line))

    return and_(~unresolved, ~shipment_mismatch, ~batch_mismatch, ~dispatch_mismatch)
