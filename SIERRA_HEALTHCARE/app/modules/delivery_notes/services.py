"""Reviewed delivery documents. No stock reservations or financial postings."""
from collections import defaultdict
from hmac import compare_digest
from hashlib import sha256
import json

from flask import current_app
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload
from apex_runtime.business_dates import actual
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, delivery_cost_allowed
from SIERRA_HEALTHCARE.app.core.references import next_reference, next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize, begin_action
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.invoices.manual import _line_statement, _options, review_token, validate_review_token
from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import integer
from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError, _load_locked_lines
from .models import DeliveryNote, DeliveryNoteLine, DeliveryNoteHistory

MAX_LINES = 500
BIGINT_MAX = 9223372036854775807


class DeliveryNoteError(InvoiceValidationError):
    pass


def text_value(value, label, limit=300, required=False):
    if value is not None and not isinstance(value, str):
        raise DeliveryNoteError(f'{label} must be text.')
    clean = (value or '').strip()
    if required and not clean:
        raise DeliveryNoteError(f'{label} is required.')
    if len(clean) > limit:
        raise DeliveryNoteError(f'{label} must not exceed {limit:,} characters.')
    if any(ord(char) < 32 and char not in '\n\t' for char in clean):
        raise DeliveryNoteError(f'{label} contains unsupported characters.')
    return clean


def permissions(user):
    base = module_permissions(user, 'delivery_notes')
    return {'view': bool(base.view), 'edit': bool(base.edit),
        'reconcile': bool(base.view and module_permissions(user, 'delivery_notes_reconcile').edit),
        'export': bool(base.view and module_permissions(user, 'delivery_notes_export').view),
        'invoice_view': bool(base.view and module_permissions(user, 'invoices').view),
        'invoice_create': bool(base.view and module_permissions(user, 'invoices').edit),
        'transfer': bool(base.view and module_permissions(user, 'transfer_out').edit and module_permissions(user, 'customer_delivery').edit)}


def authorize_notes(user, *, edit=False, reconcile=False, export=False):
    authorize(user, 'delivery_notes', edit=edit)
    rights = permissions(user)
    if reconcile and not rights['reconcile']:
        raise PermissionError('Delivery Note reconciliation permission is required.')
    if export and not rights['export']:
        raise PermissionError('Delivery Note export permission is required.')


def visible_statement(user, *, note_ids=None):
    """Whole-document scope, including preserved zero-quantity history."""
    stmt = select(DeliveryNote)
    if note_ids is None:
        stmt=stmt.where(~DeliveryNote.note_ref.startswith('CV-'))
    ids = tuple(sorted({int(identity) for identity in note_ids})) if note_ids is not None else None
    def selected(statement, column):
        return statement.where(column.in_(ids)) if ids is not None else statement
    stmt = selected(stmt, DeliveryNote.id)
    scope = scope_for_user(user)
    cost = item_cost_visibility_predicate(user)
    disallowed_cost = select(DeliveryNoteLine.delivery_note_id).join(Item, Item.id == DeliveryNoteLine.item_id).where(~func.coalesce(cost, False))
    stmt = stmt.where(DeliveryNote.id.not_in(selected(disallowed_cost, DeliveryNoteLine.delivery_note_id)))
    from .models import DeliveryNotePOLink,DeliveryNotePOLinkCoverage
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryPhysical,DeliveryReconciliationPhysical,DeliveryReconciliationCoverage
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutLine
    from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
    # A later replacement or connection must not disclose a restricted actual
    # item merely because the document's originally issued items were visible.
    if not delivery_cost_allowed(user):
        hidden_physical=select(DeliveryPhysical.delivery_note_id).join(TransferOutLine,TransferOutLine.id == DeliveryPhysical.transfer_out_line_id)\
            .join(Item,Item.id == TransferOutLine.item_id).where(DeliveryPhysical.delivery_note_id.is_not(None),~cost)
        hidden_po=select(DeliveryNotePOLink.delivery_note_id).join(DeliveryNotePOLinkCoverage,DeliveryNotePOLinkCoverage.link_id == DeliveryNotePOLink.id)\
            .join(OperationsOrderLine,OperationsOrderLine.id == DeliveryNotePOLinkCoverage.operations_order_line_id).join(Item,Item.id == OperationsOrderLine.item_id).where(~cost)
        hidden_invoice=select(DeliveryPhysical.delivery_note_id).join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.delivery_physical_id == DeliveryPhysical.id)\
            .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id == DeliveryReconciliationPhysical.reconciliation_id)\
            .join(InvoiceLine,InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id).join(Item,Item.id == InvoiceLine.item_id)\
            .where(DeliveryPhysical.delivery_note_id.is_not(None),~cost)
        stmt=stmt.where(DeliveryNote.id.not_in(selected(hidden_physical, DeliveryPhysical.delivery_note_id)),
            DeliveryNote.id.not_in(selected(hidden_po, DeliveryNotePOLink.delivery_note_id)),
            DeliveryNote.id.not_in(selected(hidden_invoice, DeliveryPhysical.delivery_note_id)))
    if scope.restricted:
        from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
        owned = DeliveryNote.created_by.in_([user.id, *scope.direct_report_ids])
        line_scope = operations_line_scope_predicate(user)
        disallowed = select(DeliveryNoteLine.delivery_note_id).join(OperationsOrderLine, OperationsOrderLine.id == DeliveryNoteLine.operations_order_line_id).where(~func.coalesce(line_scope, False))
        stmt = stmt.where(or_(and_(DeliveryNote.po_mode == 'WITHOUT_PO', owned),
            and_(DeliveryNote.po_mode == 'WITH_PO', DeliveryNote.id.not_in(selected(disallowed, DeliveryNoteLine.delivery_note_id)))))
        outside_linked_po=select(DeliveryNotePOLink.delivery_note_id).join(DeliveryNotePOLinkCoverage,DeliveryNotePOLinkCoverage.link_id == DeliveryNotePOLink.id)\
            .join(OperationsOrderLine,OperationsOrderLine.id == DeliveryNotePOLinkCoverage.operations_order_line_id).where(~func.coalesce(line_scope,False))
        outside_invoice=select(DeliveryPhysical.delivery_note_id).join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.delivery_physical_id == DeliveryPhysical.id)\
            .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id == DeliveryReconciliationPhysical.reconciliation_id)\
            .join(InvoiceLine,InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id)\
            .join(Item,Item.id == InvoiceLine.item_id).outerjoin(OperationsOrderLine,OperationsOrderLine.id == InvoiceLine.operations_order_line_id)\
            .where(DeliveryPhysical.delivery_note_id.is_not(None),~func.coalesce(invoice_line_scope_predicate(user),False))
        stmt=stmt.where(DeliveryNote.id.not_in(selected(outside_linked_po, DeliveryNotePOLink.delivery_note_id)),
            DeliveryNote.id.not_in(selected(outside_invoice, DeliveryPhysical.delivery_note_id)))
    return stmt


def load_note(user, note_id, lock=False):
    authorize_notes(user)
    note_id = integer(note_id, 'Delivery Note ID')
    if lock:
        po_ids = list(db.session.scalars(select(DeliveryNote.operations_order_id).where(DeliveryNote.id == note_id, DeliveryNote.operations_order_id.is_not(None))))
        if po_ids:
            list(db.session.scalars(select(OperationsOrder).where(OperationsOrder.id.in_(po_ids)).order_by(OperationsOrder.id).with_for_update(of=OperationsOrder)))
            # Every delivery/invoice mutation uses parent -> PO lines -> document
            # locks, so an amendment cannot deadlock with a concurrent transfer.
            source_ids = list(db.session.scalars(select(DeliveryNoteLine.operations_order_line_id).where(
                DeliveryNoteLine.delivery_note_id == note_id, DeliveryNoteLine.operations_order_line_id.is_not(None))))
            if source_ids:
                list(db.session.scalars(select(OperationsOrderLine.id).where(OperationsOrderLine.id.in_(source_ids))
                    .order_by(OperationsOrderLine.id).with_for_update(of=OperationsOrderLine)))
        db.session.execute(select(DeliveryNote.id).where(DeliveryNote.id == note_id).with_for_update())
    note = db.session.scalar(visible_statement(user, note_ids=[note_id])
        .options(joinedload(DeliveryNote.order)).execution_options(populate_existing=True))
    if note is None:
        raise PermissionError('Delivery Note was not found in your authorized workspace and scope.')
    stmt = select(DeliveryNoteLine).where(DeliveryNoteLine.delivery_note_id == note.id).order_by(DeliveryNoteLine.id)
    if lock:
        db.session.execute(select(DeliveryNoteLine.id).where(DeliveryNoteLine.delivery_note_id == note.id).order_by(DeliveryNoteLine.id).with_for_update())
    lines = list(db.session.scalars(stmt.options(joinedload(DeliveryNoteLine.item), joinedload(DeliveryNoteLine.operations_line), joinedload(DeliveryNoteLine.note)).execution_options(populate_existing=True)))
    return note, lines


def history(note, user, action, before, after, reason=None, *, history_ref=None):
    event = DeliveryNoteHistory(history_ref=history_ref or next_serial_reference('DNH'), delivery_note_id=note.id,
        action=action, previous_values=before, new_values=after, reason=reason,
        actor_id=user.id, actor_name=user.username)
    db.session.add(event)
    add_audit_event(module='delivery_notes', action=action.lower(), summary=f'{action.replace("_", " ").title()} · {note.note_ref}',
        entity_type='delivery_note', entity_id=note.id, reference=note.note_ref,
        metadata={'before': before, 'after': after, 'reason': reason}, actor_id=user.id)
    return event


def _json_line(line):
    return {'id': str(line.id), 'line_ref': line.line_ref, 'item_id': str(line.item_id),
        'operations_line_id': str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'issued_qty': str(line.issued_qty), 'amendment_qty_delta': str(line.amendment_qty_delta),
        'cancelled_qty': str(line.cancelled_qty), 'effective_qty': str(line.effective_qty)}


def _fingerprint(row):
    # This contains only nonfinancial identity/context, bound into the review.
    return sha256(json.dumps(row, sort_keys=True, default=str).encode()).hexdigest()


def _normalise(payload, note=None):
    if not isinstance(payload, dict):
        raise DeliveryNoteError('Provide valid Delivery Note information.')
    if any(key in payload for key in ('note_ref', 'delivery_note_number')):
        raise DeliveryNoteError('Delivery Note Number is assigned by the system and cannot be edited.')
    if note:
        if type(payload.get('expected_version')) is not int or payload['expected_version'] != note.version:
            raise DeliveryNoteError('This Delivery Note changed. Reload it before reviewing the amendment.')
        reason = text_value(payload.get('reason'), 'Amendment reason', 4000, required=True)
        meta = dict(note_date=note.note_date, po_mode=note.po_mode, operations_order_id=note.operations_order_id,
            source_booking_header_id=note.source_booking_header_id, customer_name=note.customer_name,
            area=note.area, destination=note.destination, remarks=note.remarks or '',
            facility_name=note.facility_name or '', city=note.city or '', customer_reference=note.customer_reference or '')
    else:
        try: note_date = actual(payload.get('note_date'), 'Delivery Note Date')
        except ValueError as exc: raise DeliveryNoteError(str(exc)) from None
        mode = payload.get('po_mode')
        if mode not in ('WITH_PO', 'WITHOUT_PO'):
            raise DeliveryNoteError('Choose With PO or Without PO.')
        po_id = integer(payload.get('operations_order_id'), 'Sales PO ID') if mode == 'WITH_PO' else None
        if mode == 'WITHOUT_PO' and payload.get('operations_order_id'):
            raise DeliveryNoteError('A Delivery Note without PO cannot contain a fabricated PO relationship.')
        booking_id = integer(payload['source_booking_header_id'], 'Booking Header ID') if payload.get('source_booking_header_id') else None
        if booking_id and mode != 'WITH_PO':
            raise DeliveryNoteError('A source booking must belong to a selected Sales PO.')
        meta = dict(note_date=note_date, po_mode=mode, operations_order_id=po_id, source_booking_header_id=booking_id,
            customer_name=text_value(payload.get('customer_name'), 'Customer Name', 300, required=mode == 'WITHOUT_PO'),
            facility_name=text_value(payload.get('facility_name'), 'Facility Name', 300),
            city=text_value(payload.get('city'), 'City', 180),
            customer_reference=text_value(payload.get('customer_reference', payload.get('reference')), 'Reference', 300),
            area=text_value(payload.get('area'), 'Area', 180),
            destination=text_value(payload.get('destination') or payload.get('facility_name') or payload.get('customer_name'), 'Delivery destination', 500),
            remarks=text_value(payload.get('remarks'), 'Remarks', 4000))
        reason = None
    raw = payload.get('lines')
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_LINES:
        raise DeliveryNoteError(f'Add between 1 and {MAX_LINES} applicable item rows.')
    rows, seen = [], set()
    for entry in raw:
        if not isinstance(entry, dict): raise DeliveryNoteError('Invalid Delivery Note item.')
        item_id = integer(entry.get('item_id'), 'Item ID')
        po_line_id = integer(entry.get('operations_line_id'), 'Sales PO Line ID') if meta['po_mode'] == 'WITH_PO' else None
        if meta['po_mode'] == 'WITHOUT_PO' and entry.get('operations_line_id'):
            raise DeliveryNoteError('Items without a PO cannot contain fabricated PO line relationships.')
        identity = po_line_id or item_id
        if identity in seen:
            raise DeliveryNoteError('Each source item may appear only once. Add further quantities to its existing row.')
        seen.add(identity)
        rows.append({'item_id': item_id, 'operations_line_id': po_line_id,
            'delivery_note_line_id': integer(entry['delivery_note_line_id'], 'Delivery Note Line ID') if entry.get('delivery_note_line_id') else None,
            'quantity': integer(entry.get('quantity'), 'Delivery Note Qty', allow_zero=bool(note)),
            'source_fingerprint': entry.get('source_fingerprint')})
    if not any(row['quantity'] for row in rows):
        raise DeliveryNoteError('Keep at least one positive item; use Cancel Delivery Note to cancel outstanding quantities.')
    return meta, rows, reason


def _source_rows(user, meta, rows, *, note=None, lock=False):
    ids = sorted({row['item_id'] for row in rows})
    if lock:
        if meta['operations_order_id']:
            _load_locked_lines([row['operations_line_id'] for row in rows])
        list(db.session.scalars(select(Item).where(Item.id.in_(ids)).order_by(Item.id).with_for_update(read=True, of=Item)))
    existing = {line.id: line for line in db.session.scalars(select(DeliveryNoteLine).where(DeliveryNoteLine.delivery_note_id == note.id))} if note else {}
    preserved_items = {old.item_id for row in rows if (old := existing.get(row.get('delivery_note_line_id'))) and row['quantity'] <= old.effective_qty}
    stmt = select(Item).where(Item.id.in_(ids), or_(Item.is_active.is_(True), Item.id.in_(preserved_items)), item_cost_visibility_predicate(user))
    items = {item.id: item for item in db.session.scalars(stmt.execution_options(populate_existing=True))}
    if len(items) != len(ids): raise DeliveryNoteError('An item is inactive, unavailable or outside your authorized scope.')
    sources = {}; source_meta = None
    if meta['po_mode'] == 'WITH_PO':
        if note is None:
            from .source_metadata import po_metadata
            source_meta = po_metadata(user, meta['operations_order_id'])
            for key in ('customer_name', 'facility_name', 'area', 'city', 'destination'):
                meta[key] = source_meta[key]
            if not (meta['customer_name'] or meta['facility_name']):
                raise DeliveryNoteError('Record the actual customer or facility name on this Sales PO before issuing its Delivery Note.')
        sources = {line.id: line for line in db.session.scalars(_line_statement(user).where(
            OperationsOrderLine.operations_order_id == meta['operations_order_id'],
            OperationsOrderLine.id.in_([r['operations_line_id'] for r in rows])).options(*_options()).execution_options(populate_existing=True))}
        # Historical identity remains editable downwards even after a PO closes
        # or an item is retired. Increases and new rows still require eligibility.
        preserved_sources = {old.operations_order_line_id for row in rows if (old := existing.get(row.get('delivery_note_line_id'))) and row['quantity'] <= old.effective_qty}
        missing = preserved_sources - sources.keys()
        if missing:
            preserved=select(OperationsOrderLine).where(OperationsOrderLine.id.in_(missing),
                OperationsOrderLine.operations_order_id == meta['operations_order_id'])
            source_scope=operations_line_scope_predicate(user)
            if source_scope is not None:preserved=preserved.where(source_scope)
            sources.update({line.id: line for line in db.session.scalars(preserved.options(*_options()))})
        if len(sources) != len(rows): raise DeliveryNoteError('Select only active eligible lines from the selected Sales PO and your authorized scope.')
        tracking = tracking_quantity_snapshots_by_line_ids(sources)
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import unbilled_note_commitments_by_line_ids
        commitments = unbilled_note_commitments_by_line_ids(sources, exclude_note_ids=(note.id,) if note else ())
        booking_caps = None
        if meta['source_booking_header_id']:
            header = db.session.get(OperationsBookingHeader, meta['source_booking_header_id'])
            if not header or header.operations_order_id != meta['operations_order_id']:
                raise DeliveryNoteError('The selected booking does not belong to this Sales PO.')
            bookings = list(db.session.scalars(select(OperationsBooking).where(
                OperationsBooking.booking_header_id == header.id, OperationsBooking.status == 'AWAITING_DELIVERY')))
            booking_caps = defaultdict(int)
            for booking in bookings: booking_caps[booking.operations_entry_id] += int(booking.booked_qty)
            used = select(DeliveryNoteLine.operations_order_line_id, func.sum(DeliveryNoteLine.effective_qty)).join(DeliveryNote).where(
                DeliveryNote.source_booking_header_id == header.id, DeliveryNote.status == 'ACTIVE')
            if note: used = used.where(DeliveryNote.id != note.id)
            for line_id, quantity in db.session.execute(used.group_by(DeliveryNoteLine.operations_order_line_id)):
                booking_caps[line_id] -= int(quantity)
        for row in rows:
            source = sources[row['operations_line_id']]
            if source.item_id != row['item_id']: raise DeliveryNoteError('The item does not belong to the selected canonical PO line.')
            cap = max(0, int(tracking[source.id].remaining_qty) - int(commitments.get(source.id, 0)))
            if booking_caps is not None: cap = max(0, booking_caps.get(source.id, 0))
            old = existing.get(row.get('delivery_note_line_id'))
            if old:
                cap = max(cap, old.effective_qty)
            if row['quantity'] > cap:
                raise DeliveryNoteError(f'PO Line {source.line_number}: only {cap:,} units remain available for this Delivery Note after existing commitments.')
    prepared = []
    for row in rows:
        item = items[row['item_id']]; source = sources.get(row['operations_line_id'])
        context = {'item_id': str(item.id), 'item_code': item.item_code, 'item_name': item.item_name,
            'operations_line_id': str(source.id) if source else None,
            'po_number': source.order.external_po_number if source else None,
            'line_number': source.line_number if source else None,
            'customer_name': (source.facility_name or source.hospital) if source else meta['customer_name']}
        fingerprint = _fingerprint(context)
        submitted = row.get('source_fingerprint')
        if submitted is not None and (not isinstance(submitted, str) or not submitted.isascii() or not compare_digest(submitted, fingerprint)):
            raise DeliveryNoteError('An item or PO source changed. Reload the items before reviewing again.')
        prepared.append({**row, **context, 'source_fingerprint': fingerprint, 'item': item})
    if prepared and source_meta is not None:
        prepared[0]['source_po_metadata'] = source_meta
    return prepared


def _review(meta, prepared, *, note=None, lines=(), reason=None):
    prior = {line.id: line for line in lines}
    display = []
    for row in prepared:
        old = prior.get(row['delivery_note_line_id'])
        display.append({key: value for key, value in row.items() if key != 'item'} | {
            'quantity': str(row['quantity']), 'previous_qty': str(old.effective_qty if old else 0),
            'difference': str(row['quantity'] - (old.effective_qty if old else 0)),
            'delivery_note_line_id': str(old.id) if old else None})
    return {**meta, 'note_date': meta['note_date'].isoformat(), 'operations_order_id': str(meta['operations_order_id']) if meta['operations_order_id'] else None,
        'source_booking_header_id': str(meta['source_booking_header_id']) if meta['source_booking_header_id'] else None,
        'note_ref': note.note_ref if note else 'Assigned on confirmation', 'delivery_note_id': str(note.id) if note else None,
        'version': note.version if note else None, 'lines': display, 'item_count': sum(bool(r['quantity']) for r in prepared),
        'total_qty': str(sum(row['quantity'] for row in prepared)), 'reason': reason}


def preview(user, payload):
    authorize_notes(user, edit=True)
    meta, rows, reason = _normalise(payload)
    prepared = _source_rows(user, meta, rows)
    review = _review(meta, prepared)
    return {'review': review, 'review_token': review_token(user, 'delivery-note-create', review)}


def create(user, payload):
    authorize_notes(user, edit=True)
    meta, rows, reason = _normalise(payload)
    try: action, replay = begin_action(user, 'delivery_note_create', {'request_key': payload.get('request_key'), 'meta': meta, 'lines': rows})
    except ValueError as exc: raise DeliveryNoteError(str(exc)) from None
    if replay:
        load_note(user, action.result['delivery_note_id'])
        return dict(action.result)
    prepared = _source_rows(user, meta, rows, lock=True)
    review = _review(meta, prepared)
    validate_review_token(user, 'delivery-note-create', review, payload.get('review_token'))
    note = DeliveryNote(note_ref=next_reference('DN', business_today(), date_format='%y%m%d'),
        **meta, created_by=user.id, updated_by=user.id)
    db.session.add(note); db.session.flush()
    refs = iter(reserve_serial_references('DNL', len(prepared)))
    lines = []
    for row in prepared:
        line = DeliveryNoteLine(delivery_note_id=note.id, line_ref=next(refs), item_id=int(row['item_id']),
            operations_order_line_id=int(row['operations_line_id']) if row['operations_line_id'] else None,
            issued_qty=row['quantity'], item_code_snapshot=row['item_code'], item_name_snapshot=row['item_name'])
        db.session.add(line); lines.append(line)
    db.session.flush()
    history(note, user, 'DELIVERY_NOTE_CREATED', {}, {'document': review, 'lines': [_json_line(line) for line in lines]})
    result = {'delivery_note_id': str(note.id), 'note_ref': note.note_ref, 'version': note.version}
    action.result = result
    return result


def _amend_prepare(user, note_id, payload, *, lock=False):
    authorize_notes(user, edit=True)
    note, lines = load_note(user, note_id, lock=lock)
    if note.note_ref.startswith('CV-'):raise DeliveryNoteError('Use the Celiac request to review this assignment.')
    if note.status != 'ACTIVE': raise DeliveryNoteError('Cancelled Delivery Notes are read-only.')
    meta, rows, reason = _normalise(payload, note)
    prior = {line.id: line for line in lines}
    by_source = {(line.operations_order_line_id or line.item_id): line for line in lines}
    seen = set()
    for row in rows:
        old = by_source.get(row['operations_line_id'] or row['item_id'])
        if old:
            if row['delivery_note_line_id'] != old.id or row['item_id'] != old.item_id:
                raise DeliveryNoteError('The original Delivery Note item identity cannot be replaced.')
            if row['quantity'] + old.cancelled_qty > BIGINT_MAX: raise DeliveryNoteError('Quantity exceeds the supported range.')
            seen.add(old.id)
        elif row['delivery_note_line_id'] is not None:
            raise DeliveryNoteError('An item line belongs to a different Delivery Note.')
    for old in lines:
        if old.id not in seen:
            rows.append({'item_id': old.item_id, 'operations_line_id': old.operations_order_line_id,
                'delivery_note_line_id': old.id, 'quantity': 0, 'source_fingerprint': None})
    if len(rows) > MAX_LINES: raise DeliveryNoteError('The Delivery Note item limit has been exceeded.')
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import note_line_coverage
    covered = note_line_coverage(prior)
    from .models import DeliveryNotePOLinkPhysical,DeliveryNotePOLink
    from .po_links import active_predicate as active_po_link
    planned=dict(db.session.execute(select(DeliveryNotePOLinkPhysical.delivery_note_line_id,func.sum(DeliveryNotePOLinkPhysical.planned_qty))
        .join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkPhysical.link_id)
        .where(DeliveryNotePOLinkPhysical.delivery_note_line_id.in_(prior),active_po_link()).group_by(DeliveryNotePOLinkPhysical.delivery_note_line_id)).all())
    for row in rows:
        if row['delivery_note_line_id'] and row['quantity'] < int(planned.get(row['delivery_note_line_id'],0)):
            raise DeliveryNoteError('A revised note quantity cannot remove an existing planned PO source. Resolve the planned document relationship before reducing that source quantity.')
        old = prior.get(row['delivery_note_line_id'])
        if old and row['quantity'] < int(covered.get(old.id, 0)):
            raise DeliveryNoteError(f'{old.item_name_snapshot}: at least {covered[old.id]:,} units support recorded deliveries. Complete the authorized return or correction first.')
    if not any(row['quantity'] != (prior[row['delivery_note_line_id']].effective_qty if row['delivery_note_line_id'] else 0) for row in rows):
        raise DeliveryNoteError('No Delivery Note quantities changed.')
    prepared = _source_rows(user, meta, rows, note=note, lock=lock)
    return note, lines, meta, prepared, reason


def amendment_preview(user, note_id, payload):
    note, lines, meta, prepared, reason = _amend_prepare(user, note_id, payload)
    review = _review(meta, prepared, note=note, lines=lines, reason=reason)
    return {'review': review, 'review_token': review_token(user, 'delivery-note-amend', review)}


def amend(user, note_id, payload):
    authorize_notes(user, edit=True)
    try: action, replay = begin_action(user, 'delivery_note_amend', {'request_key': payload.get('request_key'), 'note_id': str(note_id),
        'expected_version': payload.get('expected_version'), 'reason': payload.get('reason'), 'lines': payload.get('lines')})
    except ValueError as exc: raise DeliveryNoteError(str(exc)) from None
    if replay:
        load_note(user, note_id); return dict(action.result)
    note, lines, meta, prepared, reason = _amend_prepare(user, note_id, payload, lock=True)
    review = _review(meta, prepared, note=note, lines=lines, reason=reason)
    validate_review_token(user, 'delivery-note-amend', review, payload.get('review_token'))
    before = [_json_line(line) for line in lines]; prior = {line.id: line for line in lines}
    refs = iter(reserve_serial_references('DNL', sum(1 for row in prepared if row['delivery_note_line_id'] is None and row['quantity'])))
    for row in prepared:
        old = prior.get(row['delivery_note_line_id'])
        if old: old.amendment_qty_delta = row['quantity'] + old.cancelled_qty - old.issued_qty
        elif row['quantity']:
            line = DeliveryNoteLine(delivery_note_id=note.id, line_ref=next(refs), item_id=int(row['item_id']),
                operations_order_line_id=int(row['operations_line_id']) if row['operations_line_id'] else None,
                issued_qty=row['quantity'], item_code_snapshot=row['item_code'], item_name_snapshot=row['item_name'])
            db.session.add(line); lines.append(line)
    note.version += 1; note.updated_by = user.id; note.updated_at = utcnow(); db.session.flush()
    event = history(note, user, 'DELIVERY_NOTE_AMENDED', {'lines': before}, {'lines': [_json_line(line) for line in lines], 'review': review}, reason)
    db.session.flush()
    result = {'delivery_note_id': str(note.id), 'note_ref': note.note_ref, 'version': note.version, 'history_id': str(event.id)}
    action.result = result; return result


def cancel(user, note_id, payload):
    authorize_notes(user, edit=True)
    if not isinstance(payload, dict): raise DeliveryNoteError('Provide cancellation information.')
    reason = text_value(payload.get('reason'), 'Cancellation reason', 4000, required=True)
    try: action, replay = begin_action(user, 'delivery_note_cancel', {'request_key': payload.get('request_key'), 'note_id': str(note_id),
        'expected_version': payload.get('expected_version'), 'reason': reason})
    except ValueError as exc: raise DeliveryNoteError(str(exc)) from None
    if replay:
        load_note(user, note_id); return dict(action.result)
    note, lines = load_note(user, note_id, lock=True)
    if note.note_ref.startswith('CV-'):raise DeliveryNoteError('Use the Celiac request to cancel this assignment.')
    if type(payload.get('expected_version')) is not int or payload['expected_version'] != note.version:
        raise DeliveryNoteError('This Delivery Note changed. Reload it before cancellation.')
    if note.status != 'ACTIVE': raise DeliveryNoteError('This Delivery Note is already cancelled.')
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import note_line_coverage
    coverage = note_line_coverage(line.id for line in lines)
    before = [_json_line(line) for line in lines]
    cancelled = 0
    for line in lines:
        amount = max(0, line.effective_qty - int(coverage.get(line.id, 0)))
        line.cancelled_qty += amount; cancelled += amount
    if not cancelled: raise DeliveryNoteError('All remaining quantities support recorded deliveries. Use the existing return or reconciliation workflow.')
    if not any(line.effective_qty for line in lines):
        note.status = 'CANCELLED'; note.cancelled_by = user.id; note.cancelled_at = utcnow(); note.cancellation_reason = reason
    note.version += 1; note.updated_by = user.id; note.updated_at = utcnow(); db.session.flush()
    event = history(note, user, 'DELIVERY_NOTE_CANCELLED' if note.status == 'CANCELLED' else 'DELIVERY_NOTE_UNDELIVERED_CANCELLED',
        {'lines': before}, {'lines': [_json_line(line) for line in lines], 'status': note.status}, reason)
    db.session.flush()
    result = {'delivery_note_id': str(note.id), 'note_ref': note.note_ref, 'version': note.version,
        'cancelled_qty': str(cancelled), 'history_id': str(event.id)}
    action.result = result; return result
