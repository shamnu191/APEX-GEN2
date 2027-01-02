"""0202 shared DRQ/schedule delivery entry points.

The accepted Booking Header is the durable Transfer Out stock context. Opening
the wizard writes no stock or business status. A corrected legacy header is
validated in the signed session; it never creates another Booking/Transfer.
Final confirmation delegates each physical owner to the established
Booking/Transfer Out engine in one transaction.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from hashlib import sha256
import json
import time
import unicodedata
from types import SimpleNamespace

from flask import has_request_context, request, session, url_for
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow, business_today, format_business_date
from SIERRA_HEALTHCARE.app.independent.database import target
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine
from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import delivery_request_by_id_statement
from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_services import assert_warehouse_approved
from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import finalized_delivery_window
from SIERRA_HEALTHCARE.app.modules.delivery_requests.private_delivery import pending_private_delivery, private_stock_context
from SIERRA_HEALTHCARE.app.modules.delivery_requests.workflow_notifications import emit_event
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
from .models import OperationsBooking, OperationsBookingHeader
from .sales_scope import can_access_operations_line, scope_for_user
from .booking_services import BookingValidationError, cancel_booking, deliver_booking_with_transfer_out, validate_booking_line


class DeliveryActionError(BookingValidationError):
    def __init__(self, message, status=409, *, fields=None):
        super().__init__(message)
        self.status_code = status
        self.field_errors = fields or {}


def _actor_authorized(user, *, transfer=False):
    permission = module_permissions(user, 'warehouse_delivery_requests')
    return bool(target() == 'healthcare' and getattr(user, 'is_authenticated', False)
        and getattr(user, 'is_active', False) and getattr(user, 'access_status', '') == 'ACTIVE'
        and not scope_for_user(user).restricted and permission.view and permission.edit
        and (not transfer or module_permissions(user, 'transfer_out').edit))


def _authorize(user, *, transfer=False):
    if not _actor_authorized(user, transfer=transfer):
        raise DeliveryActionError('Warehouse delivery permission' + (' and Transfer Out permission are' if transfer else ' is') + ' required.', 403)
    if has_request_context():
        payload = request.get_json(silent=True) if request.is_json else request.form
        markers = request.args.getlist('origin_workspace') + request.args.getlist('workspace')
        markers += [payload.get(key) for key in ('origin_workspace', 'workspace') if payload and payload.get(key)]
        if any(value != 'healthcare' for value in markers):
            raise DeliveryActionError('This action belongs to Sierra Healthcare. Reopen the Healthcare request.', 409)


def _request(request_id, user, *, lock=False):
    if isinstance(request_id, bool) or not 0 < int(request_id) <= 9223372036854775807:
        raise DeliveryActionError('Delivery Request not found.', 404)
    if lock:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
        ids=list(db.session.scalars(select(DeliveryRequestLine.operations_entry_id).where(
            DeliveryRequestLine.delivery_request_id==int(request_id),DeliveryRequestLine.operations_entry_id.is_not(None))))
        _lock_po_lines(ids)
        # All mutations take canonical PO -> request -> header -> child locks.
        db.session.execute(select(DeliveryRequest.id).where(DeliveryRequest.id == int(request_id))
                           .with_for_update()).scalar_one_or_none()
    row = db.session.scalars(delivery_request_by_id_statement(int(request_id), user=user)
        .execution_options(populate_existing=True)).unique().one_or_none()
    if row is None:
        raise DeliveryActionError('Delivery Request not found or unavailable to this account.', 404)
    if lock and row.booking_header:
        db.session.execute(select(OperationsBookingHeader.id).where(OperationsBookingHeader.id == row.booking_header.id)
            .with_for_update()).scalar_one()
    return row


def _related_bookings(row):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.schedule_lifecycle import current_bookings
    return current_bookings(row)


def _bookings(row, user, *, lock=False):
    # Historical rows may retain only the canonical Booking -> DRQ Line FK.
    # Resolve that exact lineage, never a visible PO/reference or row position.
    linked = _related_bookings(row)
    ids = [entry.id for entry in linked]
    if lock:
        header_ids = sorted({entry.booking_header_id for entry in linked if entry.booking_header_id})
        list(db.session.scalars(select(OperationsBookingHeader.id).where(OperationsBookingHeader.id.in_(header_ids))
            .order_by(OperationsBookingHeader.id).with_for_update()))
    stmt = select(OperationsBooking).where(OperationsBooking.id.in_(ids)).order_by(OperationsBooking.id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = list(db.session.scalars(stmt))
    from .booking_services import require_source_access
    require_source_access(user,ids)
    for entry in result:
        if not can_access_operations_line(user, entry.operations_entry):
            raise DeliveryActionError('Access to every requested PO line is required.', 403)
        source = entry.source_delivery_request_line
        if source is None or int(source.delivery_request_id) != int(row.id):
            raise DeliveryActionError('A Booking no longer maps to this Delivery Request. Contact Healthcare Admin.')
    return result


def _private_transfers(row):
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
    return list(db.session.scalars(select(TransferOut).where(TransferOut.delivery_request_id == row.id,
        TransferOut.status == 'Confirmed').order_by(TransferOut.id))) if row.is_private else []


def canonical_delivery_status(row, bookings=None):
    """Read-only operational label; approval states remain their existing states."""
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import delivery_lifecycle
    return delivery_lifecycle(row, bookings=bookings)['label']


def delivery_return_url(row, user):
    if module_permissions(user, 'operations_booked_qty').view:
        return url_for('operations.booked_qty', schedule_selected=f'drq:{row.id}')
    return url_for('delivery_requests.request_details', request_id=row.id, origin_workspace='healthcare')


def _asn_managed(row, bookings):
    if not bookings or not getattr(row, 'is_po_delivery', False):
        return False
    from ..asn_booking.models import ASNBooking
    ids = {b.booking_header_id for b in bookings}
    return db.session.scalar(select(ASNBooking.id).where(ASNBooking.id.in_(ids)).limit(1)) is not None


def delivery_action_state(row, user):
    """The same eligibility/URLs are used by Warehouse and schedule previews."""
    if hasattr(row, 'request'):
        row = row.request
    bookings = _related_bookings(row)
    ready = bool(row.status == 'ACCEPTED' and row.offer and row.offer.status in {'ACCEPTED', 'CONVERTED_TO_BOOKING'}
        and bookings and any(b.status == 'AWAITING_DELIVERY' for b in bookings)
        and all(b.status in {'AWAITING_DELIVERY', 'DELIVERED'} for b in bookings))
    private_pending = pending_private_delivery(row)
    ready = ready or private_pending
    from .stock_lifecycle import lifecycle, RETURNED_MESSAGE
    returned=lifecycle.request_returned(row)
    ready=ready and not returned and not _asn_managed(row, bookings)
    if ready:
        try:
            assert_warehouse_approved(row)
        except ValueError:
            ready = False
    cancellation_ready = bool(ready and (private_pending or all(b.status == 'AWAITING_DELIVERY' and b.transfer_out_id is None for b in bookings)))
    can_deliver = ready and _actor_authorized(user, transfer=True)
    can_cancel = cancellation_ready and _actor_authorized(user)
    warehouse = module_permissions(user, 'warehouse_delivery_requests').view and not scope_for_user(user).restricted
    requester = module_permissions(user, 'operations_delivery_request').view
    endpoint = 'delivery_requests.request_details' if warehouse else 'delivery_requests.operations_request_details' if requester else None
    back = delivery_return_url(row, user)
    return {'can_deliver': bool(can_deliver), 'can_cancel': bool(can_cancel),
        'deliver_url': url_for('operations.request_delivery', request_id=row.id),
        'cancel_url': url_for('operations.cancel_request_delivery', request_id=row.id),
        'view_request_url': url_for(endpoint, request_id=row.id, return_to=back, origin_workspace='healthcare') if endpoint else None,
        'status_label': canonical_delivery_status(row, bookings),
        'reason': RETURNED_MESSAGE if returned else '' if ready else 'Delivery actions require an approved, accepted Warehouse response with active stock commitments.'}


def _ready(row, bookings, *, require_timing=True):
    from .stock_lifecycle import lifecycle
    try:
        lifecycle.guard_request(row)
    except ValueError as exc:
        raise DeliveryActionError(str(exc)) from exc
    try:
        assert_warehouse_approved(row)
    except ValueError as exc:
        raise DeliveryActionError(str(exc)) from exc
    if row.status not in {'ACCEPTED', 'COMPLETED'} or row.offer is None or row.offer.status not in {'ACCEPTED', 'CONVERTED_TO_BOOKING'}:
        raise DeliveryActionError('The Warehouse response must be accepted before delivery or cancellation.')
    if _asn_managed(row, bookings):
        raise DeliveryActionError('Manage delivery and cancellation through the linked ASN Booking.')
    if require_timing and not finalized_delivery_window(row):
        raise DeliveryActionError('Warehouse-confirmed delivery timing is missing. Correct the approved response before delivery.')
    if not bookings:
        if pending_private_delivery(row) or (row.is_private and _private_transfers(row)):
            return
        raise DeliveryActionError('No accepted Booking allocation is linked to this Delivery Request.')
    if any(b.status not in {'AWAITING_DELIVERY', 'DELIVERED'} for b in bookings):
        raise DeliveryActionError('This request contains a cancelled or conflicting delivery line. No delivery was posted.')


def _destination(row, bookings):
    # A saved request destination is authoritative. Do not replace it with the
    # Hospital field or a source Inventory Location when entering Step 2.
    name = str(getattr(row, 'delivery_location', None) or '').strip()
    if not name and row.is_po_delivery:
        locations = {str(b.operations_entry.delivery_location or '').strip() for b in bookings
                     if b.operations_entry is not None and str(b.operations_entry.delivery_location or '').strip()}
        if len(locations) > 1:
            raise DeliveryActionError('The request contains multiple delivery locations. Confirm one destination before delivery.')
        if locations:
            name = locations.pop()
    # A Hospital/Area label is not evidence of an actual Delivery Location.
    # Legacy missing locations are completed explicitly in Transfer Details.
    if len(name) > 255:
        raise DeliveryActionError('The delivery destination exceeds the Transfer Out limit of 255 characters.')
    return name


def _stock_context(owners, *, transfer_date=None):
    from .delivery_progress import remaining_allocation, booking_physical_outstanding
    from sqlalchemy.orm import joinedload
    from ..inventory.models import InventoryReceipt
    activity_ids={p.inventory_allocation_id for owner in owners
                  for group in owner.active_batch_allocations for p in group.lines}
    current={p.id:p for p in db.session.scalars(select(InventoryReceiptLocation)
        .where(InventoryReceiptLocation.id.in_(activity_ids)).options(
            joinedload(InventoryReceiptLocation.location),
            joinedload(InventoryReceiptLocation.receipt).options(joinedload(InventoryReceipt.item),
                joinedload(InventoryReceipt.flavour),joinedload(InventoryReceipt.stock_removal))))} if activity_ids else {}
    totals, display, references = defaultdict(int), {}, defaultdict(list)
    for owner in owners:
        allocations = list(owner.active_batch_allocations)
        if not allocations:
            raise DeliveryActionError(f'{owner.booking_ref}: accepted Batch/Location allocation is missing. Allocate its stock before delivery.')
        total = 0
        for group in allocations:
            if int(group.allocated_qty or 0) <= 0 or not group.lines or sum(int(s.allocated_qty or 0) for s in group.lines) != int(group.allocated_qty):
                raise DeliveryActionError(f'{owner.booking_ref}: the allocated Item quantities are incomplete.')
            for source in group.lines:
                record = current.get(source.inventory_allocation_id)
                if record is None or record.receipt_id != source.inventory_receipt_id or record.location_id != source.location_id or (owner.fulfillment_mode == 'REPLACEMENT' and record.receipt.item_id != group.item_id) or (owner.fulfillment_mode == 'NORMAL' and group.item_id != owner.item_id):
                    raise DeliveryActionError(f'{owner.booking_ref}: a Batch/Location mapping has changed.')
                receipt = record.receipt
                ensure_receipt_eligible(receipt, record.location, today=max(business_today(), transfer_date or business_today()), error_type=DeliveryActionError)
                if receipt.stock_removal is not None or not receipt.item.is_active or not record.location.is_active or receipt.exp_date < business_today():
                    raise DeliveryActionError(f'Batch {receipt.batch} is no longer eligible for delivery.')
                quantity = remaining_allocation(source)
                if not quantity:
                    continue
                totals[int(record.id)] += quantity
                total += quantity
                collective = owner.replacement_group is not None and owner.replacement_group.mapping_mode == 'COLLECTIVE'
                references[int(record.id)].append({'booking_id':str(owner.id), 'booking_ref':owner.booking_ref,
                    'request_line_id':str(owner.source_delivery_request_line_id), 'allocation_group_id':str(group.id),
                    'mapping_mode':'COLLECTIVE' if collective else 'ITEM_BY_ITEM',
                    'quantity':quantity, 'kind':'Group Replacement' if collective else 'Original' if int(group.item_id) == int(owner.item_id) else 'Replacement'})
                display[int(record.id)] = {'allocation_id': str(record.id), 'inventory_id': str(receipt.id),
                    'inventory_ref': receipt.display_reference, 'item_id': str(receipt.item_id),
                    'item_code': receipt.stock_code, 'uom':'PCS' if receipt.item.stock_uom=='H87' else receipt.item.stock_uom, 'nupco_code': receipt.item.nupco_code,
                    'item_name': receipt.stock_name, 'batch': receipt.batch,
                    'mfg_date': format_business_date(receipt.mfg_date), 'exp_date': format_business_date(receipt.exp_date),
                    'location_id': str(record.location_id), 'main_location': record.location.main_location,
                    'warehouse_code': record.location.warehouse_code, 'rack': record.location.rack,
                    'level': record.location.level, 'location': location_display_name(record.location)}
        if total != booking_physical_outstanding(owner):
            raise DeliveryActionError(f'{owner.booking_ref}: allocated stock does not match the accepted delivery quantity.')
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
    balances = inventory_location_balance_subquery('drq_delivery_preflight',allocation_ids=sorted(totals))
    available = {int(x.allocation_id): int(x.remaining_qty or 0) for x in db.session.execute(
        select(balances.c.allocation_id, balances.c.remaining_qty).where(balances.c.allocation_id.in_(totals)))}
    for identity, qty in totals.items():
        if available.get(identity, 0) < qty:
            raise DeliveryActionError(f"Batch {display[identity]['batch']} at {display[identity]['location']} has only {available.get(identity, 0):,} physical units; {qty:,} are allocated.")
        display[identity].update(quantity=str(qty), available_qty=qty, allocation_references=references[identity])
    return [display[key] for key in sorted(display)]


def _digest(row, bookings, lines, *, values=None):
    payload = {'request_id': row.id, 'offer_id': row.offer.id if row.offer else None,
        'offer_updated_at': str(row.offer.updated_at) if row.offer else None,
        'booking_ids': [b.id for b in bookings], 'states': [b.status for b in bookings],
        'destination': _destination(row, bookings),
        'confirmed_delivery': finalized_delivery_window(row),
        'header_values': values,
        'rows': [(line['allocation_id'], line['item_id'], line['location_id'], line['quantity']) for line in lines]}
    return sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


_HEADER_DRAFT_KEY = 'healthcare_delivery_headers_0208'
_HEADER_DRAFT_TTL = 2 * 60 * 60


def _header_draft(row, user, base_key):
    if not has_request_context():
        return None
    draft = session.get(_HEADER_DRAFT_KEY, {}).get(str(row.id))
    if not isinstance(draft, dict) or draft.get('actor_id') != str(user.id) or draft.get('context_version') != base_key:
        return None
    if time.time() - float(draft.get('saved_at') or 0) > _HEADER_DRAFT_TTL:
        return None
    return draft.get('values')


def clear_delivery_header_draft(request_id):
    if has_request_context():
        drafts = dict(session.get(_HEADER_DRAFT_KEY) or {})
        drafts.pop(str(request_id), None)
        session[_HEADER_DRAFT_KEY] = drafts


def _validated_header(values):
    """Header validation only; no stock/draft Transfer Out is inserted here."""
    errors = {}
    result = {}
    for key, label, maximum in (('destination_type', 'Destination Type', 50),
            ('destination_name', 'Delivery Location', 255), ('external_reference', 'Request Reference', 255),
            ('remarks', 'Remarks', 2000)):
        raw = values.get(key)
        clean = raw.strip() if isinstance(raw, str) else ''
        if not clean and key in {'destination_type', 'destination_name', 'external_reference'}:
            errors[key] = f'{label} is required.'
        elif len(clean) > maximum or any(unicodedata.category(char) in {'Cc','Cs'} and char not in '\n\r\t' for char in clean):
            errors[key] = f'{label} must be valid text of {maximum} characters or fewer.'
        result[key] = clean
    raw_date = values.get('transfer_date')
    try:
        parsed = date.fromisoformat(raw_date) if isinstance(raw_date, str) else None
        if parsed is None or parsed.isoformat() != raw_date:
            raise ValueError()
    except (ValueError, TypeError):
        errors['transfer_date'] = 'Enter a valid Transfer Date.'
    result['transfer_date'] = raw_date
    if errors:
        raise DeliveryActionError('Correct the highlighted Transfer Details before continuing.', 400, fields=errors)
    return result


def prepare_request_delivery(*, request_id, user, lock=False, use_saved_header=True):
    _authorize(user, transfer=True)
    row = _request(request_id, user, lock=lock)
    bookings = _bookings(row, user, lock=lock)
    _ready(row, bookings)
    completed = (bool(bookings) and all(b.status == 'DELIVERED' and (b.transfer_out_id or b.fulfillment_owner_booking_id) for b in bookings)) or bool(_private_transfers(row))
    if completed:
        return {'request': row, 'bookings': bookings, 'completed': True, 'lines': [], 'owners': []}
    private_pending = pending_private_delivery(row)
    if private_pending and lock:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.offer_services import _lock_offer_graph
        _lock_offer_graph(row.offer.id)
    pending = [b for b in bookings if b.status == 'AWAITING_DELIVERY']
    owners = [b for b in pending if not b.fulfillment_owner_booking_id]
    owner_ids = {b.id for b in owners}
    if not private_pending and (not owners or any(b.fulfillment_owner_booking_id and b.fulfillment_owner_booking_id not in owner_ids for b in pending)):
        raise DeliveryActionError('The accepted replacement group has an invalid physical stock owner.')
    for entry in pending:
        validate_booking_line(entry.operations_entry)
    name = _destination(row, bookings)
    window = finalized_delivery_window(row)
    planned_date = date.fromisoformat(window["from"])
    lines = (private_stock_context(row, transfer_date=planned_date, lock=lock, error_type=DeliveryActionError)
        if private_pending else _stock_context(owners, transfer_date=planned_date))
    actual_replacement = row.offer.has_replacement if private_pending else any(b.fulfillment_mode == 'REPLACEMENT' for b in pending)
    window = finalized_delivery_window(row)
    values = {'destination_type': 'Other' if private_pending else 'Hospital', 'destination_name': name, 'external_reference': row.request_ref,
        'transfer_date': planned_date.isoformat(),
        'remarks': f'Delivery Request {row.request_ref}', 'replacement_mode': 'replacement' if actual_replacement else 'normal'}
    base_key = _digest(row, bookings, lines)
    saved = _header_draft(row, user, base_key) if use_saved_header else None
    if isinstance(saved, dict):
        checked = _validated_header(saved)
        if (checked['destination_type'] == values['destination_type']
                and checked['external_reference'] == values['external_reference']
                and (not name or checked['destination_name'] == name)):
            values.update(checked)
            lines = (private_stock_context(row, transfer_date=date.fromisoformat(values['transfer_date']), lock=lock, error_type=DeliveryActionError)
                if private_pending else _stock_context(owners, transfer_date=date.fromisoformat(values['transfer_date'])))
    return {'request': row, 'bookings': bookings, 'owners': owners, 'completed': False, 'lines': lines,
        'values': values, 'quantity': sum(int(line['quantity']) for line in lines),
        'destination_locked': bool(name), 'details_complete': bool(values['destination_name']),
        'context_version': base_key, 'context_key': _digest(row, bookings, lines, values=values)}


def save_request_delivery_details(*, request_id, user, payload):
    """Resume header-only wizard state bound to actor, DRQ and approved stock.

    Accepted bookings remain the durable stock context. This signed session
    entry never books stock, creates a Transfer Out, or changes approved data.
    """
    if not hasattr(payload, 'get'):
        raise DeliveryActionError('Valid Transfer Details are required.', 400)
    context = prepare_request_delivery(request_id=request_id, user=user)
    if context['completed']:
        raise DeliveryActionError('This delivery is already complete. Reopen the existing delivery record.')
    if payload.get('delivery_context') != context['context_key']:
        raise DeliveryActionError('The approved allocation or delivery context changed. Reopen Delivered to load the current request.')
    values = _validated_header(payload)
    original = context['values']
    for field in ('destination_type', 'external_reference'):
        if values[field] != original[field]:
            raise DeliveryActionError('The approved destination type or request reference changed. Reopen Delivered.')
    if context['destination_locked'] and values['destination_name'] != original['destination_name']:
        raise DeliveryActionError('The approved Delivery Location cannot be changed in Transfer Out.',
            fields={'destination_name':'The approved Delivery Location is locked.'})
    values['replacement_mode'] = original['replacement_mode']
    context['lines'] = (private_stock_context(context['request'], transfer_date=date.fromisoformat(values['transfer_date']), error_type=DeliveryActionError)
        if pending_private_delivery(context['request']) else _stock_context(context['owners'], transfer_date=date.fromisoformat(values['transfer_date'])))
    context['values'] = values
    context['context_key'] = _digest(context['request'], context['bookings'], context['lines'], values=values)
    context['details_complete'] = True
    if has_request_context():
        drafts = dict(session.get(_HEADER_DRAFT_KEY) or {})
        # Keep the signed session compact and actor/request scoped. Large stock
        # snapshots remain in canonical Bookings, never in the browser cookie.
        drafts = {key:value for key,value in drafts.items() if isinstance(value, dict)
            and value.get('actor_id') == str(user.id) and time.time() - float(value.get('saved_at') or 0) <= _HEADER_DRAFT_TTL}
        while len(drafts) >= 1:
            drafts.pop(next(iter(drafts)))
        drafts[str(context['request'].id)] = {'actor_id':str(user.id), 'context_version':context['context_version'],
            'saved_at':time.time(), 'values':values}
        session[_HEADER_DRAFT_KEY] = drafts
    return context


def _notify(row, *, user, action, message):
    emit_event(event_code='DELIVERY_REQUEST_RESPONSE', user_ids=(row.requested_by_user_id,),
        permission_key='operations_delivery_request', capability='view', message=message,
        source_type='DELIVERY_REQUEST', source_id=row.id, target_action='DELIVERY_REQUESTER_REVIEW',
        event_key=f'drq-delivery-{action}:{row.id}', reference=row.request_ref, actor_user_id=user.id)


def confirm_request_delivery(*, request_id, user, payload):
    if not hasattr(payload, 'get'):
        raise DeliveryActionError('A valid delivery confirmation is required.', 400)
    context = prepare_request_delivery(request_id=request_id, user=user, lock=True)
    row = context['request']
    if context['completed']:
        return row, list({b.transfer_out_id: b.transfer_out for b in context['bookings'] if b.transfer_out_id}.values()) or _private_transfers(row), False
    if not payload.get('delivery_context') or payload['delivery_context'] != context['context_key']:
        raise DeliveryActionError('The approved delivery allocation changed. Reopen Delivered to review the current Step 2 stock.')
    values = context['values']
    _validated_header(payload)
    if any(str(payload.get(key) or '') != str(values[key]) for key in ('destination_type', 'destination_name', 'external_reference', 'transfer_date')):
        raise DeliveryActionError('The approved delivery destination/reference changed. Reopen Delivered to refresh its context.')
    transfers = []
    if pending_private_delivery(row):
        # Request, offer, receipt and position locks are already held. Release
        # this exact accepted reservation only inside the same transaction that
        # validates and posts its canonical physical Transfer Out.
        from SIERRA_HEALTHCARE.app.modules.transfer_out.services import confirm_transfer_out, TransferOutValidationError
        row.offer.requires_delivery_confirmation = False
        row.offer.updated_at = utcnow()
        db.session.flush()
        try:
            transfer = confirm_transfer_out(actor_id=user.id,
                destination_type=values['destination_type'], destination_name=values['destination_name'],
                external_reference=values['external_reference'], transfer_date=values['transfer_date'],
                remarks=payload.get('remarks') or values['remarks'],
                lines=[{'allocation_id': line['allocation_id'], 'quantity': line['quantity']} for line in context['lines']],
                replacement_mode=False, commit=False, source_type='Other', source_record_id=int(row.id))
        except TransferOutValidationError as exc:
            raise DeliveryActionError(str(exc)) from exc
        transfer.delivery_request_id = row.id
        transfers.append(transfer)
    for owner in context['owners']:
        _, transfer = deliver_booking_with_transfer_out(booking_id=owner.id, actor_id=user.id,
            destination_type=values['destination_type'], destination_name=values['destination_name'],
            external_reference=values['external_reference'], transfer_date=payload.get('transfer_date'),
            remarks=payload.get('remarks') or values['remarks'], lines=[])
        transfers.append(transfer)
    db.session.flush()
    if any(b.status != 'DELIVERED' for b in context['bookings']):
        raise DeliveryActionError('Not every accepted delivery line completed. No delivery was committed.')
    row.status = 'COMPLETED'
    row.updated_at = utcnow()
    for line in row.lines:
        if line.status == 'ACCEPTED':
            line.status = 'COMPLETED'
            line.updated_at = row.updated_at
    add_audit_event(module='delivery_requests', action='delivery_request_delivered',
        summary=f'{row.request_ref} delivered through the canonical Transfer Out workflow.',
        entity_type='delivery_request', entity_id=row.id, reference=row.request_ref, actor_id=user.id,
        metadata={'transfer_ids': [t.id for t in transfers], 'booking_ids': [b.id for b in context['bookings']]})
    _notify(row, user=user, action='delivered', message=f'{row.request_ref} has been delivered.')
    db.session.flush()
    return row, transfers, True


def cancel_request(*, request_id, user, reason):
    _authorize(user)
    if not isinstance(reason, str) or not reason.strip():
        raise DeliveryActionError('Cancellation Reason is required.', 400)
    reason = reason.strip()
    if len(reason) > 2000:
        raise DeliveryActionError('Cancellation Reason must be 2,000 characters or fewer.', 400)
    row = _request(request_id, user, lock=True)
    bookings = _bookings(row, user, lock=True)
    private_commitment = bool(row.is_private and row.offer and row.offer.requires_delivery_confirmation)
    if row.status == 'CANCELLED' and ((bookings and all(b.status == 'CANCELLED' for b in bookings)) or private_commitment):
        if str(row.cancellation_reason or '') != reason:
            raise DeliveryActionError('This request was already cancelled with a different reason. Review its history.')
        return row, False
    _ready(row, bookings, require_timing=False)
    if (not bookings and not private_commitment) or any(b.status != 'AWAITING_DELIVERY' or b.transfer_out_id is not None for b in bookings) or _private_transfers(row):
        raise DeliveryActionError('A completed or partially delivered request cannot be cancelled. Use the authorized Transfer Return workflow where required.')
    for owner in [b for b in bookings if not b.fulfillment_owner_booking_id]:
        cancel_booking(booking_id=owner.id, reason=reason, actor_id=user.id)
    if any(b.status != 'CANCELLED' for b in bookings):
        raise DeliveryActionError('Not every stock commitment could be released. Nothing was cancelled.')
    row.status = 'CANCELLED'
    row.cancelled_at = row.updated_at = utcnow()
    row.cancelled_by_user_id = user.id
    row.cancellation_reason = reason
    if row.offer:
        row.offer.status = 'CANCELLED'
        row.offer.updated_at = row.updated_at
    for line in row.lines:
        if line.status not in {'COMPLETED', 'UNABLE_TO_SUPPLY'}:
            line.status = 'CANCELLED'
            line.updated_at = row.updated_at
    add_audit_event(module='delivery_requests', action='delivery_request_delivery_cancelled',
        summary=f'{row.request_ref} cancelled; accepted stock commitments released.',
        entity_type='delivery_request', entity_id=row.id, reference=row.request_ref, actor_id=user.id,
        metadata={'reason': reason, 'booking_ids': [b.id for b in bookings]})
    _notify(row, user=user, action='cancelled', message=f'{row.request_ref} was cancelled. Reason: {reason}')
    db.session.flush()
    db.session.expire(row, ['cancelled_by'])
    return row, True
