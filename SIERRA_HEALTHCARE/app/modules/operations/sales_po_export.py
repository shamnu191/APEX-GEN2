"""Line-level CSV built from the same balances as Sales, Booking and Delivery Requests."""
from __future__ import annotations

from datetime import datetime, timezone
from itertools import islice
from sqlalchemy import func, select, union_all

from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.columns import line_value
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking

from SIERRA_HEALTHCARE.app.modules.operations.sales_po_template_contract import HEADERS as UPLOAD_HEADERS

# Export-only headings: upload and partial-update contracts remain unchanged.
_REMAINING_COLUMN = UPLOAD_HEADERS.index('REMAINING QTY')
HEADERS = (*UPLOAD_HEADERS[:_REMAINING_COLUMN], 'Operational Remaining Qty',
    'Actual Remaining Qty', *UPLOAD_HEADERS[_REMAINING_COLUMN + 1:], 'Sales Order ID', 'Sales Order Line ID',
    'Sales Order Reference', 'Item ID')

def _cols(*headings):
    return frozenset(HEADERS.index(name) + 1 for name in headings)

MONEY_COLUMNS = _cols("Price", "Price With VAT", "DOE Unit Price Difference", "DOE Value",
    "Total PO Price", "Total Delivered Price", "Total Remaining Price")
FINANCIAL_COLUMNS = MONEY_COLUMNS | _cols("VAT %", "Penalty Description")


def csv_projection(statement):
    """Keep the register predicates and load only data used by the CSV."""
    from sqlalchemy.orm import joinedload, load_only
    from ..items.models import Item
    from ..po_types.models import POType
    from ..facility_types.models import FacilityType
    from .models import OperationsOrder as Order, OperationsOrderLine as Line
    return statement.options(
        load_only(Line.id, Line.operations_order_id, Line.line_number, Line.tender,
                  Line.hospital_internal_po, Line.item_id, Line.item_type, Line.item_code,
                  Line.product_description, Line.area, Line.delivery_mode, Line.facility_name,
                  Line.schedule_date, Line.price_wo_vat, Line.vat_rate, Line.price_w_vat,
                  Line.quantity, Line.booked, Line.delivered, Line.on_hold,
                  Line.opening_delivered_qty, Line.historical_remaining_adjustment,
                  Line.opening_invoiced_overlap_qty, Line.moh_code, Line.hospital_code,
                  Line.updated_at, Line.update_date, Line.remarks, Line.supervisor, Line.med_rep,
                  Line.is_cancelled, Line.line_type, Line.adjustment_value, Line.adjustment_description),
        joinedload(Line.order).load_only(Order.external_po_number, Order.updated_at,
                                         Order.po_status, Order.operations_ref, Order.is_closed),
        joinedload(Line.item).load_only(Item.item_code, Item.item_name, Item.item_type, Item.nupco_code),
        joinedload(Line.po_type).load_only(POType.name),
        joinedload(Line.facility_type).load_only(FacilityType.name))


def business_update_timestamps(line_ids):
    """One bounded grouped query for actual related business updates.

    Cancelled invoices and superseded offers remain relevant changes. These are
    timestamps of persisted business records, never the time of this download.
    No receipt/stock-refresh timestamp is substituted for a Sales PO update.
    """
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutReturn
    from SIERRA_HEALTHCARE.app.modules.historical_openings.models import HistoricalOpening

    ids = tuple(sorted({int(value) for value in line_ids}))
    if not ids:
        return {}
    q_invoice = select(
        InvoiceLine.operations_order_line_id.label("line_id"),
        func.greatest(InvoiceLine.updated_at, Invoice.updated_at).label("changed_at"),
    ).join(Invoice, Invoice.id == InvoiceLine.invoice_id).where(InvoiceLine.operations_order_line_id.in_(ids))
    q_booking = select(
        OperationsBooking.operations_entry_id.label("line_id"),
        func.greatest(OperationsBooking.updated_at, TransferOut.updated_at, TransferOutReturn.created_at).label("changed_at"),
    ).outerjoin(TransferOut, TransferOut.id == OperationsBooking.transfer_out_id).outerjoin(
        TransferOutReturn, TransferOutReturn.transfer_out_id == TransferOut.id,
    ).where(OperationsBooking.operations_entry_id.in_(ids))
    q_request = select(
        DeliveryRequestLine.operations_entry_id.label("line_id"),
        func.greatest(DeliveryRequestLine.updated_at, DeliveryRequest.updated_at, DeliveryRequestOffer.updated_at).label("changed_at"),
    ).join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id).outerjoin(
        DeliveryRequestOffer, DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
    ).where(DeliveryRequestLine.operations_entry_id.in_(ids))
    q_opening = select(
        HistoricalOpening.operations_line_id.label("line_id"),
        func.coalesce(HistoricalOpening.updated_at, HistoricalOpening.created_at).label("changed_at"),
    ).where(HistoricalOpening.operations_line_id.in_(ids))
    changes = union_all(q_invoice, q_booking, q_request, q_opening).subquery("sales_po_export_updates")
    return {int(row.line_id): row.updated_at for row in db.session.execute(
        select(changes.c.line_id, func.max(changes.c.changed_at).label("updated_at")).group_by(changes.c.line_id)
    )}


def latest_business_update(line, *, related_at=None, fulfillment_at=None):
    values = [line.updated_at, getattr(line.order, "updated_at", None), related_at, fulfillment_at]
    timestamps = [value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
                  for value in values if isinstance(value, datetime)]
    if timestamps:
        return to_business_tz(max(timestamps)).replace(tzinfo=None)
    # A genuinely missing historical timestamp remains its saved legacy date.
    return getattr(line, "update_date", None)


def sales_po_row(line, snapshot, fulfillment, *, related_at=None, financial_visible=True):
    """Exactly one row for one canonical line; related entries are pre-aggregated."""
    value = lambda key: line_value(line, key, quantity_snapshot=snapshot)
    facility = getattr(line, "facility_type", None)
    vat = getattr(line, "vat_rate", None)
    penalties = fulfillment.penalty_descriptions or ""
    if line.line_type == "PENALTY" and line.adjustment_description:
        penalties = "\n".join(part for part in (line.adjustment_description, penalties) if part)
    row = [
        value("po_number"), line.line_number, line.tender, line.hospital_internal_po,
        value("item_type"), value("nupco_code"), value("item_code"), value("product_description"),
        line.area, value("po_type"), getattr(line, "delivery_mode", None), line.facility_name, facility.name if facility else None,
        line.schedule_date, line.price_wo_vat, vat,
        line.price_w_vat, snapshot.quantity, snapshot.remaining_qty,
        int(snapshot.quantity) - int(snapshot.invoiced_qty),
        snapshot.on_hold_qty, snapshot.booked_qty, snapshot.invoiced_qty, fulfillment.doe_qty,
        fulfillment.doe_unit_price_difference, fulfillment.doe_value, value("stock_availability_qty"),
        value("total_price"), value("total_price_delivered"), value("total_price_remaining"),
        line.moh_code, line.hospital_code,
        latest_business_update(line, related_at=related_at, fulfillment_at=fulfillment.updated_at),
        line.remarks, line.supervisor, line.med_rep, penalties or None,
        'Cancelled' if line.is_cancelled else 'Active',
        getattr(line.order, 'po_status', 'Active'), line.operations_order_id, line.id,
        line.order.operations_ref, line.item_id,
    ]
    if not financial_visible:
        for column in FINANCIAL_COLUMNS:
            row[column - 1] = None
    return row


def iter_sales_po_rows(lines, *, financial_visible=True, chunk_size=250, access_criteria=None):
    """Bounded batches preserve all authorized filtered rows beyond pagination."""
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability
    from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_services import fulfillment_summaries_by_line_ids

    iterator = iter(lines)
    while chunk := list(islice(iterator, chunk_size)):
        ids = [int(line.id) for line in chunk]
        from .register_queries import prepare_display_quantities
        quantities = prepare_display_quantities(chunk)
        attach_stock_availability(chunk, access_criteria=access_criteria)
        fulfillment = fulfillment_summaries_by_line_ids(ids)
        changed = business_update_timestamps(ids)
        for line in chunk:
            yield sales_po_row(line, quantities[int(line.id)], fulfillment[int(line.id)],
                               related_at=changed.get(int(line.id)), financial_visible=financial_visible)
