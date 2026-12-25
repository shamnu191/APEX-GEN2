"""Audited atomic revisions of existing Delivery Note PO connections.

The same authoritative reconciliation validator checks the proposed sources and
targets. Old connection, source and coverage identities remain intact; only the
old parent receives a revocation reference to the common correction ledger.
"""
from collections import defaultdict
from contextlib import contextmanager
from hashlib import sha256
import json

from sqlalchemy import select, func, or_, and_
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.workflow_actions import begin_action
from SIERRA_HEALTHCARE.app.modules.invoices.manual import review_token, validate_review_token
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import (
    DeliveryConnectionCorrection, DeliveryPhysical, DeliveryShipment, DeliveryCoverage,
    DeliveryReconciliation, DeliveryReconciliationPhysical, DeliveryReconciliationCoverage,
)
from .models import DeliveryNotePOLink, DeliveryNotePOLinkCoverage, DeliveryNotePOLinkPhysical
from .po_links import correcting
from .services import authorize_notes, integer, text_value, load_note, history, DeliveryNoteError


def _load(user, identity):
    authorize_notes(user, reconcile=True)
    identity = integer(identity, 'PO connection ID')
    link = db.session.get(DeliveryNotePOLink, identity, populate_existing=True)
    if link is None: raise DeliveryNoteError('This PO connection is unavailable.')
    note, unused = load_note(user, link.delivery_note_id)
    if note.status != 'ACTIVE' or link.revoked_correction_id is not None:
        raise DeliveryNoteError('This PO connection is no longer active. Review the current Delivery Note.')
    sources = list(db.session.scalars(select(DeliveryNotePOLinkPhysical).where(
        DeliveryNotePOLinkPhysical.link_id == link.id).order_by(DeliveryNotePOLinkPhysical.id)))
    targets = list(db.session.scalars(select(DeliveryNotePOLinkCoverage).where(
        DeliveryNotePOLinkCoverage.link_id == link.id).order_by(DeliveryNotePOLinkCoverage.id)))
    return link, note, sources, targets


def _credits(sources):
    physical = defaultdict(int); planned = defaultdict(int)
    for row in sources:
        if row.delivery_physical_id: physical[row.delivery_physical_id] += int(row.physical_qty)
        else: planned[row.delivery_note_line_id] += int(row.planned_qty)
    return dict(physical), dict(planned)


@contextmanager
def lookup_scope(user, identity, *, note_ids=()):
    """Current connection credit for server-side target search, scoped by ID."""
    link, note, sources, targets = _load(user, identity)
    if note_ids and set(map(int, note_ids)) != {note.id}:
        raise DeliveryNoteError('The PO connection belongs to a different Delivery Note.')
    physical, planned = _credits(sources)
    with correcting(link.id, physical_credits=physical, planned_credits=planned,target_credits={row.operations_order_line_id:int(row.covered_qty) for row in targets}):
        yield link


def context(user, identity):
    from .queries import physical_sources, planned_sources
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import note_po_physical_used_by_ids, unbilled_note_commitments_by_line_ids, note_po_link_overlap_credit
    link, note, recorded_sources, recorded_targets = _load(user, identity)
    physical_credit, planned_credit = _credits(recorded_sources)
    with correcting(link.id, physical_credits=physical_credit, planned_credits=planned_credit,target_credits={row.operations_order_line_id:int(row.covered_qty) for row in recorded_targets}):
        physical = physical_sources(user, [note.id]); planned = planned_sources(user, [note.id])
        used = note_po_physical_used_by_ids([int(row['delivery_physical_id']) for row in physical], include_excluded=True)
        for row in physical:
            source_id = int(row['delivery_physical_id'])
            row['po_available_qty'] = str(max(0, int(row['net_qty']) - max(0, used.get(source_id, 0) - physical_credit.get(source_id, 0))))
            row['available_qty'] = row['po_available_qty']
        ids = [row.operations_order_line_id for row in recorded_targets]
        tracking = tracking_quantity_snapshots_by_line_ids(ids)
        commitments = unbilled_note_commitments_by_line_ids(ids)
        overlap = note_po_link_overlap_credit([note.id], ids)
    source_by_id = {int(row['delivery_physical_id']): row for row in physical}
    planned_by_id = {int(row['delivery_note_line_id']): row for row in planned}
    sources = []; confirmed_sources = []
    for row in recorded_sources:
        if row.delivery_physical_id:
            current = source_by_id.get(row.delivery_physical_id)
            if current is None: continue
            source = {**current, 'id': str(row.id), 'line_ref': row.line_ref,
                'recorded_physical_qty': str(row.physical_qty),
                'physical_qty': str(min(int(row.physical_qty), int(current['po_available_qty'])))}
            confirmed_sources.append(source)
            if not link.planned: sources.append(source)
        else:
            current = planned_by_id.get(row.delivery_note_line_id)
            if current is None: continue
            sources.append({**current, 'id': str(row.id), 'line_ref': row.line_ref,
                'planned_qty': str(row.planned_qty), 'physical_qty': '0'})
    targets = []
    for row in recorded_targets:
        line = db.session.get(OperationsOrderLine, row.operations_order_line_id)
        capacity = int(tracking[line.id].remaining_qty) - int(commitments.get(line.id, 0)) + int(overlap.get(line.id, 0))
        targets.append({'id': str(row.id), 'line_ref': row.line_ref, 'operations_line_id': str(line.id),
            'operations_order_id': str(line.operations_order_id), 'line_number': line.line_number,
            'item_id': str(line.item_id), 'item_name': line.item.item_name, 'item_code': line.item.item_code,
            'nupco_code': line.item.nupco_code, 'nupco_shared_code':line.item.nupco_shared_code, 'covered_qty': str(row.covered_qty),
            'available_qty': str(max(0, capacity,int(row.covered_qty))), 'remaining_qty': str(tracking[line.id].remaining_qty)})
    origin = link.created_at.isoformat()
    if link.created_correction_id:
        correction = db.session.get(DeliveryConnectionCorrection, link.created_correction_id)
        origin = (correction.previous_values.get('connection') or {}).get('allocation_started_at') or origin
    connection = {'id': str(link.id), 'reference': link.link_ref, 'delivery_note_id': str(note.id),
        'note_ref': note.note_ref, 'operations_order_id': str(link.operations_order_id),
        'po_number': link.order.external_po_number, 'method': link.method, 'method_editable': True,
        'planned': bool(link.planned), 'sources': sources, 'targets': targets,
        'confirmed_sources': confirmed_sources, 'remarks': link.remarks,
        'created_at': link.created_at.isoformat(), 'allocation_started_at': origin, 'note_version': note.version}
    value = {'connection': connection, 'physical_sources': physical, 'planned_sources': planned}
    value['version'] = sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()
    return value


def _pin_existing_original_invoices(prepared, physical_ids, previous_po_line_ids):
    """A PO-only correction cannot silently orphan another Original connection."""
    if prepared['method'] != 'ORIGINAL' or not physical_ids: return
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_coverage_by_association
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutLine
    affected_items=select(TransferOutLine.item_id).join(DeliveryPhysical,DeliveryPhysical.transfer_out_line_id==TransferOutLine.id).where(DeliveryPhysical.id.in_(physical_ids))
    connection_ids = select(DeliveryReconciliationPhysical.reconciliation_id).where(
        DeliveryReconciliationPhysical.delivery_physical_id.in_(physical_ids))
    rows = list(db.session.execute(select(DeliveryReconciliationCoverage, InvoiceLine)
        .join(DeliveryReconciliation, DeliveryReconciliation.id == DeliveryReconciliationCoverage.reconciliation_id)
        .join(InvoiceLine, InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .where(DeliveryReconciliation.id.in_(connection_ids), DeliveryReconciliation.method == 'ORIGINAL',
            DeliveryReconciliation.revoked_correction_id.is_(None), Invoice.status == 'ACTIVE',InvoiceLine.item_id.in_(affected_items))))
    unused, effective = invoice_coverage_by_association({line.id for row, line in rows})
    target_ids = {row['operations_line_id'] for row in prepared['targets']}
    # Several PO connections can reserve distinct portions of the same item
    # pool. An invoice on another retained PO link is outside this revision.
    if any(effective.get(row.id, 0) and line.operations_order_line_id in previous_po_line_ids
            and line.operations_order_line_id not in target_ids for row, line in rows):
        raise DeliveryNoteError('An existing Original invoice connection retains another PO line. Correct that invoice reconciliation before changing this PO relationship, or use an applicable authorized Replacement correction.')


def _validate_confirmed_plan(user, prepared, confirmed):
    """Retain actual prior deliveries when correcting a partially fulfilled plan."""
    if not prepared.get('planned') or not confirmed: return
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import _physical_rows, validate_targets
    actual = _physical_rows([int(row['delivery_physical_id']) for row in confirmed])
    sources = [{**actual[int(row['delivery_physical_id'])], 'assigned_qty': row['physical_qty']}
        for row in confirmed if int(row['physical_qty']) > 0]
    if prepared['method'] == 'REPLACEMENT':
        validate_targets('REPLACEMENT', sources, [])
        return
    budgets = [{'item_id': row['item_id'], 'operations_order_line_id': row['operations_line_id'],
        'covered_qty': 0, 'remaining': row['qty']} for row in prepared['targets']]
    for source in sources:
        remaining = int(source['assigned_qty']); anchor = source.get('_anchor')
        for target in budgets:
            if target['item_id'] != int(source['item_id']) or (anchor and target['operations_order_line_id'] != anchor): continue
            amount = min(remaining, target['remaining']); target['covered_qty'] += amount; target['remaining'] -= amount; remaining -= amount
        if remaining: raise DeliveryNoteError('The corrected planned PO must retain sufficient matching quantity for its already confirmed Original deliveries.')
    validate_targets('ORIGINAL', sources, budgets)


def _prepare(user, payload, *, lock=False):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import prepare_reconciliation
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import lock_transfer_reconciliation
    link, note, old_sources, old_targets = _load(user, payload.get('po_connection_id'))
    if payload.get('delivery_note_id') and integer(payload['delivery_note_id'],'Delivery Note ID')!=note.id:
        raise DeliveryNoteError('This PO connection belongs to another Delivery Note.')
    reason = text_value(payload.get('reason'), 'PO correction reason', 4000, required=True)
    transfer_ids = list(db.session.scalars(select(DeliveryShipment.transfer_out_id).join(DeliveryPhysical,
        DeliveryPhysical.shipment_id == DeliveryShipment.id).where(DeliveryPhysical.delivery_note_id == note.id).distinct()))
    if lock: lock_transfer_reconciliation(transfer_ids)
    credits, planned_credits = _credits(old_sources)
    old_po_ids = [row.operations_order_line_id for row in old_targets]
    if bool(any(row.get('delivery_note_line_id') for row in payload.get('sources', []) if isinstance(row, dict))) != bool(link.planned):
        raise DeliveryNoteError('Keep the existing planned or confirmed source stage when correcting this PO relationship. Its recorded physical deliveries remain intact.')
    with correcting(link.id, physical_credits=credits, planned_credits=planned_credits,target_credits={row.operations_order_line_id:int(row.covered_qty) for row in old_targets}):
        prepared = prepare_reconciliation(user, {**payload, 'reason': reason}, target='PO', purpose='CONNECT', lock=lock, extra_line_ids=old_po_ids)
    if set(prepared['notes']) != {note.id}: raise DeliveryNoteError('Correct only the actual source Delivery Note of this PO connection.')
    if len({row['line'].operations_order_id for row in prepared['targets']})!=1:
        raise DeliveryNoteError('Choose one actual Sales PO for this revised connection.')
    if lock:
        link = db.session.scalar(select(DeliveryNotePOLink).where(DeliveryNotePOLink.id == link.id).with_for_update().execution_options(populate_existing=True))
        if link.revoked_correction_id is not None: raise DeliveryNoteError('This PO connection was already corrected in another session.')
    before = context(user, link.id)
    if not payload.get('expected_version') or payload['expected_version'] != before['version']:
        raise DeliveryNoteError('This PO connection or its source quantities changed. Reload its current values before confirming.')
    physical_ids = set(credits)
    physical_ids.update(row['physical_id'] for row in prepared['sources'] if row.get('physical_id'))
    # An unrelated item/PO relationship on the same note is outside this edit.
    # Only this plan's exact original source lines may add related real pools.
    if planned_credits:
        related_shipments=select(DeliveryCoverage.shipment_id).where(
            DeliveryCoverage.delivery_note_line_id.in_(planned_credits),DeliveryCoverage.revoked_correction_id.is_(None))
        exact_coverages=select(DeliveryCoverage.id).where(DeliveryCoverage.delivery_note_line_id.in_(planned_credits),DeliveryCoverage.revoked_correction_id.is_(None))
        physical_ids.update(db.session.scalars(select(DeliveryPhysical.id).where(
            DeliveryPhysical.delivery_note_id==note.id,or_(DeliveryPhysical.original_coverage_id.in_(exact_coverages),
                and_(DeliveryPhysical.original_coverage_id.is_(None),DeliveryPhysical.shipment_id.in_(related_shipments))))))
    with correcting(link.id, physical_credits=credits, planned_credits=planned_credits,target_credits={row.operations_order_line_id:int(row.covered_qty) for row in old_targets}):
        _validate_confirmed_plan(user, prepared, before['connection']['confirmed_sources'])
        _pin_existing_original_invoices(prepared, physical_ids, set(old_po_ids))
    review = {**prepared['review'], 'po_connection_id': str(link.id), 'expected_version': before['version'],
        'previous_connection': before['connection'], 'correction_reason': reason,
        'preserved_confirmed_sources': before['connection']['confirmed_sources'] if link.planned else []}
    return link, note, prepared, before, review


def preview(user, payload):
    link, note, prepared, before, review = _prepare(user, payload)
    return {'review': review, 'review_token': review_token(user, 'delivery-note-po-correction', review)}


def _refresh_commitment_relationships(user, note_id):
    """Reassociate exact existing invoice promises, without a financial posting."""
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _record_financial_commitment_releases
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_coverage_by_association
    ids = select(DeliveryReconciliationPhysical.reconciliation_id).join(DeliveryPhysical,
        DeliveryPhysical.id == DeliveryReconciliationPhysical.delivery_physical_id).where(DeliveryPhysical.delivery_note_id == note_id)
    for reconciliation in db.session.scalars(select(DeliveryReconciliation).where(
            DeliveryReconciliation.id.in_(ids), DeliveryReconciliation.revoked_correction_id.is_(None)).order_by(DeliveryReconciliation.id)):
        coverage = list(db.session.scalars(select(DeliveryReconciliationCoverage).where(DeliveryReconciliationCoverage.reconciliation_id == reconciliation.id)))
        unused, effective = invoice_coverage_by_association([row.invoice_line_id for row in coverage])
        targets = []
        for row in coverage:
            line = db.session.get(InvoiceLine, row.invoice_line_id)
            if line.invoice.status == 'ACTIVE' and effective.get(row.id, 0):
                targets.append({'invoice_line_id': line.id, 'operations_line_id': line.operations_order_line_id,
                    'qty': effective[row.id], 'note_id': note_id})
        if targets: _record_financial_commitment_releases(reconciliation, {'notes': {note_id}, 'targets': targets})


def confirm(user, payload):
    authorize_notes(user, reconcile=True)
    action, replay = begin_action(user, 'delivery_note_po_connection_correction', payload)
    if replay:
        load_note(user, action.result['delivery_note_id'])
        return dict(action.result)
    link, note, prepared, before, review = _prepare(user, payload, lock=True)
    validate_review_token(user, 'delivery-note-po-correction', review, payload.get('review_token'))
    correction = DeliveryConnectionCorrection(correction_ref=next_serial_reference('DCC'), scope_kind='DELIVERY_NOTE',
        delivery_note_id=note.id, actor_id=user.id, actor_name=user.username, reason=review['correction_reason'],
        previous_values={'connection': before['connection']}, new_values={})
    db.session.add(correction); db.session.flush()
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import save_po_links
    prepared['reuse_plan'] = None
    new_links = save_po_links(user, prepared, created_correction_id=correction.id)
    if len(new_links) != 1: raise DeliveryNoteError('A PO correction must produce one explicit revised relationship.')
    revised = new_links[0]
    if prepared.get('planned'):
        for source in before['connection']['confirmed_sources']:
            if int(source['physical_qty']) > 0:
                db.session.add(DeliveryNotePOLinkPhysical(line_ref=next_serial_reference('DNPF'), link_id=revised.id,
                    delivery_physical_id=int(source['delivery_physical_id']), physical_qty=int(source['physical_qty'])))
    link.revoked_correction_id = correction.id
    db.session.flush()
    _refresh_commitment_relationships(user, note.id)
    note.version += 1; note.updated_by = user.id; note.updated_at = utcnow()
    db.session.flush()
    after = context(user, revised.id)['connection']
    correction.new_values = {'connection': after, 'review': review}
    history(note, user, 'PO_CONNECTION_CORRECTED', {'connection': before['connection']},
        {'connection': after, 'correction_id': str(correction.id), 'reference': correction.correction_ref}, review['correction_reason'])
    result = {'delivery_note_id': str(note.id), 'note_ref': note.note_ref, 'version': note.version,
        'correction_id': str(correction.id), 'reference': correction.correction_ref,
        'previous_po_connection_id': str(link.id), 'po_connection_id': str(revised.id),
        'link_ids': [str(revised.id)], 'note_ids': [str(note.id)], 'message': 'PO connection updated. Physical deliveries and invoice financial quantities are preserved.'}
    action.result = result
    return result
