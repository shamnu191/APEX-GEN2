"""Planned PO relationships for real issued but still undelivered note lines.

These records never enter the physical delivery or invoice coverage ledgers.
The existing PO-link identity and its source-assignment identity are reused.
"""
from collections import defaultdict
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.manual import _line_statement, _options
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from .models import DeliveryNoteLine
from .services import authorize_notes, integer, text_value, DeliveryNoteError


def prepare(user, payload, *, lock=False, extra_line_ids=()):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _load_sources, _rows, _norm
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import validate_targets
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import unbilled_note_commitments_by_line_ids, note_po_link_overlap_credit
    from .queries import planned_sources
    from .po_links import current_scope
    authorize_notes(user, reconcile=True)
    method = str(payload.get('method') or '').upper()
    if method not in ('ORIGINAL', 'REPLACEMENT'):
        raise DeliveryNoteError('Choose Original or Replacement reconciliation.')
    reason = text_value(payload.get('reason'), 'PO connection reason', 4000, required=method == 'REPLACEMENT') or 'Planned original PO connection.'
    selections = {}
    for raw in _rows(payload.get('sources'), 'Planned Delivery Note sources'):
        if raw.get('delivery_physical_id') or raw.get('physical_qty'):
            raise DeliveryNoteError('Assign planned note quantities separately from confirmed physical deliveries.')
        identity = integer(raw.get('delivery_note_line_id'), 'Delivery Note line ID')
        if identity in selections: raise DeliveryNoteError('Select each Delivery Note line once.')
        selections[identity] = integer(raw.get('planned_qty'), 'Planned quantity')
    lines = list(db.session.scalars(select(DeliveryNoteLine).where(DeliveryNoteLine.id.in_(selections))))
    if len(lines) != len(selections): raise DeliveryNoteError('Select actual issued Delivery Note lines.')
    note_ids = sorted({line.delivery_note_id for line in lines})
    raw_targets = []; seen = set()
    for raw in _rows(payload.get('targets'), 'Planned PO coverage'):
        identity = integer(raw.get('operations_line_id'), 'Sales PO line ID')
        owner = integer(raw['delivery_note_id'], 'Delivery Note ID') if raw.get('delivery_note_id') else None
        if owner and owner not in note_ids: raise DeliveryNoteError('PO coverage must belong to a selected Delivery Note.')
        if (identity, owner) in seen: raise DeliveryNoteError('Combine duplicate PO coverage rows.')
        seen.add((identity, owner))
        raw_targets.append({'id': identity, 'note_id': owner, 'qty': integer(raw.get('covered_qty'), 'PO coverage quantity')})
    ids = {row['id'] for row in raw_targets}
    documents, unused = _load_sources(user, [{'kind': 'DELIVERY_NOTE', 'id': identity} for identity in note_ids],
        lock=lock, extra_line_ids=set(ids)|set(extra_line_ids), validate_delivery=False)
    notes = {identity: documents[('DELIVERY_NOTE', identity)] for identity in note_ids}
    available = {int(row['delivery_note_line_id']): row for row in planned_sources(user, note_ids)}
    po_lines = {line.id: line for line in db.session.scalars(_line_statement(user).where(OperationsOrderLine.id.in_(ids)).options(*_options()))}
    if len(po_lines) != len(ids): raise DeliveryNoteError('Select eligible Sales PO lines within your authorized scope.')
    sources = []; budgets = defaultdict(int)
    for line in sorted(lines, key=lambda row: row.id):
        row = available.get(line.id); quantity = selections[line.id]
        if row is None or quantity > int(row['available_qty']):
            raise DeliveryNoteError('A planned quantity is already connected, delivered or no longer available.')
        source = {'delivery_note_line_id': line.id, 'physical_id': None, 'note_id': line.delivery_note_id,
            'qty': quantity, 'item_id': line.item_id, 'item_name': line.item_name_snapshot, 'item_code': line.item_code_snapshot,
            'note_ref': notes[line.delivery_note_id].note_ref, 'available_qty': int(row['available_qty']),
            'operations_line_id': line.operations_order_line_id}
        sources.append(source); budgets[(line.delivery_note_id, line.item_id)] += quantity
    tracking = tracking_quantity_snapshots_by_line_ids(ids)
    commitments = unbilled_note_commitments_by_line_ids(ids)
    overlap = note_po_link_overlap_credit(note_ids, ids)
    targets = []; totals = defaultdict(int)
    for raw in raw_targets:
        line = po_lines[raw['id']]; totals[line.id] += raw['qty']
        capacity = int(tracking[line.id].remaining_qty) - int(commitments.get(line.id, 0)) + int(overlap.get(line.id, 0))
        capacity=max(capacity,current_scope().target_credits.get(line.id,0))
        if totals[line.id] > max(0, capacity): raise DeliveryNoteError('Planned PO coverage exceeds the current applicable PO quantity.')
        targets.append({'line': line, 'operations_line_id': line.id, 'item_id': line.item_id,
            'item_name': line.item.item_name, 'item_code': line.item.item_code, 'line_ref': line.line_number,
            'document_ref': line.order.external_po_number, 'note_id': raw['note_id'], 'qty': raw['qty'],
            'outstanding_qty': max(0, capacity), 'version': str(line.updated_at)})
    # Shared validator preserves exact Original item/PO authority. There are no
    # real physical IDs here, and these values are never used by invoice actions.
    validate_targets(method, [{'delivery_note_id': str(row['note_id']), 'item_id': row['item_id'],
        'assigned_qty': row['qty'], 'method': 'ORIGINAL', '_anchor': row['operations_line_id'],
        '_anchor_independent': False} for row in sources], [{'item_id': row['item_id'],
        'operations_order_line_id': row['operations_line_id'], 'covered_qty': row['qty']} for row in targets])
    ownership = []
    for row in targets:
        owners = [row['note_id']] if row['note_id'] else note_ids
        if method == 'REPLACEMENT' and len(owners) > 1:
            raise DeliveryNoteError('Choose the source Delivery Note for each planned Replacement PO coverage row.')
        remaining = row['qty']
        for owner in owners:
            amount = remaining if method == 'REPLACEMENT' else min(remaining, budgets[(owner, row['item_id'])])
            if amount:
                ownership.append({**row, 'note_id': owner, 'qty': amount}); remaining -= amount
                if method == 'ORIGINAL': budgets[(owner, row['item_id'])] -= amount
        if remaining: raise DeliveryNoteError('Select sufficient matching planned Original quantities.')
    if {row['note_id'] for row in ownership} != set(note_ids):
        raise DeliveryNoteError('Each selected planned Delivery Note requires explicit PO coverage.')
    review = {'target': 'PO', 'purpose': 'CONNECT', 'method': method, 'planned': True, 'reason': reason,
        'physical_qty': '0', 'planned_qty': str(sum(selections.values())), 'covered_qty': str(sum(row['qty'] for row in targets)),
        'customer_name': next(iter(notes.values())).customer_name, 'note_credits': {}, 'booking_header_id': None,
        'sources': [{'delivery_note_line_id': str(row['delivery_note_line_id']), 'delivery_physical_id': None,
            'delivery_note_id': str(row['note_id']), 'note_ref': row['note_ref'], 'item_id': str(row['item_id']),
            'item_name': row['item_name'], 'item_code': row['item_code'], 'physical_qty': '0',
            'planned_qty': str(row['qty']), 'available_qty': str(row['available_qty']),
            'note_version': notes[row['note_id']].version} for row in sources],
        'targets': [{'operations_line_id': str(row['operations_line_id']), 'delivery_note_id': str(row['note_id']),
            'item_id': str(row['item_id']), 'item_name': row['item_name'], 'item_code': row['item_code'],
            'line_ref': row['line_ref'], 'document_ref': row['document_ref'], 'covered_qty': str(row['qty']),
            'outstanding_qty': str(row['outstanding_qty']), 'version': row['version']} for row in ownership]}
    return {'sources': sources, 'targets': targets, 'target_ownership': ownership, 'notes': notes,
        'method': method, 'reason': reason, 'target': 'PO', 'purpose': 'CONNECT', 'planned': True,
        'customer_key': _norm(next(iter(notes.values())).customer_name), 'review': review,
        'note_credits': {}, 'booking_header_id': None}
