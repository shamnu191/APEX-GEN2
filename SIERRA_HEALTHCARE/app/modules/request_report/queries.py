"""Read-only, identity based Request Report projections.

Source history is authorized before the repetition windows are calculated.
Report filters and pagination are applied afterwards.  Neither a workflow
revision nor a physical shipment made against a booking creates a new request.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import (BigInteger, Date, DateTime, Numeric, String, and_, case,
    cast, column, exists, false, func, literal, or_, select, true, tuple_, union_all)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.core.models import SalesProfile, User
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import (
    DeliveryCoverage, DeliveryPhysical, DeliveryShipment,
)
from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote, DeliveryNoteLine
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine, SalesArea,
)
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReplacementOriginalLine,
    TransferOutReturn, TransferOutReturnLine,
)


def _null(type_=BigInteger):
    return cast(literal(None), type_)


def _text(value):
    return cast(value, String)


def _source_columns(kind, identity, line_id, reference, request_type, created,
        ops_line, item, quantity, actor, *, customer=None, area=None, facility=None,
        delivery_mode=None, delivery_date=None, note_id=None, invoice_id=None,
        remarks=None, cancellation=None, parent_kind=None, source_po_id=None):
    """All unions use real source line IDs; the composite key is display-only."""
    return (
        literal(kind).label('source_kind'), identity.label('source_id'),
        line_id.label('source_line_id'),
        (literal(kind + ':') + _text(identity) + literal(':') + _text(line_id)).label('row_key'),
        (literal('transfer:' if kind.startswith('direct_') else (parent_kind or kind) + ':') + _text(identity)).label('request_key'),
        reference.label('request_reference'), literal(request_type).label('request_type'),
        created.label('created_at'), ops_line.label('operations_line_id'), item.label('item_id'),
        cast(quantity, Numeric).label('requested_qty'), actor.label('requested_by_id'),
        (customer if customer is not None else _null(String)).label('source_customer'),
        (area if area is not None else _null(String)).label('source_area'),
        (facility if facility is not None else _null(String)).label('source_facility'),
        (delivery_mode if delivery_mode is not None else _null(String)).label('source_delivery_mode'),
        (delivery_date if delivery_date is not None else _null(Date)).label('delivery_date'),
        (note_id if note_id is not None else _null()).label('original_note_id'),
        (invoice_id if invoice_id is not None else _null()).label('original_invoice_id'),
        (remarks if remarks is not None else _null(String)).label('source_remarks'),
        (cancellation if cancellation is not None else _null(String)).label('cancellation_remarks'),
        (source_po_id if source_po_id is not None else _null()).label('source_po_id'),
    )


def _direct_transfers(user, visible_transfers):
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation
    # Never reinterpret a completed/released booking as a new direct delivery.
    # Each physical provenance path points to a permanent booking owner. Test
    # the indexed transfer FKs directly, without visiting every booking for
    # every transfer in an imported historical register.
    booked = or_(
        select(OperationsBooking.id).where(OperationsBooking.transfer_out_id == TransferOut.id).exists(),
        select(TransferOutLine.id).join(OperationsBooking,
            OperationsBooking.id == TransferOutLine.operations_booking_id)
            .where(TransferOutLine.transfer_out_id == TransferOut.id).exists(),
        select(TransferOutReplacementOriginalLine.id).join(OperationsBooking,
            OperationsBooking.id == TransferOutReplacementOriginalLine.operations_booking_id)
            .where(TransferOutReplacementOriginalLine.transfer_out_id == TransferOut.id).exists(),
        select(DeliveryShipment.id).join(OperationsBooking,
            OperationsBooking.id == DeliveryShipment.operations_booking_id)
            .where(DeliveryShipment.transfer_out_id == TransferOut.id).exists(),
        TransferOut.id.in_(select(OperationsBatchAllocation.consumed_transfer_out_id).join(OperationsBooking,
            OperationsBooking.id == OperationsBatchAllocation.operations_booking_id)
            .where(OperationsBatchAllocation.consumed_transfer_out_id.is_not(None))))
    request_source = select(DeliveryShipment.id).where(
        DeliveryShipment.transfer_out_id == TransferOut.id,
        or_(DeliveryShipment.delivery_request_id.is_not(None),
            DeliveryShipment.delivery_request_offer_line_id.is_not(None)))
    note_booking = (select(DeliveryPhysical.id).join(DeliveryShipment,
        DeliveryShipment.id == DeliveryPhysical.shipment_id)
        .join(DeliveryNote, DeliveryNote.id == DeliveryPhysical.delivery_note_id)
        .where(DeliveryShipment.transfer_out_id == TransferOut.id,
            DeliveryNote.source_booking_header_id.is_not(None)))
    legacy_note_booking = select(DeliveryNote.id).where(
        TransferOut.source_type == 'Delivery Note', DeliveryNote.id == TransferOut.source_record_id,
        DeliveryNote.source_booking_header_id.is_not(None))
    return select(TransferOut.id).where(TransferOut.id.in_(select(visible_transfers.c.id)),
        TransferOut.status == 'Confirmed', TransferOut.destination_type.in_(('Customer', 'Hospital')),
        TransferOut.delivery_request_id.is_(None), ~booked, ~request_source.exists(),
        ~note_booking.exists(), ~legacy_note_booking.exists()).cte('rr_direct_transfers')


def _direct_sources(user, visible_transfers):
    """Original coverage remains immutable even when reconciliation is revoked."""
    eligible = _direct_transfers(user, visible_transfers)
    original = (select(DeliveryShipment.transfer_out_id,
        DeliveryCoverage.invoice_line_id, DeliveryCoverage.delivery_note_line_id,
        func.sum(DeliveryCoverage.covered_qty).label('quantity'))
        .join(DeliveryCoverage, DeliveryCoverage.shipment_id == DeliveryShipment.id)
        .where(DeliveryShipment.transfer_out_id.in_(select(eligible.c.id)))
        .group_by(DeliveryShipment.transfer_out_id, DeliveryCoverage.invoice_line_id,
            DeliveryCoverage.delivery_note_line_id).cte('rr_original_direct_coverage'))
    from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import visible_statement
    invoice_cols = lambda qty: _source_columns('direct_invoice', TransferOut.id, InvoiceLine.id,
        TransferOut.transfer_ref, 'Direct Transfer Out', TransferOut.created_at,
        InvoiceLine.operations_order_line_id, InvoiceLine.item_id, qty, Invoice.created_by_user_id,
        customer=Invoice.customer_name, area=Invoice.city, facility=InvoiceLine.hospital_store_snapshot,
        delivery_date=TransferOut.transfer_date, invoice_id=Invoice.id, remarks=TransferOut.remarks)
    invoice_base = lambda cols: (select(*cols).select_from(TransferOut)
        .join(original, original.c.transfer_out_id == TransferOut.id)
        .join(InvoiceLine, InvoiceLine.id == original.c.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .join(Item, Item.id == InvoiceLine.item_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id))
    inv = invoice_base(invoice_cols(original.c.quantity)).where(invoice_line_scope_predicate(user))
    note_cols = lambda qty: _source_columns('direct_note', TransferOut.id, DeliveryNoteLine.id,
        TransferOut.transfer_ref, 'Direct Transfer Out', TransferOut.created_at,
        DeliveryNoteLine.operations_order_line_id, DeliveryNoteLine.item_id, qty, DeliveryNote.created_by,
        customer=DeliveryNote.customer_name, area=DeliveryNote.area,
        delivery_date=TransferOut.transfer_date, note_id=DeliveryNote.id, remarks=TransferOut.remarks)
    allowed_notes = visible_statement(user).with_only_columns(DeliveryNote.id).order_by(None)
    note = (select(*note_cols(original.c.quantity)).select_from(TransferOut)
        .join(original, original.c.transfer_out_id == TransferOut.id)
        .join(DeliveryNoteLine, DeliveryNoteLine.id == original.c.delivery_note_line_id)
        .join(DeliveryNote, DeliveryNote.id == DeliveryNoteLine.delivery_note_id)
        .where(DeliveryNote.id.in_(allowed_notes)))

    # Legacy source headers are permanent physical provenance. A later explicit
    # correction can normalize them into shipments with no original coverage.
    # Keep the header's original source; never substitute a newly linked invoice.
    physical = (select(TransferOutLine.transfer_out_id, TransferOutLine.item_id,
        func.sum(TransferOutLine.quantity).label('quantity'))
        .where(TransferOutLine.transfer_out_id.in_(select(eligible.c.id)))
        .group_by(TransferOutLine.transfer_out_id, TransferOutLine.item_id).cte('rr_legacy_item_qty'))
    P = TransferOutReplacementOriginalLine
    # Historical Original -> Replacement pairs repeat one original business
    # quantity for each alternative product. The original-reference identity
    # is Item + actual PO line, not the count of replacement children.
    legacy_references = (select(P.transfer_out_id, P.item_id, P.operations_order_line_id,
        P.purchase_order_id, P.purchase_order_line_id,
        case((func.min(P.reference_qty) == func.max(P.reference_qty), func.max(P.reference_qty)),
            else_=_null(Numeric)).label('quantity'))
        .where(P.transfer_out_id.in_(select(eligible.c.id)))
        .group_by(P.transfer_out_id, P.item_id, P.operations_order_line_id,
            P.purchase_order_id, P.purchase_order_line_id).cte('rr_legacy_original_references'))
    peer = aliased(InvoiceLine)
    unique_item = (select(func.count(peer.id)).where(peer.invoice_id == Invoice.id,
        peer.item_id == InvoiceLine.item_id, peer.created_at <= TransferOut.created_at)
        .correlate(Invoice, InvoiceLine, TransferOut).scalar_subquery())
    unique_line = (select(func.count(peer.id)).where(peer.invoice_id == Invoice.id,
        peer.item_id == InvoiceLine.item_id,
        peer.operations_order_line_id == InvoiceLine.operations_order_line_id,
        peer.created_at <= TransferOut.created_at).correlate(Invoice, InvoiceLine, TransferOut).scalar_subquery())
    def original_reference_quantity(item, operations_line, unique_item_count, unique_line_count,
            *, purchase_line=None, purchase_order=None, correlate=()):
        ref = legacy_references.c
        match = or_(and_(ref.operations_order_line_id.is_not(None),
                ref.operations_order_line_id == operations_line, unique_line_count == 1),
            and_(ref.operations_order_line_id.is_(None), ref.purchase_order_line_id.is_(None),
                unique_item_count == 1))
        if purchase_line is not None:
            match = or_(match, and_(ref.operations_order_line_id.is_(None),
                ref.purchase_order_line_id.is_not(None), ref.purchase_order_line_id == purchase_line,
                ref.purchase_order_id == purchase_order, unique_item_count == 1))
        return (select(case((func.count() == 1, func.max(ref.quantity)), else_=_null(Numeric)))
            .where(ref.transfer_out_id == TransferOut.id, ref.item_id == item, match)
            .correlate(TransferOut, *correlate).scalar_subquery())
    replacement_qty = original_reference_quantity(InvoiceLine.item_id, InvoiceLine.operations_order_line_id,
        unique_item, unique_line, purchase_line=InvoiceLine.purchase_order_line_id,
        purchase_order=InvoiceLine.purchase_order_id, correlate=(Invoice, InvoiceLine))
    # A missing historical line allocation is explicitly unknown. Do not repeat
    # the whole invoice quantity or divide a replacement stock pool by a ratio.
    legacy_qty = case((TransferOut.replacement_mode.is_(True), replacement_qty),
        (unique_item == 1, func.least(InvoiceLine.invoice_qty, physical.c.quantity)), else_=_null(Numeric))
    legacy_inv = (select(*invoice_cols(legacy_qty)).select_from(TransferOut)
        .join(Invoice, Invoice.id == TransferOut.source_record_id)
        .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
        .join(Item, Item.id == InvoiceLine.item_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .outerjoin(physical, and_(physical.c.transfer_out_id == TransferOut.id,
            physical.c.item_id == InvoiceLine.item_id))
        .where(TransferOut.id.in_(select(eligible.c.id)), TransferOut.source_type == 'Invoice',
            InvoiceLine.created_at <= TransferOut.created_at,
            ~select(original.c.transfer_out_id).where(original.c.transfer_out_id == TransferOut.id).exists(),
            or_(TransferOut.replacement_mode.is_(True), physical.c.quantity.is_not(None)),
            invoice_line_scope_predicate(user)))
    note_peer = aliased(DeliveryNoteLine)
    note_unique = (select(func.count(note_peer.id)).where(note_peer.delivery_note_id == DeliveryNote.id,
        note_peer.item_id == DeliveryNoteLine.item_id, note_peer.created_at <= TransferOut.created_at)
        .correlate(DeliveryNote, DeliveryNoteLine, TransferOut).scalar_subquery())
    note_unique_line = (select(func.count(note_peer.id)).where(note_peer.delivery_note_id == DeliveryNote.id,
        note_peer.item_id == DeliveryNoteLine.item_id,
        note_peer.operations_order_line_id == DeliveryNoteLine.operations_order_line_id,
        note_peer.created_at <= TransferOut.created_at).correlate(DeliveryNote, DeliveryNoteLine, TransferOut).scalar_subquery())
    note_replacement_qty = original_reference_quantity(DeliveryNoteLine.item_id,
        DeliveryNoteLine.operations_order_line_id, note_unique, note_unique_line,
        correlate=(DeliveryNote, DeliveryNoteLine))
    legacy_note_qty = case((TransferOut.replacement_mode.is_(True), note_replacement_qty),
        (note_unique == 1, func.least(DeliveryNoteLine.issued_qty, physical.c.quantity)), else_=_null(Numeric))
    legacy_note = (select(*note_cols(legacy_note_qty)).select_from(TransferOut)
        .join(DeliveryNote, DeliveryNote.id == TransferOut.source_record_id)
        .join(DeliveryNoteLine, DeliveryNoteLine.delivery_note_id == DeliveryNote.id)
        .outerjoin(physical, and_(physical.c.transfer_out_id == TransferOut.id,
            physical.c.item_id == DeliveryNoteLine.item_id))
        .where(TransferOut.id.in_(select(eligible.c.id)), TransferOut.source_type == 'Delivery Note',
            DeliveryNoteLine.created_at <= TransferOut.created_at,
            ~select(original.c.transfer_out_id).where(original.c.transfer_out_id == TransferOut.id).exists(),
            or_(TransferOut.replacement_mode.is_(True), physical.c.quantity.is_not(None)),
            DeliveryNote.id.in_(allowed_notes)))
    return inv, note, legacy_inv, legacy_note


def source_rows(user, visible_transfers):
    """All authorized original lines, without report/date/search filters."""
    from SIERRA_HEALTHCARE.app.modules.asn_booking.access import line_visibility_predicate
    from SIERRA_HEALTHCARE.app.modules.asn_booking.authorship import asn_original_actor_expression
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import _request_access_predicate
    R, L, B, H = DeliveryRequest, DeliveryRequestLine, OperationsBooking, OperationsBookingHeader
    restricted = scope_for_user(user).restricted
    authorized_requests = (select(R.id).where(_request_access_predicate(user))
        .cte('rr_authorized_request_ids').prefix_with('MATERIALIZED')) if restricted else None
    offer = (select(DeliveryRequestOffer.delivery_request_id,
        DeliveryRequestOffer.confirmed_delivery_from.label('delivery_date'))
        .join(R, and_(R.id == DeliveryRequestOffer.delivery_request_id,
            R.workflow_cycle == DeliveryRequestOffer.workflow_cycle)).cte('rr_current_offer_dates'))
    drq = (select(*_source_columns('drq', R.id, L.id, R.request_ref, '', R.created_at,
        L.operations_entry_id, L.item_id, L.requested_qty, R.requested_by_user_id,
        customer=R.hospital_name, facility=R.hospital_name,
        area=select(SalesArea.name).where(SalesArea.id == R.celiac_area_id).correlate(R).scalar_subquery(),
        delivery_mode=R.requested_delivery_mode,
        delivery_date=func.coalesce(offer.c.delivery_date, R.requested_delivery_from),
        remarks=R.remarks, cancellation=R.cancellation_reason))
        .select_from(R).join(L, L.delivery_request_id == R.id).join(Item, Item.id == L.item_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == L.operations_entry_id)
        .outerjoin(offer, offer.c.delivery_request_id == R.id)
        .where(item_cost_visibility_predicate(user)))
    if restricted:
        line_scope = operations_line_scope_predicate(user)
        drq = drq.where(R.id.in_(select(authorized_requests.c.id)),
            or_(L.operations_entry_id.is_(None), line_scope))
    # Celiac intake deliberately precedes Warehouse PO selection. Its original
    # calculation is embedded on the permanent DRQ, with real Item identities;
    # no DeliveryRequestLine exists until a real PO has been selected. Read the
    # saved requirements rather than recalculating current denominations.
    items_json = case((func.jsonb_typeof(R.celiac_calculation_snapshot['items']) == 'array',
        R.celiac_calculation_snapshot['items']), else_=cast(literal('[]'), JSONB))
    snapshot_item = func.jsonb_array_elements(items_json).table_valued(column('value', JSONB)).lateral('rr_celiac_snapshot_item')
    def saved_integer(value):
        text_value = value.as_string()
        valid = and_(text_value.op('~')(r'^[0-9]{1,19}$'),
            or_(func.length(text_value) < 19, text_value <= '9223372036854775807'))
        return case((valid, cast(text_value, BigInteger)), else_=None)
    saved_item = saved_integer(snapshot_item.c.value['item_id'])
    saved_quantity = saved_integer(snapshot_item.c.value['requested_qty'])
    no_lines = ~select(L.id).where(L.delivery_request_id == R.id).exists()
    intake_items = (select(R.id.label('request_id'), saved_item.label('item_id'),
        saved_quantity.label('quantity')).select_from(R).join(snapshot_item, true())
        .join(Item, Item.id == saved_item)
        .where(R.request_type == 'CELIAC', no_lines, saved_quantity > 0,
            R.celiac_calculation_snapshot['schema_version'].as_string() == '1')
        .cte('rr_celiac_intake_items'))
    intake = (select(*_source_columns('celiac_intake', R.id, Item.id, R.request_ref, 'Celiac', R.created_at,
        _null(), Item.id, intake_items.c.quantity, R.requested_by_user_id,
        parent_kind='drq', customer=R.hospital_name, facility=R.hospital_name,
        area=select(SalesArea.name).where(SalesArea.id == R.celiac_area_id).correlate(R).scalar_subquery(),
        delivery_mode=R.requested_delivery_mode, delivery_date=R.requested_delivery_from,
        remarks=R.remarks, cancellation=R.cancellation_reason))
        .select_from(R).join(intake_items, intake_items.c.request_id == R.id)
        .join(Item, Item.id == intake_items.c.item_id).where(item_cost_visibility_predicate(user)))
    # Header-only legacy history remains visible without invented item/line
    # identities or quantities. This technical row uses the actual DRQ ID in
    # its own namespace and is suppressed as soon as real requirements exist.
    header = (select(*_source_columns('drq_header', R.id, R.id, R.request_ref, '', R.created_at,
        _null(), _null(), _null(Numeric), R.requested_by_user_id,
        parent_kind='drq', source_po_id=R.operations_order_id,
        customer=R.hospital_name, facility=R.hospital_name,
        area=select(SalesArea.name).where(SalesArea.id == R.celiac_area_id).correlate(R).scalar_subquery(),
        delivery_mode=R.requested_delivery_mode, delivery_date=R.requested_delivery_from,
        remarks=R.remarks, cancellation=R.cancellation_reason))
        .select_from(R).where(no_lines,
            ~select(intake_items.c.request_id).where(intake_items.c.request_id == R.id).exists()))
    if restricted:
        intake = intake.where(R.id.in_(select(authorized_requests.c.id)))
        header = header.where(R.id.in_(select(authorized_requests.c.id)))
    asn = (select(*_source_columns('asn', ASNBooking.id, B.id, ASNBooking.asn_number, 'ASN',
        H.created_at, B.operations_entry_id, B.item_id, B.booked_qty,
        asn_original_actor_expression(header=H), delivery_date=B.delivery_date,
        remarks=H.remarks, cancellation=B.cancellation_reason))
        .select_from(ASNBooking).join(H, H.id == ASNBooking.id)
        .join(B, B.booking_header_id == H.id)
        .join(OperationsOrderLine, OperationsOrderLine.id == B.operations_entry_id)
        .join(Item, Item.id == B.item_id).where(item_cost_visibility_predicate(user),
            H.source_delivery_request_id.is_(None)))
    scope = line_visibility_predicate(user)
    if scope is not None:
        asn = asn.where(scope)
    rows = union_all(drq, intake, header, asn, *_direct_sources(user, visible_transfers)).cte('rr_authorized_sources')
    return rows


def booking_members(rows):
    """Disjoint original-line FK paths, including prior DRQ workflow cycles."""
    B, H = OperationsBooking, OperationsBookingHeader
    columns = (rows.c.row_key, rows.c.request_key, rows.c.source_kind, rows.c.source_id,
        rows.c.source_line_id, B.id.label('booking_id'),
        func.coalesce(B.fulfillment_owner_booking_id, B.id).label('owner_id'),
        B.booked_qty, B.delivered_coverage_qty, B.status, B.fulfillment_mode,
        B.source_workflow_cycle.label('workflow_cycle'), B.delivery_date)
    asn = (select(*columns).select_from(rows).join(B, B.id == rows.c.source_line_id)
        .where(rows.c.source_kind == 'asn'))
    direct = (select(*columns).select_from(rows)
        .join(B, B.source_delivery_request_line_id == rows.c.source_line_id)
        .where(rows.c.source_kind == 'drq'))
    legacy = (select(*columns).select_from(rows)
        .join(H, H.source_delivery_request_id == rows.c.source_id)
        .join(B, and_(B.booking_header_id == H.id, B.operations_entry_id == rows.c.operations_line_id))
        .where(rows.c.source_kind == 'drq', B.source_delivery_request_line_id.is_(None)))
    return union_all(asn, direct, legacy).cte('rr_booking_members')


def physical_rows(rows, members, user, visible_transfers):
    """One physical line per source line, with a stable shared-pool total owner."""
    from SIERRA_HEALTHCARE.app.modules.operations.schedule_lifecycle_projection import _physical_rows
    candidates = select(literal('booking').label('kind'), members.c.booking_id.label('identity')).distinct().cte()
    booked_physical, _ = _physical_rows(candidates)
    booking = select(members.c.row_key, booked_physical.c.line_id).join(booked_physical,
        booked_physical.c.identity == members.c.booking_id)
    private = (select(rows.c.row_key, DeliveryPhysical.transfer_out_line_id.label('line_id'))
        .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.delivery_request_line_id == rows.c.source_line_id)
        .join(DeliveryShipment, DeliveryShipment.delivery_request_offer_line_id ==
            func.coalesce(DeliveryRequestOfferLine.fulfillment_owner_line_id, DeliveryRequestOfferLine.id))
        .join(DeliveryPhysical, DeliveryPhysical.shipment_id == DeliveryShipment.id)
        .where(rows.c.source_kind == 'drq'))
    # Historical PRIVATE originals have header-level lineage and actual Item IDs.
    # Replacement members share a pool; its quantity is counted on one row only.
    legacy_private = (select(rows.c.row_key, TransferOutLine.id.label('line_id'))
        .join(TransferOut, TransferOut.delivery_request_id == rows.c.source_id)
        .join(TransferOutLine, TransferOutLine.transfer_out_id == TransferOut.id)
        .where(rows.c.source_kind == 'drq',
            ~select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id == TransferOut.id,
                DeliveryShipment.delivery_request_offer_line_id.is_not(None)).exists(),
            ~select(members.c.booking_id).where(members.c.row_key == rows.c.row_key).exists(),
            or_(TransferOut.replacement_mode.is_(True), TransferOutLine.item_id == rows.c.item_id)))
    direct = (select(rows.c.row_key, DeliveryPhysical.transfer_out_line_id.label('line_id'))
        .join(DeliveryShipment, DeliveryShipment.transfer_out_id == rows.c.source_id)
        .join(DeliveryCoverage, DeliveryCoverage.shipment_id == DeliveryShipment.id)
        .join(DeliveryPhysical, and_(DeliveryPhysical.shipment_id == DeliveryShipment.id,
            or_(DeliveryPhysical.original_coverage_id.is_(None), DeliveryPhysical.original_coverage_id == DeliveryCoverage.id)))
        .where(or_(and_(rows.c.source_kind == 'direct_invoice', DeliveryCoverage.invoice_line_id == rows.c.source_line_id),
            and_(rows.c.source_kind == 'direct_note', DeliveryCoverage.delivery_note_line_id == rows.c.source_line_id))))
    direct_legacy = (select(rows.c.row_key, TransferOutLine.id.label('line_id'))
        .join(TransferOut, TransferOut.id == rows.c.source_id)
        .join(TransferOutLine, TransferOutLine.transfer_out_id == TransferOut.id)
        .where(rows.c.source_kind.in_(('direct_invoice', 'direct_note')),
            ~select(DeliveryCoverage.id).join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id)
                .where(DeliveryShipment.transfer_out_id == TransferOut.id).exists(),
            or_(TransferOut.replacement_mode.is_(True), TransferOutLine.item_id == rows.c.item_id)))
    paths = union_all(booking, private, legacy_private, direct, direct_legacy).cte('rr_physical_paths')
    linked = select(paths.c.row_key, paths.c.line_id).distinct().cte('rr_physical_links')
    returned = (select(TransferOutReturnLine.transfer_out_line_id.label('line_id'),
        func.sum(TransferOutReturnLine.return_qty).label('quantity'))
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .where(TransferOutReturn.status == 'Confirmed',
            TransferOutReturnLine.transfer_out_line_id.in_(select(linked.c.line_id)))
        .group_by(TransferOutReturnLine.transfer_out_line_id).cte('rr_returned'))
    owners = (select(linked.c.row_key, linked.c.line_id,
        func.min(linked.c.row_key).over(partition_by=(rows.c.request_key, linked.c.line_id)).label('quantity_owner'),
        func.count().over(partition_by=(rows.c.request_key, linked.c.line_id)).label('shared_count'))
        .join(rows, rows.c.row_key == linked.c.row_key).cte('rr_physical_owners'))
    return (select(owners, TransferOutLine.transfer_out_id, TransferOutLine.quantity,
        func.coalesce(returned.c.quantity, 0).label('returned_qty'),
        TransferOut.replacement_mode, TransferOut.transfer_date, TransferOut.confirmed_by)
        .join(TransferOutLine, TransferOutLine.id == owners.c.line_id)
        .join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id)
        .outerjoin(returned, returned.c.line_id == owners.c.line_id)
        .where(TransferOut.status == 'Confirmed', TransferOut.id.in_(select(visible_transfers.c.id))).cte('rr_physical'))


def _source_identity_scope(source, row_keys, *, siblings=False):
    """Turn the existing composite display key back into indexed source IDs.

    Authorization remains in every source branch. Parent siblings are retained
    for shared physical-pool ownership and workflow-cycle accounting.
    """
    identities = defaultdict(list)
    allowed = {'drq','celiac_intake','drq_header','asn','direct_invoice','direct_note'}
    for key in row_keys:
        parts = str(key).split(':')
        if len(parts) != 3 or parts[0] not in allowed:
            raise ValueError('Select an existing Request Report source.')
        try:
            parent, line = (int(value) for value in parts[1:])
        except ValueError:
            raise ValueError('Select an existing Request Report source.') from None
        if not 0 < parent <= 9223372036854775807 or not 0 < line <= 9223372036854775807:
            raise ValueError('Select an existing Request Report source.')
        kinds = (('drq','celiac_intake','drq_header') if parts[0] in ('drq','celiac_intake','drq_header')
            else ('direct_invoice','direct_note') if parts[0].startswith('direct_') else ('asn',)) if siblings else (parts[0],)
        for kind in kinds:
            identities[kind].append((parent,line))
    return or_(*(and_(source.c.source_kind == kind,
        source.c.source_id.in_({parent for parent,line in pairs}) if siblings else
        tuple_(source.c.source_id,source.c.source_line_id).in_(pairs))
        for kind,pairs in identities.items())) if identities else false()


def _page_history_sources(all_rows, rows):
    """Complete history of only the page's permanent PO/line identities.

    Apply the identity predicates inside each already-authorized source branch.
    Filtering the finished union makes PostgreSQL visit every request merely to
    find the page's historical occurrences. Both frequency projections reuse
    this one source set; report date/search filters never truncate its history.
    """
    po_identity = func.coalesce(OperationsOrderLine.operations_order_id, rows.c.source_po_id)
    page_pos = (select(po_identity.label('id')).select_from(rows)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == rows.c.operations_line_id)
        .where(po_identity.is_not(None)).distinct().cte('rr_page_history_pos')
        .prefix_with('MATERIALIZED'))
    po_ids = select(page_pos.c.id)
    page_lines = select(rows.c.operations_line_id).where(rows.c.operations_line_id.is_not(None))
    relevant_lines = (select(OperationsOrderLine.id).where(or_(
        OperationsOrderLine.id.in_(page_lines), OperationsOrderLine.operations_order_id.in_(po_ids)))
        .cte('rr_page_history_lines').prefix_with('MATERIALIZED'))
    line_ids = select(relevant_lines.c.id)
    branches = []
    for branch in all_rows.element.selects:
        source = branch.selected_columns
        branches.append(branch.where(or_(source.operations_line_id.in_(line_ids),
            source.source_po_id.in_(po_ids))))
    return union_all(*branches).cte('rr_page_history_sources').prefix_with('MATERIALIZED')


def report_graph(user, *, row_keys=None, include_status=True, include_frequency=True, include_quantities=True, status_physical_only=False):
    """Single reusable SQL graph for filtering, counts, pagination and exports."""
    from SIERRA_HEALTHCARE.app.modules.transfer_out.navigation import visible_transfer_statement
    visible_transfers = visible_transfer_statement(user, select(TransferOut.id)).cte('rr_visible_transfers').prefix_with('MATERIALIZED')
    all_rows = source_rows(user, visible_transfers)
    if row_keys is not None:
        # Allow permanent line/PO filters from the selected page to reach each
        # source branch. A global materialization here would repeat the whole
        # source history for every selected-row detail/physical query.
        all_rows = all_rows.prefix_with('NOT MATERIALIZED')
    row_keys = list(row_keys) if row_keys is not None else None
    rows = all_rows if row_keys is None else (select(all_rows).where(_source_identity_scope(all_rows,row_keys))
        .cte('rr_page_sources').prefix_with('MATERIALIZED'))
    # Shared replacement pools retain all siblings of the selected source; only
    # their stable owner may carry a physical quantity on a displayed report row.
    physical_scope = all_rows if row_keys is None else (select(all_rows)
        .where(_source_identity_scope(all_rows,row_keys,siblings=True)).cte('rr_page_source_siblings'))
    if status_physical_only and not include_quantities:
        # Scheduled sources obtain their canonical state from schedule_evidence.
        # Only direct transfers need this separate physical-total graph for a
        # summary status. Callers with physical-reference filters keep all paths.
        physical_scope = select(physical_scope).where(physical_scope.c.source_kind.in_(
            ('direct_invoice','direct_note'))).cte('rr_direct_status_sources')
    members = booking_members(physical_scope)
    physical = physical_rows(physical_scope, members, user, visible_transfers)
    from SIERRA_HEALTHCARE.app.modules.operations.schedule_lifecycle_projection import schedule_evidence
    parent_kind = case((rows.c.source_kind.in_(('celiac_intake', 'drq_header')), 'drq'), else_=rows.c.source_kind)
    candidates = (select(parent_kind.label('kind'), rows.c.source_id.label('identity'))
        .where(rows.c.source_kind.in_(('asn', 'drq', 'celiac_intake', 'drq_header'))).distinct().cte('rr_lifecycle_sources'))
    evidence = schedule_evidence(candidates,include_quantities=False)
    history_rows = _page_history_sources(all_rows, rows) if row_keys is not None and include_frequency else all_rows
    # One source occurrence per real PO line, even if source revisions preserve
    # several permanent booking-line identities for that line.
    line_events_stmt = (select(history_rows.c.operations_line_id, history_rows.c.request_key,
        func.min(history_rows.c.created_at).label('created_at'))
        .where(history_rows.c.operations_line_id.is_not(None)))
    if row_keys is not None:
        line_events_stmt = line_events_stmt.where(history_rows.c.operations_line_id.in_(select(rows.c.operations_line_id)))
    line_events = line_events_stmt.group_by(history_rows.c.operations_line_id, history_rows.c.request_key).cte('rr_line_events')
    frequencies = (select(line_events,
        func.row_number().over(partition_by=line_events.c.operations_line_id,
            order_by=(line_events.c.created_at, line_events.c.request_key)).label('repeat_count'),
        func.count().over(partition_by=line_events.c.operations_line_id).label('po_line_request_count'))
        .cte('rr_line_frequency'))
    source_po_id = func.coalesce(OperationsOrderLine.operations_order_id, rows.c.source_po_id)
    historical_po_id = func.coalesce(OperationsOrderLine.operations_order_id, history_rows.c.source_po_id)
    po_events_stmt = (select(historical_po_id.label('operations_order_id'), history_rows.c.request_key)
        .select_from(history_rows).outerjoin(OperationsOrderLine, OperationsOrderLine.id == history_rows.c.operations_line_id)
        .where(historical_po_id.is_not(None)))
    if row_keys is not None:
        relevant_pos = (select(source_po_id).select_from(rows)
            .outerjoin(OperationsOrderLine, OperationsOrderLine.id == rows.c.operations_line_id))
        po_events_stmt = po_events_stmt.where(historical_po_id.in_(relevant_pos))
    po_events = po_events_stmt.distinct().cte('rr_po_events')
    po_counts = (select(po_events.c.operations_order_id, func.count().label('po_request_count'))
        .group_by(po_events.c.operations_order_id).cte('rr_po_counts'))
    totals = (select(physical.c.row_key,
        func.sum(physical.c.quantity).label('all_physical_qty'),
        func.sum(physical.c.returned_qty).label('all_returned_qty'),
        func.sum(case((physical.c.quantity_owner == physical.c.row_key, physical.c.quantity), else_=0)).label('physical_delivery_qty'),
        func.sum(case((physical.c.quantity_owner == physical.c.row_key, physical.c.returned_qty), else_=0)).label('returned_qty'),
        func.bool_or(physical.c.shared_count > 1).label('shared_physical_pool'),
        func.min(physical.c.transfer_date).label('transfer_out_date'))
        .group_by(physical.c.row_key).cte('rr_physical_totals'))
    requester, rep = aliased(User), aliased(User)
    requester_profile, rep_profile = aliased(SalesProfile), aliased(SalesProfile)
    direct_status = case((func.coalesce(totals.c.all_returned_qty, 0) > 0,
        case((totals.c.all_returned_qty >= totals.c.all_physical_qty, 'RETURNED'), else_='PARTIALLY_RETURNED')),
        else_='DELIVERED')
    type_ = case((parent_kind == 'drq', case(
        (DeliveryRequest.request_type == 'CELIAC', 'Celiac'),
        (DeliveryRequest.request_type == 'PRIVATE', 'Private / Cash'), else_='PO Delivery')),
        else_=rows.c.request_type)
    status = (case((rows.c.source_kind.in_(('direct_invoice', 'direct_note')), direct_status),
        else_=evidence.c.status_code) if include_status else _null(String))
    asn_metadata = (select(ASNBooking.id, ASNBooking.asn_number, ASNBooking.proforma_number,
        OperationsBookingHeader.source_delivery_request_id)
        .join(OperationsBookingHeader, OperationsBookingHeader.id == ASNBooking.id).cte('rr_asn_metadata'))
    direct_asn = asn_metadata.alias('rr_direct_asn_metadata')
    request_asn = asn_metadata.alias('rr_request_asn_metadata')
    enriched = (select(*[c for c in rows.c if c.key != 'request_type'], type_.label('request_type'),
        OperationsOrder.id.label('po_id'), OperationsOrder.external_po_number.label('po_number'),
        OperationsOrderLine.line_number.label('po_line'),
        func.coalesce(Item.item_name, OperationsOrderLine.product_description, 'Not Recorded').label('item_name'),
        func.coalesce(Item.item_code, OperationsOrderLine.item_code).label('item_code'), Item.nupco_code,
        OperationsOrderLine.salesman_user_id.label('sales_representative_id'),
        func.coalesce(func.nullif(rep_profile.display_name, ''), rep.username,
            func.nullif(OperationsOrderLine.med_rep, ''), 'Not Recorded').label('sales_representative'),
        func.coalesce(func.nullif(requester_profile.display_name, ''), requester.username, 'Not Recorded').label('requested_by'),
        func.coalesce(func.nullif(rows.c.source_customer, ''), OperationsOrderLine.facility_name,
            OperationsOrderLine.hospital).label('customer_name'),
        func.coalesce(func.nullif(rows.c.source_area, ''), OperationsOrderLine.area).label('area'),
        func.coalesce(func.nullif(rows.c.source_facility, ''), OperationsOrderLine.facility_name,
            OperationsOrderLine.hospital).label('facility_name'),
        func.coalesce(func.nullif(rows.c.source_delivery_mode, ''), OperationsOrderLine.delivery_mode).label('delivery_mode'),
        status.label('status_code'),
        func.coalesce(direct_asn.c.asn_number, request_asn.c.asn_number).label('asn_number'),
        func.coalesce(direct_asn.c.proforma_number, request_asn.c.proforma_number).label('proforma_number'),
        func.coalesce(direct_asn.c.id, request_asn.c.id).label('asn_id'),
        (func.coalesce(frequencies.c.repeat_count, 1) if include_frequency else literal(0)).label('repeat_count'),
        (func.coalesce(frequencies.c.po_line_request_count, 0) if include_frequency else literal(0)).label('po_line_request_count'),
        (func.coalesce(po_counts.c.po_request_count, 0) if include_frequency else literal(0)).label('po_request_count'),
        (func.coalesce(totals.c.physical_delivery_qty, 0) if include_quantities else literal(0)).label('physical_delivery_qty'),
        (func.coalesce(totals.c.returned_qty, 0) if include_quantities else literal(0)).label('returned_qty'),
        (func.coalesce(totals.c.shared_physical_pool, False) if include_quantities else literal(0)).label('shared_physical_pool'), (totals.c.transfer_out_date if include_quantities else _null(Date)).label('transfer_out_date'))
        .select_from(rows).outerjoin(OperationsOrderLine, OperationsOrderLine.id == rows.c.operations_line_id)
        .outerjoin(OperationsOrder, OperationsOrder.id == source_po_id)
        .outerjoin(Item, Item.id == rows.c.item_id)
        .outerjoin(DeliveryRequest, and_(parent_kind == 'drq', DeliveryRequest.id == rows.c.source_id))
        .outerjoin(direct_asn, and_(rows.c.source_kind == 'asn', direct_asn.c.id == rows.c.source_id))
        .outerjoin(request_asn, and_(parent_kind == 'drq', request_asn.c.source_delivery_request_id == rows.c.source_id))
        .outerjoin(requester, requester.id == rows.c.requested_by_id)
        .outerjoin(requester_profile, requester_profile.user_id == requester.id)
        .outerjoin(rep, rep.id == OperationsOrderLine.salesman_user_id)
        .outerjoin(rep_profile, rep_profile.user_id == rep.id))
    if include_status:
        enriched = enriched.outerjoin(evidence, and_(evidence.c.kind == parent_kind, evidence.c.identity == rows.c.source_id))
    if include_frequency:
        enriched = (enriched.outerjoin(frequencies, and_(frequencies.c.operations_line_id == rows.c.operations_line_id,
            frequencies.c.request_key == rows.c.request_key))
            .outerjoin(po_counts, po_counts.c.operations_order_id == OperationsOrder.id))
    if include_status or include_quantities:
        enriched = enriched.outerjoin(totals, totals.c.row_key == rows.c.row_key)
    enriched = enriched.cte('rr_rows')
    return {'rows': enriched, 'sources': rows, 'members': members, 'physical': physical}


STATUS_ALIASES = {
    'PENDING_APPROVAL': ('PENDING_APPROVAL', 'PENDING_DELIVERY_APPROVAL'),
    'PENDING_WAREHOUSE_RESPONSE': ('PENDING', 'PENDING_WAREHOUSE_REVIEW', 'AWAITING_WAREHOUSE_REVISION'),
    'PENDING_REQUESTER_ACCEPTANCE': ('AWAITING_REQUESTER_RESPONSE', 'AWAITING_RESPONSE'),
}


def _normal(value):
    return str(value or '').strip().upper().replace(' ', '_').replace('-', '_')


def _pattern(value):
    # Escape SQL wildcards; this is a literal contains search.
    return '%' + str(value).strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def _date(value, label):
    try:
        return date.fromisoformat(str(value).strip())
    except (ValueError, TypeError):
        raise ValueError(label + ' must be a valid date.') from None


def filtered_statement(graph, user, filters=None):
    filters = filters or {}
    R, P = graph['rows'], graph['physical']
    stmt = select(R)
    for key in ('po_number', 'po_line', 'item_name', 'item_code', 'nupco_code', 'area',
            'facility_name', 'customer_name', 'sales_representative', 'requested_by', 'request_reference'):
        if str(filters.get(key) or '').strip():
            stmt = stmt.where(R.c[key].ilike(_pattern(filters[key]), escape='\\'))
    for key in ('sales_representative_id', 'requested_by_id', 'po_id', 'operations_line_id'):
        if key == 'operations_line_id' and filters.get('po_line_id'):
            filters = {**filters, key: filters['po_line_id']}
        if filters.get(key):
            try:
                identity = int(filters[key])
            except (ValueError, TypeError):
                raise ValueError('Select a valid user ID.') from None
            stmt = stmt.where(R.c[key] == identity)
    kind = _normal(filters.get('request_type') or filters.get('source_type'))
    if kind and kind != 'ALL':
        type_names = {'PO_DELIVERY': 'PO Delivery', 'CELIAC': 'Celiac',
            'PRIVATE': 'Private / Cash', 'PRIVATE_/_CASH': 'Private / Cash', 'ASN': 'ASN',
            'DIRECT_TRANSFER_OUT': 'Direct Transfer Out', 'DIRECT': 'Direct Transfer Out'}
        if kind not in type_names:
            raise ValueError('Choose an existing request type.')
        stmt = stmt.where(R.c.request_type == type_names[kind])
    for prefix, column in (('request_date', R.c.created_at), ('delivery_date', R.c.delivery_date)):
        start, end = filters.get(prefix + '_from'), filters.get(prefix + '_to')
        if start:
            first = _date(start, prefix.replace('_', ' ').title())
            stmt = stmt.where(column >= (datetime.combine(first, time.min, ZoneInfo('Asia/Riyadh')) if prefix == 'request_date' else first))
        if end:
            last = _date(end, prefix.replace('_', ' ').title())
            stmt = stmt.where(column < datetime.combine(last + timedelta(days=1), time.min, ZoneInfo('Asia/Riyadh'))
                if prefix == 'request_date' else column <= last)
        if start and end and first > last:
            raise ValueError('The date range end must not precede its start.')
    status = _normal(filters.get('delivery_status'))
    if status and status != 'ALL':
        stmt = stmt.where(R.c.status_code.in_(STATUS_ALIASES.get(status, (status,))))
    frequency = _normal(filters.get('request_frequency'))
    if frequency in ('FIRST', 'FIRST_REQUESTS', 'FIRST_REQUEST'):
        stmt = stmt.where(R.c.repeat_count == 1)
    elif frequency in ('REPEATED', 'REPEATED_REQUESTS', 'REPEATED_REQUEST'):
        stmt = stmt.where(R.c.repeat_count > 1)
    if str(filters.get('asn_number') or '').strip():
        stmt = stmt.where(R.c.asn_number.ilike(_pattern(filters['asn_number']), escape='\\'))
    if str(filters.get('delivery_request_reference') or '').strip():
        stmt = stmt.where(R.c.source_kind.in_(('drq', 'celiac_intake', 'drq_header')),
            R.c.request_reference.ilike(_pattern(filters['delivery_request_reference']), escape='\\'))
    if filters.get('transfer_out_reference') or filters.get('transferred_by') or filters.get('transferred_by_id'):
        person, profile = aliased(User), aliased(SalesProfile)
        match = (select(P.c.row_key).join(TransferOut, TransferOut.id == P.c.transfer_out_id)
            .outerjoin(person, person.id == TransferOut.confirmed_by)
            .outerjoin(profile, profile.user_id == person.id).where(P.c.row_key == R.c.row_key))
        if filters.get('transfer_out_reference'):
            match = match.where(TransferOut.transfer_ref.ilike(_pattern(filters['transfer_out_reference']), escape='\\'))
        if filters.get('transferred_by'):
            pattern = _pattern(filters['transferred_by'])
            match = match.where(or_(person.username.ilike(pattern, escape='\\'), profile.display_name.ilike(pattern, escape='\\')))
        if filters.get('transferred_by_id'):
            try:
                actor = int(filters['transferred_by_id'])
            except (ValueError, TypeError):
                raise ValueError('Select a valid Transfer Out confirmer ID.') from None
            match = match.where(TransferOut.confirmed_by == actor)
        stmt = stmt.where(match.exists())
    q = str(filters.get('q') or '').strip()
    invoice = str(filters.get('invoice_number') or '').strip()
    if q or invoice:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import (
            source_invoice_rows_subquery, _transfer_invoice_lines,
        )
        def match_invoice(value, name):
            pattern = _pattern(value)
            # Materialize the small current-reference match once. Leaving the
            # canonical multi-path graph inside a correlated EXISTS causes a
            # planner to repeat it for every historical request line.
            refs = select(source_invoice_rows_subquery(name, user=user,
                invoice_pattern=pattern)).cte(name + '_matched').prefix_with('MATERIALIZED')
            scheduled = exists(select(refs.c.invoice_id).where(or_(
                and_(R.c.source_kind == 'asn', refs.c.booking_id == R.c.source_line_id),
                and_(R.c.source_kind == 'drq', refs.c.request_id == R.c.source_id))))
            direct_refs = _transfer_invoice_lines(name + '_direct')
            direct_matches = (select(direct_refs.c.transfer_out_id).join(InvoiceLine, InvoiceLine.id == direct_refs.c.invoice_line_id)
                .join(Invoice, Invoice.id == InvoiceLine.invoice_id).where(
                    Invoice.status == 'ACTIVE', InvoiceLine.effective_qty > 0, Invoice.invoice_number.ilike(pattern, escape='\\'))
                .distinct().cte(name + '_direct_matched').prefix_with('MATERIALIZED'))
            direct = and_(R.c.source_kind.in_(('direct_invoice', 'direct_note')),
                R.c.source_id.in_(select(direct_matches.c.transfer_out_id)))
            return or_(scheduled, direct)
        invoice_match = match_invoice(invoice or q, 'rr_invoice_search')
        if invoice:
            stmt = stmt.where(invoice_match)
        if q:
            qpattern = _pattern(q)
            text_match = [R.c[key].ilike(qpattern, escape='\\') for key in (
                'request_reference', 'po_number', 'po_line', 'item_name', 'item_code', 'nupco_code',
                'customer_name', 'area', 'facility_name', 'requested_by', 'sales_representative', 'asn_number')]
            transfer_match = exists(select(P.c.row_key).join(TransferOut, TransferOut.id == P.c.transfer_out_id)
                .where(P.c.row_key == R.c.row_key, TransferOut.transfer_ref.ilike(qpattern, escape='\\')))
            # When Invoice Number is separately filtered, the global search
            # remains independent and can still search a different invoice term.
            if invoice:
                invoice_match = match_invoice(q, 'rr_global_invoice_search')
            stmt = stmt.where(or_(*text_match, transfer_match, invoice_match))
    return stmt


def ordered_statement(statement, graph, sort='newest'):
    R = graph['rows']
    ascending = str(sort or '').lower() in ('oldest', 'asc')
    order = (R.c.created_at.asc().nullsfirst(), R.c.request_key.asc(), R.c.source_line_id.asc()) if ascending else (
        R.c.created_at.desc().nullslast(), R.c.request_key.desc(), R.c.source_line_id.asc())
    return statement.order_by(*order)
