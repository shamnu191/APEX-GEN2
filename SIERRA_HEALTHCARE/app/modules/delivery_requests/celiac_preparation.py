"""Celiac response preparation backed by exact canonical in-place Holding claims.

This is a response workflow, never a second stock ledger. Holding positions own
physical reservations; these rows identify which part of that pool a response
may use. The existing offer, coverage, PO commitment and acceptance services own
all final business transitions. Callers commit or roll back the whole action.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import json
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload, lazyload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .models import (CeliacResponsePreparation as Preparation, CeliacResponseAllocation as Claim,
    DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferAllocationLine, DeliveryRequestOfferLine,
    DELIVERY_REQUEST_REVISION, current_cycle_offer, active_offer_header_predicate)
from .preparation import (EDITABLE, NOT_SELECTED, _authorized_request, _context_lines, _quantity,
    _rows, _error, _canonical_payload, preparation_data)
from .group_rules import MAX_BIGINT
from .request_quantities import response_requested_quantity


def active_celiac_claims_statement(*, position_ids=None, exclude_preparation_id=None, exclude_claim_ids=None):
    """One bounded aggregate reused by every pool availability/release operation."""
    preparing = and_(Preparation.status == 'PREPARING', DeliveryRequest.status.in_(tuple(EDITABLE)))
    pending = and_(Preparation.status == 'SUBMITTED', DeliveryRequestOffer.celiac_holding_response.is_(True),
        active_offer_header_predicate())
    stmt = (select(Claim.holding_position_id, func.sum(Claim.quantity).label('quantity'))
        .join(Preparation, Preparation.id == Claim.preparation_id)
        .join(DeliveryRequest, DeliveryRequest.id == Preparation.delivery_request_id)
        .outerjoin(DeliveryRequestOffer, DeliveryRequestOffer.id == Preparation.offer_id)
        .where(Claim.released_at.is_(None), Preparation.workflow_cycle == DeliveryRequest.workflow_cycle,
            DeliveryRequest.request_type == 'CELIAC', or_(preparing, pending))
        .group_by(Claim.holding_position_id))
    if position_ids is not None:
        stmt = stmt.where(Claim.holding_position_id.in_(position_ids))
    if exclude_preparation_id is not None:
        stmt = stmt.where(Preparation.id != int(exclude_preparation_id))
    if exclude_claim_ids:
        stmt = stmt.where(Claim.id.not_in(tuple(int(value) for value in exclude_claim_ids)))
    return stmt


def uses_holding_workflow(row):
    """New/pool-backed Celiac replies only; untouched legacy revisions stay intact."""
    offer = current_cycle_offer(row)
    return bool(row.is_celiac and (offer is None or offer.celiac_holding_response))


def _prep(row, *, lock=False):
    stmt = select(Preparation).where(Preparation.delivery_request_id == row.id,
        Preparation.workflow_cycle == row.workflow_cycle).options(lazyload('*'))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return db.session.scalar(stmt)


def _claims(prep, *, lock=False):
    if prep is None:
        return []
    stmt = (select(Claim).where(Claim.preparation_id == prep.id, Claim.released_at.is_(None))
        .options(lazyload('*'), joinedload(Claim.item)).order_by(Claim.id))
    if lock:
        stmt = stmt.with_for_update(of=Claim).execution_options(populate_existing=True)
    return list(db.session.scalars(stmt).unique())


def _selection(prep):
    return list((prep.state or {}).get('selection') or []) if prep is not None else []


def shortage_decision(selection, covered_qty):
    """Read one explicit shortage without inventing a decision for unprepared stock.

    The existing preparation record and requested-line identity own this data.
    Older saved nonblank reasons remain legitimate draft decisions; a missing or
    empty historical reason never confirms a shortage. New snapshots are valid
    only for the exact requested coverage and stock coverage that were confirmed.
    """
    try:
        required = _quantity(selection.get('qty_to_cover'), 'Qty to Cover')
        covered = _quantity(covered_qty, 'Covered Qty', zero=True)
    except (ValueError, TypeError, AttributeError):
        return None
    remaining = required - covered
    if remaining <= 0:
        return None
    if 'shortage' not in selection:
        reason = selection.get('unable_reason')
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 2000:
            return None
        return {'required_qty': str(required), 'covered_qty': str(covered),
            'quantity': str(remaining), 'reason': reason.strip(),
            'confirmed_by_user_id': None, 'confirmed_at': None, 'legacy': True}
    saved = selection.get('shortage')
    if not isinstance(saved, dict):
        return None
    reason = saved.get('reason')
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 2000:
        return None
    try:
        unchanged = (_quantity(saved.get('required_qty'), 'Confirmed required quantity') == required
            and _quantity(saved.get('covered_qty'), 'Confirmed coverage', zero=True) == covered
            and _quantity(saved.get('quantity'), 'Confirmed shortage') == remaining)
    except (ValueError, TypeError):
        return None
    if not unchanged:
        return None
    return {**saved, 'required_qty': str(required), 'covered_qty': str(covered),
        'quantity': str(remaining), 'reason': reason.strip(), 'legacy': bool(saved.get('legacy', False))}


def _preparation_state(selected, covered):
    required = int(selected['qty_to_cover'])
    decision = shortage_decision(selected, covered)
    if covered >= required:
        state = 'FULLY_ALLOCATED'
    elif decision is not None:
        state = 'PARTIAL_SUPPLY' if covered else 'UNABLE_TO_SUPPLY'
    else:
        state = 'PARTIALLY_ALLOCATED' if covered else 'AWAITING_ALLOCATION'
    return {'required_qty': str(required), 'remaining_qty': str(max(0, required - covered)),
        'preparation_state': state, 'unable_confirmed': decision is not None,
        'unable_qty': decision['quantity'] if decision else '0',
        'unable_reason': decision['reason'] if decision else ''}


def _clear_shortage(prep, request_line_id):
    """A changed allocation invalidates only its own confirmed shortage snapshot."""
    rid = int(request_line_id)
    values = []
    previous = None
    for selected in _selection(prep):
        if int(selected['request_line_id']) == rid:
            if selected.get('shortage') is not None or str(selected.get('unable_reason') or '').strip():
                previous = {'request_line_id': str(rid), 'shortage': selected.get('shortage'),
                    'unable_reason': selected.get('unable_reason') or ''}
            selected = {**selected, 'shortage': None, 'unable_reason': ''}
        values.append(selected)
    prep.state = {**(prep.state or {}), 'selection': values}
    return previous


def _summary(prep, lines):
    claims = _claims(prep)
    requested = {int(line.id): line for line in lines}
    groups, totals = {}, defaultdict(lambda: {'actual': 0, 'covered': 0})
    for claim in claims:
        gid = int(claim.group_anchor_id or claim.id)
        group = groups.setdefault(gid, {'id': str(gid), 'request_line_id': str(claim.request_line_id),
            'item_id': str(claim.item_id), 'item_name': claim.item.item_name, 'item_code': claim.item.item_code,
            'quantity': 0, 'covered_qty': 0, 'method': claim.selection_method, 'position_count': 0,
            'supply_type': 'Original' if claim.item_id == requested[claim.request_line_id].item_id else 'Replacement'})
        group['quantity'] += int(claim.quantity)
        group['covered_qty'] += int(claim.covered_qty)
        group['position_count'] += 1
        totals[int(claim.request_line_id)]['actual'] += int(claim.quantity)
        totals[int(claim.request_line_id)]['covered'] += int(claim.covered_qty)
    for group in groups.values():
        group['quantity'], group['covered_qty'] = str(group['quantity']), str(group['covered_qty'])
    total_rows = []
    for selection in _selection(prep):
        rid = int(selection['request_line_id'])
        total = totals[rid]
        total_rows.append({'request_line_id': str(rid), 'actual_qty': str(total['actual']),
            'covered_qty': str(total['covered']), **_preparation_state(selection, total['covered'])})
    return list(groups.values()), total_rows


def data(request_id, actor, *, po_id=None, _row=None):
    row = _row if _row is not None else _authorized_request(request_id, actor)
    if row.status not in EDITABLE:
        raise _error('This Celiac response is no longer editable.', status=409)
    result = preparation_data(request_id, actor, po_id=po_id, _request_row=row)
    if not uses_holding_workflow(row):
        raise _error('This request uses its existing Warehouse response workflow.', status=409)
    prep = _prep(row)
    allocations, totals = _summary(prep, row.lines)
    by_line = {value['request_line_id']: value for value in totals}
    selections = [{**selected, **{key: value for key, value in by_line[str(selected['request_line_id'])].items()
        if key not in {'request_line_id', 'actual_qty', 'covered_qty'}}} for selected in _selection(prep)]
    shortages = [{**value, 'quantity': value['unable_qty'], 'reason': value['unable_reason']}
        for value in totals if value['unable_confirmed']]
    state = prep.state if prep else {}
    result.update(celiac_holding_workflow=True, preparation={
        'id': str(prep.id) if prep else None, 'version': int(prep.version) if prep else 0,
        'status': prep.status if prep else 'PREPARING', 'selection': selections,
        'timing': state.get('timing'), 'remarks': state.get('remarks', ''),
        'allocations': allocations, 'totals': totals, 'shortages': shortages})
    return result


def _operation(payload, action):
    if not isinstance(payload, dict):
        raise _error('A complete Celiac response action is required.')
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise _error('Reload the current preparation version.', status=409)
    try:
        key = str(UUID(str(payload.get('operation_key'))))
    except (ValueError, TypeError, AttributeError):
        raise _error('A unique action identity is required. Please retry the action.') from None
    fingerprint = sha256(json.dumps({'action': action, 'payload': payload}, sort_keys=True,
        separators=(',', ':'), ensure_ascii=True).encode('utf8')).hexdigest()
    return version, key, fingerprint


def _begin(request_id, actor, payload, action):
    version, key, fingerprint = _operation(payload, action)
    extra_po = payload.get('po_id') if action == 'selection' else None
    row = _authorized_request(request_id, actor, lock=True, editable=False, extra_po_id=extra_po)
    if not uses_holding_workflow(row):
        raise _error('This request uses its existing Warehouse response workflow.', status=409)
    prep = _prep(row, lock=True)
    if prep is not None:
        prior = db.session.scalar(select(AuditEvent).where(AuditEvent.entity_type == 'celiac_response_preparation',
            AuditEvent.entity_id == prep.id, AuditEvent.actor_id == actor.id,
            AuditEvent.action == 'celiac_preparation_updated',
            AuditEvent.event_metadata['operation_key'].astext == key).order_by(AuditEvent.id.desc()).limit(1))
        if prior is not None:
            if (prior.event_metadata or {}).get('fingerprint') != fingerprint:
                raise _error('This action identity was already used for different changes.', status=409)
            return row, prep, True
    if row.status not in EDITABLE:
        raise _error('This Celiac response is no longer editable.', status=409)
    if version != (int(prep.version) if prep else 0):
        raise _error('The preparation was changed in another session. Reload it before continuing.', status=409)
    if prep is None:
        prep = Preparation(delivery_request_id=row.id, workflow_cycle=row.workflow_cycle,
            version=1, status='PREPARING', state={}, created_by_user_id=actor.id, updated_by_user_id=actor.id)
        db.session.add(prep)
        db.session.flush()
    elif prep.status != 'PREPARING':
        if row.status != DELIVERY_REQUEST_REVISION or prep.status != 'SUBMITTED':
            raise _error('This prepared response has already been finalized.', status=409)
        prep.status = 'PREPARING'
        prep._revalidating_revision = True
    prep._operation = (version, key, fingerprint, action)
    return row, prep, False


def _finish(row, prep, actor, *, metadata=None):
    version, key, fingerprint, action = prep._operation
    if getattr(prep, '_revalidating_revision', False):
        try:
            validate_claims(row, prep, actor, lock=True)
        except ValueError:
            if action != 'remove_allocation':
                raise
            # A returned response may contain several expired/removed sources.
            # Explicitly removing one must not be blocked by another stale row.
            # Retain the unrevalidated proposal as inactive history until all
            # remaining claims pass the same locked eligibility proof.
            prep.status = 'SUBMITTED'
            metadata = {**(metadata or {}), 'remaining_allocations_require_revalidation': True}
    prep.version = version + 1
    prep.updated_at, prep.updated_by_user_id = utcnow(), int(actor.id)
    add_audit_event(module='delivery_requests', action='celiac_preparation_updated',
        summary=f'{row.request_ref}: Celiac response {action}.', entity_type='celiac_response_preparation',
        entity_id=prep.id, reference=row.request_ref, actor_id=actor.id,
        metadata={'operation_key': key, 'fingerprint': fingerprint, 'operation': action,
            'version': prep.version, 'delivery_request_id': row.id, 'workflow_cycle': row.workflow_cycle,
            **(metadata or {})})
    db.session.flush()


def _remarks(value):
    if value is not None and (not isinstance(value, str) or len(value.strip()) > 4000):
        raise _error('Warehouse Reply Remarks must be text of 4,000 characters or fewer.')
    return (value or '').strip()


def save_selection(request_id, actor, payload):
    row, prep, replay = _begin(request_id, actor, payload, 'selection')
    if replay:
        return data(request_id, actor, _row=row)
    selected = _rows(payload.get('selection'), 'Selected requested lines', required=True)
    before_lines, _selected_po, locked = _context_lines(row, actor, payload.get('po_id'))
    if not before_lines:
        raise _error('Select the applicable Celiac Sales PO first.')
    allowed_keys = {value['key'] for value in before_lines}
    if not locked:
        from .celiac import select_celiac_purchase_order
        row = select_celiac_purchase_order(request_id=row.id, po_id=payload.get('po_id'), actor_user=actor,
            _defer_prepared_line_check=True)
    actual = {f'request:{line.id}': line for line in row.lines}
    actual.update({f'po:{line.operations_entry_id}': line for line in row.lines})
    previous_choices = {int(value['request_line_id']): value for value in _selection(prep)}
    normalized, used = [], set()
    for value in selected:
        key = value.get('key') or f"request:{value.get('request_line_id')}"
        if key not in allowed_keys or key not in actual or int(actual[key].id) in used:
            raise _error('Select each actual requested PO line once.')
        line = actual[key]
        used.add(int(line.id))
        requested = response_requested_quantity(line)
        qty = _quantity(value.get('qty_to_cover', requested), 'Qty to Cover')
        if qty > requested:
            raise _error(f'{line.item.item_name}: Qty to Cover exceeds Requested Qty.')
        if not row.effective_replacement_allowed and qty != requested:
            raise _error('Original Only requested coverage must retain its original quantity.')
        replacement = value.get('replacement_allowed', False)
        if not isinstance(replacement, bool):
            raise _error('Choose a valid line replacement permission.')
        if replacement and not row.effective_replacement_allowed:
            raise _error('The requester did not permit replacement stock.', status=403)
        normalized.append({'key': f'request:{line.id}', 'request_line_id': str(line.id),
            'qty_to_cover': str(qty), 'replacement_allowed': replacement,
            'shortage': None, 'unable_reason': ''})
    by_id = {int(value['request_line_id']): value for value in normalized}
    totals = defaultdict(int)
    for claim in _claims(prep, lock=True):
        selection = by_id.get(int(claim.request_line_id))
        if selection is None:
            raise _error('Remove the prepared allocations explicitly before deselecting their requested line.', status=409)
        if not selection['replacement_allowed'] and claim.item_id != actual[f'request:{claim.request_line_id}'].item_id:
            raise _error('This line already has replacement stock. Remove or edit that allocation before selecting Original Only.', status=409)
        totals[int(claim.request_line_id)] += int(claim.covered_qty)
    if any(total > int(by_id[rid]['qty_to_cover']) for rid, total in totals.items()):
        raise _error('Prepared coverage exceeds the new Qty to Cover. Edit or remove the affected allocations first.', status=409)
    cleared_shortages = []
    for rid, previous in previous_choices.items():
        decision = shortage_decision(previous, totals[rid])
        current = by_id.get(rid)
        if decision and current is not None and int(previous['qty_to_cover']) == int(current['qty_to_cover']):
            current['shortage'] = decision
            current['unable_reason'] = decision['reason']
        elif previous.get('shortage') is not None or str(previous.get('unable_reason') or '').strip():
            cleared_shortages.append({'request_line_id': str(rid), 'shortage': previous.get('shortage'),
                'unable_reason': previous.get('unable_reason') or ''})
    for line in row.lines:
        line.warehouse_replacement_allowed = bool(by_id.get(int(line.id), {}).get('replacement_allowed', False))
    prep.state = {**(prep.state or {}), 'selection': normalized}
    _finish(row, prep, actor, metadata={'selection': normalized, 'cleared_shortages': cleared_shortages,
        'physical_movement': False})
    return data(request_id, actor, _row=row)


def save_timing(request_id, actor, payload):
    row, prep, replay = _begin(request_id, actor, payload, 'timing')
    if not replay:
        if not _selection(prep):
            raise _error('Select the requested items first.')
        from .delivery_timing import validate_delivery_confirmation, serialize_window
        validated = validate_delivery_confirmation(row, {'delivery_confirmation': payload.get('delivery_timing')})
        raw = {'choice': validated['choice'], 'reason': validated['reason'], **serialize_window(validated['confirmed'])}
        prep.state = {**(prep.state or {}), 'timing': raw,
            'remarks': _remarks(payload.get('remarks', (prep.state or {}).get('remarks')))}
        _finish(row, prep, actor, metadata={'delivery_timing': raw})
    return data(request_id, actor, _row=row)


def save_shortage(request_id, actor, payload):
    """Confirm, edit or undo one exact outstanding coverage decision atomically."""
    row, prep, replay = _begin(request_id, actor, payload, 'shortage')
    if replay:
        return data(request_id, actor, _row=row)
    line, selected = _selected_line(row, prep, payload.get('request_line_id'))
    action = payload.get('action')
    if not isinstance(action, str) or action not in {'confirm', 'undo'}:
        raise _error('Choose Confirm or Undo Unable to Supply for this requested line.')
    covered = sum(int(claim.covered_qty) for claim in _claims(prep, lock=True)
        if int(claim.request_line_id) == int(line.id))
    required = int(selected['qty_to_cover'])
    remaining = required - covered
    previous = shortage_decision(selected, covered)
    decision = None
    if action == 'confirm':
        reason = payload.get('reason')
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 2000:
            raise _error('Enter an Unable to Supply reason of 1 to 2,000 characters.')
        if remaining <= 0:
            raise _error('This requested line is fully allocated and has no remaining quantity to mark Unable to Supply.', status=409)
        decision = {'required_qty': str(required), 'covered_qty': str(covered),
            'quantity': str(remaining), 'reason': reason.strip(),
            'confirmed_by_user_id': str(actor.id), 'confirmed_at': utcnow().isoformat()}
    values = [{**value, 'shortage': decision, 'unable_reason': decision['reason'] if decision else ''}
        if int(value['request_line_id']) == int(line.id) else value for value in _selection(prep)]
    prep.state = {**(prep.state or {}), 'selection': values}
    _finish(row, prep, actor, metadata={'request_line_id': line.id,
        'operations_line_id': line.operations_entry_id, 'shortage_action': action,
        'previous_shortage': previous, 'shortage': decision, 'physical_movement': False,
        'stock_allocations_preserved': True, 'underlying_pool_released': False})
    return data(request_id, actor, _row=row)


def _selected_line(row, prep, request_line_id):
    rid = _quantity(request_line_id, 'Requested line')
    selected = next((value for value in _selection(prep) if int(value['request_line_id']) == rid), None)
    line = next((line for line in row.lines if int(line.id) == rid), None)
    if selected is None or line is None:
        raise _error('This requested line is not selected for the current response.')
    if selected['replacement_allowed'] and not row.effective_replacement_allowed:
        raise _error('The requester no longer permits replacement stock.', status=403)
    return line, selected


def _read_line(request_id, actor, request_line_id):
    row = _authorized_request(request_id, actor)
    if not uses_holding_workflow(row):
        raise _error('This request does not use the Celiac Holding pool.', status=403)
    prep = _prep(row)
    line, selected = _selected_line(row, prep, request_line_id)
    return row, prep, line, selected


def _page(stmt, page, *, size=20):
    total = int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    pages = max(1, (total + size - 1) // size)
    try:
        number = min(pages, max(1, int(page or 1)))
    except (TypeError, ValueError):
        raise _error('Select a valid page number.') from None
    rows = list(db.session.execute(stmt.limit(size).offset((number - 1) * size)).mappings())
    return rows, {'ok': True, 'page': number, 'pages': pages, 'total': total}


def _editing_claim_ids(prep, line, editing_allocation_id):
    if editing_allocation_id in (None, ''):
        return None
    if prep is None:
        raise _error('No saved allocation exists to edit.', status=404)
    group_id = _quantity(editing_allocation_id, 'Prepared allocation')
    members = list(db.session.execute(select(Claim.id, Claim.request_line_id, Claim.item_id)
        .where(Claim.preparation_id == prep.id, Claim.group_anchor_id == group_id, Claim.released_at.is_(None))))
    if not members or any(int(member.request_line_id) != int(line.id) for member in members):
        raise _error('The edited allocation does not belong to this selected requested line.', status=409)
    item_ids = {int(member.item_id) for member in members}
    if len(item_ids) != 1:
        raise _error('The prepared addition has inconsistent Item identities.', status=409)
    return {'claim_ids': tuple(int(member.id) for member in members), 'item_id': next(iter(item_ids))}


def items(request_id, actor, *, request_line_id, query='', page=1, editing_allocation_id=None):
    row, prep, line, selected = _read_line(request_id, actor, request_line_id)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.celiac import pool_items_statement
    edit = _editing_claim_ids(prep, line, editing_allocation_id)
    item_filter = edit['item_id'] if edit else None if selected['replacement_allowed'] else line.item_id
    stmt = pool_items_statement(item_id=item_filter, query=query, user=actor,
        exclude_claim_ids=edit['claim_ids'] if edit else None)
    stmt = stmt.where(stmt.selected_columns.item_id.in_(select(Item.id).where(item_cost_visibility_predicate(row.requested_by))))
    values, result = _page(stmt, page)
    result['rows'] = [{key: str(value) if key.endswith('_id') or key.endswith('_qty') else value
        for key, value in record.items()} for record in values]
    if not selected['replacement_allowed'] and not result['rows'] and not str(query or '').strip():
        result['rows'] = [{'item_id': str(line.item_id), 'item_name': line.item.item_name,
            'item_code': line.item.item_code, 'nupco_code': line.item.nupco_code or '', 'available_qty': '0'}]
        result['total'] = 1
    return result


def batches(request_id, actor, *, request_line_id, item_id, page=1, editing_allocation_id=None):
    row, prep, line, selected = _read_line(request_id, actor, request_line_id)
    if selected['replacement_allowed'] or _quantity(item_id, 'Item') != int(line.item_id):
        raise _error('Manual Batch Selection is available only for Original Only requested lines.', status=403)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.celiac import pool_positions_statement, serialize_pool_position
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import source_order
    edit = _editing_claim_ids(prep, line, editing_allocation_id)
    if edit and edit['item_id'] != int(line.item_id):
        raise _error('Manual selection must retain the original Item identity.', status=409)
    source = pool_positions_statement(item_id=line.item_id, user=actor,
        exclude_claim_ids=edit['claim_ids'] if edit else None).subquery('celiac_manual_positions')
    values, result = _page(select(source).order_by(*source_order(source.c), source.c.holding_position_id), page)
    result['rows'] = [serialize_pool_position(value) for value in values]
    return result


def _add(row, prep, actor, payload):
    line, selected = _selected_line(row, prep, payload.get('request_line_id'))
    if not (prep.state or {}).get('timing'):
        raise _error('Confirm the proposed Delivery Date before allocating stock.')
    item_id = _quantity(payload.get('item_id'), 'Item')
    quantity = _quantity(payload.get('quantity'), 'Qty to Allocate')
    is_original = item_id == int(line.item_id)
    if not is_original and not selected['replacement_allowed']:
        raise _error('This requested line permits original stock only.', status=403)
    item = db.session.scalar(select(Item).where(Item.id == item_id, Item.is_active.is_(True),
        item_cost_visibility_predicate(actor), item_cost_visibility_predicate(row.requested_by)))
    if item is None:
        raise _error('This Item is inactive or outside the authorized request scope.', status=403)
    if is_original:
        covered = quantity
        if payload.get('covered_qty') not in (None, '', quantity, str(quantity)):
            raise _error('Original-item coverage must equal its actual stock quantity.')
    else:
        covered = _quantity(payload.get('covered_qty'), 'Original requested coverage')
    claims = _claims(prep, lock=True)
    existing_coverage = sum(int(claim.covered_qty) for claim in claims if claim.request_line_id == line.id)
    if existing_coverage + covered > int(selected['qty_to_cover']):
        raise _error('This allocation exceeds the remaining original requested coverage.')
    # Preparing a pool claim does not create a PO commitment, but its proposed
    # coverage must still fit the authoritative current original-line limit.
    from .preparation import _remaining_snapshots
    from .reopening_connections import reopening_invoice_credit
    snapshot = _remaining_snapshots(row, [line.operations_entry_id]).get(int(line.operations_entry_id))
    eligible = max(0, snapshot.bookable_qty + reopening_invoice_credit(row).get(int(line.id), 0)) if snapshot is not None else 0
    if existing_coverage + covered > eligible:
        raise _error(f'{line.item.item_name}: prepared coverage exceeds current Remaining Eligible PO Quantity {eligible:,}.', status=409)
    if sum(int(claim.quantity) for claim in claims) + quantity > MAX_BIGINT:
        raise _error('The actual stock quantity exceeds the supported range.')
    method = payload.get('method', 'FEFO')
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.celiac import (
        select_fefo, lock_pool_positions, pool_positions_statement)
    if method == 'FEFO':
        if payload.get('positions'):
            raise _error('Use one allocation method at a time.')
        shares = select_fefo(item_id, quantity, user=actor)
    elif method == 'MANUAL':
        if selected['replacement_allowed'] or not is_original:
            raise _error('Manual Batch Selection is available only for Original Only requested lines.', status=403)
        positions = _rows(payload.get('positions'), 'Manual held stock selection', required=True, maximum=5000)
        wanted = {}
        for position in positions:
            pid = _quantity(position.get('holding_position_id'), 'Celiac Holding position')
            if pid in wanted:
                raise _error('Select each Celiac Holding position once.')
            wanted[pid] = _quantity(position.get('quantity'), 'Selected Qty')
        if sum(wanted.values()) != quantity:
            raise _error('Manual selected quantities must equal Qty to Allocate.')
        lock_pool_positions(wanted)
        available = {int(value['holding_position_id']): value for value in db.session.execute(
            pool_positions_statement(item_id=item_id, position_ids=list(wanted), user=actor)).mappings()}
        if set(available) != set(wanted) or any(qty > int(available[pid]['available_qty']) for pid, qty in wanted.items()):
            raise _error('A selected batch is no longer eligible or its remaining Celiac Held Qty is insufficient.', status=409)
        shares = [dict(available[pid], quantity=qty) for pid, qty in wanted.items()]
    else:
        raise _error('Choose automatic FEFO or Manual Batch Selection.')
    if len(claims) + len(shares) > 5000:
        raise _error('This response exceeds the supported 5,000 exact stock positions.')
    leader = None
    additions = []
    for share in shares:
        claim = Claim(preparation_id=prep.id, group_anchor_id=leader.id if leader else None,
            request_line_id=line.id, item_id=item_id, holding_position_id=int(share['holding_position_id']),
            inventory_receipt_id=int(share['inventory_id']), inventory_allocation_id=int(share['allocation_id']),
            location_id=int(share['location_id']), quantity=int(share['quantity']), covered_qty=covered if leader is None else 0,
            selection_method=method, created_by_user_id=actor.id)
        db.session.add(claim)
        if leader is None:
            db.session.flush()
            leader = claim
            leader.group_anchor_id = leader.id
        additions.append(claim)
    db.session.flush()
    return {'addition_id': leader.id, 'request_line_id': line.id, 'item_id': item_id, 'quantity': quantity,
        'covered_qty': covered, 'selection_method': method, 'claim_ids': [claim.id for claim in additions],
        'holding_position_ids': [claim.holding_position_id for claim in additions], 'physical_movement': False}


def add_allocation(request_id, actor, payload):
    row, prep, replay = _begin(request_id, actor, payload, 'add_allocation')
    if not replay:
        metadata = _add(row, prep, actor, payload)
        metadata['cleared_shortage'] = _clear_shortage(prep, metadata['request_line_id'])
        _finish(row, prep, actor, metadata=metadata)
    return data(request_id, actor, _row=row)


def _release_group(prep, group_id, actor, reason):
    gid = _quantity(group_id, 'Prepared allocation')
    claims = list(db.session.scalars(select(Claim).where(Claim.preparation_id == prep.id,
        Claim.group_anchor_id == gid, Claim.released_at.is_(None)).with_for_update().order_by(Claim.id)))
    if not claims:
        raise _error('This prepared allocation was already removed or belongs to another response.', status=409)
    # Releasing a claim only increases pool availability. The preparation lock
    # serializes edits; expired/blocked sources must still be removable.
    for claim in claims:
        claim.released_at, claim.released_by_user_id, claim.release_reason = utcnow(), int(actor.id), reason
    db.session.flush()
    return claims


def remove_allocation(request_id, actor, group_id, payload):
    payload = {**payload, 'allocation_id': str(group_id)} if isinstance(payload, dict) else payload
    row, prep, replay = _begin(request_id, actor, payload, 'remove_allocation')
    if not replay:
        reason = str(payload.get('reason') or 'Removed from prepared Warehouse response.').strip()[:2000]
        removed = _release_group(prep, group_id, actor, reason)
        cleared = [_clear_shortage(prep, rid) for rid in sorted({int(claim.request_line_id) for claim in removed})]
        _finish(row, prep, actor, metadata={'addition_id': int(group_id), 'claim_ids': [claim.id for claim in removed],
            'reason': reason, 'cleared_shortages': [value for value in cleared if value],
            'underlying_pool_released': False, 'physical_movement': False})
    return data(request_id, actor, _row=row)


def update_allocation(request_id, actor, group_id, payload):
    payload = {**payload, 'allocation_id': str(group_id)} if isinstance(payload, dict) else payload
    row, prep, replay = _begin(request_id, actor, payload, 'update_allocation')
    if not replay:
        previous = _release_group(prep, group_id, actor, 'Replaced by explicit prepared allocation edit.')
        if any(int(claim.request_line_id) != _quantity(payload.get('request_line_id'), 'Requested line') for claim in previous):
            raise _error('An allocation edit cannot move stock coverage to another requested line.')
        if any(int(claim.item_id) != _quantity(payload.get('item_id'), 'Item') for claim in previous):
            raise _error('An allocation edit must retain its actual Item. Remove it and add another Item explicitly.')
        metadata = _add(row, prep, actor, payload)
        metadata.update(previous_addition_id=int(group_id), released_claim_ids=[claim.id for claim in previous])
        if sum(int(claim.covered_qty) for claim in previous) != int(metadata['covered_qty']):
            metadata['cleared_shortage'] = _clear_shortage(prep, metadata['request_line_id'])
        _finish(row, prep, actor, metadata=metadata)
    return data(request_id, actor, _row=row)


def details(request_id, actor, group_id):
    from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
    row = _authorized_request(request_id, actor)
    prep = _prep(row)
    if prep is None:
        raise _error('No prepared allocation exists.', status=404)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import (
        WarehouseStockHoldingPosition as Position, WarehouseStockHoldingLine as HoldingLine,
        WarehouseStockHolding as Holding)
    values = db.session.execute(select(Claim.id, Claim.quantity, Claim.holding_position_id, Claim.inventory_receipt_id,
        Claim.inventory_allocation_id, Claim.location_id, Claim.item_id, STOCK_NAME, STOCK_CODE, InventoryReceipt.batch,
        InventoryReceipt.mfg_date, InventoryReceipt.exp_date, Warehouse.warehouse_code, Location.rack,
        Location.level, Location.location_kind, Location.aisle_name, Holding.id.label('holding_id'),
        Holding.display_reference.label('holding_reference'))
        .join(Item, Item.id == Claim.item_id).join(InventoryReceipt, InventoryReceipt.id == Claim.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .join(Location, Location.id == Claim.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)
        .join(Position, Position.id == Claim.holding_position_id).join(HoldingLine, HoldingLine.id == Position.holding_line_id)
        .join(Holding, Holding.id == HoldingLine.holding_id)
        .where(Claim.preparation_id == prep.id, Claim.group_anchor_id == _quantity(group_id, 'Prepared allocation'),
            Claim.released_at.is_(None)).order_by(InventoryReceipt.exp_date, Claim.id)).mappings()
    result = []
    for value in values:
        record = {key: str(value_) if key.endswith('_id') or key in {'id', 'quantity'}
            else value_.isoformat() if key in {'mfg_date', 'exp_date'} and value_ else value_
            for key, value_ in value.items()}
        record['location'] = format_location_display(value['warehouse_code'], value['rack'], value['level'],
            location_kind=value['location_kind'], aisle_name=value['aisle_name'])
        result.append(record)
    if not result:
        raise _error('This prepared allocation does not exist in the current response.', status=404)
    return {'ok': True, 'rows': result}


def validate_claims(row, prep, actor, *, lock=False):
    """Prove each active claim still belongs to its exact eligible pool position.

    Excluding this preparation credits only its own exact claims. It cannot
    authorize quantities owned by another pending response or ordinary booking.
    """
    if (prep.delivery_request_id != row.id or prep.workflow_cycle != row.workflow_cycle
            or prep.status not in {'PREPARING', 'SUBMITTED'} or not row.is_celiac):
        raise _error('The Celiac preparation no longer belongs to this request cycle.', status=409)
    claims = _claims(prep, lock=lock)
    if not claims:
        return [], {}
    ids = sorted({int(claim.holding_position_id) for claim in claims})
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.celiac import lock_pool_positions, pool_positions_statement
    if lock:
        lock_pool_positions(ids)
    positions = {int(value['holding_position_id']): value for value in db.session.execute(
        pool_positions_statement(position_ids=ids, exclude_preparation_id=prep.id, user=actor)).mappings()}
    used, source_credit = defaultdict(int), defaultdict(int)
    selected = {int(value['request_line_id']): value for value in _selection(prep)}
    original = {int(line.id): line for line in row.lines}
    coverage = defaultdict(int)
    item_ids = {int(claim.item_id) for claim in claims}
    allowed = set(db.session.scalars(select(Item.id).where(Item.id.in_(item_ids), Item.is_active.is_(True),
        item_cost_visibility_predicate(actor), item_cost_visibility_predicate(row.requested_by))))
    if allowed != item_ids:
        raise _error('A selected Item is inactive or no longer permitted for this request.', status=409)
    for claim in claims:
        source = positions.get(int(claim.holding_position_id))
        choice = selected.get(int(claim.request_line_id))
        line = original.get(int(claim.request_line_id))
        if source is None or choice is None or line is None:
            raise _error('A selected Celiac Holding position or requested line is no longer eligible. Edit the prepared allocation.', status=409)
        for actual, field in ((claim.item_id, 'item_id'), (claim.inventory_receipt_id, 'inventory_id'),
                (claim.inventory_allocation_id, 'allocation_id'), (claim.location_id, 'location_id')):
            if int(actual) != int(source[field]):
                raise _error('The exact held Item, batch or location changed. Review the prepared allocation.', status=409)
        if claim.item_id != line.item_id and not (choice['replacement_allowed'] and row.effective_replacement_allowed):
            raise _error('Replacement stock is not authorized for this requested line.', status=403)
        used[int(claim.holding_position_id)] += int(claim.quantity)
        source_credit[int(claim.inventory_allocation_id)] += int(claim.quantity)
        coverage[int(claim.request_line_id)] += int(claim.covered_qty)
    if any(amount > int(positions[pid]['available_qty']) for pid, amount in used.items()):
        raise _error('The remaining Celiac Held Qty no longer covers the prepared response.', status=409)
    if any(amount > int(selected[rid]['qty_to_cover']) for rid, amount in coverage.items()):
        raise _error('The prepared response exceeds selected original coverage.', status=409)
    grouped_claims = defaultdict(list)
    for claim in claims:
        grouped_claims[int(claim.group_anchor_id or claim.id)].append(claim)
    for group, members in grouped_claims.items():
        leader = next((claim for claim in members if int(claim.id) == group), None)
        if (leader is None or any(claim.request_line_id != leader.request_line_id or claim.item_id != leader.item_id
                or (claim.id != leader.id and claim.covered_qty != 0) for claim in members)):
            raise _error('A prepared stock addition has inconsistent permanent identities.', status=409)
        if leader.item_id == original[leader.request_line_id].item_id:
            if sum(int(claim.quantity) for claim in members) != int(leader.covered_qty):
                raise _error('Original physical quantity and original coverage differ.', status=409)
    return claims, dict(source_credit)


def canonical_response(row, prep, actor, *, submission_key=None, final=False, remarks=None):
    if not _selection(prep):
        raise _error('Select the requested items before preparing a response.')
    if not (prep.state or {}).get('timing'):
        raise _error('Confirm the proposed Delivery Date before continuing.')
    claims = _claims(prep)
    lines = {int(line.id): line for line in row.lines}
    by_line = defaultdict(list)
    for claim in claims:
        by_line[int(claim.request_line_id)].append(claim)
    plans, unresolved = [], []
    global_remarks = _remarks(remarks if remarks is not None else (prep.state or {}).get('remarks'))
    shortage_remarks = []
    for selected in _selection(prep):
        rid = int(selected['request_line_id'])
        line = lines.get(rid)
        if line is None:
            raise _error('A selected requested line no longer belongs to this request.', status=409)
        allocated = by_line[rid]
        coverage = sum(int(claim.covered_qty) for claim in allocated)
        target = int(selected['qty_to_cover'])
        decision = shortage_decision(selected, coverage)
        if coverage > target:
            raise _error('Prepared coverage exceeds the selected Qty to Cover.', status=409)
        if final and coverage < target and decision is None:
            label = f'PO Line {line.operations_entry.line_number}' if line.operations_entry else f'Requested line {line.id}'
            unresolved.append((rid, f'{label} · {line.item.item_name} ({target - coverage:,} remaining)'))
        originals = [{'key': f'request:{rid}', 'qty_to_cover': selected['qty_to_cover'],
            'covered_qty': str(coverage)}]
        if not allocated:
            if decision is not None:
                plans.append({'method': 'unable', 'originals': originals, 'stocks': [],
                    'reason': decision['reason']})
            continue
        physical = defaultdict(int)
        identity = {}
        for claim in allocated:
            aid = int(claim.inventory_allocation_id)
            physical[aid] += int(claim.quantity)
            identity[aid] = claim
        stocks = [{'allocation_id': str(aid), 'item_id': str(identity[aid].item_id),
            'quantity': str(qty), 'inventory_id': str(identity[aid].inventory_receipt_id),
            'location_id': str(identity[aid].location_id)} for aid, qty in sorted(physical.items())]
        if decision is not None:
            label = f'PO Line {line.operations_entry.line_number}' if line.operations_entry else line.item.item_name
            shortage_remarks.append(f'{label} · {line.item.item_name}: coverage {coverage:,} of {target:,}; remaining {target - coverage:,}. {decision["reason"]}')
        actual_items = {int(claim.item_id) for claim in allocated}
        has_original = int(line.item_id) in actual_items
        has_replacement = bool(actual_items - {int(line.item_id)})
        if has_replacement and not (selected['replacement_allowed'] and row.effective_replacement_allowed):
            raise _error('Original Only lines cannot include replacement stock.', status=403)
        method = 'mixed' if has_original and has_replacement else 'alternative' if has_replacement else 'original'
        plans.append({'method': method, 'originals': originals, 'stocks': stocks})
    if unresolved:
        error = _error('Prepare stock or use Unable to Supply to confirm the remaining shortage for: '
            + '; '.join(label for _rid, label in unresolved) + '.')
        error.line_errors = [{'request_line_id': str(rid), 'kind': 'unable_confirmation',
            'error': f'{label}: allocate stock or confirm Unable to Supply.'} for rid, label in unresolved]
        raise error
    context, _, _ = _context_lines(row, actor)
    offer = current_cycle_offer(row)
    combined_remarks = '\n'.join(value for value in [global_remarks, *shortage_remarks] if value)
    if len(combined_remarks) > 4000:
        raise _error('Warehouse remarks and partial-supply explanations must total 4,000 characters or fewer.')
    payload = {'workflow': 'STOCK_RESPONSE_V3', 'plans': plans, 'submission_key': submission_key,
        'version': int(offer.version) if offer else 0, 'workflow_cycle': int(row.workflow_cycle),
        'delivery_timing': (prep.state or {})['timing'],
        'warehouse_reply_remarks': combined_remarks}
    if plans:
        prepared_keys = {original['key'] for plan in plans for original in plan['originals']}
        # An unsubmitted summary may contain awaiting lines. They are not
        # synthetic Unable-to-Supply decisions and never enter the offer compiler.
        canonical_context = context if final else [value for value in context if value['key'] in prepared_keys]
        canonical = _canonical_payload(payload, row, canonical_context, list(row.lines))
    else:
        canonical = {'workflow': 'STOCK_RESPONSE_V2', 'submission_key': submission_key,
            'version': payload['version'], 'workflow_cycle': payload['workflow_cycle'],
            'delivery_confirmation': payload['delivery_timing'], 'warehouse_reply_remarks': combined_remarks,
            'original_stock': [], 'groups': [], 'unable': [], 'preparation': []}
    return canonical, payload, context


def validate_for_offer(row, prep, actor, normalized):
    """Trusted server-only bridge into the authoritative ordinary offer service."""
    if not isinstance(prep, Preparation) or prep.status != 'PREPARING':
        raise _error('A saved Celiac Holding preparation is required.', status=409)
    claims, credit = validate_claims(row, prep, actor, lock=True)
    expected = defaultdict(int)
    for claim in claims:
        expected[(int(claim.request_line_id), int(claim.inventory_allocation_id), int(claim.item_id))] += int(claim.quantity)
    actual = defaultdict(int)
    choice = {int(value['request_line_id']): value for value in _selection(prep)}
    expected_cover = defaultdict(int)
    for claim in claims:
        expected_cover[int(claim.request_line_id)] += int(claim.covered_qty)
    for decision in normalized:
        rid = int(decision['request_line_id'])
        if int(decision.get('original_qty_consumed') or 0) != expected_cover[rid]:
            raise _error('The response coverage differs from its confirmed Celiac preparation.', status=409)
        for child in decision.get('fulfillments', []):
            for aid, qty in child['allocations']:
                actual[(rid, int(aid), int(child['item_id']))] += int(qty)
    if dict(actual) != dict(expected):
        raise _error('The submitted stock differs from its confirmed exact Celiac Holding allocations.', status=409)
    return credit, choice


def _link_offer(prep, offer):
    live = _claims(prep, lock=True)
    mappings = {}
    for line in offer.lines:
        for allocation in line.allocation_lines:
            mappings[(int(line.delivery_request_line_id), int(allocation.inventory_allocation_id))] = allocation
    for claim in live:
        source = mappings.get((int(claim.request_line_id), int(claim.inventory_allocation_id)))
        if source is None:
            raise _error('The authoritative response did not retain an exact Celiac stock allocation.', status=409)
        claim.offer_allocation_id = int(source.id)
    prep.offer_id, prep.status = int(offer.id), 'SUBMITTED'
    return live


def submit(request_id, actor, payload):
    row, prep, replay = _begin(request_id, actor, payload, 'submit')
    if replay:
        offer = db.session.get(DeliveryRequestOffer, prep.offer_id)
        if offer is None:
            raise _error('The previously submitted response could not be found.', status=409)
        offer._submission_replayed = True
        return offer
    remarks = _remarks(payload.get('remarks') if payload.get('remarks') is not None else (prep.state or {}).get('remarks'))
    canonical, _payload, _context = canonical_response(row, prep, actor,
        submission_key=str(payload['operation_key']), final=True, remarks=remarks)
    # The new reservation bridge is a server-owned ORM record, never a client flag.
    from .offer_services import create_warehouse_offer
    offer = create_warehouse_offer(request_id=row.id, payload=canonical, actor_id=actor.id, _celiac_preparation=prep)
    claims = _link_offer(prep, offer)
    coverage = defaultdict(int)
    for claim in claims:
        coverage[int(claim.request_line_id)] += int(claim.covered_qty)
    submitted = {'offer_id': str(offer.id), 'offer_version': int(offer.version), 'remarks': remarks,
        'shortages': [{'request_line_id': selected['request_line_id'], **decision}
            for selected in _selection(prep)
            if (decision := shortage_decision(selected, coverage[int(selected['request_line_id'])])) is not None]}
    prep.state = {**(prep.state or {}), 'remarks': remarks, 'submitted_response': submitted}
    _finish(row, prep, actor, metadata={'offer_id': offer.id, 'offer_version': offer.version,
        'allocations': [{'claim_id': claim.id, 'offer_allocation_id': claim.offer_allocation_id,
            'holding_position_id': claim.holding_position_id, 'request_line_id': claim.request_line_id,
            'quantity': claim.quantity, 'covered_qty': claim.covered_qty} for claim in claims],
            'physical_movement': False, 'explicit_acceptance_required': bool(claims),
            'submitted_response': submitted})
    return offer


def acceptance_claims(request_row, offer, actor):
    prep = db.session.scalar(select(Preparation).where(Preparation.offer_id == offer.id,
        Preparation.delivery_request_id == request_row.id, Preparation.workflow_cycle == request_row.workflow_cycle)
        .with_for_update().execution_options(populate_existing=True))
    if prep is None or prep.status != 'SUBMITTED':
        raise _error('The accepted response has no active exact Celiac Holding preparation.', status=409)
    claims, _ = validate_claims(request_row, prep, actor, lock=True)
    actual = defaultdict(int)
    for claim in claims:
        if claim.offer_allocation_id is None:
            raise _error('An accepted Celiac allocation lost its response identity.', status=409)
        actual[int(claim.offer_allocation_id)] += int(claim.quantity)
    expected = {int(allocation.id): int(allocation.allocated_qty)
        for line in offer.lines for allocation in line.allocation_lines}
    if dict(actual) != expected:
        raise _error('The accepted stock no longer matches its exact Celiac Holding claims.', status=409)
    return prep, claims


def summary_pdf(request_id, actor, payload):
    if not isinstance(payload, dict):
        raise _error('The current preparation version is required.')
    row = _authorized_request(request_id, actor)
    prep = _prep(row)
    if prep is None or payload.get('version') != int(prep.version):
        raise _error('Reload the current prepared response before downloading its summary.', status=409)
    with db.session.no_autoflush:
        validate_claims(row, prep, actor)
        canonical, original_payload, context = canonical_response(row, prep, actor, remarks=payload.get('remarks'))
        from .draft_pdf import draft_pdf_comparisons, _preparation_groups
        from .pdf import render_delivery_response_pdf, delivery_request_summary_filename
        from .delivery_timing import validate_delivery_confirmation, confirmation_timing_payload
        from .po_context import context_for_entries
        from .stock_response_contract import stock_entries
        source_ids, item_ids = set(), set()
        for _originals, item_id, allocations in stock_entries(canonical):
            item_ids.add(int(item_id))
            source_ids.update(int(value['allocation_id']) for value in allocations)
        items_by_id = {int(item.id): item for item in db.session.scalars(select(Item).where(Item.id.in_(item_ids)))}
        sources = {int(source.id): source for source in db.session.scalars(select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(source_ids)).options(
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))).unique()}
        prepared_ids = {int(original['key'].split(':', 1)[1])
            for plan in original_payload['plans'] for original in plan['originals']}
        prepared_lines = [line for line in row.lines if int(line.id) in prepared_ids]
        if prepared_lines:
            comparisons, _ = draft_pdf_comparisons(prepared_lines, canonical, sources, items_by_id, is_private=False)
            comparisons = _preparation_groups(comparisons, original_payload['plans'],
                [value for value in context if int(value['request_line_id']) in prepared_ids])
        else:
            comparisons = []
        choices = {int(selected['request_line_id']): selected for selected in _selection(prep)}
        coverage = defaultdict(int, {int(original['key'].split(':', 1)[1]): int(original['covered_qty'])
            for plan in original_payload['plans'] for original in plan['originals']})
        for group in comparisons:
            rid = int(group['originals'][0]['line'].id)
            decision = shortage_decision(choices[rid], coverage[rid])
            if decision is not None:
                group.update(shortage_qty=int(decision['quantity']),
                    status='Partial Supply' if coverage[rid] else 'Unable to Supply', remarks=decision['reason'])
        for line in row.lines:
            if int(line.id) in prepared_ids:
                continue
            comparisons.append({'originals': [{'line': line, 'covered': None, 'original_stock_covered': 0,
                'substitution_proposed': 0, 'unsatisfied': response_requested_quantity(line)}],
                'items': [], 'collective': False, 'partial_scope': False,
                'status': 'Awaiting Allocation' if int(line.id) in choices else 'Not selected',
                'remarks': '', 'warning': '', 'status_class': ''})
        entries = [line.operations_entry for line in row.lines if line.operations_entry is not None]
        contexts = context_for_entries(entry.id for entry in entries)
        for value in contexts:
            value['destination'], value['delivery_location'] = row.hospital_name, row.delivery_location or None
        po_ref = ', '.join(dict.fromkeys(entry.order.external_po_number for entry in entries))
        timing = confirmation_timing_payload(validate_delivery_confirmation(row, canonical))
        current = current_cycle_offer(row)
        content = render_delivery_response_pdf(request_ref=row.request_ref, po_ref=po_ref,
            requester=getattr(row.requested_by, 'username', '—'), request_date=row.created_at,
            request_type=row.request_type_label, request_type_code=row.request_type, status=row.status_label,
            response_ref=None, response_date=None,
            remarks=_remarks(payload.get('remarks') if payload.get('remarks') is not None else (prep.state or {}).get('remarks')),
            comparisons=comparisons, explicit_shortage_decisions=True,
            draft=True, preparation=True, revision=int(current.version if current else 0) + 1,
            po_context_rows=contexts, delivery_timing=timing, requester_remarks=row.remarks,
            hospital=row.hospital_name, delivery_location=row.delivery_location, celiac_area=row.celiac_area_name,
            number_of_breads=row.number_of_breads, number_of_meals=row.number_of_meals,
            box_size=row.box_size, replacement_allowed=bool(row.effective_replacement_allowed))
        filename = delivery_request_summary_filename(row.request_ref, po_ref or row.request_type_label)
        return content, filename.replace('_Summary', '_Unsubmitted_Summary')


def release_preparation(request_row, *, actor_id=None, reason=None):
    """Terminal response/request decisions return claims to the existing pool."""
    prep = _prep(request_row, lock=True)
    if prep is None or prep.status not in {'PREPARING', 'SUBMITTED'}:
        return
    claims = _claims(prep, lock=True)
    now = utcnow()
    for claim in claims:
        claim.released_at = now
        claim.released_by_user_id = int(actor_id) if actor_id else None
        claim.release_reason = reason or 'Response-specific reservation ended.'
    prep.status = 'RELEASED'
    prep.updated_at = now
    if actor_id:
        prep.updated_by_user_id = int(actor_id)
    prep.version = int(prep.version) + 1
    add_audit_event(module='delivery_requests', action='celiac_response_claims_released',
        summary=f'{request_row.request_ref}: response-specific Celiac Holding claims released.',
        entity_type='celiac_response_preparation', entity_id=prep.id, reference=request_row.request_ref,
        actor_id=actor_id, metadata={'request_id': request_row.id, 'offer_id': prep.offer_id,
            'claim_ids': [claim.id for claim in claims], 'quantity': sum(int(claim.quantity) for claim in claims),
            'reason': reason, 'underlying_pool_released': False, 'physical_movement': False})
