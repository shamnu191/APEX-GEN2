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


SCHEDULE_TABS = (
    ('pending', 'Pending Delivery'),
    ('delivered', 'Delivered / Partial'),
    ('returned', 'Returned / Partial'),
    ('closed', 'Cancelled / Not Delivered / Review'),
)
SCHEDULE_STATUS_LABELS = {
    'PENDING_DELIVERY': 'Pending Delivery', 'DELIVERED': 'Delivered',
    'PARTIALLY_DELIVERED': 'Partially Delivered', 'RETURNED': 'Returned',
    'PARTIALLY_RETURNED': 'Partially Returned', 'CANCELLED': 'Cancelled',
    'NOT_DELIVERED': 'Not Delivered', 'REVIEW': 'Review', 'REJECTED': 'Rejected',
    'FULFILLMENT_REVIEW': 'Review',
}
_TAB_CODES = {
    'pending': ('PENDING_DELIVERY',),
    'delivered': ('DELIVERED', 'PARTIALLY_DELIVERED'),
    'returned': ('RETURNED', 'PARTIALLY_RETURNED'),
}


def normalized_schedule_status(value):
    value = str(value or '').strip().upper().replace(' ', '_')
    aliases = {'ACTION_REQUIRED': 'PENDING_DELIVERY', 'PENDING': 'PENDING_DELIVERY',
        'AWAITING_DELIVERY': 'PENDING_DELIVERY', 'APPROVED': 'PENDING_DELIVERY',
        'COMPLETED': 'DELIVERED', 'FULFILLMENT_REVIEW': 'REVIEW',
        'REJECTED_BY_WAREHOUSE': 'REJECTED'}
    return aliases.get(value, value)


def schedule_status_tab(code):
    code = normalized_schedule_status(code)
    for key, codes in _TAB_CODES.items():
        if code in codes:
            return key
    return 'closed'


def normalize_schedule_tab(state=None):
    state = state or {}
    explicit = str(state.get('tab') or '').strip().lower()
    if explicit in dict(SCHEDULE_TABS):
        return explicit
    for key in ('status', 'cf_status'):
        code = normalized_schedule_status(state.get(key))
        if code and code != 'ALL':
            return schedule_status_tab(code)
    return 'pending'


def _tab_expression(code):
    return case(*[(code.in_(codes), key) for key, codes in _TAB_CODES.items()], else_='closed')


def _status_label(code):
    return SCHEDULE_STATUS_LABELS.get(code, delivery_status_presentation(code)['label'])


def private_transfer_conditions():
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment
    mapped = exists(select(DeliveryShipment.id).where(
        DeliveryShipment.delivery_request_id == DeliveryRequest.id,
        DeliveryShipment.transfer_out_id == TransferOut.id)).correlate(DeliveryRequest, TransferOut)
    return (or_(TransferOut.delivery_request_id == DeliveryRequest.id, mapped), TransferOut.status == 'Confirmed')


def private_effective_status_expression():
    """Compatibility alias for the shared read-only request lifecycle."""
    return lifecycle_status_expression()


def _private_schedule_statement(*, state, user, effective_status=None):
    from sqlalchemy.orm import aliased
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    historical = aliased(DeliveryRequestOffer, name='schedule_private_offer')
    booked_history = exists(select(AuditEvent.id).where(
        AuditEvent.entity_type == 'delivery_request', AuditEvent.entity_id == DeliveryRequest.id,
        AuditEvent.action.in_(('delivery_request_delivery_cancelled', 'delivery_request_delivery_expired'))))
    historical_delivery = exists(select(1).select_from(TransferOut).where(*private_transfer_conditions()))
    finalized = and_(historical.confirmed_delivery_from.is_not(None),
        or_(historical.status.in_(('ACCEPTED', 'CONVERTED_TO_BOOKING')),
            and_(historical.requires_delivery_confirmation.is_(True),
                 historical.status.in_(('CANCELLED', 'EXPIRED', 'REJECTED')),
                 or_(historical.delivery_confirmed_at.is_not(None), booked_history,
                     DeliveryRequest.status.in_(('REVIEW', 'NOT_DELIVERED'))))))
    offer_id = (select(historical.id).where(historical.delivery_request_id == DeliveryRequest.id,
        finalized)
        .order_by(historical.workflow_cycle.desc(), historical.id.desc()).limit(1)
        .correlate(DeliveryRequest).scalar_subquery())
    stmt = (select(DeliveryRequest.id.label('identity'), DeliveryRequest.created_at.label('created_at'))
        .outerjoin(DeliveryRequestOffer, DeliveryRequestOffer.id == offer_id)
        .where(DeliveryRequest.request_type == 'PRIVATE', _request_access_predicate(user),
               or_(DeliveryRequestOffer.id.is_not(None), historical_delivery)))
    # Private/Cash has no Sales PO/line; a PO-only filter must not manufacture one.
    if any(str(state.get(key) or "").strip() for key in (
        "filter_po_number", "filter_line_number", "filter_area", "cf_po_number", "cf_line_number",
        "cf_operations_id", "cf_area")):
        stmt = stmt.where(false())
    for key in ("filter_type", "cf_type"):
        value = str(state.get(key) or "").strip().casefold()
        if value and value not in "private / cash":
            stmt = stmt.where(false())
    if state.get("q"):
        ids = operations_delivery_request_statement(user=user, q=state["q"]).with_only_columns(DeliveryRequest.id).order_by(None)
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_search_query
        invoices=source_invoice_search_query(user,'%'+state['q']+'%')
        stmt = stmt.where(or_(DeliveryRequest.id.in_(ids), DeliveryRequest.id.in_(select(invoices.c.request_id)),
            exists(select(1).select_from(TransferOut).where(*private_transfer_conditions(),
                TransferOut.transfer_ref.ilike('%' + state['q'] + '%')))))
    if state.get('cf_invoice_number'):
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_search_query
        invoices=source_invoice_search_query(user,'%'+state['cf_invoice_number']+'%')
        stmt=stmt.where(DeliveryRequest.id.in_(select(invoices.c.request_id)))
    for key in ("filter_item", "cf_item", "cf_product_name", "cf_item_code", "cf_nupco_code"):
        value = str(state.get(key) or "").strip()
        if value:
            pattern = "%" + value + "%"
            stmt = stmt.where(DeliveryRequest.lines.any(DeliveryRequestLine.item.has(or_(
                Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))))))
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
    if state.get("cf_allocation_status"):
        allocation_status = str(state["cf_allocation_status"]).upper()
        if allocation_status == 'CONSUMED':
            stmt = stmt.where(exists(select(1).select_from(TransferOut).where(*private_transfer_conditions())))
        elif allocation_status == 'ACTIVE':
            stmt = stmt.where(DeliveryRequest.status == 'ACCEPTED', DeliveryRequestOffer.requires_delivery_confirmation.is_(True))
        elif allocation_status == 'RELEASED':
            stmt = stmt.where(DeliveryRequest.status.in_(('CANCELLED', 'REVIEW', 'NOT_DELIVERED')),
                              DeliveryRequestOffer.requires_delivery_confirmation.is_(True))
        else:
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


def _schedule_line_state(state):
    # The status and tab describe the canonical schedule. All remaining
    # search criteria must match the same booking in each workbook sheet.
    return {**state, 'status': '', 'cf_status': '', '_schedule_history': True}


def _filtered_export_state(state):
    values = _schedule_line_state(state)
    return values if any(value and key not in ('_schedule_history', 'tab', 'queue_order', 'home')
                         for key, value in values.items()) else None


def _schedule_candidates(*, state, user):
    """One scoped existing schedule identity; no active-only booking condition.

    All old booking cycles remain eligible search evidence. Current lifecycle
    classification happens after the canonical parent has been qualified.
    """
    parent_state = _schedule_line_state(state)
    base = (booking_list_statement(state=parent_state, user=user, include_asn_management=True)
        .order_by(None).with_only_columns(OperationsBooking.id.label('booking_id'),
            OperationsBooking.booking_header_id.label('header_id'),
            booking_request_id_expression().label('request_id'),
            OperationsBooking.created_at.label('created_at')))
    selected = state.get('_schedule_identity')
    if selected:
        kind, identity = selected
        source_identity = (OperationsBooking.booking_header_id if kind == 'asn' else
            booking_request_id_expression() if kind == 'drq' else OperationsBooking.id)
        base = base.where(source_identity == identity)
    source = base.cte('schedule_candidate_booking_keys').prefix_with('MATERIALIZED')
    asn_ids = select(ASNBooking.id)
    visible_requests = select(DeliveryRequest.id).where(_request_access_predicate(user),
        DeliveryRequest.request_type != 'PRIVATE')
    grouped = (select(literal('drq').label('kind'), source.c.request_id.label('identity'),
        func.min(source.c.created_at).label('created_at'))
        .where(source.c.request_id.is_not(None), source.c.request_id.in_(visible_requests),
            or_(source.c.header_id.is_(None), ~source.c.header_id.in_(asn_ids)))
        .group_by(source.c.request_id))
    standalone = (select(literal('booking').label('kind'), source.c.booking_id.label('identity'),
        source.c.created_at).where(source.c.request_id.is_(None),
            or_(source.c.header_id.is_(None), ~source.c.header_id.in_(asn_ids))))
    asns = (select(literal('asn').label('kind'), source.c.header_id.label('identity'),
        func.min(source.c.created_at).label('created_at'))
        .where(source.c.header_id.in_(asn_ids)).group_by(source.c.header_id))
    private = _private_schedule_statement(state=parent_state, user=user)
    if selected:
        private = private.where(DeliveryRequest.id == selected[1] if selected[0] == 'drq' else false())
    private = private.subquery()
    private_rows = select(literal('drq').label('kind'), private.c.identity, private.c.created_at)
    # Reuse each qualified parent set once. The kind remains a literal in the
    # outer UNION, so lifecycle joins can still prune unrelated source paths.
    # This avoids repeating the same permission/history query for every metric.
    branches = []
    for kind, statement, name in (('drq', grouped, 'request'),
            ('booking', standalone, 'standalone'), ('drq', private_rows, 'private'),
            ('asn', asns, 'asn')):
        columns = statement.selected_columns
        branch = statement.with_only_columns(columns.identity, columns.created_at).cte(
            'schedule_qualified_' + name).prefix_with('MATERIALIZED')
        branches.append(select(literal(kind).label('kind'), branch.c.identity, branch.c.created_at))
    union = union_all(*branches).subquery()
    result = select(union.c.kind, union.c.identity, union.c.created_at)
    if selected:
        result = result.where(union.c.kind == selected[0], union.c.identity == selected[1])
    from flask import has_request_context, request
    if has_request_context() and request.args.get('action_required') == 'bookings.delivery':
        from apex_runtime.action_registry import destination
        result = destination(result.where(union.c.kind == 'booking'), 'booking', union.c.identity, user)
    return result


def _schedule_projection(*, state, user):
    from .schedule_lifecycle_projection import schedule_evidence
    candidates = _schedule_candidates(state=state, user=user).cte('schedule_lifecycle_candidates').prefix_with('NOT MATERIALIZED')
    evidence = schedule_evidence(candidates, include_quantities=False)
    if not hasattr(evidence, 'c'):
        evidence = evidence.cte()
    return (select(candidates.c.kind, candidates.c.identity, candidates.c.created_at,
        evidence.c.status_code, _tab_expression(evidence.c.status_code).label('tab'))
        .join(evidence, and_(evidence.c.kind == candidates.c.kind,
                            evidence.c.identity == candidates.c.identity)))


def _filter_schedule_projection(stmt, state, *, include_tab=True, include_status=True):
    columns = stmt.selected_columns
    if include_tab and not state.get('_schedule_all'):
        # ALL is retained for authorized internal source lookup and historical
        # bookmarks. Normal entry explicitly supplies one of the four tabs.
        all_statuses = any(normalized_schedule_status(state.get(k)) == 'ALL' for k in ('status', 'cf_status'))
        if state.get('tab') in dict(SCHEDULE_TABS) or not all_statuses:
            stmt = stmt.where(columns.tab == normalize_schedule_tab(state))
    if include_status:
        for key in ('status', 'cf_status'):
            code = normalized_schedule_status(state.get(key))
            if code and code != 'ALL':
                stmt = stmt.where(columns.status_code == code)
    return stmt


def delivery_schedule_statement(*, state=None, user, request_status_rows=None, booking_status_rows=None, asn_status_rows=None):
    """Authoritative status filtering occurs in SQL before count/pagination."""
    state = dict(state or {})
    return _filter_schedule_projection(_schedule_projection(state=state, user=user), state)


def schedule_tab_counts(*, state=None, user):
    state = {**(state or {}), 'status': '', 'cf_status': '', '_schedule_all': True}
    source = _schedule_projection(state=state, user=user).subquery()
    counts = dict(db.session.execute(select(source.c.tab, func.count())
        .group_by(source.c.tab)).all())
    return {key: int(counts.get(key, 0)) for key, _ in SCHEDULE_TABS}


def schedule_facet_projection(*, state, user):
    """Shared all-status graph for existing server-side field facets."""
    all_state = {**state, 'status': '', 'cf_status': '', 'cf_allocation_status': '', '_schedule_all': True}
    return _schedule_projection(state=all_state, user=user).cte('schedule_facet_candidates').prefix_with('MATERIALIZED')


def schedule_facet_statement(candidates, *, state, user):
    stmt = select(candidates)
    value = str(state.get('cf_allocation_status') or '').strip()
    if value:
        matching = _schedule_candidates(state={**state, 'status': '', 'cf_status': ''}, user=user).subquery()
        stmt = stmt.where(exists(select(1).select_from(matching).where(
            matching.c.kind == candidates.c.kind, matching.c.identity == candidates.c.identity)))
    return _filter_schedule_projection(stmt, state)


def schedule_facet_status_rows(*, state, user, include_asn=False):
    # Compatibility for any cached caller. The field-facet implementation now
    # reuses the complete parent status projection directly.
    candidates = schedule_facet_projection(state=state, user=user)
    requests = select(candidates.c.identity.label('id'), candidates.c.status_code.label('code')).where(candidates.c.kind == 'drq').cte()
    bookings = select(candidates.c.identity.label('id'), candidates.c.status_code.label('code')).where(candidates.c.kind == 'booking').cte()
    if include_asn:
        asns = select(candidates.c.identity.label('id'), candidates.c.status_code.label('status')).where(candidates.c.kind == 'asn').cte()
        return candidates, requests, bookings, asns
    return candidates, requests, bookings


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
    invoice_info: dict | None = None
    status_code: str = ""
    tab: str = ""

    @property
    def invoice_number(self):
        return (self.invoice_info or {}).get('invoice_number','Pending Invoicing')


def load_schedule_records(identities, *, user, export_state=None):
    identities = list(identities)
    request_ids = [int(row.identity) for row in identities if row.kind == "drq"]
    booking_ids = [int(row.identity) for row in identities if row.kind == "booking"]
    asn_ids = [int(row.identity) for row in identities if row.kind == "asn"]
    from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
    requests = {}
    if request_ids:
        requests = {row.id: row for row in db.session.scalars(
            operations_delivery_request_statement(user=user).where(DeliveryRequest.id.in_(request_ids)))}
    child_stmt = booking_list_statement(user=user, state=export_state, include_asn_management=True).order_by(OperationsBooking.id).where(or_(
        OperationsBooking.id.in_(booking_ids), booking_request_id_expression().in_(request_ids), OperationsBooking.booking_header_id.in_(asn_ids)))
    children = list(db.session.scalars(child_stmt)) if request_ids or booking_ids or asn_ids else []
    grouped, by_id = defaultdict(list), {}
    for child in children:
        by_id[int(child.id)] = child
        parent = source_request(child)
        if parent is not None and int(child.source_workflow_cycle) == int(parent.workflow_cycle):
            grouped[int(parent.id)].append(child)
    private_ids = [key for key, row in requests.items() if row.is_private]
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries,reference_summary
    invoice_summaries=invoice_reference_summaries(user,booking_ids=[row.id for row in children],
        request_ids=private_ids if export_state else request_ids)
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
        code = normalized_schedule_status(getattr(identity, 'status_code', ''))
        label = _status_label(code) if code else ''
        tab = schedule_status_tab(code)
        if identity.kind == 'asn':
            asn=db.session.get(ASNBooking,int(identity.identity))
            bs=tuple(b for b in children if b.booking_header_id==asn.id)
            if not bs:continue
            when=format_business_date(bs[0].delivery_date) if bs[0].delivery_date else 'Not Scheduled'
            records.append(DeliveryScheduleRecord(f'asn:{asn.id}',asn.asn_number,when,
                f'{len(bs)} authorized lines',label or _status_label(normalized_schedule_status(asn.status)),identity.created_at,bookings=bs,
                invoice_info=invoice_summaries['headers'].get(asn.id,reference_summary([])),status_code=code,tab=tab))
            continue
        if identity.kind == "booking":
            booking = by_id.get(int(identity.identity))
            if booking is None:
                continue
            item = booking.item or booking.operations_entry.item
            records.append(DeliveryScheduleRecord(str(booking.id), booking.booking_ref,
                item.item_name if item else "Item unavailable", f"{int(booking.booked_qty):,}",
                label or booking_lifecycle(booking)["label"], identity.created_at, bookings=(booking,),
                invoice_info=invoice_summaries['bookings'].get(booking.id,reference_summary([])),status_code=code,tab=tab))
            continue
        parent = requests.get(int(identity.identity))
        if parent is None:
            continue
        lines = visible_operations_request_lines(user, parent)
        bookings = tuple(grouped[parent.id])
        if export_state and not parent.is_private:
            line_ids = {b.source_delivery_request_line_id for b in bookings if b.source_delivery_request_line_id}
            entries = {b.operations_entry_id for b in bookings if not b.source_delivery_request_line_id}
            lines = [line for line in lines if line.id in line_ids or line.operations_entry_id in entries]
        actual_transfers = tuple(transfers[parent.id])
        status = label or delivery_lifecycle(parent)["label"]
        summary = parent.hospital_name or parent.request_type_label
        records.append(DeliveryScheduleRecord(f"drq:{parent.id}", parent.request_ref, summary,
            f"{len(lines)} Item{'s' if len(lines) != 1 else ''}", status, identity.created_at,
            request=parent, bookings=bookings, visible_lines=lines,
            timing=delivery_timing_payload(parent), transfers=actual_transfers,
            invoice_info=invoice_summaries['requests'].get(parent.id,reference_summary([])),status_code=code,tab=tab))
    return records


def _page_children(identities, *, user, include_details=False):
    request_ids = [int(row.identity) for row in identities if row.kind == 'drq']
    booking_ids = [int(row.identity) for row in identities if row.kind == 'booking']
    asn_ids = [int(row.identity) for row in identities if row.kind == 'asn']
    return booking_list_statement(user=user, include_asn_management=True,
        include_details=include_details).order_by(None).where(or_(
            OperationsBooking.id.in_(booking_ids), booking_request_id_expression().in_(request_ids),
            OperationsBooking.booking_header_id.in_(asn_ids)))


def load_schedule_cards(identities, *, user):
    """Parent cards only; batch allocation, children and history stay unopened."""
    identities = list(identities)
    if not identities:
        return []
    from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
    from SIERRA_HEALTHCARE.app.core.side_cards import configuration, definition
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.listing import request_card_rows
    fields = set(configuration(user, definition(user, 'operations.booked_qty'))['fields'])
    request_ids = [int(row.identity) for row in identities if row.kind == 'drq']
    booking_ids = [int(row.identity) for row in identities if row.kind == 'booking']
    asn_ids = [int(row.identity) for row in identities if row.kind == 'asn']
    requests = {}
    if request_ids:
        parents = db.session.scalars(operations_delivery_request_statement(user=user, include_details=False)
            .where(DeliveryRequest.id.in_(request_ids)))
        requests = {row.id: row for row in request_card_rows(user, parents)}
    children = _page_children(identities, user=user).with_only_columns(
        OperationsBooking.id.label('id'), OperationsBooking.booking_header_id.label('header_id'),
        OperationsBooking.booking_ref, OperationsBooking.delivery_date, OperationsBooking.booked_qty,
        Item.item_name).subquery('schedule_page_card_lines')
    asns = dict(db.session.execute(select(ASNBooking.id, ASNBooking.asn_number)
        .where(ASNBooking.id.in_(asn_ids))).all()) if asn_ids else {}
    asn_totals = {row.header_id: row for row in db.session.execute(select(children.c.header_id,
        func.count().label('line_count')).where(children.c.header_id.in_(asn_ids))
        .group_by(children.c.header_id))} if asn_ids else {}
    first_dates = dict(db.session.execute(select(children.c.header_id, children.c.delivery_date)
        .where(children.c.header_id.in_(asn_ids)).distinct(children.c.header_id)
        .order_by(children.c.header_id, children.c.id)).all()) if asn_ids else {}
    standalone = {row.id: row for row in db.session.execute(select(children)
        .where(children.c.id.in_(booking_ids)))} if booking_ids else {}
    invoices = {'requests': {}, 'headers': {}, 'bookings': {}}
    if 'invoice_number' in fields:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries
        invoices = invoice_reference_summaries(user, booking_ids=booking_ids,
            request_ids=request_ids, header_ids=asn_ids)
    records = []
    for identity in identities:
        code = normalized_schedule_status(identity.status_code)
        common = dict(status_code=code, tab=schedule_status_tab(code))
        if identity.kind == 'asn':
            total = asn_totals.get(identity.identity)
            if total is None:
                continue
            when = first_dates.get(identity.identity)
            records.append(DeliveryScheduleRecord(f'asn:{identity.identity}', asns[identity.identity],
                format_business_date(when) if when else 'Not Scheduled',
                f'{total.line_count} authorized lines', _status_label(code), identity.created_at,
                invoice_info=invoices['headers'].get(identity.identity), **common))
        elif identity.kind == 'booking':
            booking = standalone.get(identity.identity)
            if booking is not None:
                records.append(DeliveryScheduleRecord(str(booking.id), booking.booking_ref,
                    booking.item_name or 'Item unavailable', f'{int(booking.booked_qty):,}',
                    _status_label(code), identity.created_at,
                    invoice_info=invoices['bookings'].get(booking.id), **common))
        else:
            parent = requests.get(identity.identity)
            if parent is not None:
                records.append(DeliveryScheduleRecord(f'drq:{parent.id}', parent.request_ref,
                    parent.hospital_name or parent.request_type_label,
                    f"{parent.product_count} Item{'s' if parent.product_count != 1 else ''}",
                    _status_label(code), identity.created_at,
                    invoice_info=invoices['requests'].get(parent.id), **common))
    return records


def schedule_register_page(identities, *, user, page=1, per_page=100):
    """Bounded child register for the requested parent page, opened on demand."""
    identities = list(identities)
    stmt = _page_children(identities, user=user)
    total = int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    size = min(100, max(1, int(per_page)))
    page = min(max(1, int(page)), max(1, ceil(total / size)))
    rows = list(db.session.scalars(_page_children(identities, user=user, include_details=True)
        .order_by(OperationsBooking.id).limit(size).offset((page - 1) * size)))
    codes = {(row.kind, int(row.identity)): row.status_code for row in identities}
    for row in rows:
        parent = source_request(row)
        key = ('asn', row.booking_header_id) if ('asn', row.booking_header_id) in codes else (
            ('drq', parent.id) if parent else ('booking', row.id))
        row.report_schedule_status_code = codes.get(key, row.status)
        row.report_schedule_status_label = _status_label(row.report_schedule_status_code)
    return Page(rows, page, size, total)


def _selected_identity(selected_key):
    value = str(selected_key or '')
    kind, identity = value.split(':', 1) if value.startswith(('drq:', 'asn:')) else ('booking', value)
    if not identity.isdigit() or not 0 < int(identity) <= 9223372036854775807:
        return None
    return kind, int(identity)


def schedule_record_tab(selected_key, *, user):
    selected = _selected_identity(selected_key)
    if not selected:
        return None
    # Authorize and scope the exact existing source before exposing its status.
    source = delivery_schedule_statement(state={'_schedule_all': True, '_schedule_identity': selected}, user=user).subquery()
    return db.session.scalar(select(source.c.tab).where(source.c.kind == selected[0], source.c.identity == selected[1]))


selected_record_tab = schedule_record_tab


def schedule_page_with_counts(*, state, user, page=1, per_page=10, selected_key=None, identities_only=False):
    """Evaluate lifecycle once for accurate tabs, count and the requested page."""
    from types import SimpleNamespace
    source = _schedule_projection(state=state, user=user).cte('schedule_page_candidates').prefix_with('MATERIALIZED')
    filtered = _filter_schedule_projection(select(source), state).cte('schedule_page_matches').prefix_with('MATERIALIZED')
    per_page = min(100, max(1, int(per_page)))
    requested = max(1, int(page or 1))
    ordering = (filtered.c.created_at.asc(), filtered.c.kind, filtered.c.identity.asc()) if state.get('queue_order') == 'oldest' else (
        filtered.c.created_at.desc(), filtered.c.kind, filtered.c.identity.desc())
    ranked = select(filtered, func.row_number().over(order_by=ordering).label('position')).cte('schedule_page_ranked')
    total = select(func.count()).select_from(filtered).scalar_subquery()
    counts = select(*[func.count().filter(source.c.tab == key).label('count_'+key) for key, _ in SCHEDULE_TABS],
        total.label('total')).select_from(source).cte('schedule_page_counts')
    target_page = case((((requested-1)*per_page >= counts.c.total) & (literal(requested) > 1), 1), else_=requested)
    selected = _selected_identity(selected_key)
    if selected:
        position = (select(ranked.c.position).where(ranked.c.kind == selected[0], ranked.c.identity == selected[1]).scalar_subquery())
        target_page = case((position.is_not(None), func.floor((position-1) / per_page)+1), else_=target_page)
    window = select(counts, cast(target_page, BigInteger).label('page')).cte('schedule_page_window')
    statement = (select(window, ranked).select_from(window).outerjoin(ranked,
        and_(ranked.c.position > (window.c.page-1)*per_page, ranked.c.position <= window.c.page*per_page))
        .order_by(ranked.c.position))
    # PostgreSQL can spend longer compiling the many lifecycle branches than
    # executing them. Keep this setting local to this read transaction.
    from sqlalchemy import text
    db.session.execute(text('SET LOCAL jit = off'))
    rows = list(db.session.execute(statement).mappings())
    summary = rows[0]
    tab_counts = {key: int(summary['count_'+key]) for key, _ in SCHEDULE_TABS}
    identities = [SimpleNamespace(**{key: row[key] for key in ('kind','identity','created_at','status_code','tab')})
        for row in rows if row['identity'] is not None]
    items = identities if identities_only else load_schedule_cards(identities, user=user)
    return Page(items, int(summary['page']), per_page, int(summary['total'])), tab_counts


def schedule_page(*, state, user, page=1, per_page=10, selected_key=None, total=None, identities_only=False):
    stmt = delivery_schedule_statement(state=state, user=user)
    source = stmt.subquery('schedule_page_source')
    if total is None:
        total = int(db.session.scalar(select(func.count()).select_from(source)))
    per_page = min(1000, max(1, int(per_page)))
    pages = max(1, ceil(total / per_page))
    page = max(1, int(page or 1))
    if page > pages:
        page = 1
    ordering = (source.c.created_at.asc(), source.c.kind, source.c.identity.asc()) if state.get('queue_order') == 'oldest' else (
        source.c.created_at.desc(), source.c.kind, source.c.identity.desc())
    selected = _selected_identity(selected_key)
    if selected:
        ranked = select(source.c.kind, source.c.identity,
            func.row_number().over(order_by=ordering).label('position')).subquery()
        position = db.session.scalar(select(ranked.c.position).where(
            ranked.c.kind == selected[0], ranked.c.identity == selected[1]))
        if position:
            page = (int(position) - 1) // per_page + 1
    identities = list(db.session.execute(select(source).order_by(*ordering)
        .limit(per_page).offset((page - 1) * per_page)))
    return Page(identities if identities_only else load_schedule_cards(identities, user=user), page, per_page, total)


def schedule_booking_export_statement(*, state, user):
    """Keep detailed existing export rows within the selected canonical tab."""
    schedules = delivery_schedule_statement(state=state, user=user).cte(
        'selected_export_schedules').prefix_with('MATERIALIZED')
    requests = select(schedules.c.identity).where(schedules.c.kind == 'drq')
    headers = select(schedules.c.identity).where(schedules.c.kind == 'asn')
    bookings = select(schedules.c.identity).where(schedules.c.kind == 'booking')
    return booking_list_statement(state=_filtered_export_state(state), user=user,
        include_asn_management=True).where(or_(
        OperationsBooking.id.in_(bookings), OperationsBooking.booking_header_id.in_(headers),
        booking_request_id_expression().in_(requests)))


def request_schedule_record(request_id, *, user):
    stmt = delivery_schedule_statement(state={'_schedule_all': True,
        '_schedule_identity': ('drq', int(request_id))}, user=user)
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
        from .schedule_lifecycle_projection import evidence_by_keys
        history = evidence_by_keys([('drq', int(row.identity)) for row in identities], user=user)
        for record in load_schedule_records(identities, user=user, export_state=_filtered_export_state(state)):
            timing = record.timing or {}
            requested, final = timing.get("requested") or {}, timing.get("final") or {}
            parent = record.request
            yield (parent.request_ref, parent.request_type_label, parent.hospital_name or "",
                   parent.celiac_area_name or "", parent.number_of_breads if parent.is_celiac else None,
                   parent.number_of_meals if parent.is_celiac else None,
                   parent.box_size_label if parent.is_celiac else "", requested.get("label", "Not recorded"),
                   final.get("label", "Not confirmed"), record.status_label, len(record.visible_lines),
                   ", ".join(dict.fromkeys(line.operations_entry.order.external_po_number for line in record.visible_lines if line.operations_entry)),
                   ", ".join(dict.fromkeys(booking.booking_ref for booking in record.bookings)),
                   ", ".join(row["reference"] for row in history.get(("drq", parent.id), {}).get("transfers", [])),
                   record.invoice_info['invoice_numbers'])
        offset += len(identities)


def schedule_asn_export_rows(*,state,user):
    """One scoped ASN parent row; no hidden area quantities or references."""
    from SIERRA_HEALTHCARE.app.modules.asn_booking.services import payloads
    stmt=delivery_schedule_statement(state=state,user=user).subquery('asn_schedule_export')
    offset=0
    while True:
        rows=list(db.session.execute(select(stmt.c.identity,stmt.c.status_code).where(stmt.c.kind=='asn').order_by(stmt.c.created_at.desc(),stmt.c.identity.desc()).limit(100).offset(offset)))
        ids=[row.identity for row in rows]
        codes={row.identity:row.status_code for row in rows}
        if not ids:break
        headers={row.id:row for row in db.session.scalars(select(ASNBooking).where(ASNBooking.id.in_(ids)))}
        child_ids = None
        line_state = _filtered_export_state(state)
        if line_state:
            child_ids = (booking_list_statement(state=line_state, user=user,
                include_asn_management=True, include_details=False)
                .where(OperationsBooking.booking_header_id.in_(ids))
                .order_by(None).with_only_columns(OperationsBooking.id).correlate(None))
        for row in payloads(user,[headers[identity] for identity in ids],schedule_export=True,booking_ids=child_ids):
            if not row['lines']:
                continue
            yield (row['asn_number'],_status_label(codes[int(row['id'])]),row['delivery_date'] or 'Not Scheduled',row['item_count'],row['line_count'],', '.join(row['po_references']),row['asn_qty'],row['booked'],row['allocated'],sum(x['remaining'] for x in row['lines']),row['invoice_numbers'])
        offset+=len(ids)
