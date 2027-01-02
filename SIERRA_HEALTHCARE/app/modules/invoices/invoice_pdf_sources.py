"""Read-only, invoice-bounded batch evidence for document previews.

Exact Original coverage retains its recorded invoice-line identity. Shared
replacement/reconciled/booking sources are explicitly marked as pools: their
physical quantities are never represented as the invoice's financial quantity.
"""
from collections import defaultdict

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased


def invoice_batch_data(user, invoice, lines):
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import confirmed_return_qty_by_transfer_line_subquery
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutLine, TransferOutReturnLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBatchAllocation, OperationsBatchAllocationLine
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import (
        DeliveryArrangement, DeliveryShipment, DeliveryCoverage, DeliveryPhysical,
        DeliveryReconciliation, DeliveryReconciliationCoverage, BookingInvoiceAllocation,
    )
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import (
        physical_quantities_subquery, reconciled_physical_subquery,
        invoice_coverage_by_association, booking_invoice_allocation_subquery,
    )
    from .invoice_pdf import InvoicePDFBatch

    if invoice.status != 'ACTIVE':
        return {}
    ids = [line.id for line in lines if line.effective_qty > 0]
    if not ids:
        return {}
    selected = {int(line.id): line for line in lines}
    direct_filter = (DeliveryCoverage.invoice_line_id.in_(ids),
                     DeliveryCoverage.revoked_correction_id.is_(None))
    recon_filter = (DeliveryReconciliationCoverage.invoice_line_id.in_(ids),
                    DeliveryReconciliation.revoked_correction_id.is_(None))
    legacy_filter = (TransferOut.source_type == 'Invoice', TransferOut.source_record_id == invoice.id,
        TransferOut.status == 'Confirmed',
        ~select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id == TransferOut.id).exists())
    booking_filter = (BookingInvoiceAllocation.invoice_line_id.in_(ids),
                      BookingInvoiceAllocation.revoked_correction_id.is_(None))
    source_exists = db.session.execute(select(
        select(DeliveryCoverage.id).where(*direct_filter).exists().label('direct'),
        select(DeliveryReconciliationCoverage.id).join(DeliveryReconciliation,
            DeliveryReconciliation.id == DeliveryReconciliationCoverage.reconciliation_id)
            .where(*recon_filter).exists().label('reconciled'),
        select(TransferOut.id).where(*legacy_filter).exists().label('legacy'),
        select(BookingInvoiceAllocation.id).where(*booking_filter).exists().label('booking'),
    )).one()
    # A normal invoice is saved before stock preparation. One bounded presence
    # read avoids materializing any physical/allocation windows for that case.
    if not any(source_exists):
        return {}
    records = defaultdict(list)
    seen = set()
    direct_physical = set()

    def add(line_id, row, *, source, evidence, kind='DELIVERED', shared=False, replacement=False):
        qty = int(row.quantity or 0)
        if qty <= 0:
            return
        identity = (int(line_id), *evidence)
        if identity in seen:
            return
        seen.add(identity)
        records[str(line_id)].append(InvoicePDFBatch(
            batch=str(row.batch or ''),
            mfg_date=row.mfg_date.isoformat() if row.mfg_date else '',
            exp_date=row.exp_date.isoformat() if row.exp_date else '',
            quantity=qty, item_code=str(row.item_code or ''), item_name=str(row.item_name or ''),
            source=source, kind=kind, shared=shared, replacement=replacement))

    direct = list(db.session.execute(select(DeliveryCoverage.id, DeliveryCoverage.shipment_id)
        .where(*direct_filter))) if source_exists.direct else []
    recon_ids = list(db.session.scalars(select(DeliveryReconciliationCoverage.reconciliation_id)
        .join(DeliveryReconciliation, DeliveryReconciliation.id == DeliveryReconciliationCoverage.reconciliation_id)
        .where(*recon_filter).distinct())) if source_exists.reconciled else []
    direct_values, recon_values = invoice_coverage_by_association(ids) if direct or recon_ids else ({}, {})

    if direct:
        shipment_ids = {row.shipment_id for row in direct}
        transfer_ids = select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.shipment_id.in_(shipment_ids))
        physical = physical_quantities_subquery('invoice_pdf_direct_batches', transfer_line_ids=transfer_ids)
        statement = (select(DeliveryCoverage.id.label('coverage_id'), DeliveryCoverage.invoice_line_id,
            DeliveryArrangement.method, TransferOut.transfer_ref, TransferOutLine.batch,
            TransferOutLine.mfg_date, TransferOutLine.exp_date, Item.id.label('item_id'), Item.item_code,
            Item.item_name, physical.c.physical_id, physical.c.net_qty.label('quantity')).select_from(DeliveryCoverage)
            .join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id)
            .join(DeliveryArrangement, DeliveryArrangement.id == DeliveryShipment.arrangement_id)
            .join(physical, and_(physical.c.shipment_id == DeliveryShipment.id, or_(
                and_(DeliveryArrangement.method == 'ORIGINAL', physical.c.original_coverage_id == DeliveryCoverage.id),
                DeliveryArrangement.method == 'REPLACEMENT')))
            .join(TransferOutLine, TransferOutLine.id == physical.c.transfer_out_line_id)
            .join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id)
            .join(Item, Item.id == TransferOutLine.item_id)
            .where(DeliveryCoverage.id.in_([row.id for row in direct]), physical.c.net_qty > 0,
                   item_cost_visibility_predicate(user)).order_by(DeliveryCoverage.id, physical.c.physical_id))
        for row in db.session.execute(statement):
            if direct_values.get(row.coverage_id, 0) <= 0:
                continue
            replacement = row.method == 'REPLACEMENT'
            # The join on original_coverage_id is the exact commercial owner.
            # Item and batch labels always describe the recorded physical issue.
            direct_physical.add((int(row.invoice_line_id), int(row.physical_id)))
            add(row.invoice_line_id, row, source=row.transfer_ref,
                evidence=('direct_physical', int(row.physical_id)), shared=replacement, replacement=replacement)

    if recon_ids:
        from ..delivery_notes.models import DeliveryNoteLine
        from .models import InvoiceLine
        original=aliased(DeliveryCoverage)
        assigned = reconciled_physical_subquery('invoice_pdf_reconciled_batches', reconciliation_ids=recon_ids)
        statement = (select(DeliveryReconciliationCoverage.id.label('coverage_id'), DeliveryReconciliationCoverage.invoice_line_id,
            DeliveryReconciliation.method, DeliveryReconciliation.reconciliation_ref, TransferOutLine.batch,
            TransferOutLine.mfg_date, TransferOutLine.exp_date, Item.id.label('item_id'), Item.item_code,
            Item.item_name, assigned.c.id.label('assigned_id'), assigned.c.physical_id,
            func.coalesce(DeliveryNoteLine.item_id,InvoiceLine.item_id,Item.id).label('owner_item_id'),
            assigned.c.net_qty.label('quantity')).select_from(DeliveryReconciliationCoverage)
            .join(DeliveryReconciliation, DeliveryReconciliation.id == DeliveryReconciliationCoverage.reconciliation_id)
            .join(assigned, assigned.c.reconciliation_id == DeliveryReconciliation.id)
            .join(DeliveryPhysical, DeliveryPhysical.id == assigned.c.physical_id)
            .join(TransferOutLine, TransferOutLine.id == DeliveryPhysical.transfer_out_line_id)
            .join(Item, Item.id == TransferOutLine.item_id)
            .outerjoin(original,original.id==DeliveryPhysical.original_coverage_id)
            .outerjoin(DeliveryNoteLine,DeliveryNoteLine.id==original.delivery_note_line_id)
            .outerjoin(InvoiceLine,InvoiceLine.id==original.invoice_line_id)
            .where(DeliveryReconciliationCoverage.invoice_line_id.in_(ids), assigned.c.net_qty > 0,
                   item_cost_visibility_predicate(user)).order_by(DeliveryReconciliationCoverage.id, assigned.c.id))
        for row in db.session.execute(statement):
            if recon_values.get(row.coverage_id, 0) <= 0:
                continue
            replacement = row.method == 'REPLACEMENT'
            if not replacement and int(row.owner_item_id) != int(selected[row.invoice_line_id].item_id):
                continue
            if (int(row.invoice_line_id), int(row.physical_id)) in direct_physical:
                continue  # Already represented by the same complete physical pool.
            add(row.invoice_line_id, row, source=row.reconciliation_ref,
                evidence=('reconciled_physical', int(row.assigned_id)), shared=True, replacement=replacement)

    # Pre-canonical, directly invoice-linked transfers retain their exact source
    # Invoice ID. A pooled line is labelled as such; no item-name matching occurs.
    legacy_transfer_ids = select(TransferOut.id).where(*legacy_filter)
    legacy_line_ids = select(TransferOutLine.id).where(TransferOutLine.transfer_out_id.in_(legacy_transfer_ids))
    returned = confirmed_return_qty_by_transfer_line_subquery('invoice_pdf_legacy_returned')
    returned = returned.element.where(TransferOutReturnLine.transfer_out_line_id.in_(legacy_line_ids)).subquery('invoice_pdf_legacy_returns')
    quantity = func.greatest(0, TransferOutLine.quantity - func.coalesce(returned.c.returned_qty, 0))
    legacy = (select(TransferOut.transfer_ref, TransferOut.replacement_mode, TransferOutLine.item_id,
        TransferOutLine.id.label('transfer_line_id'),
        TransferOutLine.batch, TransferOutLine.mfg_date, TransferOutLine.exp_date, Item.item_code,
        Item.item_name, quantity.label('quantity')).select_from(TransferOut)
        .join(TransferOutLine, TransferOutLine.transfer_out_id == TransferOut.id)
        .join(Item, Item.id == TransferOutLine.item_id)
        .outerjoin(returned, returned.c.transfer_out_line_id == TransferOutLine.id)
        .where(TransferOut.id.in_(legacy_transfer_ids), quantity > 0, item_cost_visibility_predicate(user)))
    for row in db.session.execute(legacy) if source_exists.legacy else ():
        if row.replacement_mode:
            # Old generic invoice links do not prove which replacement product
            # covers which original line. Omit that ambiguous batch attribution.
            continue
        for line in lines:
            if line.id in selected and line.effective_qty > 0 and int(line.item_id) == int(row.item_id):
                add(line.id, row, source=row.transfer_ref, evidence=('legacy_transfer', int(row.transfer_line_id)), shared=True)

    # Invoice-first documents usually have no booking association. Avoid two
    # windowed allocation/fulfilment queries when their bounded source is empty.
    source_kinds = list(db.session.execute(select(BookingInvoiceAllocation.booking_id,
        BookingInvoiceAllocation.delivery_request_offer_line_id)
        .where(*booking_filter))) if source_exists.booking else []
    has_bookings = any(row.booking_id is not None for row in source_kinds)
    has_offers = any(row.delivery_request_offer_line_id is not None for row in source_kinds)
    if has_bookings or has_offers:
        pending = booking_invoice_allocation_subquery('invoice_pdf_pending_booking', invoice_line_ids=ids, pending=True)
        booking = aliased(OperationsBooking)
        owner_id = func.coalesce(booking.fulfillment_owner_booking_id, booking.id)
        owner_booking = aliased(OperationsBooking)
        available = OperationsBatchAllocationLine.allocated_qty - OperationsBatchAllocationLine.issued_qty
        allocation = (select(pending.c.invoice_line_id, booking.item_id.label('owner_item_id'), booking.fulfillment_mode, owner_booking.booking_ref,
            OperationsBatchAllocationLine.id.label('allocation_line_id'),
            InventoryReceipt.item_id, InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
            Item.item_code, Item.item_name, available.label('quantity')).select_from(pending)
            .join(booking, booking.id == pending.c.booking_id)
            .join(owner_booking, owner_booking.id == owner_id)
            .join(OperationsBatchAllocation, OperationsBatchAllocation.operations_booking_id == owner_id)
            .join(OperationsBatchAllocationLine, OperationsBatchAllocationLine.allocation_id == OperationsBatchAllocation.id)
            .join(InventoryReceipt, InventoryReceipt.id == OperationsBatchAllocationLine.inventory_receipt_id)
            .join(Item, Item.id == InventoryReceipt.item_id)
            .where(pending.c.effective_qty > 0, OperationsBatchAllocation.status == 'ACTIVE', available > 0,
                   item_cost_visibility_predicate(user)).order_by(pending.c.invoice_line_id, OperationsBatchAllocationLine.id))
        for row in db.session.execute(allocation) if has_bookings else ():
            if row.fulfillment_mode != 'REPLACEMENT' and int(row.owner_item_id) != int(selected[row.invoice_line_id].item_id):
                continue
            add(row.invoice_line_id, row, source=row.booking_ref,
                evidence=('booking_allocation', int(row.allocation_line_id)), kind='ALLOCATED', shared=True,
                replacement=row.fulfillment_mode == 'REPLACEMENT')

        # A Private/Cash accepted offer has the same permanent invoice obligation;
        # its allocation identity remains the existing offer line, never a fake PO.
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
            DeliveryRequestLine, DeliveryRequestOfferLine, DeliveryRequestOffer, DeliveryRequestOfferAllocationLine, DeliveryRequest,
        )
        offer_line = aliased(DeliveryRequestOfferLine)
        owner_offer = func.coalesce(offer_line.fulfillment_owner_line_id, offer_line.id)
        available = DeliveryRequestOfferAllocationLine.allocated_qty - DeliveryRequestOfferAllocationLine.issued_qty
        statement = (select(pending.c.invoice_line_id, DeliveryRequestLine.item_id.label('owner_item_id'), offer_line.preparation_method, DeliveryRequestOffer.offer_ref,
            DeliveryRequestOfferAllocationLine.id.label('allocation_line_id'),
            InventoryReceipt.item_id, InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
            Item.item_code, Item.item_name, available.label('quantity')).select_from(pending)
            .join(offer_line, offer_line.id == pending.c.delivery_request_offer_line_id)
            .join(DeliveryRequestLine, DeliveryRequestLine.id == offer_line.delivery_request_line_id)
            .join(DeliveryRequestOffer, DeliveryRequestOffer.id == offer_line.offer_id)
            .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
            .join(DeliveryRequestOfferAllocationLine, DeliveryRequestOfferAllocationLine.offer_line_id == owner_offer)
            .join(InventoryReceipt, InventoryReceipt.id == DeliveryRequestOfferAllocationLine.inventory_receipt_id)
            .join(Item, Item.id == InventoryReceipt.item_id)
            .where(pending.c.effective_qty > 0, available > 0,
                DeliveryRequestOffer.status.in_(('ACCEPTED', 'CONVERTED_TO_BOOKING')),
                DeliveryRequest.status.in_(('ACCEPTED', 'COMPLETED')), item_cost_visibility_predicate(user))
            .order_by(pending.c.invoice_line_id, DeliveryRequestOfferAllocationLine.id))
        for row in db.session.execute(statement) if has_offers else ():
            if row.preparation_method != 'REPLACEMENT' and int(row.owner_item_id) != int(selected[row.invoice_line_id].item_id):
                continue
            add(row.invoice_line_id, row, source=row.offer_ref,
                evidence=('offer_allocation', int(row.allocation_line_id)), kind='ALLOCATED', shared=True,
                replacement=row.preparation_method == 'REPLACEMENT')

    result = {}
    for line_id, batches in records.items():
        merged = {}
        for row in batches:
            key = (row.batch, row.mfg_date, row.exp_date, row.item_code, row.item_name,
                   row.source, row.kind, row.shared, row.replacement)
            merged[key] = merged.get(key, 0) + row.quantity
        result[line_id] = tuple(InvoicePDFBatch(batch=key[0], mfg_date=key[1], exp_date=key[2],
            item_code=key[3], item_name=key[4], source=key[5], kind=key[6], shared=key[7], replacement=key[8],
            quantity=qty) for key, qty in merged.items())
    return result
