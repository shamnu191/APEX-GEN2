"""Direct availability proposals; no booking, reservation or movement writes."""
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from hmac import compare_digest
from uuid import uuid4
from sqlalchemy import select, func
from flask import abort
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from . import services, queries, rules, planning, presentation
from .direct_models import DirectAllocation as Header, DirectAllocationLine as Line, DirectAllocationPosition as Position
from .direct_io import read_rows


def require_access(user, *, edit=False):
    permission = module_permissions(user, 'operations_booked_qty')
    if scope_for_user(user).restricted or not (permission.edit if edit else permission.view):
        abort(403, description='You do not have permission to allocate stock.' if edit else 'Direct allocations require Operations access.')


def submission_token(user):
    return services._signer().dumps({'workspace': 'healthcare', 'actor': str(user.id), 'purpose': 'direct_excel', 'key': uuid4().hex})


from apex_runtime.stock_keys import item_key as normalize


def resolve_items(user, rows, choices=None):
    """Product takes precedence. PO/Line resolves identity only, no Sales scope."""
    choices = choices or {}
    if not isinstance(choices, dict) or set(choices) - {str(r['excel_row']) for r in rows}:
        raise rules.AllocationError('Item choices do not match this workbook.')
    named = [r for r in rows if r['product_name']]
    # Bounded Item Master lookup, including Unicode/case/whitespace normalization.
    # Returning only matching candidates avoids exposing unrelated Item data.
    from ..items.stock_match import sql_name
    from sqlalchemy.orm import load_only
    from sqlalchemy import any_, bindparam, String
    from sqlalchemy.dialects.postgresql import ARRAY
    keys = {normalize(row['product_name']) for row in named}
    # Earlier templates also allow the display form "name - code".
    # Use only indexed master-name candidates, then compare the full
    # identifier (including any punctuation inside a name) below.
    for key in tuple(keys):
        offset = key.find(' - ')
        while offset > 0:
            keys.add(key[:offset])
            offset = key.find(' - ', offset + 1)
    items = db.session.scalars(select(Item).where(Item.is_active.is_(True),
        item_cost_visibility_predicate(user), sql_name(Item.item_name) == any_(bindparam("master_names", sorted(keys), type_=ARRAY(String))))
        .options(load_only(Item.id, Item.item_name, Item.item_code, Item.nupco_code))
        .order_by(Item.id)) if keys else []
    lookup = defaultdict(list)
    for item in items:
        for text in {normalize(item.item_name), normalize(f'{item.item_name} - {item.item_code}')}:
            lookup[text].append(item)
    po_rows = [r for r in rows if not r['product_name']]
    by_po = defaultdict(list)
    if po_rows:
        # Deliberately project only product identity and PO/line references.
        stmt = (select(OperationsOrder.external_po_number, OperationsOrderLine.line_number, Item)
                .join(OperationsOrderLine, OperationsOrderLine.operations_order_id == OperationsOrder.id)
                .join(Item, Item.id == OperationsOrderLine.item_id)
                .where(OperationsOrder.external_po_number.in_({r['po_number'] for r in po_rows}),
                       Item.is_active.is_(True), item_cost_visibility_predicate(user)))
        for po, line, item in db.session.execute(stmt): by_po[str(po).strip()].append((str(line).strip(), item))
    result, errors = [], []
    for row in rows:
        if row['product_name']:
            candidates = lookup.get(normalize(row['product_name']), [])
        else:
            pool = by_po[row['po_number']]
            candidates = [item for number, item in pool if number == row['line_number']]
            if not candidates and row['line_number'].isascii() and row['line_number'].isdigit():
                candidates = [item for number, item in pool if number.isascii() and number.isdigit() and int(number) == int(row['line_number'])]
        # Different PO lines cannot be guessed even if they point to one Item.
        chosen = choices.get(str(row['excel_row']))
        if chosen is not None:
            candidates = [item for item in candidates if str(item.id) == str(chosen)]
        if len(candidates) != 1:
            message = ('Choose the correct existing Item Master record.' if candidates else
                       'Product not found in Item Master.' if row['product_name'] else
                       'PO and Line could not identify a product. Enter Product Name.')
            errors.append({'row': row['excel_row'], 'message': message,
                'choices': [{'id': str(i.id), 'label': f'{i.item_name} — {i.item_code} — {i.nupco_code or ""}'} for i in candidates]})
            continue
        item = candidates[0]
        result.append({**row, 'item_id': str(item.id), 'item_name': item.item_name, 'item_code': item.item_code, 'nupco': item.nupco_code or ''})
    return result, errors


def get_record(user, allocation_id, *, lock=False):
    require_access(user)
    stmt = select(Header).where(Header.id == allocation_id).execution_options(populate_existing=True)
    if lock: stmt = stmt.with_for_update(of=Header)
    obj = db.session.scalar(stmt)
    if obj is None: abort(404)
    return obj


def allocate(user, data, token, choices=None):
    require_access(user, edit=True)
    signed = services._token(token, user, 'direct_excel', 86400)
    key = f'{user.id}:{signed["key"]}'
    digest = rules.digest({'mode': 'DIRECT_ENTRY', 'workbook': sha256(data).hexdigest(), 'choices': choices or {}})
    services._lock_key('direct:'+key)
    existing = db.session.scalar(select(Header).where(Header.submission_key == key))
    if existing:
        if existing.request_digest != digest: raise rules.AllocationError('This submission was already used for a different workbook. Start a new Direct Entry upload.')
        return existing, [], True
    rows, errors = read_rows(data)
    if errors: return None, errors, False
    rows, errors = resolve_items(user, rows, choices)
    if errors: return None, errors, False
    item_ids = sorted({int(r['item_id']) for r in rows})
    # A canonical read captures availability at this moment. No stock rows are
    # locked or reserved by a proposal; a later real transaction revalidates.
    sources = services.source_payloads(queries.source_rows(item_ids, maximum=planning.MAX_SOURCES))
    positions = {s['allocation_id']: s for s in sources}
    free = {sid: int(s['available_qty']) for sid, s in positions.items()}
    pools = defaultdict(list)
    for s in sorted(sources, key=planning.fefo):
        for target in s['eligible_item_ids']:pools[target].append(s['allocation_id'])
    header = Header(reference='DXA-'+uuid4().hex[:20].upper(), submission_key=key, request_digest=digest,
                    created_by=user.id, status='PROPOSED', link_status='NOT_REQUIRED')
    db.session.add(header); db.session.flush()
    snapshots = []
    for row in rows:  # Excel row order is deterministic priority for direct requirements.
        batches = []
        for _, sid, qty in planning.fefo_shares(pools[row['item_id']], free, int(row['requested_qty'])):
            free[sid] -= qty
            batches.append({**positions[sid], 'qty': str(qty)})
        proposed = sum(int(s['qty']) for s in batches)
        line = Line(allocation_id=header.id, excel_row=row['excel_row'], po_number=row['po_number'] or None,
                    line_number=row['line_number'] or None, item_id=int(row['item_id']), requested_qty=int(row['requested_qty']),
                    reserved_qty=0, snapshot={})
        db.session.add(line); db.session.flush()
        line.snapshot = {**row, 'id': str(line.id), 'qty': str(proposed), 'batches': batches,
                         'proposal_kind': 'AVAILABILITY_ONLY', 'version': 1,
                         'checked_at': utcnow().isoformat()}
        snapshots.append(line.snapshot)
    presentation.validate_sources(snapshots)
    db.session.flush()
    add_audit_event(module='auto_allocation', action='direct_excel_availability.created', actor_id=user.id, entity_type='direct_excel_allocation', entity_id=header.id, reference=header.reference,
        summary=f'{header.reference}: Direct Entry availability checked; no stock reserved.',
        metadata={'mode': 'DIRECT_ENTRY', 'requested': sum(int(r['requested_qty']) for r in rows),
                  'proposed': sum(int(r['qty']) for r in snapshots), 'reserved': 0, 'requirements': snapshots})
    db.session.expire(header, ['lines'])
    return header, [], False


def close(user, allocation_id, action, reason):
    require_access(user, edit=True)
    if action not in ('RELEASED', 'CANCELLED'): raise rules.AllocationError('Choose Release or Cancel.')
    reason = str(reason or '').strip()
    if not reason or len(reason) > 2000: raise rules.AllocationError('Enter a release/cancellation reason (up to 2,000 characters).')
    header = get_record(user, allocation_id, lock=True)
    if header.status in ('RELEASED', 'CANCELLED'): return header, True
    if header.status == 'PROPOSED' and action != 'CANCELLED':
        raise rules.AllocationError('An availability proposal reserves no stock. Use Cancel Proposal to close it.')
    source_ids = sorted({p.inventory_allocation_id for line in header.lines for p in line.positions if p.allocated_qty})
    if source_ids:
        list(db.session.scalars(select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.id.in_(source_ids))
            .order_by(InventoryReceiptLocation.id).with_for_update()))
    active = list(db.session.scalars(select(Position).join(Line, Line.id == Position.line_id)
        .where(Line.allocation_id == header.id).order_by(Position.id).with_for_update(of=Position).execution_options(populate_existing=True)))
    before = [{'position_id': str(p.id), 'source_id': str(p.inventory_allocation_id), 'quantity': int(p.allocated_qty)} for p in active]
    for p in active: p.allocated_qty = 0
    header.status = action; header.close_reason = reason; header.closed_by = user.id; header.closed_at = utcnow()
    add_audit_event(module='auto_allocation', action='direct_excel_allocation.'+action.lower(), actor_id=user.id, entity_type='direct_excel_allocation', entity_id=header.id, reference=header.reference,
        summary=f'{header.reference}: {action.lower()}. {reason}', metadata={'before': before, 'after_reserved': 0, 'mode': 'DIRECT_ENTRY'})
    db.session.flush(); db.session.expire(header, ['lines'])
    return header, False


def record_rows(header):
    rows = []
    for line in header.lines:
        row = dict(line.snapshot)
        qty = int(row['qty']); requested = line.requested_qty
        active=sum(p.allocated_qty for p in line.positions) if header.status=='ACTIVE' else 0
        status=('Fully Proposed' if qty==requested else 'Partially Proposed' if qty else 'No Quantity Proposed')
        if header.link_status!='NOT_REQUIRED':status='Historical Reservation' if active else 'Historical — Released' if header.closed_at else 'Historical — Unallocated'
        row.update(id=str(line.id), display_batches=presentation.batch_rows(row), active_qty=str(active),
                   unallocated=str(requested-qty), allocation_status=status)
        rows.append(row)
    presentation.validate_sources(rows)
    return rows


def proposal_snapshot(header):
    return rules.digest({'id':str(header.id),'status':header.status,
                         'lines':[(str(line.id),line.snapshot) for line in header.lines]})


def proposal_line(header, line_id):
    identity=rules.identity(line_id,'Requirement line')
    line=next((line for line in header.lines if line.id==identity),None)
    if line is None:raise rules.AllocationError('This requirement line does not belong to the selected availability plan.')
    return line


def _require_proposal(header):
    if header.status!='PROPOSED' or header.link_status!='NOT_REQUIRED':
        raise rules.AllocationError('Only an open availability proposal can change its proposed batches. Historical reservations retain their original records.')
    if any(line.reserved_qty or line.positions for line in header.lines):
        raise rules.AllocationError('This record has reservation history and requires authorized reconciliation before changing its proposal.')


def proposal_sources(user, allocation_id, line_id, *, search='', warehouse_id=None, page=1):
    header=get_record(user,allocation_id);_require_proposal(header)
    line=proposal_line(header,line_id)
    elsewhere=defaultdict(int)
    for other in header.lines:
        if other.id!=line.id:
            for source in other.snapshot.get('batches',[]):elsewhere[str(source['allocation_id'])]+=int(source['qty'])
    sources=services.source_payloads(queries.source_rows([line.item_id],maximum=planning.MAX_SOURCES))
    for source in sources:
        source['proposable_qty']=str(max(0,int(source['available_qty'])-elsewhere[source['allocation_id']]))
    warehouses=sorted({(str(s['warehouse_id']),s['warehouse']) for s in sources})
    if warehouse_id:
        wanted=str(rules.identity(warehouse_id,'Warehouse'))
        sources=[s for s in sources if str(s['warehouse_id'])==wanted]
    term=normalize(str(search or '')[:120])
    if term:sources=[s for s in sources if term in normalize(' '.join(str(s[k] or '') for k in ('batch','warehouse','location','mfg_date','exp_date')))]
    sources.sort(key=planning.fefo)
    pages=max(1,(len(sources)+9)//10);page=min(max(1,int(page)),pages)
    return {'rows':sources[(page-1)*10:page*10],'page':page,'pages':pages,'total':len(sources),
            'warehouses':[{'id':identity,'label':label} for identity,label in warehouses],
            'snapshot':proposal_snapshot(header),'line_id':str(line.id),'requested_qty':str(line.requested_qty),
            'selected':line.snapshot.get('batches',[])}


def update_proposal(user, allocation_id, data):
    require_access(user,edit=True)
    if not isinstance(data,dict):raise rules.AllocationError('Provide a valid availability proposal.')
    header=get_record(user,allocation_id,lock=True);_require_proposal(header)
    if not compare_digest(str(data.get('snapshot') or ''),proposal_snapshot(header)):
        raise rules.AllocationError('This availability proposal changed. Reload and review it before saving.')
    before=[deepcopy(line.snapshot) for line in header.lines]
    sources=services.source_payloads(queries.source_rows(sorted({line.item_id for line in header.lines}),maximum=planning.MAX_SOURCES))
    positions={s['allocation_id']:s for s in sources}
    snapshots=[]
    if data.get('mode')=='FEFO':
        free={sid:int(s['available_qty']) for sid,s in positions.items()};pools=defaultdict(list)
        for source in sorted(sources,key=planning.fefo):
            for target in source['eligible_item_ids']:pools[target].append(source['allocation_id'])
        for line in header.lines:
            batches=[]
            for _,sid,qty in planning.fefo_shares(pools[str(line.item_id)],free,int(line.requested_qty)):
                free[sid]-=qty;batches.append({**positions[sid],'qty':str(qty)})
            snapshots.append({**line.snapshot,'batches':batches,'qty':str(sum(int(s['qty']) for s in batches))})
    else:
        selected=proposal_line(header,data.get('line_id'))
        entries=data.get('sources')
        if not isinstance(entries,list) or len(entries)>500:raise rules.AllocationError('Select at most 500 batch locations for one requirement.')
        batches=[];seen=set()
        for entry in entries:
            if not isinstance(entry,dict):raise rules.AllocationError('Invalid proposed stock source.')
            sid=str(rules.identity(entry.get('allocation_id'),'Stock source'))
            try:qty=rules.identity(entry.get('quantity'),'Proposed quantity')
            except rules.AllocationError:
                raise rules.AllocationError('Enter a positive whole proposed quantity within the supported range.') from None
            source=positions.get(sid)
            if sid in seen:raise rules.AllocationError('A stock source may appear only once in this proposed requirement.')
            if source is None or str(selected.item_id) not in source['eligible_item_ids']:
                raise rules.AllocationError('The selected batch is no longer eligible for this Item. Refresh availability.')
            seen.add(sid);batches.append({**source,'qty':str(qty)})
        if sum(int(s['qty']) for s in batches)>selected.requested_qty:
            raise rules.AllocationError('Proposed quantity cannot exceed the requested quantity.')
        for line in header.lines:
            chosen=batches if line.id==selected.id else line.snapshot.get('batches',[])
            refreshed=[]
            for source in chosen:
                current=positions.get(str(source['allocation_id']))
                if current is None or str(line.item_id) not in current['eligible_item_ids']:
                    raise rules.AllocationError('Available stock changed elsewhere in this proposal. Refresh FEFO availability before saving.')
                refreshed.append({**current,'qty':str(source['qty'])})
            snapshots.append({**line.snapshot,'batches':refreshed,'qty':str(sum(int(s['qty']) for s in refreshed))})
        try:presentation.validate_sources(snapshots)
        except rules.AllocationError:
            raise rules.AllocationError('Proposed quantities exceed current eligible availability or repeat a shared source. Refresh availability and review the quantities.') from None
    presentation.validate_sources(snapshots)
    checked_at=utcnow().isoformat()
    for line,value in zip(header.lines,snapshots):
        line.snapshot={**value,'id':str(line.id),'proposal_kind':'AVAILABILITY_ONLY',
                       'version':int(line.snapshot.get('version',1))+1,'checked_at':checked_at}
    db.session.flush()
    add_audit_event(module='auto_allocation',action='direct_excel_availability.updated',actor_id=user.id,
        entity_type='direct_excel_allocation',entity_id=header.id,reference=header.reference,
        summary=f'{header.reference}: proposed batches updated; no stock reserved.',
        metadata={'mode':'DIRECT_ENTRY','before':before,'after':[line.snapshot for line in header.lines],'reserved':0})
    return header
