"""Bounded read-only Request Report pages, details and export iteration.

These functions accept the caller's read-only repeatable-read Session. They do
not flush, commit, amend source records, expire holds or post inventory activity.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from math import ceil

from flask import has_request_context, url_for
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.core.models import AuditEvent, SalesProfile, User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import (
    DeliveryArrangement, DeliveryCoverage, DeliveryCoverageAdjustment, DeliveryPhysical, DeliveryShipment,
)
from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote, DeliveryNoteLine
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine,
)
from .queries import report_graph, filtered_statement, ordered_statement, STATUS_ALIASES


def _number(value):
    if value is None:
        return None
    value = Decimal(value)
    return int(value) if value == value.to_integral_value() else float(value)


def _identity(value):
    if isinstance(value, bool):
        raise ValueError('A permanent record ID is required.')
    try:
        result = int(value)
    except (ValueError, TypeError):
        raise ValueError('A permanent record ID is required.') from None
    if not 0 < result <= 9223372036854775807:
        raise ValueError('A valid permanent record ID is required.')
    return result


def _date(value):
    if isinstance(value, datetime):
        value = to_business_tz(value)
    return value.strftime('%d-%m-%Y') if value else '—'


def _datetime(value):
    value = to_business_tz(value) if value else None
    return value.strftime('%d-%m-%Y, %I:%M %p') if value else 'Not Recorded'


def _iso(value):
    return value.isoformat() if value else None


def _status(code):
    from SIERRA_HEALTHCARE.app.modules.operations.schedule_lifecycle_projection import status_label
    for display, codes in STATUS_ALIASES.items():
        if code in codes:
            return display.replace('_', ' ').title()
    return status_label(code) if code else 'Not Recorded'


def _url(endpoint, **values):
    return url_for(endpoint, **values) if has_request_context() else None


def _rights(user):
    return {key: bool(module_permissions(user, module).view) for key, module in (
        ('invoice', 'invoices'), ('transfer', 'transfer_out'), ('asn', 'operations_asn'),
        ('request', 'operations_delivery_request'), ('schedule', 'operations_booked_qty'),
        ('note', 'delivery_notes'))}


def _users(session, ids):
    ids = {int(value) for value in ids if value is not None}
    if not ids:
        return {}
    return {int(row.id): row.name for row in session.execute(select(User.id,
        func.coalesce(func.nullif(SalesProfile.display_name, ''), User.username).label('name'))
        .outerjoin(SalesProfile, SalesProfile.user_id == User.id).where(User.id.in_(ids)))}


def _source_url(row, rights):
    kind, identity = row['source_kind'], row['source_id']
    if kind in ('drq', 'celiac_intake', 'drq_header') and rights['request']:
        return _url('delivery_requests.operations_request_details', request_id=identity)
    if kind == 'asn' and rights['asn']:
        return _url('asn_booking.detail', asn_id=identity)
    if kind.startswith('direct_') and rights['transfer']:
        return _url('transfer_out.list_transfers', open_transfer=identity)
    return None


def _summary(session, statement):
    scope = statement.order_by(None).subquery('rr_filtered_summary')
    def count(condition=None):
        return func.count(func.distinct(case((condition, scope.c.request_key), else_=None)
            if condition is not None else scope.c.request_key))
    record = session.execute(select(
        count().label('total_requests'), func.count().label('total_lines'),
        func.count(case((scope.c.source_kind != 'drq_header', 1), else_=None)).label('recorded_item_lines'),
        count(scope.c.source_kind == 'drq_header').label('requests_without_recorded_lines'),
        count(scope.c.repeat_count > 1).label('repeated_requests'),
        *[count(scope.c.status_code == code).label(key) for key, code in (
            ('pending_delivery', 'PENDING_DELIVERY'), ('delivered', 'DELIVERED'),
            ('partially_delivered', 'PARTIALLY_DELIVERED'), ('review', 'REVIEW'),
            ('not_delivered', 'NOT_DELIVERED'), ('cancelled', 'CANCELLED'))])).mappings().one()
    return {key: int(value or 0) for key, value in record.items()}


def _quantities(session, graph, records):
    """Use the schedule's workflow-cycle convention at original line level."""
    keys = [row['row_key'] for row in records]
    members = graph['members']
    cycles = (select(members, func.max(members.c.workflow_cycle).over(
        partition_by=members.c.request_key).label('latest_cycle')).subquery())
    bookings = list(session.execute(select(cycles).where(cycles.c.row_key.in_(keys))).mappings())
    result = {key: {'booked_qty': 0, 'approved_covered_qty': 0, 'delivered_covered_qty': 0,
        'booking_ids': set(), 'owner_ids': set(), 'offer_line_ids': set()} for key in keys}
    for line in bookings:
        target = result[line['row_key']]
        delivered = int(line['delivered_coverage_qty'] or 0)
        if not delivered and line['status'] in ('DELIVERED', 'RETURNED'):
            delivered = int(line['booked_qty'])
        target['booked_qty'] += int(line['booked_qty']) if line['workflow_cycle'] == line['latest_cycle'] else delivered
        target['delivered_covered_qty'] += delivered
        target['booking_ids'].add(int(line['booking_id']))
        target['owner_ids'].add(int(line['owner_id']))
        target['approved_covered_qty'] = target['booked_qty']
    drq_rows = {int(row['source_line_id']): row for row in records if row['source_kind'] == 'drq'}
    if drq_rows:
        offers = list(session.execute(select(DeliveryRequestOfferLine.id,
            DeliveryRequestOfferLine.delivery_request_line_id,
            DeliveryRequestOfferLine.original_qty_consumed, DeliveryRequestOfferLine.delivered_coverage_qty,
            DeliveryRequestOfferLine.fulfillment_owner_line_id, DeliveryRequestOfferLine.disposition,
            DeliveryRequestOffer.workflow_cycle, DeliveryRequestOffer.status.label('offer_status'),
            DeliveryRequestOffer.confirmed_delivery_to, DeliveryRequestOffer.requires_delivery_confirmation,
            DeliveryRequest.status.label('request_status'), DeliveryRequest.workflow_cycle.label('current_cycle'),
            DeliveryRequest.request_type)
            .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
            .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
            .where(DeliveryRequestOfferLine.delivery_request_line_id.in_(drq_rows))).mappings())
        latest = {}
        for line in offers:
            identity = int(line['delivery_request_line_id'])
            if line['confirmed_delivery_to'] is not None and line['disposition'] == 'STOCK_PROPOSED':
                latest[identity] = max(latest.get(identity, 0), line['workflow_cycle'])
        for line in offers:
            target = result[drq_rows[int(line['delivery_request_line_id'])]['row_key']]
            target['offer_line_ids'].add(int(line['id']))
            if line['fulfillment_owner_line_id'] is not None:
                target['offer_line_ids'].add(int(line['fulfillment_owner_line_id']))
            if target['booking_ids'] or line['disposition'] != 'STOCK_PROPOSED':
                continue
            accepted = line['offer_status'] in ('ACCEPTED', 'CONVERTED_TO_BOOKING')
            if accepted and line['workflow_cycle'] == line['current_cycle']:
                target['approved_covered_qty'] += int(line['original_qty_consumed'] or 0)
            if line['request_type'] != 'PRIVATE' or line['confirmed_delivery_to'] is None:
                continue
            delivered = int(line['delivered_coverage_qty'] or 0)
            if not delivered and not line['requires_delivery_confirmation'] and line['request_status'] == 'COMPLETED':
                delivered = int(line['original_qty_consumed'] or 0)
            target['booked_qty'] += int(line['original_qty_consumed'] or 0) if line['workflow_cycle'] == latest.get(int(line['delivery_request_line_id'])) else delivered
            target['delivered_covered_qty'] += delivered
    for row in records:
        if row['source_kind'].startswith('direct_'):
            quantity = _number(row['requested_qty'])
            result[row['row_key']].update(booked_qty=0, approved_covered_qty=quantity,
                delivered_covered_qty=quantity)
    return result


def _current_invoices(session, user, records, quantities, physical):
    """The shared booking and reconciliation ledger owns current references."""
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import (
        source_invoice_rows_subquery, _transfer_invoice_lines,
    )
    result = defaultdict(dict)
    booking_to_rows, request_to_rows = defaultdict(set), defaultdict(set)
    for row in records:
        for identity in quantities[row['row_key']]['booking_ids']:
            booking_to_rows[identity].add(row['row_key'])
        if row['source_kind'] == 'drq':
            request_to_rows[int(row['source_id'])].add(row['row_key'])
    if booking_to_rows or request_to_rows:
        refs = source_invoice_rows_subquery('rr_page_invoice_refs',
            booking_ids=list(booking_to_rows), request_ids=list(request_to_rows), user=user)
        for ref in session.execute(select(refs)).mappings():
            keys = booking_to_rows.get(int(ref['booking_id']), set()) if ref['booking_id'] is not None else request_to_rows.get(int(ref['request_id'] or 0), set())
            for key in keys:
                result[key][int(ref['invoice_id'])] = ref['invoice_number']
    direct_rows = defaultdict(set)
    for row in records:
        if row['source_kind'].startswith('direct_'):
            direct_rows[int(row['source_id'])].add(row['row_key'])
    if direct_rows:
        from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        paths = _transfer_invoice_lines('rr_page_direct_invoice_refs', transfer_ids=list(direct_rows))
        authorized = (select(InvoiceLine.invoice_id).join(Item, Item.id == InvoiceLine.item_id)
            .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
            .where(InvoiceLine.invoice_id.in_(select(InvoiceLine.invoice_id).where(
                InvoiceLine.id.in_(select(paths.c.invoice_line_id)))))
            .group_by(InvoiceLine.invoice_id).having(func.bool_and(func.coalesce(invoice_line_scope_predicate(user), False))))
        refs = (select(paths.c.transfer_out_id, Invoice.id, Invoice.invoice_number)
            .join(InvoiceLine, InvoiceLine.id == paths.c.invoice_line_id)
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .where(Invoice.status == 'ACTIVE', InvoiceLine.effective_qty > 0, Invoice.id.in_(authorized)).distinct())
        for transfer_id, invoice_id, number in session.execute(refs):
            for key in direct_rows[int(transfer_id)]:
                result[key][int(invoice_id)] = number
    return result


def _original_coverage_returns(session, records, quantities, physical):
    """Net return loss in original coverage units, without replacement ratios.

Original Coverage is immutable delivery provenance even after a connection is
corrected. The common physical-net projection accounts for exact Original
returns; Replacement releases use their explicitly recorded coverage ledger.
The original approved request is never replaced by amended financial units.
"""
    line_ids = {int(row['line_id']) for row in physical}
    if not line_ids:
        return {}, set()
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import physical_quantities_subquery
    net = physical_quantities_subquery('rr_original_physical_net', transfer_line_ids=line_ids)
    original_net = (select(net.c.original_coverage_id, func.sum(net.c.net_qty).label('quantity'))
        .where(net.c.original_coverage_id.is_not(None)).group_by(net.c.original_coverage_id).subquery())
    shipment_ids = select(DeliveryPhysical.shipment_id).where(DeliveryPhysical.transfer_out_line_id.in_(line_ids))
    coverage_ids = select(DeliveryCoverage.id).where(DeliveryCoverage.shipment_id.in_(shipment_ids))
    adjustments = (select(DeliveryCoverageAdjustment.coverage_id,
        func.sum(DeliveryCoverageAdjustment.released_qty).label('quantity'))
        .where(DeliveryCoverageAdjustment.coverage_id.in_(coverage_ids))
        .group_by(DeliveryCoverageAdjustment.coverage_id).subquery())
    effective = case((DeliveryArrangement.method == 'ORIGINAL',
        func.least(DeliveryCoverage.covered_qty, func.coalesce(original_net.c.quantity, 0))),
        else_=func.greatest(0, DeliveryCoverage.covered_qty - func.coalesce(adjustments.c.quantity, 0)))
    sources = session.execute(select(DeliveryCoverage.id, DeliveryCoverage.invoice_line_id,
        DeliveryCoverage.delivery_note_line_id, DeliveryCoverage.covered_qty, effective.label('net_qty'),
        DeliveryShipment.transfer_out_id, DeliveryShipment.operations_booking_id,
        DeliveryShipment.delivery_request_offer_line_id,
        func.coalesce(InvoiceLine.operations_order_line_id, DeliveryNoteLine.operations_order_line_id).label('operations_line_id'),
        func.coalesce(InvoiceLine.item_id, DeliveryNoteLine.item_id).label('item_id'))
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id)
        .join(DeliveryArrangement, DeliveryArrangement.id == DeliveryShipment.arrangement_id)
        .outerjoin(original_net, original_net.c.original_coverage_id == DeliveryCoverage.id)
        .outerjoin(adjustments, adjustments.c.coverage_id == DeliveryCoverage.id)
        .outerjoin(InvoiceLine, InvoiceLine.id == DeliveryCoverage.invoice_line_id)
        .outerjoin(DeliveryNoteLine, DeliveryNoteLine.id == DeliveryCoverage.delivery_note_line_id)
        .where(DeliveryCoverage.id.in_(coverage_ids))).mappings()
    row_transfers = defaultdict(set)
    for row in physical:
        row_transfers[row['row_key']].add(int(row['transfer_out_id']))
    losses, normalized = defaultdict(int), set()
    for coverage in sources:
        for row in records:
            key = row['row_key']
            if int(coverage['transfer_out_id']) not in row_transfers[key]:
                continue
            if row['source_kind'] == 'direct_invoice':
                matches = coverage['invoice_line_id'] == row['source_line_id']
            elif row['source_kind'] == 'direct_note':
                matches = coverage['delivery_note_line_id'] == row['source_line_id']
            elif quantities[key]['booking_ids']:
                matches = (coverage['operations_booking_id'] in quantities[key]['owner_ids'] and
                    coverage['operations_line_id'] == row['operations_line_id'])
            else:
                matches = (coverage['delivery_request_offer_line_id'] in quantities[key]['offer_line_ids'] and
                    coverage['item_id'] == row['item_id'])
            if matches:
                losses[key] += max(0, int(coverage['covered_qty']) - int(coverage['net_qty']))
                normalized.add((key, int(coverage['transfer_out_id'])))
    return losses, normalized


def _remarks(session, records):
    groups = defaultdict(list)
    asn_ids = {int(row['source_id']) for row in records if row['source_kind'] == 'asn'}
    drq_ids = {int(row['source_id']) for row in records if row['source_kind'] in ('drq', 'celiac_intake', 'drq_header')}
    clauses = []
    if asn_ids:
        clauses.append(and_(AuditEvent.entity_type == 'asn_booking', AuditEvent.entity_id.in_(asn_ids)))
    if drq_ids:
        clauses.append(and_(AuditEvent.entity_type.in_(('delivery_request', 'operations_delivery_request')),
            AuditEvent.entity_id.in_(drq_ids)))
    if clauses:
        # Only lifecycle reason events; no download of operational change bodies.
        statement = select(AuditEvent.entity_type, AuditEvent.entity_id, AuditEvent.action,
            AuditEvent.created_at, AuditEvent.event_metadata).where(or_(*clauses),
                or_(AuditEvent.action.ilike('%review%'), AuditEvent.action.ilike('%not_delivered%'),
                    AuditEvent.action.ilike('%status%'), AuditEvent.action.ilike('%cancel%'),
                    AuditEvent.action.ilike('%overdue%'), AuditEvent.action.ilike('%delivery_expired%'))).order_by(AuditEvent.id)
        for event in session.execute(statement):
            key = ('asn' if event.entity_type == 'asn_booking' else 'drq', int(event.entity_id))
            groups[key].append(event)
    result = {}
    for row in records:
        notes = {'review_remarks': '', 'cancellation_remarks': row.get('cancellation_remarks') or '', 'not_delivered_remarks': ''}
        parent = 'drq' if row['source_kind'] in ('celiac_intake', 'drq_header') else row['source_kind']
        for event in groups.get((parent, int(row['source_id'])), []):
            meta = event.event_metadata or {}
            after = meta.get('after') or {}
            status = str(after.get('status') or meta.get('status') or '').upper().replace(' ', '_')
            reason = after.get('reason') or after.get('remarks') or meta.get('remarks') or meta.get('reason') or ''
            if status == 'REVIEW' or 'overdue' in event.action or 'delivery_expired' in event.action or ('review' in event.action and 'not_delivered' not in event.action):
                notes['review_remarks'] = after.get('system_description') or reason or notes['review_remarks']
            if status == 'NOT_DELIVERED' or 'not_delivered' in event.action:
                notes['not_delivered_remarks'] = reason or notes['not_delivered_remarks']
            if status == 'CANCELLED' or 'cancel' in event.action:
                notes['cancellation_remarks'] = reason or notes['cancellation_remarks']
        result[row['row_key']] = notes
    return result


def _hydrate(session, user, graph, raw_records, *, details=False):
    records = [dict(row) for row in raw_records]
    if not records:
        return []
    keys = [row['row_key'] for row in records]
    rights = _rights(user)
    quantities = _quantities(session, graph, records)
    physical = list(session.execute(select(graph['physical']).where(graph['physical'].c.row_key.in_(keys))).mappings())
    transfers_by_row, physical_by_row = defaultdict(set), defaultdict(list)
    for row in physical:
        transfers_by_row[row['row_key']].add(int(row['transfer_out_id']))
        physical_by_row[row['row_key']].append(row)
    transfer_ids = {int(row['transfer_out_id']) for row in physical}
    transfer_records = list(session.execute(select(TransferOut.id, TransferOut.transfer_ref,
        TransferOut.transfer_date, TransferOut.confirmed_by, TransferOut.confirmed_at,
        TransferOut.replacement_mode).where(TransferOut.id.in_(transfer_ids))
        .order_by(TransferOut.transfer_date, TransferOut.id))) if transfer_ids else []
    transfer_by_id = {int(row.id): row for row in transfer_records}
    people = _users(session, [row.confirmed_by for row in transfer_records])
    invoice_refs = _current_invoices(session, user, records, quantities, physical)
    coverage_losses, normalized_coverage = _original_coverage_returns(session, records, quantities, physical)
    from SIERRA_HEALTHCARE.app.modules.asn_booking.authorship import asn_authorship_by_ids
    authorship = asn_authorship_by_ids([row['source_id'] for row in records if row['source_kind'] == 'asn'], session=session)
    remarks = _remarks(session, records)
    line_ids = {int(row['line_id']) for row in physical}
    returns = []
    if line_ids:
        returns = list(session.execute(select(TransferOutReturn.id, TransferOutReturn.return_ref,
            TransferOutReturn.transfer_out_id, TransferOutReturn.created_at,
            TransferOutReturnLine.transfer_out_line_id, TransferOutReturnLine.return_qty)
            .join(TransferOutReturnLine, TransferOutReturnLine.return_id == TransferOutReturn.id)
            .where(TransferOutReturn.status == 'Confirmed', TransferOutReturnLine.transfer_out_line_id.in_(line_ids))
            .order_by(TransferOutReturn.created_at, TransferOutReturn.id)))
    note_refs = defaultdict(dict)
    if transfer_ids:
        notes = (select(DeliveryShipment.transfer_out_id, DeliveryNote.id, DeliveryNote.note_ref)
            .join(DeliveryPhysical, DeliveryPhysical.shipment_id == DeliveryShipment.id)
            .join(DeliveryNote, DeliveryNote.id == DeliveryPhysical.delivery_note_id)
            .where(DeliveryShipment.transfer_out_id.in_(transfer_ids)).distinct())
        for transfer_id, identity, reference in session.execute(notes):
            note_refs[int(transfer_id)][int(identity)] = reference
    original_note_ids = {int(row['original_note_id']) for row in records if row['original_note_id'] is not None}
    original_notes = dict(session.execute(select(DeliveryNote.id, DeliveryNote.note_ref).where(DeliveryNote.id.in_(original_note_ids))).all()) if original_note_ids else {}
    original_invoice_ids = {int(row['original_invoice_id']) for row in records if row['original_invoice_id'] is not None}
    original_invoices = dict(session.execute(select(Invoice.id, Invoice.invoice_number).where(Invoice.id.in_(original_invoice_ids))).all()) if original_invoice_ids else {}
    physical_details = {}
    if details and line_ids:
        statement = (select(TransferOutLine.id, TransferOutLine.transfer_out_id, TransferOutLine.item_id,
            TransferOutLine.quantity, TransferOutLine.batch, TransferOutLine.mfg_date, TransferOutLine.exp_date,
            TransferOutLine.location_id, Item.item_name, Item.item_code, Location)
            .join(Item, Item.id == TransferOutLine.item_id)
            .join(Location, Location.id == TransferOutLine.location_id)
            .where(TransferOutLine.id.in_(line_ids)).order_by(TransferOutLine.transfer_out_id, TransferOutLine.id))
        from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
        for entry in session.execute(statement):
            # The display helper uses a warehouse relationship. Select the
            # immutable location's own stored projection to avoid lazy queries.
            location = entry.Location
            location_text = ' / '.join(str(value) for value in (
                location.main_location, location.holding_name or location.aisle_name,
                location.rack, location.level) if value)
            physical_details[int(entry.id)] = {'id': str(entry.id), 'item_id': str(entry.item_id),
                'item_name': entry.item_name, 'item_code': entry.item_code,
                'quantity': _number(entry.quantity), 'batch': entry.batch,
                'manufacturing_date': _date(entry.mfg_date), 'expiry_date': _date(entry.exp_date),
                'location_id': str(entry.location_id), 'location': location_text,
                'transfer_out_id': str(entry.transfer_out_id),
                'transfer_reference': transfer_by_id[int(entry.transfer_out_id)].transfer_ref}
    for row in records:
        key = row['row_key']
        quantities_ = quantities[key]
        own_physical = physical_by_row[key]
        # Original stock returns release exact original units. Replacement
        # units are never converted to original coverage by a physical ratio.
        original_returns = coverage_losses.get(key, 0) + sum(int(value['returned_qty']) for value in own_physical
            if not value['replacement_mode'] and value['quantity_owner'] == key
            and (key, int(value['transfer_out_id'])) not in normalized_coverage)
        covered = quantities_['delivered_covered_qty']
        if covered is not None:
            covered = max(0, covered - original_returns)
        row.update({name: _number(quantities_[name]) for name in ('approved_covered_qty', 'booked_qty')})
        row['delivered_covered_qty'] = covered
        obligation = row['booked_qty'] if row['booked_qty'] else row['requested_qty']
        row['outstanding_delivery_qty'] = max(0, _number(obligation) - covered) if obligation is not None and covered is not None else None
        row['request_date_iso'] = _iso(row['created_at'])
        row['request_date'] = _date(row['created_at'])
        row['request_datetime'] = _datetime(row['created_at'])
        row['delivery_date_iso'] = _iso(row['delivery_date'])
        row['delivery_date'] = _date(row['delivery_date'])
        row['delivery_status'] = _status(row['status_code'])
        row['repeat_count'] = int(row['repeat_count'])
        row['request_frequency'] = 'First Request' if row['repeat_count'] == 1 else f"Repeated ({row['repeat_count']})"
        row['po_line_id'] = str(row['operations_line_id']) if row['operations_line_id'] is not None else None
        row['po_number'] = row['po_number'] or 'No PO'
        if row['po_id'] is None:
            row['sales_representative'] = '—'
        row['requester_attribution_source'] = {
            'drq': 'Delivery Request Creator', 'celiac_intake': 'Delivery Request Creator',
            'drq_header': 'Delivery Request Creator', 'asn': 'ASN Creator',
            'direct_invoice': 'Invoice Creator', 'direct_note': 'Delivery Note Creator',
        }[row['source_kind']]
        row['creation_method'] = ''
        row['uploaded_by'] = ''
        if row['source_kind'] == 'asn':
            author = authorship.get(int(row['source_id'])) or authorship.get(str(row['source_id'])) or {}
            row['requested_by'] = author.get('requested_by') or 'Not Recorded'
            row['requested_by_id'] = author.get('requester_id')
            row['requester_attribution_source'] = author.get('attribution_source') or 'Not Recorded'
            row['creation_method'] = author.get('creation_method') or 'Not Recorded'
            row['uploaded_by'] = author.get('uploaded_by') or ''
        row.update(remarks[key])
        row['source_url'] = _source_url(row, rights)
        row['asn_url'] = _url('asn_booking.detail', asn_id=row['asn_id']) if row.get('asn_id') is not None and rights['asn'] else None
        transfers = []
        kind = {'asn': 'ASN', 'drq': 'REQUEST'}.get(row['source_kind'])
        for transfer in transfer_records:
            if int(transfer.id) not in transfers_by_row[key]:
                continue
            options = {'open_transfer': transfer.id}
            if kind and (rights['asn'] if kind == 'ASN' else rights['schedule']):
                options.update(source_kind=kind, source_id=row['source_id'])
            transfers.append({'id': str(transfer.id), 'reference': transfer.transfer_ref,
                'date': _date(transfer.transfer_date), 'date_iso': _iso(transfer.transfer_date),
                'transferred_by': people.get(transfer.confirmed_by, 'Not Recorded'),
                'transferred_by_id': str(transfer.confirmed_by) if transfer.confirmed_by is not None else None,
                'method': 'Replacement' if transfer.replacement_mode else 'Original',
                'url': _url('transfer_out.list_transfers', **options) if rights['transfer'] else None})
        row['transfers'] = transfers
        row['transfer_links'] = transfers
        row['transfer_out_reference'] = ' · '.join(item['reference'] for item in transfers) or 'No Reference'
        row['transferred_by'] = ' · '.join(dict.fromkeys(item['transferred_by'] for item in transfers)) or 'Not Recorded'
        row['transfer_out_date'] = ' · '.join(dict.fromkeys(item['date'] for item in transfers)) or '—'
        row['show_transfer_url'] = None
        if rights['transfer'] and transfers:
            if len(transfers) == 1:
                row['show_transfer_url'] = transfers[0]['url']
            elif kind and (rights['asn'] if kind == 'ASN' else rights['schedule']):
                row['show_transfer_url'] = _url('transfer_out.list_transfers', source_kind=kind, source_id=row['source_id'])
        invoices = [{'id': str(identity), 'reference': number, 'number': number,
            'url': _url('invoices.list_invoices', selected_invoice=identity) if rights['invoice'] else None}
            for identity, number in sorted(invoice_refs[key].items())]
        row['invoice_links'] = invoices
        row['invoice_number'] = ' · '.join(item['reference'] for item in invoices) or 'Pending Invoicing'
        row['invoices'] = invoices
        note_numbers = {}
        for identity in transfers_by_row[key]:
            note_numbers.update(note_refs[identity])
        if row['original_note_id'] is not None and int(row['original_note_id']) in original_notes:
            note_numbers[int(row['original_note_id'])] = original_notes[int(row['original_note_id'])]
        row['delivery_note_number'] = ' · '.join(number for _, number in sorted(note_numbers.items())) or '—'
        current_line_ids = {int(value['line_id']) for value in own_physical}
        return_details = {}
        for entry in returns:
            if int(entry.transfer_out_line_id) not in current_line_ids:
                continue
            target = return_details.setdefault(int(entry.id), {'id': str(entry.id), 'reference': entry.return_ref,
                'date': _date(entry.created_at), 'quantity': 0, 'transfer_id': str(entry.transfer_out_id),
                'transfer_reference': transfer_by_id[int(entry.transfer_out_id)].transfer_ref,
                'url': _url('transfer_out.list_transfers', open_transfer=entry.transfer_out_id,
                    _anchor='transfer-return-' + str(entry.id)) if rights['transfer'] else None})
            target['quantity'] += int(entry.return_qty)
        row['returns'] = list(return_details.values())
        row['transfer_return_reference'] = ' · '.join(value['reference'] for value in return_details.values()) or '—'
        row['shared_pool_note'] = ('Shared physical stock pool: quantity is counted once on its designated source line; '
            'details preserve the complete products and batches.') if row['shared_physical_pool'] else ''
        row['quantity_note'] = ('Original coverage was not recorded against a unique historical source line.'
            if row['requested_qty'] is None else '')
        row['source_line_kind'] = {'drq': 'DELIVERY_REQUEST_LINE', 'celiac_intake': 'ITEM_MASTER',
            'drq_header': 'REQUEST_HEADER', 'asn': 'ASN_BOOKING_LINE',
            'direct_invoice': 'INVOICE_LINE', 'direct_note': 'DELIVERY_NOTE_LINE'}[row['source_kind']]
        if row['source_kind'] == 'drq_header':
            row['quantity_note'] = 'Original requested item lines and quantities were not recorded in the available source history.'
        row['original_document_reference'] = (original_invoices.get(int(row['original_invoice_id']))
            if row['original_invoice_id'] is not None else original_notes.get(int(row['original_note_id']))
            if row['original_note_id'] is not None else row['request_reference'])
        row['attribution'] = {'requested_by': row['requested_by'],
            'requested_by_id': str(row['requested_by_id']) if row['requested_by_id'] is not None else None,
            'source': row['requester_attribution_source'], 'creation_method': row['creation_method'],
            'uploaded_by': row['uploaded_by'], 'original_document_reference': row['original_document_reference']}
        if details:
            row['physical_lines'] = [{**physical_details[int(value['line_id'])],
                'returned_qty': _number(value['returned_qty']),
                'net_qty': max(0, _number(value['quantity']) - _number(value['returned_qty'])),
                'shared_pool': int(value['shared_count']) > 1,
                'quantity_counted_on_this_row': value['quantity_owner'] == key}
                for value in own_physical if int(value['line_id']) in physical_details]
        for name in ('requested_qty', 'physical_delivery_qty', 'returned_qty'):
            row[name] = _number(row[name])
        for name in ('source_id', 'source_line_id', 'item_id', 'po_id', 'operations_line_id',
                'requested_by_id', 'sales_representative_id', 'original_note_id', 'original_invoice_id', 'asn_id', 'source_po_id'):
            row[name] = str(row[name]) if row[name] is not None else None
        row['created_at'] = _iso(row['created_at'])
    return records


def report_page(user, filters=None, page=1, per_page=10, sort='newest', *, session=None):
    session = session if session is not None else db.session
    filters = filters or {}
    try:
        size = min(1000, max(1, int(per_page or 10)))
        page = max(1, int(page or 1))
    except (ValueError, TypeError):
        raise ValueError('Use a valid page and page size.') from None
    physical_filters = any(filters.get(key) for key in ('q','transfer_out_reference','transferred_by','transferred_by_id'))
    graph = report_graph(user, include_status=bool(filters.get('delivery_status')),
        include_frequency=bool(filters.get('request_frequency')), include_quantities=False,
        status_physical_only=not physical_filters)
    statement = filtered_statement(graph, user, filters)
    window = ordered_statement(statement, graph, sort).with_only_columns(
        graph['rows'].c.row_key,func.count().over().label('matching_count'))
    selected = list(session.execute(window.limit(size).offset((page-1)*size)))
    total = int(selected[0].matching_count) if selected else 0
    if not selected and page > 1:
        # Preserve the existing last-page clamp for stale/out-of-range links.
        total = int(session.scalar(select(func.count()).select_from(
            statement.order_by(None).subquery('rr_filtered_count'))) or 0)
        page = min(page,max(1,ceil(total/size)))
        selected = list(session.execute(window.limit(size).offset((page-1)*size))) if total else []
    pages = max(1,ceil(total/size))
    keys = [row.row_key for row in selected]
    graph = report_graph(user, row_keys=keys)
    records = {row['row_key']: row for row in session.execute(select(graph['rows'])).mappings()} if keys else {}
    raw = [records[key] for key in keys if key in records]
    return {'rows': _hydrate(session, user, graph, raw), 'page': page, 'pages': pages,
        'per_page': size, 'total': total, 'total_lines': total,
        'count_scope': 'Distinct authorized source requests; line counts are shown separately.',
        'frequency_scope': 'Complete authorized source history, before report date/search filters.'}


def report_summary(user, filters=None, *, session=None):
    """Complete authorized filtered totals, requested independently of paging."""
    session = session if session is not None else db.session
    filters = filters or {}
    physical_filters = any(filters.get(key) for key in ('q','transfer_out_reference','transferred_by','transferred_by_id'))
    graph = report_graph(user, include_quantities=False,status_physical_only=not physical_filters)
    return _summary(session, filtered_statement(graph, user, filters))


def report_details(user, source_kind, source_id, source_line_id, *, session=None):
    session = session if session is not None else db.session
    if source_kind not in ('drq', 'celiac_intake', 'drq_header', 'asn', 'direct_invoice', 'direct_note'):
        raise ValueError('Select an existing Request Report source.')
    source_id, line_id = _identity(source_id), _identity(source_line_id)
    graph = report_graph(user, row_keys=[f'{source_kind}:{source_id}:{line_id}'])
    rows = graph['rows']
    raw = session.execute(select(rows).where(rows.c.source_kind == source_kind,
        rows.c.source_id == source_id, rows.c.source_line_id == line_id)).mappings().one_or_none()
    if raw is None:
        raise PermissionError('This request line is unavailable in your authorized scope.')
    result = _hydrate(session, user, graph, [raw], details=True)[0]
    result['related_requests'] = []
    result['related_requests_total'] = 0
    if raw['operations_line_id'] is not None:
        match_graph = report_graph(user, include_status=False, include_frequency=False, include_quantities=False)
        match_rows = match_graph['rows']
        related = select(match_rows).where(match_rows.c.operations_line_id == raw['operations_line_id'])
        result['related_requests_total'] = int(session.scalar(select(func.count()).select_from(related.subquery())) or 0)
        related_keys = list(session.scalars(ordered_statement(related, match_graph, 'oldest')
            .with_only_columns(match_rows.c.row_key).limit(100)))
        related_graph = report_graph(user, row_keys=related_keys)
        related_rows = {row['row_key']: row for row in session.execute(select(related_graph['rows'])).mappings()} if related_keys else {}
        result['related_requests'] = _hydrate(session, user, related_graph,
            [related_rows[key] for key in related_keys if key in related_rows])
    return result


def iter_export_rows(user, filters=None, sort='newest', *, session=None):
    """All matching rows, bounded hydration, one caller-owned report snapshot."""
    session = session if session is not None else db.session
    filters = filters or {}
    physical_filters = any(filters.get(key) for key in ('q','transfer_out_reference','transferred_by','transferred_by_id'))
    graph = report_graph(user,include_status=bool(filters.get('delivery_status')),
        include_quantities=False,status_physical_only=not physical_filters)
    statement = ordered_statement(filtered_statement(graph, user, filters), graph, sort)
    # The cursor computes complete-history frequency windows once and applies
    # every calculated filter before batching. Status and physical presentation
    # need only the selected chunk; the report snapshot keeps both consistent.
    result = session.execute(statement.execution_options(stream_results=True, yield_per=250)).mappings()
    try:
        for records in result.partitions(250):
            # The cursor owns the once-per-report frequency/status calculation;
            # supporting references must not replay the full physical graph for
            # every Excel chunk. Keep complete siblings only for these sources.
            details = report_graph(user,row_keys=[row['row_key'] for row in records],include_frequency=False)
            values = {row['row_key']:dict(row) for row in session.execute(select(details['rows'])).mappings()}
            hydrated = []
            for source in records:
                row = values[source['row_key']]
                for key in ('repeat_count','po_line_request_count','po_request_count'):
                    row[key] = source[key]
                hydrated.append(row)
            yield from _hydrate(session, user, details, hydrated)
    finally:
        result.close()
