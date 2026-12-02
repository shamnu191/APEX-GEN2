"""0195 canonical Delivery Schedule projection, grouped before pagination.

A finalized DRQ already owns one unique OperationsBookingHeader (PO/Celiac) or
one canonical DRQ with Transfer Out children (Private/Cash). Booking lines and
batches remain operational child records. This module never merges/deletes them
and never creates a parallel schedule table or stock transaction.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import ceil

from flask import current_app
from sqlalchemy import BigInteger, and_, case, cast, exists, false, func, literal, or_, select, union_all
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.core.pagination import Page
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import visible_operations_request_lines
from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import (
    delivery_lifecycle, booking_lifecycle, aggregate_booking_code, delivery_status_presentation,
    lifecycle_status_expression, apply_request_status_filter,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import delivery_timing_payload
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine,
    DeliveryRequestOfferAllocationLine,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import (
    _request_access_predicate, operations_delivery_request_statement,
)
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine,
)
from .booking_queries import booking_list_statement, booking_request_id_expression, _date_value
from .date_ranges import date_window
from .models import OperationsBooking, OperationsBookingHeader
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking


def normalized_schedule_status(value):
    value = str(value or "").strip().upper()
    return "AWAITING_DELIVERY" if value in {"ACTION_REQUIRED", "PENDING"} else value


def private_transfer_conditions():
    return (TransferOut.delivery_request_id == DeliveryRequest.id, TransferOut.status == "Confirmed")


def private_effective_status_expression():
    """Compatibility alias for the shared read-only request lifecycle."""
    return lifecycle_status_expression()


def _private_schedule_statement(*, state, user):
    stmt = (select(DeliveryRequest.id.label("identity"), DeliveryRequest.created_at.label("created_at"))
            .join(DeliveryRequestOffer, DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id)
            .where(DeliveryRequest.request_type == "PRIVATE", _request_access_predicate(user),
                   DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
                   DeliveryRequest.status.in_(("ACCEPTED", "COMPLETED")),
                   DeliveryRequestOffer.status.in_(("ACCEPTED", "CONVERTED_TO_BOOKING")),
                   exists(select(1).select_from(TransferOut).where(*private_transfer_conditions()))))
    # Private/Cash has no Sales PO/line; a PO-only filter must not manufacture one.
    if any(str(state.get(key) or "").strip() for key in (
        "filter_po_number", "filter_line_number", "filter_area", "cf_po_number", "cf_line_number",
        "cf_operations_id", "cf_area")):
        stmt = stmt.where(false())
    for key in ("filter_type", "cf_type"):
        value = str(state.get(key) or "").strip().casefold()
        if value and value not in "private / cash":
            stmt = stmt.where(false())
    for key in ("status", "cf_status"):
        value = normalized_schedule_status(state.get(key))
        if value and value != 'ALL':
            stmt = apply_request_status_filter(stmt, value)
    if state.get("q"):
        ids = operations_delivery_request_statement(user=user, q=state["q"]).with_only_columns(DeliveryRequest.id).order_by(None)
        stmt = stmt.where(DeliveryRequest.id.in_(ids))
    for key in ("filter_item", "cf_item", "cf_product_name", "cf_item_code", "cf_nupco_code"):
        value = str(state.get(key) or "").strip()
        if value:
            pattern = "%" + value + "%"
            stmt = stmt.where(DeliveryRequest.lines.any(DeliveryRequestLine.item.has(or_(
                Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern)))))
    if state.get("cf_asn_ref"):
        stmt = stmt.where(DeliveryRequest.request_ref.ilike("%" + state["cf_asn_ref"] + "%"))
    if state.get("cf_remarks"):
        stmt = stmt.where(or_(DeliveryRequest.remarks.ilike("%" + state["cf_remarks"] + "%"),
                            DeliveryRequestOffer.warehouse_reply_remarks.ilike("%" + state["cf_remarks"] + "%")))
    if state.get("cf_booked_qty"):
        try:
            qty = int(str(state["cf_booked_qty"]).replace(",", ""))
            stmt = stmt.where(DeliveryRequestOffer.lines.any(DeliveryRequestOfferLine.original_qty_consumed == qty))
        except (TypeError, ValueError):
            stmt = stmt.where(false())
    if state.get("cf_batch"):
        stmt = stmt.where(DeliveryRequestOffer.lines.any(DeliveryRequestOfferLine.allocation_lines.any(
            DeliveryRequestOfferAllocationLine.inventory_receipt.has(InventoryReceipt.batch.ilike("%" + state["cf_batch"] + "%")))))
    if state.get("cf_transfer_ref"):
        stmt = stmt.where(exists(select(1).select_from(TransferOut).where(
            *private_transfer_conditions(), TransferOut.transfer_ref.ilike("%" + state["cf_transfer_ref"] + "%"))))
    if state.get("cf_allocation_status") and str(state["cf_allocation_status"]).upper() != "CONSUMED":
        stmt = stmt.where(false())
    created = func.date(func.timezone(current_app.config.get("APP_TIMEZONE", "Asia/Riyadh"), DeliveryRequest.created_at))
    for key, operator in (("created_from", "ge"), ("created_to", "le"), ("cf_created_date", "eq")):
        value = _date_value(state.get(key))
        if value:
            stmt = stmt.where({"ge": created >= value, "le": created <= value, "eq": created == value}[operator])
        elif state.get(key):
            stmt = stmt.where(false())
    for prefix in ("delivery", "schedule"):
        start, end = date_window(state, prefix, prefix.title() + " Date")
        if start:
            stmt = stmt.where(DeliveryRequestOffer.confirmed_delivery_to >= start)
        if end:
            stmt = stmt.where(DeliveryRequestOffer.confirmed_delivery_from <= end)
    if _date_value(state.get("cf_delivery_date")):
        value = _date_value(state["cf_delivery_date"])
        stmt = stmt.where(DeliveryRequestOffer.confirmed_delivery_from <= value,
                          DeliveryRequestOffer.confirmed_delivery_to >= value)
    if str(state.get("no_delivery_date") or "").lower() in {"1", "true", "yes"}:
        stmt = stmt.where(DeliveryRequestOffer.confirmed_delivery_from.is_(None))
    return stmt


def delivery_schedule_statement(*, state=None, user):
    """One SQL row per canonical DRQ, plus existing non-DRQ booking rows.

    Scope and stock/status/date filters qualify children first. Grouping and
    pagination then operate on canonical identities, never visible text. A
    matching child qualifies its parent without trimming other authorized child
    details from that parent preview.
    """
    state = dict(state or {})
    for key in ("status", "cf_status"):
        state[key] = normalized_schedule_status(state.get(key))
    # Item/date/search predicates qualify a canonical parent. Status is evaluated
    # for the entire parent afterwards: one delivered child must never make a
    # partially delivered request match the Delivered filter.
    parent_state = {**state, "status": "", "cf_status": ""}
    base = (booking_list_statement(state=parent_state, user=user, include_asn_management=True).order_by(None)
            .with_only_columns(OperationsBooking.id.label("booking_id"),
                               booking_request_id_expression().label("request_id"),
                               OperationsBooking.created_at.label("created_at")))
    source = base.subquery("qualified_schedule_children")
    visible_requests = operations_delivery_request_statement(user=user)
    for key in ("status", "cf_status"):
        if state.get(key) != 'ALL':
            visible_requests = apply_request_status_filter(visible_requests, state.get(key))
    visible_requests = visible_requests.with_only_columns(DeliveryRequest.id).order_by(None)
    grouped = (select(literal("drq").label("kind"), source.c.request_id.label("identity"),
                      func.min(source.c.created_at).label("created_at"))
               .where(source.c.request_id.is_not(None), source.c.request_id.in_(visible_requests))
               .group_by(source.c.request_id))
    standalone_source = (booking_list_statement(state=state, user=user, include_asn_management=True).order_by(None)
        .with_only_columns(OperationsBooking.id.label("booking_id"),
                           OperationsBooking.booking_header_id.label("header_id"),
                           booking_request_id_expression().label("request_id"),
                           OperationsBooking.created_at.label("created_at"))).subquery("standalone_schedule_children")
    standalone = select(literal("booking").label("kind"), standalone_source.c.booking_id.label("identity"), standalone_source.c.created_at).where(standalone_source.c.request_id.is_(None), or_(standalone_source.c.header_id.is_(None), ~standalone_source.c.header_id.in_(select(ASNBooking.id))))
    asn_ids = select(ASNBooking.id)
    filters=[state.get(k) for k in ('status','cf_status') if state.get(k) and state.get(k)!='ALL']
    if not filters and 'ALL' not in (state.get('status'),state.get('cf_status')):
        asn_ids=asn_ids.where(ASNBooking.status.in_(('New','Approved')))
    for status_filter in filters:
        if status_filter == 'DELIVERED':asn_ids=asn_ids.where(ASNBooking.status=='Delivered')
        elif status_filter == 'CANCELLED':asn_ids=asn_ids.where(ASNBooking.status.in_(('Cancelled','Rejected')))
        elif status_filter == 'NOT_DELIVERED':asn_ids=asn_ids.where(ASNBooking.status=='Not Delivered')
        elif status_filter == 'REJECTED':asn_ids=asn_ids.where(ASNBooking.status=='Rejected')
        elif status_filter == 'AWAITING_DELIVERY':asn_ids=asn_ids.where(ASNBooking.status.in_(('New','Approved')))
        elif status_filter == 'PARTIALLY_DELIVERED':
            def children(status):
                return booking_list_statement(state=parent_state,user=user,include_asn_management=True).order_by(None).where(
                    OperationsBooking.status==status).with_only_columns(OperationsBooking.booking_header_id)
            asn_ids=asn_ids.where(ASNBooking.status=='Approved',ASNBooking.id.in_(children('DELIVERED')),ASNBooking.id.in_(children('AWAITING_DELIVERY')))
        elif status_filter in ('PARTIALLY_RETURNED','RETURNED'):
            asn_ids=asn_ids.where(ASNBooking.status=='Returned')
        else:asn_ids=asn_ids.where(false())
    # ASN parent status owns scheduling. Child status filters must not hide
    # inactive historical headers or show one delivered child as a whole ASN.
    asn_source=(booking_list_statement(state=parent_state,user=user,include_asn_management=True).order_by(None)
        .with_only_columns(OperationsBooking.booking_header_id.label('header_id'),OperationsBooking.created_at.label('created_at'))).subquery('asn_schedule_children')
    asn_rows = select(literal('asn').label('kind'),asn_source.c.header_id.label('identity'),func.min(asn_source.c.created_at).label('created_at')).where(asn_source.c.header_id.in_(asn_ids)).group_by(asn_source.c.header_id)
    private = _private_schedule_statement(state=state, user=user).subquery("qualified_private_schedules")
    private_rows = select(literal("drq").label("kind"), private.c.identity, private.c.created_at)
    union = union_all(grouped, standalone, private_rows, asn_rows).subquery("canonical_delivery_schedules")
    result = select(union.c.kind, union.c.identity, union.c.created_at)
    from flask import has_request_context, request
    if has_request_context() and request.args.get('action_required') == 'bookings.delivery':
        from apex_runtime.action_registry import destination
        result = destination(result.where(union.c.kind == 'booking'), 'booking', union.c.identity, user)
    return result


def source_request(booking):
    header = booking.booking_header
    if header and header.source_delivery_request_id:
        return header.source_delivery_request
    return booking.source_delivery_request_line.delivery_request if booking.source_delivery_request_line else None


def aggregate_status(bookings):
    return delivery_status_presentation(aggregate_booking_code(bookings) or "AWAITING_DELIVERY")["label"]


@dataclass
class DeliveryScheduleRecord:
    key: str
    reference: str
    summary: str
    count_label: str
    status_label: str
    created_at: object
    request: object = None
    bookings: tuple = ()
    visible_lines: tuple = ()
    timing: dict | None = None
    transfers: tuple = ()


def load_schedule_records(identities, *, user):
    identities = list(identities)
    request_ids = [int(row.identity) for row in identities if row.kind == "drq"]
    booking_ids = [int(row.identity) for row in identities if row.kind == "booking"]
    asn_ids = [int(row.identity) for row in identities if row.kind == "asn"]
    requests = {}
    if request_ids:
        requests = {row.id: row for row in db.session.scalars(
            operations_delivery_request_statement(user=user).where(DeliveryRequest.id.in_(request_ids)))}
    child_stmt = booking_list_statement(user=user, include_asn_management=True).order_by(OperationsBooking.id).where(or_(
        OperationsBooking.id.in_(booking_ids), booking_request_id_expression().in_(request_ids), OperationsBooking.booking_header_id.in_(asn_ids)))
    children = list(db.session.scalars(child_stmt)) if request_ids or booking_ids or asn_ids else []
    grouped, by_id = defaultdict(list), {}
    for child in children:
        by_id[int(child.id)] = child
        parent = source_request(child)
        if parent is not None:
            grouped[int(parent.id)].append(child)
    private_ids = [key for key, row in requests.items() if row.is_private]
    transfers = defaultdict(list)
    if private_ids:
        rows = db.session.scalars(select(TransferOut).where(
            TransferOut.delivery_request_id.in_(private_ids),
            TransferOut.status == "Confirmed").options(
                selectinload(TransferOut.lines), selectinload(TransferOut.returns).selectinload(TransferOutReturn.lines)))
        for transfer in rows:
            parent = requests[int(transfer.delivery_request_id)]
            transfers[parent.id].append(transfer)
    records = []
    for identity in identities:
        if identity.kind == 'asn':
            asn=db.session.get(ASNBooking,int(identity.identity))
            bs=tuple(b for b in children if b.booking_header_id==asn.id)
            if not bs:continue
            when=bs[0].delivery_date.isoformat() if bs[0].delivery_date else 'Not Scheduled'
            records.append(DeliveryScheduleRecord(f'asn:{asn.id}',asn.asn_number,when,
                f'{len(bs)} authorized lines',asn.status,identity.created_at,bookings=bs))
            continue
        if identity.kind == "booking":
            booking = by_id.get(int(identity.identity))
            if booking is None:
                continue
            item = booking.item or booking.operations_entry.item
            records.append(DeliveryScheduleRecord(str(booking.id), booking.booking_ref,
                item.item_name if item else "Item unavailable", f"{int(booking.booked_qty):,}",
                booking_lifecycle(booking)["label"], identity.created_at, bookings=(booking,)))
            continue
        parent = requests.get(int(identity.identity))
        if parent is None:
            continue
        lines = visible_operations_request_lines(user, parent)
        bookings = tuple(grouped[parent.id])
        actual_transfers = tuple(transfers[parent.id])
        status = delivery_lifecycle(parent)["label"]
        summary = parent.hospital_name or parent.request_type_label
        records.append(DeliveryScheduleRecord(f"drq:{parent.id}", parent.request_ref, summary,
            f"{len(lines)} Item{'s' if len(lines) != 1 else ''}", status, identity.created_at,
            request=parent, bookings=bookings, visible_lines=lines,
            timing=delivery_timing_payload(parent), transfers=actual_transfers))
    return records


def schedule_page(*, state, user, page=1, per_page=10, selected_key=None):
    stmt = delivery_schedule_statement(state=state, user=user)
    if selected_key:
        kind, identity = selected_key.split(":",1) if selected_key.startswith(("drq:","asn:")) else ("booking", selected_key)
        stmt = stmt.where(stmt.selected_columns.kind == kind, stmt.selected_columns.identity == int(identity))
    source = stmt.subquery("schedule_page_source")
    total = int(db.session.scalar(select(func.count()).select_from(source)))
    per_page = min(1000, max(1, int(per_page)))
    pages = max(1, ceil(total / per_page))
    page = max(1, int(page or 1))
    if page > pages:
        page = 1
    ordered = select(source)
    if state.get("queue_order") == "oldest":
        ordered = ordered.order_by(source.c.created_at.asc(), source.c.kind, source.c.identity.asc())
    else:
        ordered = ordered.order_by(source.c.created_at.desc(), source.c.kind, source.c.identity.desc())
    identities = list(db.session.execute(ordered.limit(per_page).offset((page - 1) * per_page)))
    return Page(load_schedule_records(identities, user=user), page, per_page, total)


def request_schedule_record(request_id, *, user):
    stmt = delivery_schedule_statement(user=user)
    identity = db.session.execute(stmt.where(stmt.selected_columns.kind == "drq", stmt.selected_columns.identity == int(request_id))).first()
    return next(iter(load_schedule_records([identity], user=user)), None) if identity else None


def schedule_parent_export_rows(*, state, user):
    """Bounded hydration of parent rows; detailed booking exports stay intact."""
    stmt = delivery_schedule_statement(state=state, user=user).subquery("schedule_export_ids")
    offset = 0
    while True:
        identities = list(db.session.execute(select(stmt).where(stmt.c.kind == "drq")
            .order_by(stmt.c.created_at.desc(), stmt.c.identity.desc()).limit(100).offset(offset)))
        if not identities:
            break
        for record in load_schedule_records(identities, user=user):
            timing = record.timing or {}
            requested, final = timing.get("requested") or {}, timing.get("final") or {}
            parent = record.request
            yield (parent.request_ref, parent.request_type_label, parent.hospital_name or "",
                   parent.celiac_area_name or "", parent.number_of_meals if parent.is_celiac else None,
                   parent.box_size_label if parent.is_celiac else "", requested.get("label", "Not recorded"),
                   final.get("label", "Not confirmed"), record.status_label, len(record.visible_lines),
                   ", ".join(dict.fromkeys(line.operations_entry.order.external_po_number for line in record.visible_lines if line.operations_entry)),
                   ", ".join(dict.fromkeys(booking.booking_ref for booking in record.bookings)),
                   ", ".join(transfer.transfer_ref for transfer in record.transfers))
        offset += len(identities)


def schedule_asn_export_rows(*,state,user):
    """One scoped ASN parent row; no hidden area quantities or references."""
    from SIERRA_HEALTHCARE.app.modules.asn_booking.services import payload
    stmt=delivery_schedule_statement(state=state,user=user).subquery('asn_schedule_export')
    offset=0
    while True:
        ids=list(db.session.scalars(select(stmt.c.identity).where(stmt.c.kind=='asn').order_by(stmt.c.created_at.desc(),stmt.c.identity.desc()).limit(100).offset(offset)))
        if not ids:break
        for identity in ids:
            row=payload(user,db.session.get(ASNBooking,identity))
            yield (row['asn_number'],row['status'],row['delivery_date'] or 'Not Scheduled',row['item_count'],row['line_count'],', '.join(row['po_references']),row['asn_qty'],row['booked'],row['allocated'],sum(x['remaining'] for x in row['lines']))
        offset+=len(ids)
