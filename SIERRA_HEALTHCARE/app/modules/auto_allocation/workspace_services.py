"""Durable allocation proposals; only Confirm invokes the canonical stock writers.

All functions share the caller's Healthcare transaction. Draft rows contain
reviewed intent and permanent links, never an independent stock ledger.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import date
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import and_, case, func, literal, or_, select, union_all
from sqlalchemy.orm import joinedload, noload, selectinload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize, begin_action
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsOrder, OperationsOrderLine, OperationsBooking, OperationsBookingHeader,
    OperationsBatchAllocation, OperationsBatchAllocationLine)
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from .models import AutoAllocationDraft as Plan, AutoAllocationDraftLine as PlanLine, AutoAllocationDraftBatch as PlanBatch
from . import services as legacy, workspace_rules as rules, workspace_queries as queries, workspace_excel as excel

SCHEMA = 298
STALE = 'This allocation changed. Reopen it or recalculate and review before continuing.'


def _require(user, *, edit=False):
    from SIERRA_HEALTHCARE.app.independent.database import target
    from apex_runtime.submodule_access import submodule_permissions
    rights = submodule_permissions(user,'healthcare','auto_allocation.hub')
    if target() != 'healthcare' or not rights['edit' if edit else 'view']:
        raise PermissionError('You do not have permission for this Auto Allocation action.')
    if edit and getattr(user, 'access_status', 'ACTIVE') != 'ACTIVE':
        raise PermissionError('An active Healthcare user is required to edit allocations.')


def permissions(user):
    from apex_runtime.submodule_access import submodule_permissions
    allocation = submodule_permissions(user,'healthcare','auto_allocation.hub')
    booking = submodule_permissions(user,'healthcare','operations.booked_qty')
    return {'can_edit':allocation['edit'], 'can_confirm_normal':allocation['edit'] and booking['edit']}


def _require_booking(user):
    _require(user,edit=True)
    if not permissions(user)['can_confirm_normal']:
        raise PermissionError('Delivery Schedule booking edit permission is also required to confirm this allocation.')


def _schema():return Plan.filter_context['workspace_version'].astext == str(SCHEMA)


def _iso(value):return value.isoformat() if value is not None else None


def _state(line, *, saved=False):
    if line.booking_id is not None:return 'CONFIRMED'
    state = (line.snapshot or {}).get('state', 'PENDING')
    # Existing 0298–0301 plans may still contain zero-quantity PENDING rows.
    # Project them as historical review evidence without mutating old records.
    if saved and state == 'PENDING' and int(line.proposed_qty) <= 0:return 'UNALLOCATED'
    return state


def _pending(*, include_zero=False):
    pending = and_(PlanLine.booking_id.is_(None), func.coalesce(PlanLine.snapshot['state'].astext, 'PENDING') == 'PENDING')
    return pending if include_zero else and_(pending, PlanLine.proposed_qty > 0)


def _count_state():
    state = func.coalesce(PlanLine.snapshot['state'].astext, 'PENDING')
    return case((PlanLine.booking_id.is_not(None), 'confirmed_count'),
        (state == 'REMOVED', 'removed_count'),
        (or_(state == 'UNALLOCATED', PlanLine.proposed_qty <= 0), 'unallocated_count'),
        else_='pending_count')


def _empty_counts():
    return {'pending_count':0, 'confirmed_count':0, 'removed_count':0, 'unallocated_count':0}


def _archive_unallocated(rows):
    # Draft calculations retain zero rows until Save. For a saved plan they
    # are not booking intent; keep their IDs, uploaded demand, snapshots and
    # audit trail in history only. Do not release or create any reservation.
    archived = []
    now = utcnow().isoformat()
    for row in rows:
        if _state(row) != 'PENDING' or int(row.proposed_qty) > 0:continue
        row.snapshot = {**(row.snapshot or {}), 'state':'UNALLOCATED',
            'unallocated_at':now, 'unallocated_reason':'Zero allocated quantity; excluded from saved pending lines.'}
        row.validation_state = 'UNALLOCATED'
        archived.append(str(row.id))
    return archived


def _visible_entries(user, ids):
    if not ids:return set()
    return set(db.session.scalars(apply_operations_scope(select(OperationsOrderLine.id).join(OperationsOrder,
        OperationsOrder.id == OperationsOrderLine.operations_order_id).where(OperationsOrderLine.id.in_(ids)), user)))


def _visible_line_predicate(user):
    stmt = apply_operations_scope(select(OperationsOrderLine.id).join(OperationsOrder,
        OperationsOrder.id == OperationsOrderLine.operations_order_id), user)
    return PlanLine.operations_entry_id.in_(stmt)


def _inaccessible_plan(user):
    return select(PlanLine.id).where(PlanLine.draft_id == Plan.id,~_visible_line_predicate(user)).correlate(Plan).exists()


def _get(user, plan_id, *, lock=False, validation=False):
    _require(user)
    stmt = select(Plan).where(Plan.id == rules.identity(plan_id, 'Allocation'), Plan.created_by == user.id,
        Plan.status != 'DELETED', _schema(),~_inaccessible_plan(user)).options(noload(Plan.lines),joinedload(Plan.creator))
    if lock:stmt = stmt.with_for_update(of=Plan).execution_options(populate_existing=True)
    plan = db.session.scalar(stmt)
    if plan is None or (plan.filter_context or {}).get('kind') != ('EXCEL_VALIDATION' if validation else 'PLAN'):
        raise rules.AllocationError('Allocation not found or no longer available within your complete current Sales scope.')
    if validation:
        ids = {int(row['operations_line_id']) for row in plan.filter_context.get('validation',{}).get('rows',[]) if row.get('operations_line_id')}
        if ids and _visible_entries(user,ids) != ids:
            raise PermissionError('The uploaded validation contains PO lines outside your current Sales scope. Revalidate the workbook.')
    return plan


def _version(plan, version):
    if str(plan.version) != str(version):raise legacy.ProposalChanged(STALE)


def _lock_plan(plan_id):legacy._lock_key('workspace-plan:' + str(rules.identity(plan_id, 'Allocation')))


def _lines(plan, *, batches=False, lock=False):
    stmt = select(PlanLine).where(PlanLine.draft_id == plan.id).order_by(PlanLine.id)
    stmt = stmt.options(selectinload(PlanLine.batches) if batches else noload(PlanLine.batches))
    if lock:stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return list(db.session.scalars(stmt))


def _line(user, plan, line_id, *, lock=False, batches=False):
    stmt = select(PlanLine).where(PlanLine.draft_id == plan.id, PlanLine.id == rules.identity(line_id, 'Allocation line'),
        _visible_line_predicate(user)).options(selectinload(PlanLine.batches) if batches else noload(PlanLine.batches))
    if lock:stmt = stmt.with_for_update().execution_options(populate_existing=True)
    if batches:
        # A preceding grid read can leave a noload collection in this session.
        stmt = stmt.execution_options(populate_existing=True)
    row = db.session.scalar(stmt)
    if row is None:raise rules.AllocationError('Allocation line is unavailable in your current Sales scope.')
    return row


def _audit(user, plan, action, metadata, summary=None):
    add_audit_event(module='auto_allocation', action='workspace_' + action,
        entity_type='auto_allocation_draft', entity_id=plan.id, reference=plan.draft_ref,
        actor_id=user.id, summary=summary or f'{plan.draft_ref}: {action.replace("_", " ")}.',
        metadata={'workspace_version':SCHEMA, 'plan_id':str(plan.id), 'version':plan.version, **metadata})


def _touch(plan, context=None):
    if context is not None:plan.filter_context = context
    plan.version += 1; plan.updated_at = utcnow()


def _new(user, kind):
    plan = Plan(draft_ref=next_reference('AAD'), submission_key=str(uuid4()), created_by=user.id,
        status='DRAFT', version=1, filter_context={'workspace_version':SCHEMA, 'kind':kind, 'saved':False})
    db.session.add(plan); db.session.flush()
    return plan


def _counts(plan_id, user=None):
    state = _count_state()
    stmt = select(state.label('count_state'),func.count().label('total')).where(PlanLine.draft_id == plan_id)
    if user is not None:stmt = stmt.where(_visible_line_predicate(user))
    result = _empty_counts()
    for row in db.session.execute(stmt.group_by('count_state')):result[row.count_state] += row.total
    return result


def _counts_many(plan_ids, user):
    result = {identity:_empty_counts() for identity in plan_ids}
    if not plan_ids:return result
    state = _count_state()
    stmt = select(PlanLine.draft_id,state.label('count_state'),func.count().label('total')).where(
        PlanLine.draft_id.in_(plan_ids),_visible_line_predicate(user)).group_by(PlanLine.draft_id,'count_state')
    for row in db.session.execute(stmt):
        result[row.draft_id][row.count_state] += row.total
    return result


def plan_payload(user, plan):
    ctx = plan.filter_context or {}; cfg = deepcopy(ctx.get('configuration', {}))
    counts = _counts(plan.id, user)
    return {'id':str(plan.id), 'reference':plan.draft_ref, 'name':ctx.get('name') or plan.draft_ref,
        'version':plan.version, 'method':cfg.get('method', 'choose'), 'saved':ctx.get('saved') is True,
        'status':'CONFIRMED' if counts['confirmed_count'] and not counts['pending_count'] else 'PENDING' if ctx.get('saved') else 'UNSAVED',
        'created_at':_iso(plan.created_at), 'updated_at':_iso(plan.updated_at),
        'created_by':plan.creator.username if plan.creator else str(plan.created_by), 'created_by_id':str(plan.created_by),
        'configuration':cfg, 'rules':deepcopy(cfg.get('rules', {})), 'filters':deepcopy(cfg.get('filters', {})),
        'item_limits':deepcopy(cfg.get('item_limits', {})), 'area_priority':list(cfg.get('area_priority', [])),
        'calculated_on':ctx.get('calculated_on'), 'requires_recalculation':bool(ctx.get('requires_recalculation')),
        'can_edit':permissions(user)['can_edit'], **counts}


def validate_excel(user, data, filename=''):
    _require(user, edit=True)
    result = excel.validate(user, data)
    plan = _new(user, 'EXCEL_VALIDATION')
    ctx = dict(plan.filter_context)
    ctx.update(validation=result, filename=str(filename or '')[:200], upload_digest=sha256(data).hexdigest())
    plan.filter_context = ctx
    token = legacy._signer().dumps({'actor':str(user.id), 'workspace':'healthcare', 'purpose':'workspace_excel', 'id':str(plan.id)})
    _audit(user, plan, 'excel_validated', {'valid':result['valid'], 'row_count':result['row_count'],
        'invalid_count':result['invalid_count'], 'upload_digest':ctx['upload_digest']})
    # Preview is bounded; the validation and error report always retain every row.
    return {key:value for key,value in result.items() if key not in ('targets','rows')} | {
        'rows':result['rows'][:200], 'preview_count':min(200, result['row_count']), 'validation_token':token,
        'excel_token':token if result['valid'] else None}


def _excel_result(user, token, *, valid=True):
    payload = legacy._token(token, user, 'workspace_excel', 7 * 24 * 3600)
    plan = _get(user, payload.get('id'), validation=True)
    result = (plan.filter_context or {}).get('validation', {})
    if valid and (not result.get('valid') or not result.get('targets')):
        raise rules.AllocationError('Resolve every uploaded row and validate the workbook before allocating.')
    return plan, result


def excel_errors(user, token):
    _require(user)
    return excel.errors_xlsx(_excel_result(user, token, valid=False)[1])


def _scope(user, config, *, excel_result=None):
    if config['method'] == 'excel':
        if excel_result is None:raise rules.AllocationError('Validate an Excel workbook before allocating.')
        rows = queries.load_lines(user, line_ids=list(excel_result['targets']), require_all=True)
        uploaded = defaultdict(list)
        for original in excel_result.get('rows',[]):
            if original.get('operations_line_id') in excel_result['targets']:uploaded[original['operations_line_id']].append(original)
        for row in rows:
            target = int(excel_result['targets'][row['operations_line_id']])
            if target > int(row['open_qty']):
                raise legacy.ProposalChanged(f"PO {row['po_number']} / Line {row['line_number']} has less remaining quantity. Revalidate the workbook.")
            from apex_runtime.stock_keys import item_key
            current_item = {item_key(value) for value in (row['item_name'],row['item_code']) if value}
            for original in uploaded[row['operations_line_id']]:
                supplied_item = item_key(original.get('uploaded_item'))
                if (row['po_number'] != original['po_number'] or row['line_number'] != original['line_number']
                    or supplied_item and supplied_item not in current_item
                    or original.get('uploaded_ordered_qty') is not None and original['uploaded_ordered_qty'] != row['ordered_qty']):
                    raise legacy.ProposalChanged('An uploaded PO identity, Item or supplied Ordered Qty changed. Revalidate the workbook before allocating.')
        return rows
    if not config['selected_po_ids']:raise rules.AllocationError('Select at least one eligible Sales PO.')
    rows = queries.load_lines(user, config['filters'], po_ids=config['selected_po_ids'], item_ids=config['selected_item_ids'])
    if not rows:raise rules.AllocationError('No eligible open PO lines match the selected POs and Items.')
    return rows


def stock_summary(user, value):
    _require(user)
    config = rules.configuration(value)
    result = _excel_result(user, value.get('excel_token'))[1] if config['method'] == 'excel' else None
    rows = _scope(user, config, excel_result=result)
    sources = rules.eligible_sources(queries.sources_for({row['item_id'] for row in rows}), config['rules']['min_shelf_life'], business_today())
    from .pools import attach, pool
    rows = attach(rows,sources)
    stock = defaultdict(int)
    for source in sources:stock[pool(source)] += int(source['available_qty'])
    items, areas = {}, {}
    for row in rows:
        entry = items.setdefault(pool(row), {'id':pool(row),'name':row['item_name'],'code':row['item_code'],'open_qty':0})
        entry['open_qty'] += int(result['targets'][row['operations_line_id']] if result else row['open_qty'])
        if row['area_id']:areas[row['area_id']] = row['area']
    for entry in items.values():
        item = entry['id']; maximum = min(entry['open_qty'], stock[item])
        entry.update(open_qty=str(entry['open_qty']), eligible_stock=str(stock[item]), maximum_limit=str(maximum),
            effective_limit=str(min(maximum, int(config['item_limits'].get(item, maximum))) if config['method'] == 'choose' else maximum))
    return {'items':sorted(items.values(), key=lambda row:(row['name'].casefold(),int(row['id']))),
        'areas':[{'id':key,'label':value} for key,value in sorted(areas.items(), key=lambda pair:(pair[1],int(pair[0])))]}


def stock_rows(user, item_id, minimum='40', page=1, per_page=10):
    _require(user)
    item_id = str(rules.identity(item_id, 'Item'))
    # Stock inspection is restricted to an Item present in authorized product demand.
    if not db.session.scalar(queries.base_statement(user).with_only_columns(OperationsOrderLine.id)
        .where(OperationsOrderLine.item_id == int(item_id)).limit(1)):
        raise rules.AllocationError('Item is outside your current allocation scope.')
    sources = rules.eligible_sources(queries.sources_for([item_id]), rules.percentage(minimum, 'Minimum shelf life'), business_today())
    rows, pagination = queries.paginate(sources, page, per_page)
    return {'rows':rows, 'pagination':pagination, 'eligible_stock':str(sum(int(row['available_qty']) for row in sources))}


def _replace_rows(plan, rows, old_lines):
    by_entry = {str(line.operations_entry_id):line for line in old_lines}
    current_ids = {row['operations_line_id'] for row in rows}
    for old in old_lines:
        if _state(old) == 'CONFIRMED' or str(old.operations_entry_id) in current_ids:continue
        if _state(old) != 'REMOVED':
            old.snapshot = {**old.snapshot, 'state':'REMOVED', 'removed_at':utcnow().isoformat(),
                'removal_reason':'No longer eligible in the recalculated demand', 'removed_qty':str(old.proposed_qty)}
            old.validation_state = 'REMOVED'
    for row in rows:
        line = by_entry.get(row['operations_line_id'])
        if line is not None and line.booking_id is not None:continue
        if line is None:
            line = PlanLine(draft_id=plan.id, operations_entry_id=int(row['operations_line_id']), proposed_qty=0,
                validation_state='PENDING', snapshot={}, batches=[])
            db.session.add(line); old_lines.append(line)
        previous = line.snapshot or {}
        # Keep exact line identity and setup while replacing only unconfirmed intent.
        setup = {key:previous[key] for key in ('asn','removed_at','removal_reason','restored_at') if key in previous}
        if row['state'] == 'REMOVED' and previous:
            snapshot = {**previous, **setup, 'state':'REMOVED'}
            if previous.get('state') != 'REMOVED':
                snapshot.update(removed_at=utcnow().isoformat(), removal_reason='Excluded from allocation', removed_qty=str(line.proposed_qty))
            line.snapshot = snapshot; line.validation_state = 'REMOVED'
            continue
        line.proposed_qty = int(row['allocated_qty']); line.validation_state = row['state']
        line.snapshot = {**row, **setup, 'asn':setup.get('asn', {'enabled':False}), 'requires_stock_reselection':False}
        old_batches = {str(batch.inventory_allocation_id):batch for batch in line.batches}
        selected = set()
        for source in row['batches']:
            key = source['allocation_id']; selected.add(key); batch = old_batches.get(key)
            if batch is None:
                batch = PlanBatch(inventory_allocation_id=int(key), inventory_receipt_id=int(source['inventory_id']), proposed_qty=int(source['qty']))
                line.batches.append(batch)
            else:batch.proposed_qty = int(source['qty'])
        for key, batch in old_batches.items():
            if key not in selected:line.batches.remove(batch)
    db.session.flush()
    for line in old_lines:
        if _state(line) != 'PENDING':continue
        identities = {str(batch.inventory_allocation_id):str(batch.id) for batch in line.batches}
        snapshot = dict(line.snapshot)
        snapshot['batches'] = [{**source,'id':identities.get(source['allocation_id'])} for source in snapshot.get('batches',[])]
        line.snapshot = snapshot


def calculate(user, value, *, recalculate=False):
    _require(user, edit=True)
    plan = None; old_lines = []; original_context = {}
    if value.get('plan_id'):
        _lock_plan(value['plan_id']); plan = _get(user, value['plan_id'], lock=True); _version(plan, value.get('version'))
        original_context = deepcopy(plan.filter_context); old_lines = _lines(plan, batches=True)
        if recalculate:value = {**original_context['configuration'], 'plan_id':str(plan.id), 'version':plan.version}
    config = rules.configuration(value)
    confirmed = [row for row in old_lines if _state(row) == 'CONFIRMED']
    if confirmed and config != rules.configuration(original_context['configuration']):
        raise rules.AllocationError('This plan already contains confirmed bookings. Recalculate its pending lines using the saved configuration or start a new allocation.')
    excel_plan = None; excel_result = None
    if config['method'] == 'excel':
        if original_context.get('excel_source_id') and not value.get('excel_token'):
            excel_plan = _get(user, original_context['excel_source_id'], validation=True)
            excel_result = (excel_plan.filter_context or {}).get('validation')
        else:excel_plan, excel_result = _excel_result(user, value.get('excel_token'))
    confirmed_ids = {str(row.operations_entry_id) for row in confirmed}
    if excel_result and confirmed_ids:
        excel_result = {**excel_result, 'targets':{key:qty for key,qty in excel_result['targets'].items() if key not in confirmed_ids}}
    if excel_result is not None and not excel_result['targets']:
        demand = []
    else:demand = _scope(user, config, excel_result=excel_result)
    demand = [row for row in demand if row['operations_line_id'] not in confirmed_ids]
    # Confirmed commitments consume the original item limit exactly once.
    engine_config = deepcopy(config)
    used = defaultdict(int)
    for row in confirmed:used[row.snapshot.get('stock_pool_id',row.snapshot['item_id'])] += int(row.proposed_qty)
    for item, limit in list(engine_config['item_limits'].items()):engine_config['item_limits'][item] = str(max(0, int(limit) - used[item]))
    result = rules.allocate(demand, queries.sources_for({row['item_id'] for row in demand} | set(used)), engine_config,
        business_today(), excel_targets=excel_result['targets'] if excel_result else None)
    if sum(len(row['batches']) for row in result['rows']) > 100000:
        raise rules.AllocationError('This allocation contains more than 100,000 batch selections. Narrow the selected demand.')
    was_existing = plan is not None
    if plan is None:plan = _new(user, 'PLAN')
    previous_proposal = [{'id':str(line.id),'operations_line_id':str(line.operations_entry_id),'state':_state(line),
        'allocated_qty':str(line.proposed_qty),'batches':deepcopy((line.snapshot or {}).get('batches',[]))}
        for line in old_lines if _state(line) != 'CONFIRMED']
    _replace_rows(plan, result['rows'], old_lines)
    archived = _archive_unallocated(old_lines) if original_context.get('saved') else []
    totals = result['item_totals']
    if confirmed:
        old_totals = {row['id']:row for row in original_context.get('item_totals', [])}
        totals_by_id = {row['id']:row for row in totals}
        for item, quantity in used.items():
            previous_item = old_totals[item]
            entry = totals_by_id.setdefault(item, {**previous_item, 'allocated_qty':'0', 'line_count':0, 'allocated_line_count':0, 'open_qty':'0'})
            entry['allocated_qty'] = str(int(entry['allocated_qty']) + quantity)
            entry['line_count'] += sum(row.snapshot.get('stock_pool_id',row.snapshot['item_id']) == item for row in confirmed)
            entry['allocated_line_count'] += sum(row.snapshot.get('stock_pool_id',row.snapshot['item_id']) == item for row in confirmed)
        for item, entry in totals_by_id.items():
            if item in old_totals:
                entry['eligible_stock'] = old_totals[item]['eligible_stock']; entry['effective_limit'] = old_totals[item]['effective_limit']
            entry['remaining_stock'] = str(max(0, int(entry['eligible_stock']) - int(entry['allocated_qty'])))
            entry['remaining_limit'] = str(max(0, int(entry['effective_limit']) - int(entry['allocated_qty'])))
        totals = sorted(totals_by_id.values(), key=lambda row:(row['name'].casefold(),int(row['id'])))
    context = {**(plan.filter_context or {}), 'workspace_version':SCHEMA, 'kind':'PLAN', 'configuration':config,
        'calculated_on':result['calculated_on'], 'requires_recalculation':False, 'item_totals':totals}
    if excel_plan:context.update(excel_source_id=str(excel_plan.id), excel_rows=(excel_plan.filter_context['validation']['rows']))
    if any(row['state'] == 'PENDING' and (not context.get('saved') or int(row['allocated_qty']) > 0) for row in result['rows']):plan.status = 'DRAFT'
    elif context.get('saved') and confirmed:
        plan.status = 'BOOKED'
        if plan.booked_at is None:plan.booked_at = utcnow()
    _touch(plan, context); plan.submission_digest = rules.digest({'configuration':config, 'rows':result['rows']})
    _audit(user, plan, 'recalculated' if was_existing else 'calculated', {'configuration':config,
        'line_count':len(result['rows']), 'confirmed_preserved':len(confirmed), 'item_totals':totals,
        'stock_reserved':False, 'proposal_digest':plan.submission_digest,
        'previous_configuration':original_context.get('configuration'),'previous_proposal':previous_proposal,
        'zero_quantity_archived_line_ids':archived})
    return plan


def save(user, plan_id, value):
    _require(user, edit=True); _lock_plan(plan_id); plan = _get(user, plan_id, lock=True); _version(plan, value.get('version'))
    ctx = deepcopy(plan.filter_context)
    if ctx.get('requires_recalculation'):raise legacy.ProposalChanged('Recalculate and review this allocation before saving.')
    name = ' '.join(str(value.get('name') or plan.draft_ref).split())
    if len(name) > 120:raise rules.AllocationError('Allocation name must contain at most 120 characters.')
    # Count authoritative pending rows across every page, not client totals.
    count = int(db.session.scalar(select(func.count()).select_from(PlanLine).where(
        PlanLine.draft_id == plan.id, _pending(), _visible_line_predicate(user))) or 0)
    if not count:
        raise rules.AllocationError('Allocate a positive quantity to at least one PO line before saving.')
    zero_rows = list(db.session.scalars(select(PlanLine).where(PlanLine.draft_id == plan.id,
        _pending(include_zero=True), PlanLine.proposed_qty <= 0, _visible_line_predicate(user))
        .options(noload(PlanLine.batches)).order_by(PlanLine.id).with_for_update()))
    archived = _archive_unallocated(zero_rows)
    if not ctx.get('saved'):ctx['original_saved_item_totals'] = deepcopy(ctx.get('item_totals',[]))
    ctx.update(saved=True, name=name); _touch(plan, ctx)
    _audit(user, plan, 'saved', {'name':name, 'saved_line_count':count, 'zero_quantity_archived_line_ids':archived,
        'stock_reserved':False}, f'{plan.draft_ref}: saved {count} positively allocated pending lines; zero quantities excluded; stock remains available until confirmation.')
    return plan


def _page_numbers(value, total):
    try:page, size = max(1, int(value.get('page') or 1)), int(value.get('per_page') or 10)
    except (TypeError, ValueError):raise rules.AllocationError('Page and page size must be whole numbers.') from None
    if not 1 <= size <= 1000:raise rules.AllocationError('Page size must be between 1 and 1,000.')
    pages = max(1, (total + size - 1) // size); page = min(page, pages)
    return {'page':page, 'pages':pages, 'per_page':size, 'total':total}


def _truth(value, default=False):return default if value is None else value is True or str(value).lower() == 'true'


def _canonical_bookings(ids):
    if not ids:return {}
    stmt = select(OperationsBooking).where(OperationsBooking.id.in_(ids)).options(
        selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines)
            .joinedload(OperationsBatchAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
        selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines)
            .joinedload(OperationsBatchAllocationLine.inventory_receipt).joinedload(InventoryReceipt.flavour),
        selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines)
            .joinedload(OperationsBatchAllocationLine.location).joinedload(Location.warehouse))
    return {row.id:row for row in db.session.scalars(stmt)}


def _canonical_batches(booking, today):
    rows = []
    for group in booking.batch_allocations:
        if group.status not in ('ACTIVE', 'CONSUMED'):continue
        for position in group.lines:
            receipt, location = position.inventory_receipt, position.location
            qty = int(position.allocated_qty)
            if qty <= 0:continue
            row = {'id':str(position.id), 'allocation_line_id':str(position.id), 'allocation_id':str(position.inventory_allocation_id),
                'allocation_group_id':str(group.id), 'allocation_reference':group.allocation_ref, 'allocation_status':group.status,
                'inventory_id':str(position.inventory_receipt_id), 'item_id':str(receipt.item_id if receipt else group.item_id),
                'eligible_item_ids':[str(group.item_id)], 'item_code':receipt.stock_code if receipt else '',
                'source_unit':receipt.item.stock_uom if receipt else '',
                'location_id':str(position.location_id), 'warehouse_id':str(location.warehouse_id) if location else None,
                'warehouse':location.warehouse.warehouse_code if location and location.warehouse else '',
                'location':location.display_name if location else '', 'batch':receipt.batch if receipt else '',
                'batch_number':receipt.batch if receipt else '', 'mfg_date':_iso(receipt.mfg_date) if receipt else None,
                'exp_date':_iso(receipt.exp_date) if receipt else None, 'qty':str(qty), 'issued_qty':str(position.issued_qty or 0)}
            shelf = rules.shelf_life(row, today)
            row['shelf_life'] = format(shelf.quantize(rules.Decimal('0.01')), 'f') if shelf is not None else None
            rows.append(row)
    return sorted(rows, key=lambda row:(row['exp_date'] or '9999-12-31', int(row['inventory_id']), int(row['allocation_id'])))


def _row_payload(user, plan, line, booking=None, *, batches=False):
    row = deepcopy(line.snapshot or {}); row.pop('batches', None)
    state = _state(line, saved=bool(plan.filter_context.get('saved'))); rights = permissions(user); permitted = rights['can_edit']
    row.update(id=str(line.id), operations_line_id=str(line.operations_entry_id), state=state,
        allocated_qty='0' if state == 'REMOVED' else str(line.proposed_qty),
        delivery_date=_iso(line.delivery_date), booking_id=str(line.booking_id) if line.booking_id else None,
        booking_reference=line.booking_reference, can_edit=permitted and state == 'PENDING',
        can_confirm=rights['can_confirm_normal'] and state == 'PENDING' and int(line.proposed_qty) > 0
            and plan.filter_context.get('saved') is True and not plan.filter_context.get('requires_recalculation')
            and not row.get('requires_stock_reselection'),
        asn=deepcopy(row.get('asn', {'enabled':False})))
    sources = (line.snapshot or {}).get('batches', [])
    if state == 'CONFIRMED':
        row.update(booking_status=booking.status if booking else 'MISSING',
            actual_booking_qty=str(booking.booked_qty) if booking else None,
            booking_header_id=str(booking.booking_header_id) if booking else None)
        if booking:
            row.update(booking_reference=booking.booking_ref, delivery_date=_iso(booking.delivery_date),
                allocated_qty=str(booking.booked_qty), actual_fulfillment_qty=str(booking.actual_fulfillment_qty))
            sources = _canonical_batches(booking, business_today())
        else:sources = []
        row['can_confirm'] = False; row['can_edit'] = False
    if row['asn'].get('enabled'):
        try:
            from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
            require_action(user, 'create'); require_action(user, 'allocate')
        except PermissionError:row['can_confirm'] = False
    if state == 'PENDING' and not row['can_confirm']:
        row['confirm_reason'] = ('Recalculate and review before confirmation.' if plan.filter_context.get('requires_recalculation') or row.get('requires_stock_reselection')
            else 'No allocated stock.' if not int(line.proposed_qty) else 'Save this allocation before confirming.' if not plan.filter_context.get('saved')
            else 'Required booking or ASN permission is unavailable.')
    # Always project current allocation coverage from the authoritative
    # quantity and recorded open quantity, not a stale saved percentage.
    row['coverage_percent'] = rules.reporting_coverage(row['allocated_qty'], row.get('open_qty'))
    if state == 'UNALLOCATED':sources = []
    row['batch_count'] = len(sources)
    if batches:row['batches'] = sources
    return row


def _live_pending(user, plan, rows):
    if not plan.filter_context.get('saved'):return rows
    ids = [row['operations_line_id'] for row in rows if row['state'] == 'PENDING']
    if not ids:return rows
    # Read exact page identities; the unfiltered invoice register is never built.
    current = {row['operations_line_id']:row for row in queries.load_lines(user,
        plan.filter_context['configuration']['filters'],line_ids=ids)}
    for row in rows:
        if row['state'] != 'PENDING':continue
        fresh = current.get(row['operations_line_id'])
        row['open_qty'] = fresh['open_qty'] if fresh else '0'
        row['current_open_qty'] = row['open_qty']
        row['coverage_percent'] = rules.reporting_coverage(row['allocated_qty'], row['open_qty'])
        if fresh is None:
            row['can_confirm'] = False; row['current_validation'] = row['confirm_reason'] = 'This PO line is no longer eligible or has no remaining quantity. Recalculate before confirming.'
        elif int(row['allocated_qty']) > int(fresh['open_qty']):
            row['can_confirm'] = False; row['current_validation'] = row['confirm_reason'] = 'Current remaining quantity is below the saved allocation. Recalculate before confirming.'
    return rows


def _item_totals(user, plan, *, current=False):
    # Original stock and item limits remain historical; active planned quantities
    # are recomputed from the complete plan independently of table filters/pages.
    totals = {entry['id']:{**entry, 'allocated_qty':0, 'line_count':0, 'allocated_line_count':0} for entry in plan.filter_context.get('item_totals', [])}
    original_stock = {entry['id']:entry for entry in plan.filter_context.get('original_saved_item_totals',[])}
    for key,entry in totals.items():
        entry['calculated_eligible_stock'] = entry['eligible_stock']
        if key in original_stock:entry['eligible_stock'] = original_stock[key]['eligible_stock']
    item_id = func.coalesce(PlanLine.snapshot['stock_pool_id'].astext,PlanLine.snapshot['item_id'].astext)
    stmt = select(item_id.label('item_id'), func.sum(PlanLine.proposed_qty).label('qty'),
        func.count().label('line_count'), func.sum(case((PlanLine.proposed_qty > 0, 1), else_=0)).label('allocated_count'))
    stmt = stmt.where(PlanLine.draft_id == plan.id, _visible_line_predicate(user),
        or_(PlanLine.booking_id.is_not(None), func.coalesce(PlanLine.snapshot['state'].astext, 'PENDING') != 'REMOVED'))
    if plan.filter_context.get('saved'):
        stmt = stmt.where(or_(PlanLine.booking_id.is_not(None), _pending()))
    for row in db.session.execute(stmt.group_by(item_id)):
        if row.item_id in totals:totals[row.item_id].update(allocated_qty=int(row.qty or 0),line_count=row.line_count,allocated_line_count=int(row.allocated_count or 0))
    live = defaultdict(int)
    visible_items = set(db.session.scalars(select(item_id)
        .where(PlanLine.draft_id == plan.id, _visible_line_predicate(user)).distinct()))
    totals = {key:value for key,value in totals.items() if key in visible_items}
    if current and totals:
        eligible = rules.eligible_sources(queries.sources_for(totals), plan.filter_context['configuration']['rules']['min_shelf_life'], business_today())
        for row in eligible:live[row.get('stock_pool_id',row['item_id'])] += int(row['available_qty'])
    for key, entry in totals.items():
        qty = entry['allocated_qty']; entry['allocated_qty'] = str(qty)
        entry['remaining_stock'] = str(max(0, int(entry['eligible_stock']) - qty))
        entry['remaining_limit'] = str(max(0, int(entry['effective_limit']) - qty))
        if current:entry['current_available'] = str(live[key])
    return sorted(totals.values(), key=lambda row:(row['name'].casefold(), int(row['id'])))


def review(user, plan_id, value=None):
    _require(user); value = value or {}; plan = _get(user, plan_id)
    stmt = select(PlanLine).where(PlanLine.draft_id == plan.id, _visible_line_predicate(user))
    if _truth(value.get('removed_only')):
        stmt = stmt.where(PlanLine.booking_id.is_(None), PlanLine.snapshot['state'].astext == 'REMOVED')
    elif _truth(value.get('include_removed')):pass
    elif _truth(value.get('pending_only'), bool(plan.filter_context.get('saved'))):
        stmt = stmt.where(_pending(include_zero=not plan.filter_context.get('saved')))
    elif plan.filter_context.get('saved'):
        stmt = stmt.where(or_(PlanLine.booking_id.is_not(None), _pending()))
    else:stmt = stmt.where(or_(PlanLine.booking_id.is_not(None), PlanLine.snapshot['state'].astext != 'REMOVED'))
    if _truth(value.get('allocated_only')):stmt = stmt.where(PlanLine.proposed_qty > 0)
    if value.get('item_id'):
        selected_item = str(rules.identity(value['item_id'], 'Item'))
        stmt = stmt.where(func.coalesce(PlanLine.snapshot['stock_pool_id'].astext,
                                        PlanLine.snapshot['item_id'].astext) == selected_item)
    term = str(value.get('q') or '').strip()[:200]
    if term:
        pattern = '%' + term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        stmt = stmt.where(or_(*(PlanLine.snapshot[key].astext.ilike(pattern, escape='\\') for key in (
            'po_number','line_number','item_name','item_code','facility','area'))))
    total = int(db.session.scalar(select(func.count()).select_from(stmt.with_only_columns(PlanLine.id).subquery())) or 0)
    pagination = _page_numbers(value, total)
    sorts = {'schedule':PlanLine.snapshot['schedule_date'].astext,'po':PlanLine.snapshot['po_number'].astext,
        'item':PlanLine.snapshot['item_name'].astext,'area':PlanLine.snapshot['area'].astext,'allocated':PlanLine.proposed_qty}
    sort = value.get('sort') or 'schedule'; direction = value.get('direction') or 'asc'
    if sort not in sorts or direction not in ('asc','desc'):raise rules.AllocationError('Choose a valid allocation sort order.')
    ordering = sorts[sort].desc().nullslast() if direction == 'desc' else sorts[sort].asc().nullslast()
    records = list(db.session.scalars(stmt.options(noload(PlanLine.batches)).order_by(
        ordering, PlanLine.operations_entry_id, PlanLine.id)
        .limit(pagination['per_page']).offset((pagination['page'] - 1) * pagination['per_page'])))
    bookings = _canonical_bookings([row.booking_id for row in records if row.booking_id])
    header = plan_payload(user, plan)
    rows = _live_pending(user,plan,_enrich_asn([_row_payload(user,plan,row,bookings.get(row.booking_id)) for row in records],bookings))
    return {'plan':header, 'rows':rows,
        'pagination':pagination, 'item_totals':_item_totals(user,plan,current=bool(plan.filter_context.get('saved'))),
        'removed_count':header['removed_count']}


def line_batches(user, plan_id, line_id):
    plan = _get(user, plan_id); line = _line(user,plan,line_id)
    booking = _canonical_bookings([line.booking_id]).get(line.booking_id) if line.booking_id else None
    payload = _row_payload(user,plan,line,booking,batches=True)
    return {'line_id':str(line.id),'rows':payload['batches'],'batches':payload['batches'],'allocated_qty':payload['allocated_qty']}


def list_plans(user, value=None):
    _require(user); value = value or {}
    from .direct_models import DirectAllocation
    draft_source = case((_schema(), 'workspace'), else_='legacy_draft')
    saved = select(Plan.id.label('id'), Plan.draft_ref.label('reference'), Plan.created_at.label('created_at'),
        Plan.status.label('status'), Plan.version.label('version'), draft_source.label('source'),
        func.coalesce(Plan.filter_context['name'].astext,Plan.draft_ref).label('name'),
        func.coalesce(Plan.filter_context['configuration']['method'].astext,'choose').label('method'))
    saved = saved.where(Plan.created_by == user.id, Plan.status != 'DELETED',~_inaccessible_plan(user),or_(
        Plan.filter_context['workspace_version'].astext.is_(None), and_(_schema(), Plan.filter_context['kind'].astext == 'PLAN',
        Plan.filter_context['saved'].astext == 'true')))
    alternatives = [saved]
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
    direct_allowed = not scope_for_user(user).restricted and module_permissions(user,'operations_booked_qty').view
    if direct_allowed:
        alternatives.append(select(DirectAllocation.id.label('id'), DirectAllocation.reference.label('reference'),
            DirectAllocation.created_at.label('created_at'), DirectAllocation.status.label('status'), literal(1).label('version'),
            literal('legacy_direct').label('source'), DirectAllocation.reference.label('name'),literal('legacy').label('method'))
            .where(DirectAllocation.created_by == user.id))
    combined = union_all(*alternatives).subquery() if len(alternatives) > 1 else saved.subquery()
    stmt = select(combined)
    term = str(value.get('q') or '').strip()[:200]
    if term:
        pattern = '%' + term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        stmt = stmt.where(or_(combined.c.reference.ilike(pattern,escape='\\'),combined.c.name.ilike(pattern,escape='\\')))
    total = int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    pagination = _page_numbers(value,total)
    records = db.session.execute(stmt.order_by(combined.c.created_at.desc(),combined.c.id.desc())
        .limit(pagination['per_page']).offset((pagination['page'] - 1) * pagination['per_page'])).mappings().all()
    counts = _counts_many([record['id'] for record in records if record['source'] != 'legacy_direct'],user)
    rights = permissions(user); result = []
    for record in records:
        row = dict(record); row.update(id=str(row['id']),created_at=_iso(row['created_at']),saved=True,legacy=row['source'] != 'workspace')
        if row['source'] == 'workspace':
            row.update(counts[int(row['id'])],can_edit=rights['can_edit'])
            row['status'] = 'CONFIRMED' if row['confirmed_count'] and not row['pending_count'] else 'PENDING'
            row['line_count'] = row['pending_count'] + row['confirmed_count']
        elif row['source'] == 'legacy_draft':
            row.update(counts[int(row['id'])]); row['open_url'] = '/operations/auto-allocation/drafts/' + row['id']
            row['can_edit'] = False; row['can_confirm'] = False
        else:
            row.update(pending_count=0,confirmed_count=0,removed_count=0,can_edit=False,can_confirm=False,
                open_url='/operations/auto-allocation/direct/' + row['id'])
        result.append(row)
    return {'plans':result,'pagination':pagination,'total':total}


def remove(user, plan_id, value, *, restore=False):
    _require(user,edit=True); _lock_plan(plan_id); plan = _get(user,plan_id,lock=True); _version(plan,value.get('version'))
    ids = rules.identities(value.get('line_ids', []),'Allocation line')
    if not ids:raise rules.AllocationError('Select at least one allocation line.')
    rows = list(db.session.scalars(select(PlanLine).where(PlanLine.draft_id == plan.id, PlanLine.id.in_([int(x) for x in ids]),
        _visible_line_predicate(user)).options(noload(PlanLine.batches)).order_by(PlanLine.id).with_for_update()))
    if {str(row.id) for row in rows} != set(ids):raise rules.AllocationError('One or more selected lines are outside your current authorized allocation.')
    if any(_state(row, saved=bool(plan.filter_context.get('saved'))) != ('REMOVED' if restore else 'PENDING') for row in rows):
        raise rules.AllocationError('Only removed lines can be restored.' if restore else 'Only pending, unconfirmed lines can be removed.')
    reason = str(value.get('reason') or 'Removed from allocation').strip()[:2000]
    context = deepcopy(plan.filter_context); excluded = set(context['configuration']['excluded_line_ids']); now = utcnow().isoformat()
    for row in rows:
        snapshot = deepcopy(row.snapshot)
        if restore:
            snapshot.update(state='PENDING',restored_at=now,requires_stock_reselection=True)
            excluded.discard(str(row.operations_entry_id)); row.validation_state = 'PENDING'
        else:
            snapshot.update(state='REMOVED',removed_at=now,removal_reason=reason,removed_qty=str(row.proposed_qty))
            excluded.add(str(row.operations_entry_id)); row.validation_state = 'REMOVED'
        row.snapshot = snapshot
    if restore and context.get('saved'):_archive_unallocated(rows)
    context['configuration']['excluded_line_ids'] = sorted(excluded,key=int)
    if restore:
        context['requires_recalculation'] = True
        plan.status = 'DRAFT'
    _touch(plan,context)
    _audit(user,plan,'lines_restored' if restore else 'lines_removed',{'line_ids':ids,'operations_line_ids':[str(row.operations_entry_id) for row in rows],
        'reason':reason,'stock_released':False,'history_preserved':True})
    return plan


def _pending_scope(user, scope, plan_id=None):
    if scope not in ('current','all'):raise rules.AllocationError('Choose this allocation or all authorized saved allocations.')
    stmt = select(PlanLine).join(Plan,Plan.id == PlanLine.draft_id).where(Plan.created_by == user.id, Plan.status != 'DELETED',
        _schema(),~_inaccessible_plan(user),Plan.filter_context['kind'].astext == 'PLAN',Plan.filter_context['saved'].astext == 'true',_pending(),_visible_line_predicate(user))
    if scope == 'current':stmt = stmt.where(Plan.id == _get(user,plan_id).id)
    return stmt


def pending_count(user, scope, plan_id=None):
    _require(user)
    stmt = _pending_scope(user,scope,plan_id)
    count = int(db.session.scalar(select(func.count()).select_from(stmt.with_only_columns(PlanLine.id).subquery())) or 0)
    return {'scope':scope,'plan_id':str(plan_id) if plan_id else None,'count':count,'pending_count':count}


def delete_pending(user, value):
    _require(user,edit=True)
    scope = str(value.get('scope') or ''); plan_id = value.get('plan_id')
    expected = rules.whole(value.get('expected_count'),'Reviewed pending count')
    action,replay = begin_action(user,'allocation_delete_pending',value)
    if replay:return action.result
    # Same owner lock serializes two bulk removals. Per-plan locks are always ascending.
    legacy._lock_key('workspace-delete:' + str(user.id))
    base = _pending_scope(user,scope,plan_id)
    plan_ids = list(db.session.scalars(base.with_only_columns(Plan.id).distinct().order_by(Plan.id)))
    for identity in plan_ids:_lock_plan(identity)
    plans = {plan.id:plan for plan in db.session.scalars(select(Plan).where(Plan.id.in_(plan_ids)).options(noload(Plan.lines))
        .order_by(Plan.id).with_for_update().execution_options(populate_existing=True))}
    rows = list(db.session.scalars(_pending_scope(user,scope,plan_id).options(noload(PlanLine.batches))
        .order_by(PlanLine.draft_id,PlanLine.id).with_for_update(of=PlanLine).execution_options(populate_existing=True)))
    if any(row.draft_id not in plans for row in rows):
        raise legacy.ProposalChanged('Another allocation gained pending lines. Review the new exact count before deleting.')
    if len(rows) != expected:raise legacy.ProposalChanged('The pending count changed. Review the new exact count before deleting.')
    reason = str(value.get('reason') or 'Deleted from pending saved allocation').strip()[:2000]
    grouped = defaultdict(list); now = utcnow().isoformat()
    for row in rows:
        row.snapshot = {**row.snapshot,'state':'REMOVED','removed_at':now,'removal_reason':reason,'removed_qty':str(row.proposed_qty)}
        row.validation_state = 'REMOVED'; grouped[row.draft_id].append(row)
    for identity, changed in grouped.items():
        plan = plans[identity]; context = deepcopy(plan.filter_context)
        context['configuration']['excluded_line_ids'] = sorted(set(context['configuration']['excluded_line_ids']) |
            {str(row.operations_entry_id) for row in changed},key=int)
        _touch(plan,context)
        _audit(user,plan,'pending_deleted',{'scope':scope,'reviewed_count':expected,'line_ids':[str(row.id) for row in changed],
            'reason':reason,'history_preserved':True,'stock_released':False})
    action.result = {'deleted_count':len(rows),'scope':scope,'plan_id':str(plan_id) if plan_id else None,
        'message':f'{len(rows):,} pending allocation line(s) removed. Booking history is preserved.'}
    return action.result


def _asn_details(user, value, delivery_date, *, lock=False):
    if not isinstance(value, dict):raise rules.AllocationError('Provide valid ASN booking details.')
    enabled = value.get('enabled') is True
    if not enabled:return {'enabled':False}, delivery_date, None
    from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.asn_booking import services as asn_services
    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
    require_action(user,'create'); require_action(user,'allocate')
    try:number = asn_services.normalize_number(value.get('number'))
    except ValueError as exc:raise rules.AllocationError(str(exc)) from None
    status = str(value.get('status') or '')
    if status not in ('New','Approved'):raise rules.AllocationError('Choose New or Approved ASN status.')
    existing_id = db.session.scalar(select(ASNBooking.id).where(ASNBooking.asn_number == number))
    if existing_id is None:
        return {'enabled':True,'number':number,'status':status,'id':None,'existing':False,'date_locked':False}, delivery_date, None
    asn = asn_services.get_header(user,existing_id,manage=True,lock=lock)
    lifecycle.guard_asn(asn)
    if asn.status not in ('New','Approved'):raise rules.AllocationError('This ASN is not open as New or Approved and cannot receive allocation lines.')
    children = asn_services.visible_bookings(user,asn.id,fresh=lock)
    if not children or any(row.status != 'AWAITING_DELIVERY' or row.transfer_out_id for row in children):
        raise rules.AllocationError('This ASN has issued or closed lines and cannot receive another allocation line.')
    dates = {row.delivery_date for row in children}
    if len(dates) != 1:raise rules.AllocationError('This ASN has inconsistent existing delivery dates. Correct it through ASN Booking before adding lines.')
    delivery_date = next(iter(dates))
    return {'enabled':True,'number':asn.asn_number,'status':asn.status,'id':str(asn.id),'existing':True,
        'date_locked':True,'booking_reference':asn.header.booking_ref}, delivery_date, asn


def setup_booking(user, plan_id, line_id, value):
    _require(user,edit=True); _lock_plan(plan_id); plan = _get(user,plan_id,lock=True); _version(plan,value.get('version'))
    if not plan.filter_context.get('saved'):raise rules.AllocationError('Save this allocation before entering booking details.')
    line = _line(user,plan,line_id,lock=True)
    if _state(line) != 'PENDING' or line.proposed_qty <= 0:
        raise rules.AllocationError('Only a pending line with a positive allocation can change booking details.')
    raw_date = rules.iso_date(value.get('delivery_date'),'Delivery Date')
    delivery = date.fromisoformat(raw_date) if raw_date else None
    asn,delivery,parent = _asn_details(user,value.get('asn', {'enabled':False}),delivery)
    if parent:
        same_line = db.session.scalar(select(OperationsBooking.id).where(OperationsBooking.booking_header_id == parent.id,
            OperationsBooking.operations_entry_id == line.operations_entry_id).limit(1))
        if same_line:raise rules.AllocationError('This PO line already belongs to the existing ASN. Manage that booking through ASN Booking.')
    before = {'asn':line.snapshot.get('asn',{'enabled':False}), 'delivery_date':_iso(line.delivery_date)}
    line.snapshot = {**line.snapshot,'asn':asn}; line.delivery_date = delivery
    _touch(plan)
    _audit(user,plan,'booking_details_changed',{'line_id':str(line.id),'before':before,
        'after':{'asn':asn,'delivery_date':_iso(delivery)},'booking_created':False,'stock_reserved':False})
    return plan


def confirm(user, plan_id, line_id, value):
    _require_booking(user)
    plan_id = rules.identity(plan_id,'Allocation'); line_id = rules.identity(line_id,'Allocation line')
    action,replay = begin_action(user,'allocation_confirm',{**value,'plan_id':str(plan_id),'line_id':str(line_id)})
    _lock_plan(plan_id)
    plan = _get(user,plan_id); line = _line(user,plan,line_id,batches=True)
    if replay:return plan,True,action.result
    if line.booking_id is not None:
        action.result = {'plan_id':str(plan.id),'line_id':str(line.id),'booking_id':str(line.booking_id),
            'booking_reference':line.booking_reference,'repeated':True}
        return plan,True,action.result
    _version(plan,value.get('version'))
    if not plan.filter_context.get('saved'):raise rules.AllocationError('Save the allocation before confirming a booking.')
    if _state(line) != 'PENDING' or line.proposed_qty <= 0:raise rules.AllocationError('Choose a pending line with a positive allocation.')
    if plan.filter_context.get('requires_recalculation') or line.snapshot.get('requires_stock_reselection'):
        raise legacy.ProposalChanged('Recalculate and review this pending allocation before confirming.')
    selected_asn = deepcopy(line.snapshot.get('asn',{'enabled':False}))
    parent_id = None
    if selected_asn.get('enabled'):
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
        require_action(user,'create'); require_action(user,'allocate')
        number = selected_asn['number']
        # Same unique-number and invoice source locks as the existing ASN writer.
        db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:' + number,0))))
        parent_id = db.session.scalar(select(ASNBooking.id).where(ASNBooking.asn_number == number))
        if parent_id:
            from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
            lock_booking_sources((('booking',parent_id),))
    context_ids = {line.operations_entry_id}
    if parent_id:context_ids.update(db.session.scalars(select(OperationsBooking.operations_entry_id).where(OperationsBooking.booking_header_id == parent_id)))
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
    _lock_po_lines(sorted(context_ids))
    current = queries.load_lines(user,plan.filter_context['configuration']['filters'],line_ids=[line.operations_entry_id],
        require_all=True)
    fresh = current[0]; original = line.snapshot
    if any(str(fresh.get(key)) != str(original.get(key)) for key in ('po_id','item_id','ordered_qty','area_id','tender_type_id')):
        raise legacy.ProposalChanged('The PO line identity, ordered quantity or allocation scope changed. Recalculate before confirming.')
    if int(line.proposed_qty) > int(fresh['open_qty']):
        raise legacy.ProposalChanged('The PO line no longer has enough remaining quantity for this saved allocation. Recalculate and review it.')
    if line.delivery_date is None or line.delivery_date <= business_today():
        raise rules.AllocationError('Choose a future Delivery Date before confirming this allocation.')
    asn,delivery,parent = _asn_details(user,selected_asn,line.delivery_date,lock=bool(parent_id))
    if selected_asn.get('enabled'):
        if selected_asn.get('id') != asn.get('id') or selected_asn.get('status') != asn.get('status') or delivery != line.delivery_date:
            raise legacy.ProposalChanged('The existing ASN identity, status or delivery date changed. Apply and review its current ASN details before confirming.')
        if delivery is None or delivery <= business_today():raise rules.AllocationError('The existing ASN requires a future Delivery Date. Update it through ASN Booking first.')
    selected = {str(row.inventory_allocation_id):row for row in line.batches}
    proposed_sources = {row['allocation_id']:row for row in original.get('batches',[])}
    if not selected or set(selected) != set(proposed_sources) or sum(row.proposed_qty for row in selected.values()) != line.proposed_qty:
        raise legacy.ProposalChanged('The saved batch selections do not reconcile. Recalculate the allocation.')
    source_ids = sorted(int(key) for key in selected)
    receipt_ids = sorted({row.inventory_receipt_id for row in selected.values()})
    from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
    from ..items.stock_match import resolve
    resolve([fresh['item_id']], lock=True)
    lock_inventory_receipts(receipt_ids)
    locked = list(db.session.scalars(select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.id.in_(source_ids))
        .order_by(InventoryReceiptLocation.id).with_for_update()))
    if locked != source_ids:raise legacy.ProposalChanged('A selected stock position no longer exists. Recalculate the allocation.')
    # Inventory removal takes receipt/position locks before invalidating plans.
    # Match that order; the plan advisory lock already serializes workspace edits.
    plan = _get(user,plan_id,lock=True); _version(plan,value.get('version'))
    line = _line(user,plan,line_id,lock=True,batches=True)
    if line.booking_id or _state(line) != 'PENDING' or line.proposed_qty <= 0 or line.snapshot.get('requires_stock_reselection'):
        raise legacy.ProposalChanged(STALE)
    available = {row['allocation_id']:row for row in rules.eligible_sources(queries.sources_for([fresh['item_id']]),
        plan.filter_context['configuration']['rules']['min_shelf_life'],business_today())}
    for key,batch in selected.items():
        source, snapshot = available.get(key), proposed_sources[key]
        if source is None or int(source['available_qty']) < batch.proposed_qty:
            raise legacy.ProposalChanged('The saved batches no longer have enough eligible available stock. Recalculate and review; no substitute or partial booking was made.')
        if batch.proposed_qty != int(snapshot['qty']) or any(str(source.get(field)) != str(snapshot.get(field)) for field in (
            'inventory_id','item_id','location_id','warehouse_id','batch','mfg_date','exp_date')):
            raise legacy.ProposalChanged('The selected batch identity, location or shelf-life dates changed. Recalculate and review before confirming.')
    from SIERRA_HEALTHCARE.app.modules.operations import booking_services as canonical
    kwargs = {}
    if asn.get('enabled'):kwargs.update(_allocation_workspace=canonical._ALLOCATION_WORKSPACE_ASN,existing_asn_id=parent.id if parent else None)
    created = canonical.create_bookings_bulk(po_number=fresh['po_number'],remarks='Auto Allocation ' + plan.draft_ref,
        lines=[{'operations_entry_id':line.operations_entry_id,'booked_qty':int(line.proposed_qty),
            'remarks':('ASN ' + asn['number'] + ' — ' if asn.get('enabled') else '') + 'Auto Allocation ' + plan.draft_ref,
            'delivery_date':_iso(delivery),'fulfillment_mode':'NORMAL',
            'allocation_lines':[{'allocation_id':int(key),'quantity':row.proposed_qty} for key,row in selected.items()]}],
        actor_id=user.id,**kwargs)
    booking = created[0]
    if asn.get('enabled'):
        from SIERRA_HEALTHCARE.app.modules.asn_booking import services as asn_services
        if parent is None:
            parent = ASNBooking(id=booking.booking_header_id,asn_number=asn['number'],status=asn['status'],proforma_number=None)
            db.session.add(parent); db.session.flush()
            asn_services.audit(user,parent,'created',None,{'status':parent.status,'proforma_number':None,
                'date':_iso(delivery),'creation_method':'AUTO_ALLOCATION','plan_id':str(plan.id),'plan_line_id':str(line.id),
                'booking_line_ids':[str(booking.id)],'created_by_user_id':str(user.id),'created_by_name':user.username})
        else:
            asn_services.audit(user,parent,'allocation_appended',None,{'status':parent.status,'date':_iso(delivery),
                'plan_id':str(plan.id),'plan_line_id':str(line.id),'booking_line_ids':[str(booking.id)]})
        asn.update(id=str(parent.id),existing=True,date_locked=True,booking_reference=booking.booking_ref)
    line.booking_id = booking.id; line.booking_reference = booking.booking_ref; line.validation_state = 'CONFIRMED'
    line.snapshot = {**line.snapshot,'state':'CONFIRMED','asn':asn,'confirmed_at':utcnow().isoformat(),
        'confirmation_request_key':str(value.get('request_key')),'confirmed_by':str(user.id),
        'current_open_at_confirmation':fresh['open_qty']}
    _touch(plan); db.session.flush()
    if not _counts(plan.id)['pending_count']:plan.status = 'BOOKED'; plan.booked_at = utcnow()
    _audit(user,plan,'booking_confirmed',{'line_id':str(line.id),'operations_line_id':str(line.operations_entry_id),
        'booking_id':str(booking.id),'booking_header_id':str(booking.booking_header_id),'booking_reference':booking.booking_ref,
        'asn':asn,'delivery_date':_iso(delivery),'quantity':str(line.proposed_qty),'sources':original['batches'],
        'canonical_stock_reserved':True,'request_key':str(value.get('request_key'))})
    action.result = {'plan_id':str(plan.id),'line_id':str(line.id),'booking_id':str(booking.id),
        'booking_reference':booking.booking_ref,'booking_header_id':str(booking.booking_header_id),
        'asn_id':str(parent.id) if parent else None,'repeated':False}
    return plan,False,action.result


def audit_confirmation_failure(user, plan_id, line_id, error):
    """Called only after rollback; failed confirmation never erases pending intent."""
    _require(user,edit=True); plan = _get(user,plan_id); line = _line(user,plan,line_id)
    _audit(user,plan,'booking_confirmation_failed',{'line_id':str(line.id),'operations_line_id':str(line.operations_entry_id),
        'reason':str(error)[:2000],'stock_reserved':False,'pending_state_preserved':line.booking_id is None})


def _enrich_asn(rows, bookings):
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    parents = {row.id:row for row in db.session.scalars(select(ASNBooking).where(ASNBooking.id.in_(
        {booking.booking_header_id for booking in bookings.values()})))} if bookings else {}
    for row in rows:
        if row.get('booking_header_id'):
            parent = parents.get(int(row['booking_header_id']))
            if parent:row['asn'] = {'enabled':True,'number':parent.asn_number,'status':parent.status,'id':str(parent.id),
                'existing':True,'date_locked':True,'proforma_number':parent.proforma_number}
            else:row['asn'] = {'enabled':False}
    return rows


def report_snapshot(user, plan_id):
    _require(user); plan = _get(user,plan_id); records = _lines(plan)
    allowed = _visible_entries(user,[row.operations_entry_id for row in records])
    if any(row.operations_entry_id not in allowed for row in records):
        raise PermissionError('A complete allocation report requires access to every original PO line. An unauthorized partial report was not generated.')
    bookings = _canonical_bookings([row.booking_id for row in records if row.booking_id])
    rows = _live_pending(user,plan,_enrich_asn([_row_payload(user,plan,row,bookings.get(row.booking_id),batches=True) for row in records],bookings))
    header = plan_payload(user,plan)
    header['excel_rows'] = deepcopy(plan.filter_context.get('excel_rows',[]))
    header['original_stock_snapshot'] = deepcopy(plan.filter_context.get('original_saved_item_totals',plan.filter_context.get('item_totals',[])))
    return {'plan':header,'rows':rows,'item_totals':_item_totals(user,plan,current=bool(plan.filter_context.get('saved')))}
