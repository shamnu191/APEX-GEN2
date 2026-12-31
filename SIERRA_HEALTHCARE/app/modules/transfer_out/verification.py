"""Transfer review, durable document identity and atomic promotion to an issued TO."""
from hashlib import sha256
import json
import re
from flask import abort, url_for
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload, selectinload
from apex_runtime.documents.registry import Owner, applicable
from apex_runtime.documents.service import lock_requirements, verified, verification_reviews
from apex_runtime.stock_units import label
from ...core.security import module_permissions
from ...core.timezone import utcnow, business_today
from ...core.workflow_actions import authorize
from ...extensions import db
from ..inventory.models import InventoryReceipt, InventoryReceiptLocation as Position
from ..locations.display import location_display_name
from ..locations.models import Location
from ..warehouses.models import Warehouse
from .models import TransferOut, TransferOutLine
from .navigation import visible_transfer_statement
from .services import (TransferOutValidationError as Error, _parse_line_inputs,
                       _parse_transfer_date, EXPIRED_OR_DAMAGED_DESTINATION)

CODE = 'transfer_verification'
STALE = 'Transfer details changed. Review the current items, destination and quantities and use a matching signed copy.'


def _digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode()).hexdigest()


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{20,64}', value):
        raise Error('Open the Transfer Out review again to verify these details.')
    return value


def _transfer(user, pk, lines=False):
    if not module_permissions(user, 'transfer_out').view:
        abort(403)
    stmt = visible_transfer_statement(user, select(TransferOut).where(TransferOut.id == pk))
    if lines:
        opts = selectinload(TransferOut.lines)
        stmt = stmt.options(opts.joinedload(TransferOutLine.location).joinedload(Location.warehouse),
                            opts.joinedload(TransferOutLine.inventory_receipt).joinedload(InventoryReceipt.flavour), opts.joinedload(TransferOutLine.item))
    transfer = db.session.scalar(stmt)
    if not transfer:
        abort(404)
    if transfer.source_type == 'Internal Transfer':
        from ..operations.sales_scope import can_access_operations_line, sales_profile_for_user
        from ..operations.models import OperationsBooking
        if sales_profile_for_user(user) is not None:
            booking = db.session.scalar(select(OperationsBooking).where(OperationsBooking.transfer_out_id == pk))
            if booking and not can_access_operations_line(user, booking.operations_entry):
                abort(404)
    return transfer


def _read(pk, lock=False):
    row = db.session.execute(text('SELECT * FROM transfer_verifications WHERE id=:pk' +
                                  (' FOR SHARE' if lock else '')), dict(pk=pk)).mappings().first()
    if not row:
        abort(404)
    return row


def _ref(row):
    return f"TOV-{row['id']:08d}"


def owner(user, pk, lock=False):
    row = _read(pk, lock)
    access = module_permissions(user, 'transfer_out')
    if not access.view:
        abort(403)
    if row.transfer_id:
        transfer = _transfer(user, row.transfer_id)
        return Owner(transfer.transfer_ref, access.edit, row.created_at)
    if not access.edit or row.created_by != user.id:
        abort(404)
    if row.snapshot['type'] == 'Customer':
        from ..customer_delivery.services import _load_sources
        authorize(user, 'customer_delivery', edit=True)
        _load_sources(user, row.snapshot['documents'])
    return Owner(_ref(row), True, row.created_at)


def _position(identity, receipt, item, location, batch, qty):
    return dict(position=str(identity), receipt=str(receipt.id), item=str(item.id),
                location_id=str(location.id), code=receipt.flavour.code if receipt.flavour else item.item_code,
                name=f"{item.item_name} — {receipt.flavour.name}" if receipt.flavour else item.item_name,
                location=location_display_name(location), batch=batch, qty=int(qty),
                uom=label(receipt.stock_uom or item.stock_uom or 'H87'))


def _rows(stock, positions):
    out = []
    for i in sorted(stock):
        p = positions.get(i)
        if not p:
            raise Error(STALE)
        out.append(_position(i, p.receipt, p.receipt.item, p.location, p.receipt.batch, stock[i]))
    return out


def _positions(ids):
    return {p.id: p for p in db.session.scalars(select(Position).where(Position.id.in_(ids)).options(
        joinedload(Position.receipt).joinedload(InventoryReceipt.item),
        joinedload(Position.receipt).joinedload(InventoryReceipt.flavour),
        joinedload(Position.location).joinedload(Location.warehouse)))}


def _manual(kind, warehouse, destination, ref, date, stock, positions):
    return dict(type=kind, warehouse=str(warehouse or ''), destination=destination or kind,
                refs=[ref.strip()] if ref and ref.strip() else [], date=date.isoformat(),
                rows=_rows(stock, positions))


def manual(form, lines):
    from .queries import _active_source_statement
    kind = form.get('destination_type')
    destination = None
    if kind != EXPIRED_OR_DAMAGED_DESTINATION:
        if kind not in ('Branch', 'Other Warehouse'):
            raise Error('Choose an active warehouse or branch.')
        raw = str(form.get('destination_warehouse_id') or '')
        if not raw.isascii() or not raw.isdigit() or int(raw) > 2**63-1:
            raise Error('Choose a destination.')
        destination = db.session.scalar(select(Warehouse).where(Warehouse.id == int(raw), Warehouse.is_active.is_(True)))
        if not destination:
            raise Error('Choose an active destination.')
    stock = dict(_parse_line_inputs(lines))
    eligible = {r.allocation_id: r.available_qty for r in db.session.execute(_active_source_statement(
        today=business_today(), allow_expired=destination is None, allocation_ids=sorted(stock)))}
    if any(q > eligible.get(i, 0) for i, q in stock.items()):
        raise Error('One or more physical quantities are no longer available. Review your locations.')
    return [_manual(kind, destination.id if destination else None,
                    destination.warehouse_code if destination else None, form.get('external_reference'),
                    _parse_transfer_date(form.get('transfer_date')), stock, _positions(stock))]


def customer(prepared):
    from ..customer_delivery.services import _public_line, _delivery_context_metadata
    context = prepared['context']
    meta = _delivery_context_metadata(context)
    owners = bool(context['bookings'])
    groups = prepared['groups']
    parts = [[g] for g in groups] if owners else [groups]
    positions = _positions(prepared['stock'])
    result = []
    for part in parts:
        refs = [meta.get(k) for k in ('asn_number', 'booking_reference', 'delivery_source_reference')]
        documents, coverage = {}, []
        for group in part:
            for c in group['coverage']:
                s = _public_line(c['source'])
                docs = (s['source_kind'], s['document_id'])
                documents[docs] = dict(kind=docs[0], id=docs[1])
                po = s['po_number']
                if po and s['po_line']:
                    po = f"{po} / Line {s['po_line']}"
                refs.extend((s['document_number'], po, s['celiac_note_reference']))
                coverage.append([*docs, s['line_id'], c['qty'], group['method']])
        stock = ({r['allocation_id']: r['qty'] for r in part[0]['physical']} if owners else prepared['stock'])
        result.append(dict(type=prepared['destination_type'], destination=prepared['destination_name'],
            date=prepared['delivery_date'].isoformat(), refs=list(dict.fromkeys(x for x in refs if x)),
            documents=list(documents.values()), coverage=coverage, booking=str(part[0]['booking_id']) if owners else '',
            request=str(context['request'].id) if context['request'] else '', rows=_rows(stock, positions)))
    return result


def _drafts(actor_id, key, lock=False):
    return db.session.execute(text("""SELECT * FROM transfer_verifications
        WHERE created_by=:actor AND review_key=:key ORDER BY part""" + (' FOR UPDATE' if lock else '')),
        dict(actor=actor_id, key=_key(key))).mappings().all()


def _insert(actor_id, key, snapshots, created, transfer_id=None):
    db.session.execute(text("""INSERT INTO transfer_verifications
        (created_by, review_key, part, digest, snapshot, created_at, transfer_id, posted_at)
        VALUES (:actor,:key,:part,:digest,CAST(:snapshot AS json),:created,:transfer,:posted)
        ON CONFLICT DO NOTHING"""), [
        dict(actor=actor_id, key=_key(key), part=part, digest=_digest(data), snapshot=json.dumps(data),
             created=created, transfer=transfer_id, posted=created if transfer_id else None)
        for part, data in enumerate(snapshots)])


def _match(records, snapshots):
    if not records or len(records) != len(snapshots) or any(
            r.digest != _digest(data) for r, data in zip(records, snapshots)):
        raise Error(STALE)


def public(row, transfer=None):
    return dict(id=str(row.id), reference=transfer.transfer_ref if transfer else _ref(row),
                pdf=url_for('transfer_out.verification_pdf', pk=row.id),
                sources=' · '.join(row.snapshot['refs']), count=len(row.snapshot['rows']))


def review(user, key, snapshots):
    _insert(user.id, key, snapshots, utcnow())
    records = _drafts(user.id, key)
    _match(records, snapshots)
    if any(r.transfer_id for r in records):
        raise Error('This review has already posted. Open the transfer in History.')
    from apex_runtime.documents.settings import Actor
    from ...core.workspaces import access_state
    state = access_state(user)
    rights = module_permissions(user,'transfer_out')
    if not (state.get('active') and state.get('healthcare') and rights.view and rights.edit):
        abort(403)
    documents = verification_reviews(Actor('healthcare', user.id, bool(state['admin'])),
        {r.id: Owner(_ref(r), True, r.created_at) for r in records})
    return [dict(public(r), documents=documents[r.id]) for r in records]


def _history_refs(transfer):
    from ..customer_delivery.booking_connections import _transfer_invoice_lines
    from ..customer_delivery.models import DeliveryCoverage, DeliveryShipment
    from ..invoices.models import Invoice, InvoiceLine
    from ..delivery_notes.models import DeliveryNote, DeliveryNoteLine
    from ..operations.models import OperationsBooking
    from ..asn_booking.models import ASNBooking
    links = _transfer_invoice_lines('sheet_refs', [transfer.id])
    refs = [transfer.external_reference]
    refs.extend(db.session.scalars(select(Invoice.invoice_number).join(InvoiceLine, InvoiceLine.invoice_id==Invoice.id)
        .join(links,links.c.invoice_line_id==InvoiceLine.id).order_by(InvoiceLine.id)))
    refs.extend(db.session.scalars(select(DeliveryNote.note_ref)
        .join(DeliveryNoteLine, DeliveryNoteLine.delivery_note_id==DeliveryNote.id)
        .join(DeliveryCoverage, DeliveryCoverage.delivery_note_line_id==DeliveryNoteLine.id)
        .join(DeliveryShipment, DeliveryShipment.id==DeliveryCoverage.shipment_id)
        .where(DeliveryShipment.transfer_out_id==transfer.id, DeliveryCoverage.revoked_correction_id.is_(None))
        .order_by(DeliveryCoverage.id)))
    for booking, asn in db.session.execute(select(OperationsBooking.booking_ref,ASNBooking.asn_number)
            .outerjoin(ASNBooking,ASNBooking.id==OperationsBooking.booking_header_id)
            .where(OperationsBooking.transfer_out_id==transfer.id).order_by(OperationsBooking.id)):
        refs.extend((booking,asn))
    return list(dict.fromkeys(ref for ref in refs if ref))


def historical_document(user, transfer_id):
    transfer = _transfer(user, transfer_id, lines=True)
    return transfer.transfer_ref, dict(type=transfer.destination_type, destination=transfer.destination_name or transfer.destination_type,
        refs=_history_refs(transfer), date=transfer.transfer_date.isoformat(), historical=True, rows=[
            _position(x.inventory_receipt_location_id, x.inventory_receipt, x.item, x.location, x.batch, x.quantity)
            for x in transfer.lines])


def saved(user, transfer_id):
    transfer = _transfer(user, transfer_id)
    def existing():
        return db.session.execute(text('SELECT * FROM transfer_verifications WHERE transfer_id=:pk'),
                                  dict(pk=transfer_id)).mappings().first()
    row = existing()
    if not row:
        if not module_permissions(user,'transfer_out').edit:
            # Older transfers without an upload slot are fully readable without a write.
            return dict(id=None,reference=transfer.transfer_ref,documents=dict(slots=[],complete=True),
                        pdf=url_for('transfer_out.history_verification_pdf',transfer_id=transfer.id))
        _, data = historical_document(user,transfer_id)
        _insert(user.id, f'history_transfer_out_{transfer_id}', [data], transfer.created_at, transfer_id)
        row = existing()
    return public(row, transfer)


def document(user, pk):
    target = owner(user, pk)
    row = _read(pk)
    data = row.snapshot.copy()
    if row.transfer_id:
        transfer = _transfer(user, row.transfer_id, lines=True)
        lines = {str(x.inventory_receipt_location_id): x for x in transfer.lines}
        if len(lines) != len(data['rows']):
            raise Error('The issued transfer does not match its verification. Review the original transfer.')
        data['rows'] = [dict(r, qty=lines[r['position']].quantity, batch=lines[r['position']].batch)
                        for r in data['rows']]
        data['date'] = transfer.transfer_date.isoformat()
        if not data.get('historical'):
            data['draft'] = _ref(row)
    return target.ref, data


def customer_claim(user, key, prepared):
    if not key:
        return
    records = _drafts(user.id, key, True)
    _match(records, customer(prepared))
    if any(r.transfer_id for r in records):
        raise Error('A transfer was already posted from this review. Check Transfer Out History.')
    prepared['context']['verified_reviews'] = {row.snapshot['booking']: row for row in records}


def claim_manual(actor_id, key, kind, warehouse, destination, ref, date, parsed):
    if not key:
        return None
    records = _drafts(actor_id, key, True)
    stock = dict(parsed)
    _match(records, [_manual(kind, warehouse, destination, ref, date, stock, _positions(stock))])
    return records[0]


def check(claim, capability, normalized, destination, date):
    if capability is not None:
        ident = str(capability.groups[0]['booking_id']) if capability.context['bookings'] else ''
        claim = capability.context.get('verified_reviews', {}).get(ident)
    if claim:
        stock = {line.stock_source.id: line.quantity for line in normalized}
        positions = {line.stock_source.id: line.stock_source for line in normalized}
        if (claim.snapshot['rows'] != _rows(stock, positions) or claim.snapshot['date'] != date.isoformat()
                or claim.snapshot['destination'] != destination):
            raise Error(STALE)
    rules, files = lock_requirements(CODE, claim.id if claim else None)
    if not any(t['field'] == 'signed' for t in rules):
        raise Error('Transfer verification settings are unavailable. Refresh this review.')
    for rule in rules:
        if applicable(rule, claim.created_at if claim else utcnow()) and not verified(files.get(rule['tid'])):
            raise Error('Upload a verified signed Transfer Out sheet for this exact review before confirmation.')
    return claim


def bind(claim, transfer):
    if claim:
        result = db.session.execute(text("""UPDATE transfer_verifications SET transfer_id=:id,posted_at=:posted
            WHERE id=:pk AND transfer_id IS NULL"""), dict(pk=claim.id, id=transfer.id, posted=utcnow()))
        if result.rowcount != 1:
            raise Error('This verification sheet already belongs to an issued transfer.')

