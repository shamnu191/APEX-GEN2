"""Validate an unsent Warehouse draft for a read-only batch-summary PDF.

Source identities, Item IDs, quantities and selected Batch/Location rows are
checked against canonical PostgreSQL relationships. Never writes or commits.
"""
from __future__ import annotations
from collections import defaultdict
from types import SimpleNamespace

from .group_rules import positive_int64
from .stock_response_rules import compile_stock_response
from .batch_details import selected_batch_details


def draft_pdf_comparisons(request_lines, payload, allocations_by_id, items_by_id, *, is_private=False):
    if not isinstance(payload, dict):
        raise ValueError('The Warehouse draft format is invalid.')
    by_id = {int(line.id): line for line in request_lines}
    from .stock_response_rules import clear_unable_draft_selections
    payload, _cleanup = clear_unable_draft_selections(payload, request_lines)
    # PRIVATE has no Sales PO relationship and cannot manufacture a collective
    # PO group. Its existing line/physical-quantity contract is validated first.
    if is_private:
        from .offer_services import _normalize_offer_payload
        if payload.get('groups') or payload.get('suggestions'):
            raise ValueError('Private drafts require independent item responses with selected stock.')
        normalized = _normalize_offer_payload(payload, set(by_id), is_private=True)
        for decision in normalized:
            rid = int(decision['request_line_id'])
            if int(decision.get('original_qty_consumed') or 0) > int(by_id[rid].requested_qty):
                raise ValueError('Selected Private stock exceeds the requested quantity.')
            for child in decision['fulfillments']:
                child['allocations'] = [{'allocation_id': aid, 'quantity': qty}
                                        for aid, qty in child['allocations']]
        compiled, plans = {**payload, 'lines': normalized, 'suggestions': []}, []
        exact_by_line = {int(decision['request_line_id']): sum(
            int(child['physical_qty']) for child in decision['fulfillments']
            if decision.get('preparation_method') != 'REPLACEMENT' and int(child['item_id']) == int(by_id[int(decision['request_line_id'])].item_id))
            for decision in normalized}
    else:
        if payload.get('workflow') != 'STOCK_RESPONSE_V2':
            raise ValueError('The Warehouse draft format is invalid.')
        # Validate original quantities, group ownership, every requested line
        # and exact batch selected totals before rendering.
        compiled, plans = compile_stock_response(payload, request_lines)
        exact_by_line = {int(row['request_line_id']): sum(int(a['quantity']) for a in row['allocations'])
                         for row in payload.get('original_stock', [])}
    by_group = {}
    ordered = {}
    for plan in plans:
        originals = {int(rid) for rid in plan['originals']}
        key = ('group',int(plan['owner_request_line_id']))
        ordered[key] = {'originals': [], 'items': [], 'collective': len(originals)>1,
                        'partial_scope':False, 'status':'DRAFT · Replacement Proposed',
                        'warning': 'Substitute stock requires requester authorization; different products are not automatically equivalent.',
                        'remarks':'', 'status_class':''}
        by_group.update({rid:key for rid in originals})
    for rid in by_id:
        if rid not in by_group:
            ordered[('line',rid)]={'originals': [], 'items': [], 'collective':False,
                'partial_scope':False,'status':'DRAFT','warning':'','remarks':'','status_class':''}

    selected_qty = defaultdict(int)

    def physical_group(raw,kind):
        iid = positive_int64(raw.get('item_id'), 'Stock Item')
        if iid not in items_by_id:
            raise ValueError('One selected Item is missing from Item Master.')
        records = []
        allocated = 0
        # One real batch may supply several independent request lines. Reject
        # duplicates inside this item only; aggregate all line usage below and
        # let the route check that total against live eligible availability.
        shown = set()
        for row in raw['allocations']:
            source_id = positive_int64(row.get('allocation_id'), 'Stock source')
            amount = positive_int64(row.get('quantity'), 'Selected Batch Quantity')
            source = allocations_by_id.get(source_id)
            if source is None or int(source.receipt.item_id) != iid:
                raise ValueError('A stock source does not belong to its proposed Item.')
            if source_id in shown:
                raise ValueError('A stock source must occur only once within each proposed item.')
            shown.add(source_id)
            selected_qty[source_id] += amount
            allocation = SimpleNamespace(inventory_receipt=source.receipt,
                inventory_allocation_id=source_id,location=source.location,
                location_id=source.location_id,allocated_qty=amount)
            records.extend(selected_batch_details([allocation]))
            allocated += amount
        if allocated != int(raw['physical_qty']):
            raise ValueError('Selected draft Batch Quantity does not match the proposed Item total.')
        return {'item':items_by_id[iid],'item_id':iid,'quantity':allocated,'kind':kind,
                'batch_details':records,'allocations':[], 'suggestion_only':False}

    for decision in compiled['lines']:
        rid = int(decision['request_line_id'])
        line = by_id[rid]
        group = ordered[by_group.get(rid,('line',rid))]
        proposed = int(decision.get('original_qty_consumed',0) or 0)
        kind = decision.get('disposition')
        original_exact = exact_by_line.get(rid,0)
        for child in decision.get('fulfillments',[]):
            group['items'].append(physical_group(child,'Original Stock' if decision.get('preparation_method') != 'REPLACEMENT' and int(child['item_id'])==int(line.item_id) else 'Replacement Stock Proposed'))
        group['originals'].append({'line':line,'covered':proposed if proposed else None,
            'original_stock_covered':original_exact,
            'substitution_proposed':max(0,proposed-original_exact),
            'unsatisfied':max(0,int(line.requested_qty)-proposed)})
        if kind == 'UNABLE_TO_SUPPLY':
            group['status']='DRAFT · Unable to Supply'
            group['remarks']=str(decision.get('unable_remark') or '')
    # In a group, only the physical owner contains fulfillment children, so
    # each actual Batch/Location source is emitted exactly once.
    for suggestion in compiled.get('suggestions',[]):
        rid=int(suggestion['request_line_id'])
        group=ordered[by_group.get(rid,('line',rid))]
        iid=int(suggestion['item_id'])
        if iid not in items_by_id:
            raise ValueError('A suggested Item no longer exists.')
        group['items'].append({'item':items_by_id[iid],'item_id':iid,'quantity':int(suggestion['quantity']),
            'kind':'Suggestion Only · Not Allocated','batch_details':[], 'suggestion_only':True})
        group['warning']='Suggestion-only quantities are not selected stock, holds, or fulfillment.'
    return list(ordered.values()),dict(selected_qty)


def _unbound_celiac_lines(request_row, context_lines):
    """Read-only views keyed by the actual selected PO line IDs, never ORM rows.

    A Celiac request has no permanent requested-line records until final Send.
    Its signed context already contains the saved-denomination calculation.
    These views let the existing pure compiler validate that same calculation
    without allocating identities, attaching relationships or staging a PO.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
    from .celiac_snapshots import snapshot_items

    entry_ids = {int(value['operations_line_id']) for value in context_lines}
    entries = {int(entry.id): entry for entry in db.session.scalars(
        select(OperationsOrderLine).where(OperationsOrderLine.id.in_(entry_ids)).options(
            joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.order))
    ).unique()}
    if set(entries) != entry_ids:
        raise ValueError('The selected Celiac PO lines are no longer available.')
    applied = snapshot_items(request_row)
    result = []
    for value in context_lines:
        entry = entries[int(value['operations_line_id'])]
        saved = applied.get(int(entry.item_id), {})
        denomination = saved.get('boxes', {}).get(request_row.box_size, {})
        result.append(SimpleNamespace(
            id=entry.id, identity_kind='operations_line', operations_entry_id=entry.id,
            operations_entry=entry, item_id=entry.item_id, item=entry.item,
            requested_qty=int(value['requested_qty']),
            celiac_denomination_id=value.get('denomination_id'),
            celiac_denomination=value.get('denomination'),
            celiac_denomination_version=value.get('denomination_version'),
            celiac_item_category=saved.get('item_category'),
            celiac_uom=denomination.get('unit_of_measure'),
            celiac_number_of_breads=request_row.number_of_breads,
            celiac_number_of_meals=request_row.number_of_meals))
    return result


def _preparation_groups(comparisons, plans, context_lines):
    """Keep each temporary group's originals and its physical pool independent.

    The compiler distributes identical original stock across canonical request
    lines. Recombine those physical portions only for their actual temporary
    group, retaining each original row and counting every source quantity once.
    """
    line_ids = {value['key']: int(value.get('id') or value['operations_line_id']) for value in context_lines}
    group_by_line = {int(original['line'].id): group for group in comparisons for original in group['originals']}
    original_by_line = {int(original['line'].id): original for group in comparisons for original in group['originals']}
    emitted, result = set(), []
    for plan in plans:
        ids = [line_ids[value['key']] for value in plan['originals']]
        source_groups, seen_groups = [], set()
        for line_id in ids:
            group = group_by_line[line_id]
            identity = id(group)
            if identity not in seen_groups:
                source_groups.append(group)
                seen_groups.add(identity)
        products = {}
        original_items = {int(original_by_line[line_id]['line'].item_id) for line_id in ids}
        for group in source_groups:
            for item in group['items']:
                iid = int(item['item_id'])
                product = products.setdefault(iid, {**item, 'quantity': 0, 'batch_details': {}})
                product['quantity'] += int(item['quantity'])
                product['kind'] = 'Original Stock' if plan['method'] != 'replacement' and iid in original_items else 'Replacement Stock Proposed'
                for batch in item['batch_details']:
                    aid = int(batch['inventory_allocation_id'])
                    existing = product['batch_details'].setdefault(aid, {**batch, 'selected_qty': 0})
                    existing['selected_qty'] += int(batch['selected_qty'])
        for product in products.values():
            product['batch_details'] = sorted(product['batch_details'].values(),
                key=lambda batch: (str(batch['exp_date'] or '9999'), str(batch['mfg_date'] or '9999'), batch['inventory_allocation_id']))
        warning = ('The requested items and proposed products belong to one shared stock response. '
            'Physical product quantities are not assigned to individual requested items by an invented conversion ratio.') if len(ids) > 1 else ''
        if plan['method'] == 'replacement' or any(iid not in original_items for iid in products):
            warning += (' ' if warning else '') + 'Replacement stock requires the original requester\'s decision.'
        result.append({'originals': [original_by_line[line_id] for line_id in ids], 'items': list(products.values()),
            'collective': len(ids) > 1, 'partial_scope': False,
            'status': 'Unsubmitted · Unable to Supply' if plan['method'] == 'unable' else 'Unsubmitted',
            'remarks': str(plan.get('reason') or '').strip() if plan['method'] == 'unable' else '',
            'warning': warning, 'status_class': ''})
        emitted.update(ids)
    for value in context_lines:
        line_id = line_ids[value['key']]
        if line_id not in emitted:
            result.append({'originals': [original_by_line[line_id]], 'items': [], 'collective': False,
                'partial_scope': False, 'status': 'Not selected', 'remarks': '', 'warning': '', 'status_class': ''})
    return result


def build_preparation_summary_pdf(request_id, payload, actor):
    """Render the current V3 preparation with no offer, draft or stock writes.

    The same signed context, quantity compiler and canonical source guards used
    by final submission supply this read-only projection. Final Send remains a
    separate transaction which locks and revalidates live PO/stock balances.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
    from SIERRA_HEALTHCARE.app.core.timezone import business_today
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
    from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
    from .delivery_timing import validate_delivery_confirmation, confirmation_timing_payload
    from .models import current_cycle_offer, retained_offer_edit_id
    from .pdf import render_delivery_response_pdf, delivery_request_summary_filename
    from .po_context import context_for_entries
    from .preparation import preparation_summary_context, _canonical_payload
    from .stock_response_contract import stock_entries

    with db.session.no_autoflush:
        row, context_lines, selected_po, po_locked = preparation_summary_context(request_id, payload, actor)
        line_order = None
        if row.is_celiac and not po_locked:
            lines = _unbound_celiac_lines(row, context_lines)
            line_order = {int(value['operations_line_id']): position for position, value in enumerate(context_lines)}
        else:
            lines = list(row.lines)
            if row.is_celiac:
                from .celiac import validate_celiac_response_lineage, CeliacPlanningError
                from .celiac_quantities import celiac_request_validation
                validate_celiac_response_lineage(row, lines, validate_quantities=False, actor_user=actor)
                validation = celiac_request_validation(row, actor_user=actor, lock=False, lines=lines)
                errors = [value for value in validation.values() if value['error']]
                if errors:
                    raise CeliacPlanningError('The selected Celiac PO needs correction before downloading its summary.', errors)
        # The compiler only carries this field through; summary generation has
        # no submission identity and never calls the mutation/replay service.
        canonical = _canonical_payload({**payload, 'submission_key': None}, row, context_lines, lines, line_order=line_order)
        raw_remarks = payload.get('warehouse_reply_remarks')
        if raw_remarks is not None and not isinstance(raw_remarks, str):
            raise ValueError('Enter Warehouse Reply Remarks as text.')
        remarks = (raw_remarks or '').strip()
        if len(remarks) > 4000:
            raise ValueError('Warehouse Reply Remarks must be 4,000 characters or fewer.')
        timing = confirmation_timing_payload(validate_delivery_confirmation(row, canonical))
        source_ids, item_ids = set(), set()
        for _originals, item_id, allocations in stock_entries(canonical):
            item_ids.add(int(item_id))
            source_ids.update(int(value['allocation_id']) for value in allocations)
        item_scope = [Item.id.in_(item_ids), Item.is_active.is_(True),
            item_cost_visibility_predicate(actor), item_cost_visibility_predicate(row.requested_by)]
        if row.is_celiac:
            from .celiac import celiac_tender_item_predicate
            item_scope.append(celiac_tender_item_predicate())
        items = {int(item.id): item for item in db.session.scalars(select(Item).where(*item_scope))} if item_ids else {}
        if set(items) != item_ids:
            raise ValueError('A proposed Item is inactive or outside the authorized request scope.')
        sources = {int(source.id): source for source in db.session.scalars(
            select(InventoryReceiptLocation).where(InventoryReceiptLocation.id.in_(source_ids)).options(
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))
        ).unique()} if source_ids else {}
        if set(sources) != source_ids:
            raise ValueError('A selected Batch / Location no longer belongs to this workspace.')
        comparisons, selected_qty = draft_pdf_comparisons(lines, canonical, sources, items, is_private=row.is_private)
        if set(selected_qty) != source_ids:
            raise ValueError('The selected Batch / Location sources could not be verified.')
        if row.is_celiac:
            from .celiac import require_celiac_prepared_lines_available
            require_celiac_prepared_lines_available(row, (
                original['line'] for group in comparisons for original in group['originals']
                if int(original.get('covered') or 0) > 0))
        if selected_qty:
            balances = inventory_location_balance_subquery('dr_preparation_pdf_eligible',
                exclude_offer_id=retained_offer_edit_id(row))
            available = {int(value.allocation_id): max(0, int(value.available_qty or 0)) for value in db.session.execute(
                select(balances.c.allocation_id, balances.c.available_qty).where(balances.c.allocation_id.in_(source_ids)))}
            for source_id, quantity in selected_qty.items():
                source = sources[source_id]
                ensure_receipt_eligible(source.receipt, source.location, today=business_today(), error_type=ValueError)
                if quantity > available.get(source_id, 0):
                    raise ValueError(f'{source.receipt.item.item_name} · Batch {source.receipt.batch}: '
                        f'selected {quantity:,}; current Available Quantity {available.get(source_id, 0):,}.')
        entries = [line.operations_entry for line in lines if line.operations_entry is not None]
        if entries:
            entry_ids = {int(entry.id) for entry in entries}
            open_ids = set(db.session.scalars(select(OperationsOrderLine.id).where(
                OperationsOrderLine.id.in_(entry_ids), OperationsOrderLine.is_active.is_(True), open_po_predicate())))
            if open_ids != entry_ids:
                raise ValueError('A selected Sales PO or PO line is closed, inactive or cancelled. Review the current request before continuing.')
            tracking = tracking_quantity_snapshots_by_line_ids({int(entry.id) for entry in entries},
                exclude_offer_id=retained_offer_edit_id(row))
            for group in comparisons:
                for original in group['originals']:
                    line = original['line']
                    entry = line.operations_entry
                    if entry is None or not entry.is_active or int(entry.item_id) != int(line.item_id):
                        raise ValueError('An original Sales PO line is inactive or has changed Item.')
                    snapshot = tracking.get(int(entry.id))
                    remaining = max(0, int(snapshot.bookable_qty) if snapshot is not None else int(entry.quantity or 0))
                    if int(original.get('covered') or 0) > remaining:
                        raise ValueError(f'PO Line {entry.line_number}: current Remaining Eligible Quantity '
                            f'{max(0, remaining):,} no longer covers the proposed response.')
        for group in comparisons:
            for original in group['originals']:
                original['covered'] = int(original.get('covered') or 0)
        comparisons = _preparation_groups(comparisons, payload['plans'], context_lines)
        contexts = context_for_entries(entry.id for entry in entries)
        if row.is_celiac:
            for context in contexts:
                context['destination'] = row.hospital_name
                context['delivery_location'] = row.delivery_location or None
        elif row.delivery_location:
            for context in contexts:
                context['delivery_location'] = row.delivery_location
        po_numbers = list(dict.fromkeys(entry.order.external_po_number for entry in entries))
        po_ref = ', '.join(po_numbers) if po_numbers else None
        current_offer = current_cycle_offer(row)
        pdf = render_delivery_response_pdf(
            request_ref=row.request_ref, po_ref=po_ref,
            requester=getattr(row.requested_by, 'username', '—'), request_date=row.created_at,
            request_type=row.request_type_label, request_type_code=row.request_type, status=row.status_label,
            response_ref=None, response_date=None, remarks=remarks, comparisons=comparisons,
            draft=True, preparation=True, revision=int(current_offer.version if current_offer else 0) + 1,
            po_context_rows=contexts, delivery_timing=timing, requester_remarks=row.remarks,
            hospital=row.hospital_name if row.is_celiac else ', '.join(dict.fromkeys(
                str(entry.hospital).strip() for entry in entries if entry.hospital)) or None,
            delivery_location=row.delivery_location,
            celiac_area=row.celiac_area_name if row.is_celiac else None,
            number_of_breads=row.number_of_breads if row.is_celiac else None,
            number_of_meals=row.number_of_meals if row.is_celiac else None,
            box_size=row.box_size if row.is_celiac else None,
            replacement_allowed=bool(row.effective_replacement_allowed))
        filename = delivery_request_summary_filename(row.request_ref, po_ref or row.request_type_label)
        return pdf, filename.replace('_Summary', '_Unsubmitted_Summary')
