"""Read-only booking lookup and immutable receipt of a Warehouse communication."""
import hashlib
import json
from datetime import date
from types import SimpleNamespace

from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import select, text

from ...core.security import module_permissions
from ...extensions import db
from ...independent.tokens import business_signing_key
from ..asn_booking import services as asn
from ..asn_booking.access import line_visibility_predicate
from ..asn_booking.models import ASNBooking
from ..asn_booking.status import statuses_by_ids
from ..operations.models import OperationsBooking as Booking, OperationsOrderLine as Entry
from .offer_services import DeliveryRequestOfferError


def can_share(actor):
    return module_permissions(actor, 'operations_asn').view


def require_view(actor):
    if not can_share(actor):
        raise DeliveryRequestOfferError('ASN Booking View access is required to share an ASN.', status_code=403)


def _match(row, actor, raw, keys, *, lock=False):
    require_view(actor)
    if not row.is_po_delivery:
        raise ValueError('Only PO Delivery requests can use an existing ASN.')
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('Enter an existing ASN Number.')
    number = asn.normalize_number(raw)
    if (not isinstance(keys, list) or not keys or len(keys) > len(row.lines)
            or not all(isinstance(k, str) for k in keys) or len(keys) != len(set(keys))):
        raise ValueError('Select each requested line only once.')
    selected = {f'request:{line.id}': line for line in row.lines}
    if any(k not in selected or not selected[k].operations_entry_id for k in keys):
        raise ValueError('Select lines from this request only.')
    sources = {selected[k].operations_entry_id: selected[k] for k in keys}
    query = asn.visible_header_statement(actor).where(ASNBooking.asn_number == number)
    if lock:
        query = query.with_for_update(of=ASNBooking).execution_options(populate_existing=True)
    parent = db.session.scalar(query)
    if parent is None:
        raise ValueError('ASN not found or outside your authorized scope. Check the exact ASN Number.')
    stmt = (select(Booking).join(Entry, Entry.id == Booking.operations_entry_id)
            .where(Booking.booking_header_id == parent.id, Booking.operations_entry_id.in_(sources),
                   Entry.item_id == Booking.item_id)
            .order_by(Booking.id))
    # An ASN can span POs. The selected request's permanent line is
    # authoritative, even when the header names a different first PO.
    if row.operations_order_id:
        stmt = stmt.where(Entry.operations_order_id == row.operations_order_id)
    scope = line_visibility_predicate(actor)
    if scope is not None:
        stmt = stmt.where(scope)
    if lock:
        stmt = stmt.with_for_update(of=Booking).execution_options(populate_existing=True)
    bookings = list(db.session.scalars(stmt))
    if (len(sources) != len(keys) or len(bookings) != len(keys)
            or {b.operations_entry_id for b in bookings} != set(sources)
            or any(b.item_id != sources[b.operations_entry_id].item_id for b in bookings)):
        raise ValueError('The ASN must cover every selected PO line and item within your access.')
    status = statuses_by_ids((parent.id,)).get(parent.id, parent.status)
    if status not in ('New', 'Approved', 'Delivered') or any(
            b.status not in ('AWAITING_DELIVERY', 'DELIVERED') or b.booked_qty <= 0 for b in bookings):
        raise ValueError('This ASN is no longer available for sharing. Check the booking status.')
    lines = []
    for booking in bookings:
        source = sources[booking.operations_entry_id]
        entry = source.operations_entry
        lines.append(dict(key=f'request:{source.id}', booking_id=str(booking.id),
            entry_id=str(entry.id), item_id=str(source.item_id), po_number=entry.order.external_po_number,
            line_number=entry.line_number, item=source.item.item_name, booked_qty=str(booking.booked_qty),
            delivery_date=booking.delivery_date.isoformat() if booking.delivery_date else None))
    snapshot = dict(id=str(parent.id), asn_number=parent.asn_number, status=status,
                    proforma_number=parent.proforma_number, lines=lines)
    proof = ['healthcare', actor.id, row.id, row.workflow_cycle, row.updated_at, parent.header.updated_at,
             [(b.id, b.updated_at, b.status) for b in bookings], snapshot]
    fingerprint = hashlib.sha256(json.dumps(proof, sort_keys=True, default=str).encode()).hexdigest()
    return parent, snapshot, fingerprint


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt='warehouse-share-asn-0376')


def lookup(row, actor, data):
    _, snapshot, digest = _match(row, actor, data.get('asn_number'), data.get('keys'))
    return {'ok': True, 'booking': snapshot, 'review': _signer().dumps(digest)}


def reviewed(row, actor, data, lines):
    if set(data) != {'mode','asn_number','id','keys','review'}:
        raise ValueError('Only the reviewed existing ASN can be shared. Remove creation and allocation fields.')
    permitted = {line['key']: int(line['requested_qty']) for line in lines}
    parent, snapshot, digest = _match(row, actor, data['asn_number'], data['keys'], lock=True)
    if any(key not in permitted for key in data['keys']):
        raise ValueError('A selected line is no longer part of this request.')
    token = data['review']
    try:
        saved = _signer().loads(token, max_age=900) if isinstance(token, str) and len(token) <= 1024 else None
    except BadData:
        saved = None
    if saved != digest or data['id'] != str(parent.id):
        raise DeliveryRequestOfferError('The ASN or request changed. Look up the ASN again.', status_code=409)
    # Limit response coverage to the requested amount. The immutable snapshot
    # retains the full quantity on the original booking, including larger lots.
    selected = {line['key']: (min(int(line['booked_qty']), permitted[line['key']]), None)
                for line in snapshot['lines']}
    return parent, snapshot, selected


def remember(revision, snapshot):
    db.session.execute(text('INSERT INTO hc_shared_asn_replies(revision_id,asn_id) VALUES (:rid,:aid)'),
                       dict(rid=revision.id, aid=int(snapshot['id'])))


def present(snapshot, visible):
    lines = []
    for part in snapshot['lines']:
        rid = int(part['key'].split(':')[1])
        if rid not in visible:
            continue
        lines.append({'line': visible[rid], 'stock': [], 'booking': SimpleNamespace(
            id=part['booking_id'], booked_qty=int(part['booked_qty']),
            delivery_date=date.fromisoformat(part['delivery_date']) if part['delivery_date'] else None)})
    if not lines:
        return None
    return dict(asn=snapshot, status=snapshot['status'], lines=lines, skipped=[], shared=True)

