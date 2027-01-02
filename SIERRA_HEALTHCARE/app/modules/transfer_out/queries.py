from __future__ import annotations

from SIERRA_HEALTHCARE.app.core.reference_presentation import reference_search
from datetime import date
from .stock_labels import STOCK_NAME, STOCK_CODE, FLAVOUR_ON, ItemFlavour

from sqlalchemy import and_, case, exists, func, or_, select, union_all
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.inventory.balances import confirmed_transfer_qty_by_allocation_subquery, inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS,
    PurchaseOrder,
    PurchaseOrderCancellationAction,
    PurchaseOrderLine,
    SupplierResponseLine,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReplacementOriginalLine, TransferOutReturn, TransferOutReturnLine, TransferOutReturnLocation,
)


def _with_relations(stmt):
    return stmt.options(
        joinedload(TransferOut.creator),
        joinedload(TransferOut.confirmer),
        selectinload(TransferOut.lines).joinedload(TransferOutLine.item),
        selectinload(TransferOut.lines).joinedload(TransferOutLine.location).joinedload(Location.warehouse),
        selectinload(TransferOut.lines).joinedload(TransferOutLine.inventory_receipt).joinedload(InventoryReceipt.flavour),
        selectinload(TransferOut.lines).joinedload(TransferOutLine.inventory_receipt).joinedload(InventoryReceipt.purchase_order),
        selectinload(TransferOut.lines).joinedload(TransferOutLine.inventory_receipt).joinedload(InventoryReceipt.shipment),
        selectinload(TransferOut.lines).joinedload(TransferOutLine.inventory_receipt).joinedload(InventoryReceipt.warehouse_receipt),
        selectinload(TransferOut.lines).selectinload(TransferOutLine.return_lines).joinedload(TransferOutReturnLine.return_transaction),
        selectinload(TransferOut.replacement_original_lines).joinedload(TransferOutReplacementOriginalLine.item),
        selectinload(TransferOut.replacement_original_lines).joinedload(TransferOutReplacementOriginalLine.replacement_item),
        selectinload(TransferOut.replacement_original_lines).joinedload(TransferOutReplacementOriginalLine.purchase_order),
        selectinload(TransferOut.replacement_original_lines).joinedload(TransferOutReplacementOriginalLine.purchase_order_line),
        selectinload(TransferOut.returns).joinedload(TransferOutReturn.creator),
        selectinload(TransferOut.returns).joinedload(TransferOutReturn.confirmer),
        selectinload(TransferOut.returns).selectinload(TransferOutReturn.lines).options(
            joinedload(TransferOutReturnLine.item),
            joinedload(TransferOutReturnLine.inventory_receipt).joinedload(InventoryReceipt.flavour),
            joinedload(TransferOutReturnLine.original_transfer_line),
            selectinload(TransferOutReturnLine.locations).joinedload(TransferOutReturnLocation.location).joinedload(Location.warehouse),
        ),
    )


def _matching_transfer_ids(search: str = ""):
    stmt = select(TransferOut.id)
    q = (search or "").strip()
    if not q:
        return stmt
    pattern = f"%{q}%"
    line_match = exists(
        select(1)
        .select_from(TransferOutLine)
        .join(Item, Item.id == TransferOutLine.item_id)
        .join(InventoryReceipt, InventoryReceipt.id == TransferOutLine.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InventoryReceipt.purchase_order_id)
        .where(
            TransferOutLine.transfer_out_id == TransferOut.id,
            or_(
                ItemFlavour.name.ilike(pattern), ItemFlavour.code.ilike(pattern),
                Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern),
                (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
                TransferOutLine.batch.ilike(pattern),
                PurchaseOrder.po_ref.ilike(pattern),
            ),
        )
    )
    original_match = exists(
        select(1)
        .select_from(TransferOutReplacementOriginalLine)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == TransferOutReplacementOriginalLine.purchase_order_id)
        .join(Item, Item.id == TransferOutReplacementOriginalLine.item_id)
        .where(
            TransferOutReplacementOriginalLine.transfer_out_id == TransferOut.id,
            or_(
                PurchaseOrder.po_ref.ilike(pattern),
                Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern),
                (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
            ),
        )
    )
    return stmt.where(
        or_(
            TransferOut.transfer_ref.ilike(pattern),
            TransferOut.destination_type.ilike(pattern),
            TransferOut.destination_name.ilike(pattern),
            TransferOut.external_reference.ilike(pattern),
            line_match,
            original_match,
            _document_reference_match(pattern),
        )
    )


def _document_reference_match(pattern):
    """Search source references through canonical IDs across the full history."""
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote, DeliveryNoteLine
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryPhysical, DeliveryShipment, DeliveryCoverage
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import _invoice_transfer_paths
    from .navigation import _booking_transfer_ids
    po_ids = select(OperationsOrder.id).where(OperationsOrder.external_po_number.ilike(pattern))
    po_lines = select(OperationsOrderLine.id).where(OperationsOrderLine.operations_order_id.in_(po_ids))
    invoices = (select(Invoice.id).where(or_(Invoice.invoice_number.ilike(pattern),
        Invoice.id.in_(select(InvoiceLine.invoice_id).where(InvoiceLine.operations_order_line_id.in_(po_lines))))))
    invoice_paths = _invoice_transfer_paths('transfer_reference_invoice_paths', invoice_ids=invoices)
    notes = (select(DeliveryNote.id).where(or_(DeliveryNote.note_ref.ilike(pattern),
        DeliveryNote.id.in_(select(DeliveryNoteLine.delivery_note_id).where(DeliveryNoteLine.operations_order_line_id.in_(po_lines))))))
    note_paths = union_all(
        select(DeliveryShipment.transfer_out_id).join(DeliveryPhysical, DeliveryPhysical.shipment_id == DeliveryShipment.id)
            .where(DeliveryPhysical.delivery_note_id.in_(notes)),
        select(DeliveryShipment.transfer_out_id).join(DeliveryCoverage, DeliveryCoverage.shipment_id == DeliveryShipment.id)
            .join(DeliveryNoteLine, DeliveryNoteLine.id == DeliveryCoverage.delivery_note_line_id)
            .where(DeliveryNoteLine.delivery_note_id.in_(notes)),
        select(TransferOut.id).where(TransferOut.source_type == 'Delivery Note', TransferOut.source_record_id.in_(notes))).subquery('transfer_reference_note_paths')
    requests = select(DeliveryRequest.id).where(DeliveryRequest.request_ref.ilike(pattern))
    request_headers = select(OperationsBookingHeader.id).where(OperationsBookingHeader.source_delivery_request_id.in_(requests))
    request_lines = select(DeliveryRequestLine.id).where(DeliveryRequestLine.delivery_request_id.in_(requests))
    matching_bookings = (select(OperationsBooking.id).join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id)
        .where(or_(OperationsBooking.booking_header_id.in_(select(ASNBooking.id).where(ASNBooking.asn_number.ilike(pattern))),
            OperationsBooking.booking_header_id.in_(request_headers), OperationsBooking.source_delivery_request_line_id.in_(request_lines),
            OperationsOrderLine.operations_order_id.in_(po_ids), OperationsOrderLine.facility_name.ilike(pattern),
            OperationsOrderLine.hospital.ilike(pattern))).cte('transfer_reference_bookings').prefix_with('MATERIALIZED'))
    bookings = _booking_transfer_ids(select(matching_bookings.c.id))
    private_paths = (select(DeliveryShipment.transfer_out_id).outerjoin(DeliveryRequestOfferLine,
        DeliveryRequestOfferLine.id == DeliveryShipment.delivery_request_offer_line_id)
        .outerjoin(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .where(or_(DeliveryShipment.delivery_request_id.in_(requests), DeliveryRequestOffer.delivery_request_id.in_(requests))))
    return or_(TransferOut.id.in_(select(invoice_paths.c.transfer_out_id)),
        TransferOut.id.in_(select(note_paths.c.transfer_out_id)), TransferOut.id.in_(bookings),
        TransferOut.delivery_request_id.in_(requests), TransferOut.id.in_(private_paths))


def transfer_out_list_statement(search: str = "", *, include_details=True):
    statement = (select(TransferOut)
        .where(TransferOut.id.in_(_matching_transfer_ids(search)))
        .order_by(TransferOut.created_at.desc(), TransferOut.id.desc()))
    return _with_relations(statement) if include_details else statement


def transfer_card_rows(transfers):
    """Batch card counts for the selected parent page, without movement graphs."""
    from types import SimpleNamespace
    from SIERRA_HEALTHCARE.app.extensions import db
    transfers = list(transfers)
    ids = [row.id for row in transfers]
    if not ids:
        return []
    lines = (select(TransferOutLine.transfer_out_id.label('id'),
        func.count(func.distinct(TransferOutLine.item_id)).label('unique_item_count'),
        func.count(func.distinct(TransferOutLine.inventory_receipt_id)).label('batch_count'),
        func.count(func.distinct(TransferOutLine.inventory_receipt_location_id)).label('location_count'),
        func.sum(TransferOutLine.quantity).label('total_quantity'))
        .where(TransferOutLine.transfer_out_id.in_(ids)).group_by(TransferOutLine.transfer_out_id)
        .subquery('transfer_page_lines'))
    returned = (select(TransferOutReturn.transfer_out_id.label('id'),
        func.sum(TransferOutReturnLine.return_qty).label('returned_quantity'))
        .join(TransferOutReturnLine, TransferOutReturnLine.return_id == TransferOutReturn.id)
        .where(TransferOutReturn.transfer_out_id.in_(ids), TransferOutReturn.status == 'Confirmed')
        .group_by(TransferOutReturn.transfer_out_id).subquery('transfer_page_returns'))
    values = {int(row['id']): dict(row) for row in db.session.execute(
        select(lines, func.coalesce(returned.c.returned_quantity, 0).label('returned_quantity'))
        .outerjoin(returned, returned.c.id == lines.c.id)).mappings()}
    cards = []
    for transfer in transfers:
        quantities = {key: int(values.get(transfer.id, {}).get(key, 0) or 0) for key in
                      ('unique_item_count', 'batch_count', 'location_count', 'total_quantity', 'returned_quantity')}
        total, back = quantities['total_quantity'], quantities['returned_quantity']
        cards.append(SimpleNamespace(**{c.key: getattr(transfer, c.key) for c in TransferOut.__table__.columns},
            **quantities, still_out_quantity=max(0, total-back),
            return_status_label='Fully Returned' if total > 0 and back >= total else 'Partially Returned' if back > 0 else 'Confirmed',
            is_expired_or_damaged=transfer.is_expired_or_damaged,
            destination_label=transfer.destination_label, type_label=transfer.type_label))
    return cards


def transfer_out_by_id_statement(transfer_id: int):
    return _with_relations(select(TransferOut).where(TransferOut.id == transfer_id).limit(1))


def transfer_out_pdf_statement(transfer_id: int):
    """Load exactly one persisted TRO and only relations required by its PDF.

    The select-in loaders produce a fixed query count regardless of the number of
    Transfer lines, so PDF generation does not introduce per-line N+1 queries.
    """
    return (
        select(TransferOut)
        .where(TransferOut.id == transfer_id)
        .limit(1)
        .options(
            selectinload(TransferOut.lines).joinedload(TransferOutLine.item),
            selectinload(TransferOut.lines).joinedload(TransferOutLine.location).joinedload(Location.warehouse),
            selectinload(TransferOut.lines).joinedload(TransferOutLine.inventory_receipt).joinedload(InventoryReceipt.flavour),
            selectinload(TransferOut.lines).joinedload(TransferOutLine.inventory_receipt).joinedload(InventoryReceipt.purchase_order),
            selectinload(TransferOut.lines).selectinload(TransferOutLine.return_lines).joinedload(TransferOutReturnLine.return_transaction),
            selectinload(TransferOut.returns).selectinload(TransferOutReturn.lines).options(
                joinedload(TransferOutReturnLine.item),
                joinedload(TransferOutReturnLine.inventory_receipt).joinedload(InventoryReceipt.flavour),
                selectinload(TransferOutReturnLine.locations).joinedload(TransferOutReturnLocation.location).joinedload(Location.warehouse)),
            selectinload(TransferOut.replacement_original_lines).options(
                joinedload(TransferOutReplacementOriginalLine.item),
                joinedload(TransferOutReplacementOriginalLine.replacement_item),
                joinedload(TransferOutReplacementOriginalLine.purchase_order),
            ),
        )
    )


def transferred_qty_by_allocation_subquery():
    """Backward-compatible wrapper around the canonical Inventory balance source."""
    subq = confirmed_transfer_qty_by_allocation_subquery("transfer_out_qty_by_allocation")
    return (
        select(
            subq.c.allocation_id,
            subq.c.transferred_out_qty.label("transferred_qty"),
        )
        .subquery("transfer_out_qty_by_allocation_compat")
    )


def _active_source_statement(*, today: date, allow_expired: bool = False, exclude_offer_id=None, exclude_booking_ids=(), booked_holding_ids=(),item_ids=None,allocation_ids=None):
    """One row per currently transferable Inventory location allocation.

    Remaining quantity comes from the shared Inventory current-balance aggregate.
    Only allocated, active, non-removed, non-expired stock reaches this source.
    """
    balances = inventory_location_balance_subquery("transfer_active_location_balance", exclude_offer_id=exclude_offer_id, exclude_booking_ids=exclude_booking_ids,item_ids=item_ids,allocation_ids=allocation_ids)
    removed = exists(
        select(1)
        .select_from(InventoryStockRemoval)
        .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
    )
    available = balances.c.available_qty
    if booked_holding_ids:
        from SIERRA_HEALTHCARE.app.modules.inventory.models import SFDA_CLEARED, STOCK_ISSUE_ACTIVE
        from sqlalchemy import and_
        available = case((and_(balances.c.allocation_id.in_(tuple(booked_holding_ids)),
            Location.location_kind == 'WAREHOUSE_HOLDING', InventoryReceipt.sfda_status == SFDA_CLEARED,
            InventoryReceipt.stock_issue_status != STOCK_ISSUE_ACTIVE),
            func.greatest(0, balances.c.raw_remaining_qty-balances.c.unavailable_shelf_qty-balances.c.allocated_qty-balances.c.warehouse_held_qty)),
            else_=balances.c.available_qty)
    return (
        select(
            balances.c.allocation_id,
            InventoryReceipt.id.label("inventory_id"),
            InventoryReceipt.display_reference.label("inventory_ref"),
            InventoryReceipt.inventory_ref.label("stored_inventory_ref"),
            InventoryReceipt.item_id,
            STOCK_CODE, Item.nupco_code, STOCK_NAME,
            Item.item_code.label('base_code'), Item.item_name.label('base_name'),
            ItemFlavour.name.label('flavour'),
            Item.item_type,
            Item.item_type_id,
            Supplier.id.label("supplier_id"),
            Supplier.name.label("supplier_name"),
            Supplier.email.label("supplier_email"),
            InventoryReceipt.batch,
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location,
            Location.rack,
            Location.level,
            Location.location_kind,
            Location.aisle_name,
            Location.holding_name,
            available.label("available_qty"),
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .join(Supplier, Supplier.id == Item.supplier_id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(
            ~removed,
            Item.is_active.is_(True),
            Location.is_active.is_(True),
            (Warehouse.id.is_(None) | Warehouse.is_active.is_(True)),
            *(([]) if allow_expired else [InventoryReceipt.exp_date >= today]),
            available > 0,
        )
    )



def active_stock_lookup_statement(search: str, *, today: date | None = None, limit: int = 20, allow_expired: bool = False):
    """Backward-compatible exact-source lookup.

    The redesigned UI uses Item -> Batch -> Location endpoints, but this helper
    remains for regression compatibility and still enforces active/non-expired stock.
    """
    q = (search or "").strip()
    if not q:
        return None
    pattern = f"%{q}%"
    active = _active_source_statement(today=today or business_today(), allow_expired=allow_expired).subquery("transfer_legacy_sources")
    return (
        select(*active.c)
        .where(
            or_(
                active.c.base_code.ilike(pattern), active.c.item_code.ilike(pattern),
                active.c.nupco_code.ilike(pattern),
                active.c.item_name.ilike(pattern),
                active.c.batch.ilike(pattern),
                reference_search(active.c.stored_inventory_ref, active.c.inventory_ref, pattern, record_type="inventory"),
                active.c.warehouse_code.ilike(pattern),
                active.c.main_location.ilike(pattern),
                active.c.rack.ilike(pattern),
                active.c.level.ilike(pattern),
                active.c.aisle_name.ilike(pattern),
            )
        )
        .order_by(active.c.item_code.asc(), active.c.exp_date.asc(), active.c.batch.asc(), active.c.warehouse_code.asc(), active.c.rack.asc(), active.c.level.asc(), active.c.location_id.asc())
        .limit(max(1, min(int(limit), 50)))
    )

def active_item_lookup_statement(
    search: str,
    *,
    today: date,
    supplier: str = "",
    supplier_id: int | None = None,
    item_type: str = "",
    item_type_id: int | None = None,
    exclude_item_ids: tuple[int, ...] = (),
    page: int = 1,
    limit: int = 10,
    allow_expired: bool = False,
    authorized_item_ids=None,
):
    """Server-side paged Item-first lookup aggregated from transferable Inventory.

    Supplier and Item Type are query predicates over the existing Item Master
    relationship. Available Quantity remains the shared canonical Inventory balance.
    A window count returns the full filtered Item count without an N+1 count loop.
    """
    q = (search or "").strip()
    supplier_name = (supplier or "").strip()
    normalized_type = (item_type or "").strip().upper()
    per_page = max(1, min(int(limit), 10))
    page_number = max(1, int(page or 1))
    active = _active_source_statement(today=today, allow_expired=allow_expired).subquery("transfer_active_sources")
    stmt = select(
        active.c.item_id,
        active.c.base_code.label('item_code'),
        active.c.nupco_code,
        active.c.base_name.label('item_name'),
        active.c.item_type,
        active.c.item_type_id,
        active.c.supplier_id,
        active.c.supplier_name,
        active.c.supplier_email,
        func.sum(active.c.available_qty).label("available_qty"),
        func.count(func.distinct(active.c.inventory_id)).label("batch_count"),
        func.count().over().label("total_count"),
    )
    if authorized_item_ids is not None:
        # Scope before aggregation/window count so hidden Items cannot leak
        # through Supplier totals or consume positions on a selector page.
        stmt = stmt.where(active.c.item_id.in_(authorized_item_ids))
    if supplier_id is not None and int(supplier_id) > 0:
        stmt = stmt.where(active.c.supplier_id == int(supplier_id))
    elif supplier_name:
        # Legacy Transfer selectors may still pass a display-name filter. New
        # replacement selectors resolve the canonical Supplier BIGINT first.
        stmt = stmt.where(active.c.supplier_name.ilike(f"%{supplier_name}%"))
    if item_type_id is not None and int(item_type_id) > 0:
        stmt = stmt.where(active.c.item_type_id == int(item_type_id))
    elif normalized_type in {"GF", "FL", "LP", "NA"}:
        stmt = stmt.where(active.c.item_type == normalized_type)
    excluded = tuple(sorted({int(value) for value in exclude_item_ids if int(value) > 0}))
    if excluded:
        stmt = stmt.where(active.c.item_id.notin_(excluded))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.having(func.bool_or(or_(
            active.c.base_code.ilike(pattern), active.c.item_code.ilike(pattern),
            active.c.nupco_code.ilike(pattern),
            active.c.item_name.ilike(pattern),
        )))
    return (
        stmt
        .group_by(
            active.c.item_id, active.c.base_code, active.c.nupco_code, active.c.base_name,
            active.c.item_type, active.c.item_type_id, active.c.supplier_id, active.c.supplier_name, active.c.supplier_email,
        )
        .order_by(active.c.base_name.asc(), active.c.base_code.asc(), active.c.item_id.asc())
        .limit(per_page)
        .offset((page_number - 1) * per_page)
    )


def transferable_supplier_lookup_statement(search: str, *, today: date, limit: int = 10, allow_expired: bool = False, authorized_item_ids=None):
    """Return a limited server-side Supplier list from Items that have transferable stock."""
    q = (search or "").strip()
    active = _active_source_statement(today=today, allow_expired=allow_expired).subquery("transfer_supplier_sources")
    stmt = (
        select(
            active.c.supplier_id,
            active.c.supplier_name,
            func.min(active.c.supplier_email).label("supplier_email"),
            func.count(func.distinct(active.c.item_id)).label("item_count"),
        )
        .select_from(active)
        .join(Supplier, Supplier.id == active.c.supplier_id)
        .where(func.btrim(active.c.supplier_name) != "", Supplier.is_active.is_(True))
        .group_by(active.c.supplier_id, active.c.supplier_name)
    )
    if authorized_item_ids is not None:
        stmt = stmt.where(active.c.item_id.in_(authorized_item_ids))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.having(or_(
            active.c.supplier_name.ilike(pattern),
            func.min(active.c.supplier_email).ilike(pattern),
        ))
    return stmt.order_by(active.c.supplier_name.asc()).limit(max(1, min(int(limit), 10)))


def item_master_supplier_lookup_statement(search: str, *, limit: int = 10):
    """Return Suppliers represented by active Item Master records only.

    Replacement reference selection is deliberately independent from Inventory,
    Shipment, Batch and Location availability.
    """
    q = (search or "").strip()
    stmt = (
        select(
            Supplier.id.label("supplier_id"),
            Supplier.name.label("supplier_name"),
            Supplier.email.label("supplier_email"),
            func.count(func.distinct(Item.id)).label("item_count"),
        )
        .select_from(Item)
        .join(Supplier, Supplier.id == Item.supplier_id)
        .where(Item.is_active.is_(True), Supplier.is_active.is_(True))
        .group_by(Supplier.id, Supplier.name, Supplier.email)
    )
    if q:
        pattern = f"%{q}%"
        stmt = stmt.having(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern)))
    return stmt.order_by(Supplier.name.asc()).limit(max(1, min(int(limit), 10)))


def product_source_scope(stmt, actor=None):
    """Apply warehouse access, item scope and original stock-unit checks before totals."""
    from ..items.stock_match import receipt_compatible
    from ...core.delivery_cost_access import item_cost_visibility_predicate
    stmt = stmt.where(receipt_compatible(InventoryReceipt, Item))
    if actor is not None:
        stmt = stmt.where(item_cost_visibility_predicate(actor))
        allowed = getattr(actor, 'warehouse_ids', None)
        if allowed is not None:
            stmt = stmt.where(Location.warehouse_id.in_(tuple(allowed)))
    return stmt


def active_batches_for_item_statement(item_id: int, *, today: date, allow_expired: bool = False, exclude_offer_id=None, match_product=False, actor=None):
    """One row per real receipt, including compatible original products when requested."""
    ids = {item_id}
    if match_product:
        from ..items.stock_match import expand
        ids = expand(ids)
    stmt = _active_source_statement(today=today, allow_expired=allow_expired, exclude_offer_id=exclude_offer_id,
                                    item_ids=tuple(sorted(ids))).where(InventoryReceipt.item_id.in_(ids))
    if match_product or actor is not None:
        stmt = product_source_scope(stmt, actor)
    active = stmt.add_columns(Item.stock_uom.label('source_unit')).subquery("transfer_item_sources")
    return (
        select(
            active.c.inventory_id,
            active.c.inventory_ref,
            active.c.item_id,
            active.c.item_code, active.c.source_unit,
            active.c.nupco_code,
            active.c.item_name, active.c.flavour,
            active.c.batch,
            active.c.mfg_date,
            active.c.exp_date,
            func.sum(active.c.available_qty).label("available_qty"),
            func.count(func.distinct(active.c.location_id)).label("location_count"),
        )
        .group_by(
            active.c.inventory_id,
            active.c.inventory_ref,
            active.c.item_id,
            active.c.item_code, active.c.source_unit,
            active.c.nupco_code,
            active.c.item_name, active.c.flavour,
            active.c.batch,
            active.c.mfg_date,
            active.c.exp_date,
        )
        .having(func.sum(active.c.available_qty) > 0)
        .order_by(active.c.exp_date.asc(), active.c.batch.asc(), active.c.inventory_id.asc())
    )


def active_locations_for_inventory_statement(inventory_id: int, *, today: date, allow_expired: bool = False):
    """Exact rack sources for one selected Inventory batch/lot."""
    active = _active_source_statement(today=today, allow_expired=allow_expired).where(InventoryReceipt.id == inventory_id).subquery("transfer_batch_sources")
    return (
        select(
            active.c.allocation_id,
            active.c.inventory_id,
            active.c.inventory_ref,
            active.c.item_id,
            active.c.item_code,
            active.c.nupco_code,
            active.c.item_name, active.c.flavour,
            active.c.batch,
            active.c.mfg_date,
            active.c.exp_date,
            active.c.location_id,
            active.c.warehouse_code,
            active.c.main_location,
            active.c.rack,
            active.c.level,
            active.c.location_kind,
            active.c.aisle_name,
            active.c.available_qty,
        )
        .order_by(active.c.warehouse_code.asc(), active.c.rack.asc(), active.c.level.asc(), active.c.location_id.asc(), active.c.allocation_id.asc())
    )


def active_locations_for_inventory_ids_statement(inventory_ids: list[int], *, today: date, allow_expired: bool = False, exclude_offer_id=None, actor=None):
    """Batch exact rack sources for several selected Inventory lots in one query.

    This powers the same-Item multi-Batch selector without issuing one location
    query per Batch. Exact allocation IDs remain the canonical stock source.
    """
    clean_ids = sorted({int(value) for value in inventory_ids if int(value) > 0})
    if not clean_ids:
        return select(InventoryReceiptLocation.id).where(False)
    active = _active_source_statement(today=today, allow_expired=allow_expired, exclude_offer_id=exclude_offer_id).where(InventoryReceipt.id.in_(clean_ids))
    if actor is not None:
        active = product_source_scope(active, actor)
    active = active.add_columns(Item.stock_uom.label('source_unit')).subquery("transfer_multi_batch_sources")
    return (
        select(
            active.c.allocation_id,
            active.c.inventory_id,
            active.c.inventory_ref,
            active.c.item_id,
            active.c.item_code, active.c.source_unit,
            active.c.nupco_code,
            active.c.item_name, active.c.flavour,
            active.c.batch,
            active.c.mfg_date,
            active.c.exp_date,
            active.c.location_id,
            active.c.warehouse_code,
            active.c.main_location,
            active.c.rack,
            active.c.level,
            active.c.location_kind,
            active.c.aisle_name,
            active.c.available_qty,
        )
        .order_by(
            # The combined source list must retain the same FEFO sequence as
            # active_batches_for_item_statement. Inventory IDs are allocation
            # identities, not expiry order; sorting by ID here used to undo
            # FEFO for Warehouse responses and multi-batch booking selectors.
            active.c.exp_date.asc().nulls_last(),
            active.c.batch.asc(),
            active.c.inventory_id.asc(),
            active.c.warehouse_code.asc(),
            active.c.rack.asc(),
            active.c.level.asc(),
            active.c.location_id.asc(),
            active.c.allocation_id.asc(),
        )
    )


def stock_sources_by_ids_statement(allocation_ids: list[int]):
    """Restore submitted source rows after a validation error.

    Current availability still comes from the canonical balance aggregate. This
    intentionally does not hide a now-invalid/expired source so the user's form can
    be restored while final confirmation continues to reject invalid stock.
    """
    balances = inventory_location_balance_subquery("transfer_restore_location_balance")
    return (
        select(
            balances.c.allocation_id,
            InventoryReceipt.id.label("inventory_id"),
            InventoryReceipt.display_reference.label("inventory_ref"),
            InventoryReceipt.inventory_ref.label("stored_inventory_ref"),
            InventoryReceipt.item_id,
            STOCK_CODE, Item.nupco_code, STOCK_NAME,
            Item.item_code.label('base_code'), Item.item_name.label('base_name'),
            ItemFlavour.name.label('flavour'),
            Item.item_type,
            Item.item_type_id,
            Supplier.id.label("supplier_id"),
            Supplier.name.label("supplier_name"),
            Supplier.email.label("supplier_email"),
            InventoryReceipt.batch,
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location,
            Location.rack,
            Location.level,
            Location.location_kind,
            Location.aisle_name,
            balances.c.available_qty.label("available_qty"),
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .join(Supplier, Supplier.id == Item.supplier_id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(balances.c.allocation_id.in_(allocation_ids))
        .order_by(InventoryReceipt.id.asc(), balances.c.allocation_id.asc())
    )




def active_return_location_lookup_statement(search: str = "", *, limit: int = 20):
    """Server-side active Location search for Transfer Return allocation.

    Return stock may be placed into any active Location, including a rack that did
    not previously hold the Inventory batch.
    """
    q = (search or "").strip()
    stmt = (
        select(
            Location.id, Location.location_ref, Location.main_location, Location.rack, Location.level, Location.location_kind, Location.aisle_name,
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
        )
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(Location.is_active.is_(True))
    )
    # Reject non-storage aisles, but retain the legacy treatment of non-aisle
    # return destinations; the commit path performs the same validation.
    from SIERRA_HEALTHCARE.app.modules.locations.selection import approved_aisle_clause
    from SIERRA_HEALTHCARE.app.modules.locations.models import LOCATION_KIND_AISLE
    stmt = stmt.where(or_(Location.location_kind != LOCATION_KIND_AISLE,
                          approved_aisle_clause()))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            Location.location_ref.ilike(pattern),
            Warehouse.warehouse_code.ilike(pattern),
            Location.main_location.ilike(pattern),
            Location.rack.ilike(pattern),
            Location.level.ilike(pattern),
            Location.aisle_name.ilike(pattern),
        ))
    return stmt.order_by(func.coalesce(Warehouse.warehouse_code, Location.main_location).asc(), Location.rack.asc(), Location.level.asc(), Location.id.asc()).limit(max(1, min(int(limit), 50)))

def export_lines_statement(search: str = ""):
    """Transfer Out Excel rows with current confirmed return quantity per exact TRO line.

    Return aggregation is keyed by transfer_out_line_id (BIGINT), so multiple
    returns are summed without matching on Batch/Item text and without N+1.
    """
    line_return_totals = (
        select(
            TransferOutReturnLine.transfer_out_line_id.label("transfer_out_line_id"),
            func.sum(TransferOutReturnLine.return_qty).label("returned_qty"),
        )
        .select_from(TransferOutReturnLine)
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .where(TransferOutReturn.status == "Confirmed")
        .group_by(TransferOutReturnLine.transfer_out_line_id)
        .subquery("transfer_export_line_return_totals")
    )
    returned = func.coalesce(line_return_totals.c.returned_qty, 0)
    net_out = func.greatest(0, TransferOutLine.quantity - returned)
    return (
        select(
            TransferOut.transfer_ref,
            TransferOut.destination_type,
            TransferOut.destination_name,
            TransferOut.external_reference,
            TransferOut.transfer_date,
            STOCK_CODE, Item.nupco_code, STOCK_NAME,
            TransferOutLine.batch,
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location,
            Location.rack,
            Location.level,
            Location.location_kind,
            Location.aisle_name,
            TransferOutLine.quantity,
            returned.label("returned_qty"),
            net_out.label("net_out_qty"),
            case(
                (returned >= TransferOutLine.quantity, "Fully Returned"),
                (returned > 0, "Partially Returned"),
                else_="Confirmed",
            ).label("status"),
            User.username.label("created_by_username"),
            TransferOut.created_at,
        )
        .select_from(TransferOutLine)
        .join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id)
        .join(Item, Item.id == TransferOutLine.item_id)
        .join(InventoryReceipt, InventoryReceipt.id == TransferOutLine.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .join(Location, Location.id == TransferOutLine.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .outerjoin(line_return_totals, line_return_totals.c.transfer_out_line_id == TransferOutLine.id)
        .outerjoin(User, User.id == TransferOut.created_by)
        .where(TransferOut.id.in_(_matching_transfer_ids(search)))
        .order_by(TransferOut.created_at.desc(), TransferOut.id.desc(), TransferOutLine.id.asc())
    )


def replacement_original_po_lines_statement(
    search: str = "",
    *,
    supplier: str = "",
    supplier_id: int | None = None,
    item_type: str = "",
    item_type_id: int | None = None,
    exclude_item_ids: tuple[int, ...] = (),
    page: int = 1,
    limit: int = 10,
):
    """DB-side paged Item Master selector for Replacement reference Items.

    Original/replaced-against Items are business references only. They do not
    require a Shipment, PO, Batch, Location or current Inventory balance.
    Search may still match NUPCO internally, but the compact selector does not
    display NUPCO. A window count keeps paging metadata in the same query.
    """
    q = (search or "").strip()
    supplier_name = (supplier or "").strip()
    normalized_type = (item_type or "").strip().upper()
    per_page = max(1, min(int(limit), 10))
    page_number = max(1, int(page or 1))
    stmt = (
        select(
            Item.id.label("item_id"),
            Item.item_ref,
            Item.item_code,
            Item.nupco_code,
            Item.item_name,
            Item.item_type,
            Item.item_type_id,
            Item.manufacturer,
            Supplier.id.label("supplier_id"),
            Supplier.name.label("supplier_name"),
            Supplier.email.label("supplier_email"),
            func.count().over().label("total_count"),
        )
        .join(Supplier, Supplier.id == Item.supplier_id)
        .where(Item.is_active.is_(True), Supplier.is_active.is_(True))
    )
    if supplier_id is not None and int(supplier_id) > 0:
        stmt = stmt.where(Item.supplier_id == int(supplier_id))
    elif supplier_name:
        stmt = stmt.where(Supplier.name.ilike(f"%{supplier_name}%"))
    if item_type_id is not None and int(item_type_id) > 0:
        stmt = stmt.where(Item.item_type_id == int(item_type_id))
    elif normalized_type in {"GF", "FL", "LP", "NA"}:
        stmt = stmt.where(Item.item_type == normalized_type)
    excluded = tuple(sorted({int(value) for value in exclude_item_ids if int(value) > 0}))
    if excluded:
        stmt = stmt.where(Item.id.notin_(excluded))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            Item.item_ref.ilike(pattern),
            Item.item_code.ilike(pattern),
            (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
            Item.item_name.ilike(pattern),
            Item.manufacturer.ilike(pattern),
            Supplier.name.ilike(pattern),
        ))
    return (
        stmt
        .order_by(Item.item_name.asc(), Item.item_code.asc(), Item.id.asc())
        .limit(per_page)
        .offset((page_number - 1) * per_page)
    )

