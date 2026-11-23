"""Read-only Warehouse-response approval and requester coverage projections.

This is the second (Warehouse response) decision stage. It never writes the
original DeliveryRequest.approval_required first-stage field, selects another
business database, or introduces an approval chain. Stock submission still
recalculates and locks the actual local inventory in offer_services.
"""
from __future__ import annotations

from collections import defaultdict
from .validation_errors import line_validation_error, source_request_lines

from flask import g, has_request_context
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.federation import WORKSPACE


def original_requester_identity(request_row):
    """Resolve the one canonical local requester, with central display metadata.

    Life keeps its local actor ID for every business relationship. The bounded
    identity API supplies only the central username; it does not expose another
    workspace's Delivery Requests, permissions, stock, or sessions.
    """
    local_id = int(request_row.requested_by_user_id)
    cache = getattr(g, 'drq_requester_display', {}) if has_request_context() else {}
    key = (WORKSPACE, local_id)
    if key in cache:
        return dict(cache[key])
    actor = request_row.requested_by
    name = str(getattr(actor, 'username', '') or '').strip()
    if WORKSPACE == 'life':
        from SIERRA_HEALTHCARE.app.independent.models import LifeIdentity
        from SIERRA_HEALTHCARE.app.federation.identity import remote_identities
        central_id = db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(
            LifeIdentity.user_id == local_id))
        if central_id:
            principal = getattr(g, 'shared_identity', None) if has_request_context() else None
            if principal is None or int(principal.id) != int(central_id):
                principal = remote_identities([int(central_id)]).get(int(central_id))
            if principal is not None:
                name = str(getattr(principal, 'username', '') or '').strip()
    # Keep ownership explicit even for an orphaned historical identity. Never
    # silently substitute the current Warehouse actor or an administrator.
    if not name or name.startswith('identity:'):
        name = f'Original requester #{local_id}'
    result = {'id': str(local_id), 'name': name, 'role': 'Original Requester'}
    if has_request_context():
        cache[key] = result
        g.drq_requester_display = cache
    return dict(result)


def validate_response_approval_selection(payload, request_row):
    """Validate optional UI metadata without letting it determine the outcome.

    Old clients need not send this field. A boolean is a presentation snapshot,
    not authority: false cannot bypass a non-exact proposal and true cannot force
    requester approval for exact stock or an all-unable outcome.
    """
    if not isinstance(payload, dict):
        raise ValueError('The Warehouse response is invalid.')
    block = payload.get('response_approval')
    if block is not None:
        if not isinstance(block, dict) or set(block) - {'approval_required', 'approver_user_id'}:
            raise ValueError('Select only the original requester for Warehouse-response approval.')
    else:
        block = {}
    if any(payload.get(key) for key in ('approvers', 'approver_ids', 'approval_chain')):
        raise ValueError('Only one original requester may approve this Warehouse response.')
    flags = [source['approval_required'] for source in (payload, block) if 'approval_required' in source]
    if any(type(value) is not bool for value in flags):
        raise ValueError('Approval Required must be a boolean response indicator.')
    choices = [source[key] for source in (payload, block)
               for key in ('approver_user_id', 'approver_id') if key in source]
    for choice in choices:
        if choice in (None, ''):
            continue
        raw = str(choice)
        if not raw.isascii() or not raw.isdigit() or int(raw) != int(request_row.requested_by_user_id):
            raise ValueError('Only the original Delivery Request requester can be selected as approver.')


def response_policy_from_normalized(request_lines, normalized, suggestions=()):
    """Classify the same normalized physical decisions used by actual Send."""
    by_id = {int(line.id): line for line in request_lines}
    rows = list(normalized)
    unable_only = bool(rows) and not suggestions and all(
        row['disposition'] == 'UNABLE_TO_SUPPLY' for row in rows)
    exact = bool(rows) and not suggestions and len(rows) == len(by_id)
    seen = set()
    for row in rows:
        rid = int(row['request_line_id'])
        original = by_id.get(rid)
        children = row.get('fulfillments') or []
        if original is None or rid in seen or row['disposition'] != 'STOCK_PROPOSED':
            exact = False
        elif (int(row.get('original_qty_consumed') or 0) != int(original.requested_qty)
              or int(row.get('actual_fulfillment_qty') or 0) != int(original.requested_qty)
              or len(children) != 1
              or int(children[0]['item_id']) != int(original.item_id)
              or int(children[0]['physical_qty']) != int(original.requested_qty)):
            exact = False
        seen.add(rid)
    exact = bool(exact and seen == set(by_id))
    required = not exact and not unable_only
    return {
        'required': required, 'approval_required': required,
        'mode': 'UNABLE_ONLY' if unable_only else 'EXACT_ORIGINAL' if exact else 'REQUESTER',
        'reason': ('Unable to Deliver with no alternative supply is recorded automatically.' if unable_only else
                   'Exact original items and quantities proceed through automatic approval.' if exact else
                   'This non-exact supply proposal requires the original requester\'s decision.'),
    }


def requester_review_summary(comparison_groups, *, has_response=False):
    """Per-original canonical coverage; never sum unrelated products or units.

    This schema has no canonical UOM/conversion field. Requested-line coverage
    comes from persisted original_qty_consumed, while actual replacement stock
    remains item-wise. A collective basket is never distributed by an invented
    ratio or counted once for every member.
    """
    lines = []
    for group in comparison_groups:
        shared = len(group.get('originals') or []) > 1
        replacements = []
        if not shared and not group.get('partial_scope'):
            for item in group.get('items') or []:
                if item.get('suggestion_only'):
                    continue
                quantity = max(0, int(item['quantity']) - int(item.get('original_stock_qty') or 0))
                if quantity:
                    product = item.get('item')
                    replacements.append({'id': str(item['item_id']),
                        'name': str(getattr(product, 'item_name', '') or ''),
                        'item_code': str(getattr(product, 'item_code', '') or ''),
                        'quantity': str(quantity), 'unit': ''})
        for original in group.get('originals') or []:
            line = original['line']
            requested = max(0, int(line.requested_qty))
            covered = max(0, int(original.get('covered') or 0))
            exact = max(0, int(original.get('original_stock_covered') or 0))
            replacement = max(0, int(original.get('substitution_proposed') or 0))
            unable = (group.get('status') == 'Unable to Supply'
                      or getattr(line, 'status', '') == 'UNABLE_TO_SUPPLY')
            from .coverage import coverage_line
            coverage = coverage_line({'id': line.id, 'item_id': line.item_id,
                'requested': requested, 'covered': covered if has_response else None,
                'comparable': not group.get('partial_scope') and not (group.get('collective') and replacement > 0)})
            percentage = coverage['percent']
            product = getattr(line, 'item', None)
            lines.append({'request_line_id': str(line.id),
                'item_name': str(getattr(product, 'item_name', '') or ''),
                'item_code': str(getattr(product, 'item_code', '') or ''),
                'nupco_code': str(getattr(product, 'nupco_code', '') or ''),
                'unit': 'requested units', 'requested_qty': str(requested),
                'original_qty': str(exact), 'replacement_qty': str(replacement),
                'proposed_qty': str(covered), 'coverage_qty': str(covered),
                'unable_qty': str(requested if unable else 0),
                'coverage_percent': format(percentage, 'g') if percentage is not None else None,
                'coverage_state': coverage['state'],
                'has_response': bool(has_response), 'status': group.get('status') or 'Awaiting Warehouse',
                'quantities_comparable': False, 'shared_group': shared,
                'replacement_items': list(replacements)})
    return {'lines': lines, 'aggregate': None, 'per_item': True,
        'has_response': bool(has_response),
        'coverage_basis': 'Coverage follows each original requested quantity. Actual replacement stock is shown separately; no unit conversion is assumed.'}


def preview_response_policy(request_row, payload, actor):
    """Validate a complete draft using local canonical rows without any write."""
    from .approval_services import assert_warehouse_approved, has_full_request_scope
    from .models import REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED, REQUEST_TYPE_PRIVATE
    from .offer_services import _normalize_offer_payload
    from .groups import expand_group_payload
    from .stock_response_rules import clear_unable_draft_selections, normalize_suggestions
    from .stock_response_contract import validate_editor_input, validate_source_identity_hints, response_version, review_summary
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != 'healthcare':
        raise ValueError('Warehouse stock response review belongs to Sierra Healthcare.')
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
    from SIERRA_HEALTHCARE.app.core.timezone import business_today
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation, InventoryReceipt, STOCK_ISSUE_ACTIVE
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
    from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids

    if not actor.is_active or actor.access_status != 'ACTIVE' or not has_full_request_scope(actor, request_row):
        raise ValueError('This Delivery Request is outside your active Warehouse scope.')
    assert_warehouse_approved(request_row)
    validate_response_approval_selection(payload, request_row)
    if response_version(payload) != int(request_row.offer.version if request_row.offer else 0):
        raise ValueError('The Warehouse response changed; refresh before reviewing its approval.')
    from .delivery_timing import validate_delivery_confirmation, serialize_window
    confirmed_timing = validate_delivery_confirmation(request_row, payload)
    if request_row.is_celiac:
        from .celiac import validate_celiac_response_lineage
        validate_celiac_response_lineage(request_row)
    request_lines = list(request_row.lines)
    payload, _cleanup = clear_unable_draft_selections(payload, request_lines)
    validate_editor_input(payload, request_row)
    raw_payload = payload
    payload, plans = expand_group_payload(payload, request_lines)
    owners = {rid: plan['owner_request_line_id'] for plan in plans
              if plan.get('mapping_mode') == 'COLLECTIVE' for rid in plan['originals']}
    if request_row.is_private and plans:
        raise ValueError('Private / Cash replacements must be prepared item by item.')
    normalized = _normalize_offer_payload(payload, {int(line.id) for line in request_lines},
        is_private=request_row.request_type == REQUEST_TYPE_PRIVATE, collective_owners=owners)
    suggestions = normalize_suggestions(payload, request_lines, normalized)
    if suggestions and (request_row.is_private or request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY):
        raise ValueError('Select eligible replacement stock and batches before reviewing this response.')
    original_only_alternatives = set()
    if request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY:
        for raw, plan in zip(payload.get('groups') or [], plans, strict=True):
            if raw.get('original_only_stock_proposal') is not True or len(plan['originals']) != 1:
                raise ValueError('Original Only requires an explicit single-original shortage proposal.')
            original_id = next(iter(plan['originals']))
            original_item = next(int(line.item_id) for line in request_lines if int(line.id) == int(original_id))
            if any(int(item['item_id']) == original_item for item in raw.get('items') or []):
                raise ValueError('Supply the original item through its own stock selector.')
            original_only_alternatives.update(int(rid) for rid in plan['originals'])
    by_id = {int(line.id): line for line in request_lines}
    if not request_row.is_private:
        from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
        try:
            require_open_lines([line.operations_entry for line in request_lines if line.operations_entry is not None])
        except ValueError as exc:
            raise line_validation_error(str(exc), by_id, kind="purchase_order") from exc
    entry_ids = {int(line.operations_entry_id) for line in request_lines if line.operations_entry_id is not None}
    tracking = tracking_quantity_snapshots_by_line_ids(entry_ids) if entry_ids else {}
    physical = []
    for row in normalized:
        original = by_id[int(row['request_line_id'])]
        if int(row['original_qty_consumed']) > int(original.requested_qty):
            raise line_validation_error('Proposed coverage exceeds the original requested quantity.', [original.id], kind='quantity')
        if row['disposition'] == 'STOCK_PROPOSED':
            if not request_row.is_private:
                if request_row.request_mode not in {REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED}:
                    raise ValueError('The Delivery Request mode is invalid.')
                entry = original.operations_entry
                if entry is None or not entry.is_active or int(entry.item_id) != int(original.item_id):
                    raise line_validation_error('An original Sales Order line is no longer active or has changed item.', [original.id], kind='item')
                snapshot = tracking.get(int(entry.id))
                remaining = int(snapshot.remaining_qty) if snapshot is not None else int(entry.quantity or 0)
                if int(row['original_qty_consumed']) > remaining:
                    raise line_validation_error(f'Current Remaining Eligible Quantity {max(0, remaining):,} no longer covers the proposed response.', [original.id], kind='remaining')
            actual_items = {int(child['item_id']) for child in row['fulfillments']}
            has_replacement = any(item_id != int(original.item_id) for item_id in actual_items)
            has_original = int(original.item_id) in actual_items
            if not request_row.effective_replacement_allowed and int(original.id) not in original_only_alternatives and has_replacement:
                raise ValueError('Replacement is not allowed for this requested item.')
            if int(original.id) in original_only_alternatives:
                if not has_replacement or not row.get('collective'):
                    raise ValueError('Select an explicit eligible replacement for the original-stock shortage.')
            elif request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY and not request_row.is_private:
                if len(row['fulfillments']) != 1 or actual_items != {int(original.item_id)}:
                    raise ValueError('Original Only stock cannot be silently substituted.')
            elif has_original and has_replacement and not row.get('collective'):
                raise ValueError('Choose original stock or replacement stock; use the supported group workflow for a combined proposal.')
            if not has_replacement and not row.get('collective'):
                if (len(row['fulfillments']) != 1
                        or int(row['fulfillments'][0]['physical_qty']) != int(row['original_qty_consumed'])):
                    raise ValueError('Original stock quantity must equal the requested quantity covered.')
        physical.extend(row['fulfillments'])
    for suggestion in suggestions:
        original = by_id[int(suggestion['request_line_id'])]
        snapshot = tracking.get(int(original.operations_entry_id)) if original.operations_entry_id is not None else None
        if snapshot is not None and int(snapshot.remaining_qty) <= 0:
            raise ValueError('The suggested alternative has no remaining original requirement.')
    sources = {int(source) for child in physical for source, _qty in child['allocations']}
    item_ids = {int(child['item_id']) for child in physical} | {int(s['item_id']) for s in suggestions}
    if len(sources) > 20000 or len(physical) > 2000:
        raise ValueError('The response contains too many selected stock items or batches.')
    item_rows = {int(item.id): item for item in db.session.scalars(select(Item).where(
        Item.id.in_(item_ids), Item.is_active.is_(True), item_cost_visibility_predicate(actor),
        item_cost_visibility_predicate(request_row.requested_by)))} if item_ids else {}
    if set(item_rows) != item_ids:
        raise ValueError('A proposed item is inactive or outside the authorized item scope.')
    source_rows = {int(source.id): source for source in db.session.scalars(
        select(InventoryReceiptLocation).where(InventoryReceiptLocation.id.in_(sources)).options(
            joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
            joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
            joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))).unique()} if sources else {}
    if set(source_rows) != sources:
        raise line_validation_error('A selected stock source does not belong to this workspace.', source_request_lines(sources - set(source_rows), normalized))
    validate_source_identity_hints(raw_payload, source_rows)
    selected = defaultdict(int)
    for child in physical:
        for source_id, amount in child['allocations']:
            source = source_rows[int(source_id)]
            if int(source.receipt.item_id) != int(child['item_id']):
                raise line_validation_error('A selected batch does not belong to the proposed item.', source_request_lines([source_id], normalized, owners))
            selected[int(source_id)] += int(amount)
    if selected:
        balances = inventory_location_balance_subquery('dr_response_policy_eligible')
        available = {int(row.allocation_id): int(row.available_qty or 0) for row in db.session.execute(
            select(balances.c.allocation_id, balances.c.available_qty).where(balances.c.allocation_id.in_(sources)))}
        for source_id, amount in selected.items():
            source = source_rows[source_id]
            receipt = source.receipt
            if receipt.stock_removal is not None or getattr(receipt, 'stock_issue_status', None) == STOCK_ISSUE_ACTIVE:
                raise line_validation_error('A selected batch is no longer eligible.', source_request_lines([source_id], normalized))
            try:
                ensure_receipt_eligible(receipt, source.location, error_type=ValueError)
            except ValueError as exc:
                raise line_validation_error(str(exc), source_request_lines([source_id], normalized)) from exc
            if receipt.exp_date < business_today():
                raise line_validation_error(f'Batch {receipt.batch} has expired. Select an eligible batch.', source_request_lines([source_id], normalized, owners))
            if amount > max(0, available.get(source_id, 0)):
                raise line_validation_error(f'{receipt.item.item_name} · Batch {receipt.batch} · {source.location.display_name}: '
                    f'selected {amount:,}; current Available Quantity {max(0, available.get(source_id, 0)):,}.',
                    source_request_lines([source_id], normalized, owners))
    if original_only_alternatives:
        from .suggestion_policy import original_only_suggestion_eligible
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
        ids = {int(by_id[rid].item_id) for rid in original_only_alternatives}
        original_available = {int(row.item_id): int(row.available_qty or 0)
                              for row in db.session.execute(available_by_item_statement(ids))}
        outstanding = tracking
        for rid in original_only_alternatives:
            original = by_id[rid]
            remaining = int(original.requested_qty)
            if original.operations_entry_id is not None:
                snapshot = outstanding.get(int(original.operations_entry_id))
                remaining = min(remaining, max(0, int(snapshot.remaining_qty))) if snapshot is not None else 0
            if not original_only_suggestion_eligible(request_row.request_mode, request_row.request_type,
                    original_available.get(int(original.item_id), 0), remaining):
                raise ValueError('An Original Only alternative requires a current eligible original-stock shortage.')
    policy = response_policy_from_normalized(request_lines, normalized, suggestions)
    if confirmed_timing['changed'] and policy['mode'] != 'UNABLE_ONLY':
        policy.update(required=True, approval_required=True, mode='REQUESTER',
            reason="The Warehouse delivery date or range differs from the original request and requires the original requester's decision.")
    policy['delivery_timing'] = {'requested': serialize_window(confirmed_timing['requested']),
        'proposed': serialize_window(confirmed_timing['confirmed']), 'final': None,
        'choice': confirmed_timing['choice'], 'reason': confirmed_timing['reason'],
        'changed': confirmed_timing['changed']}
    identity = original_requester_identity(request_row)
    from .coverage import reviewed_response_coverage
    policy.update(approver=identity if policy['required'] else None,
        allowed_approvers=[identity] if policy['required'] else [], stock_revalidated=True,
        review=review_summary(request_row, normalized, plans, source_rows),
        coverage=reviewed_response_coverage(request_row, normalized, plans))
    return policy
