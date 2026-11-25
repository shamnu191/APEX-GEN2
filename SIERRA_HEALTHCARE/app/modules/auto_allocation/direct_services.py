"""Inventory-only direct requirements. No Sales quantity reads or booking writes."""
from collections import defaultdict
from hashlib import sha256
from uuid import uuid4
from sqlalchemy import select, func
from sqlalchemy.orm import joinedload
from flask import abort
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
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


def normalize(value): return presentation.batch_key(value)


def resolve_items(user, rows, choices=None):
    """Product takes precedence. PO/Line resolves identity only, no Sales scope."""
    choices = choices or {}
    if not isinstance(choices, dict) or set(choices) - {str(r['excel_row']) for r in rows}:
        raise rules.AllocationError('Item choices do not match this workbook.')
    named = [r for r in rows if r['product_name']]
    # Bounded Item Master lookup, including Unicode/case/whitespace normalization.
    # Returning only matching candidates avoids exposing unrelated Item data.
    items = list(db.session.scalars(select(Item).where(Item.is_active.is_(True), item_cost_visibility_predicate(user)))) if named else []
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
    candidates = queries.source_rows(item_ids, maximum=planning.MAX_SOURCES)
    ids = sorted({int(r['allocation_id']) for r in candidates})
    receipts = sorted({int(r['inventory_id']) for r in candidates})
    # Same source->receipt locking order as canonical Booking/Transfer Out.
    if ids:
        list(db.session.scalars(select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.id.in_(ids))
            .order_by(InventoryReceiptLocation.id).with_for_update()))
        list(db.session.scalars(select(InventoryReceipt.id).where(InventoryReceipt.id.in_(receipts))
            .order_by(InventoryReceipt.id).with_for_update()))
    # Re-resolve product identity under the transaction; never use browser choices as stock IDs.
    fresh, errors = resolve_items(user, rows, choices)
    if errors or [r['item_id'] for r in fresh] != [r['item_id'] for r in rows]:
        raise rules.AllocationError('Product identity changed. Upload again before allocating.')
    raw = [r for r in queries.source_rows(item_ids, maximum=planning.MAX_SOURCES) if int(r['allocation_id']) in ids]
    sources = services.source_payloads(raw)
    positions = {s['allocation_id']: s for s in sources}
    free = {sid: int(s['available_qty']) for sid, s in positions.items()}
    pools = defaultdict(list)
    for s in sorted(sources, key=planning.fefo): pools[s['item_id']].append(s['allocation_id'])
    header = Header(reference='DXA-'+uuid4().hex[:20].upper(), submission_key=key, request_digest=digest, created_by=user.id)
    db.session.add(header); db.session.flush()
    snapshots = []
    for row in rows:  # Excel row order is deterministic priority for direct requirements.
        batches = []
        for _, sid, qty in planning.fefo_shares(pools[row['item_id']], free, int(row['requested_qty'])):
            free[sid] -= qty
            batches.append({**positions[sid], 'qty': str(qty)})
        reserved = sum(int(s['qty']) for s in batches)
        snapshot = {**row, 'id': str(row['excel_row']), 'qty': str(reserved), 'batches': batches}
        snapshots.append(snapshot)
        line = Line(allocation_id=header.id, excel_row=row['excel_row'], po_number=row['po_number'] or None,
                    line_number=row['line_number'] or None, item_id=int(row['item_id']), requested_qty=int(row['requested_qty']),
                    reserved_qty=reserved, snapshot=snapshot)
        db.session.add(line); db.session.flush()
        for source in batches:
            db.session.add(Position(line_id=line.id, inventory_receipt_id=int(source['inventory_id']),
                inventory_allocation_id=int(source['allocation_id']), location_id=int(source['location_id']), allocated_qty=int(source['qty'])))
    presentation.validate_sources(snapshots)
    if not any(int(r['qty']) for r in snapshots): header.status = 'UNALLOCATED'
    db.session.flush()
    add_audit_event(module='auto_allocation', action='direct_excel_allocation.created', actor_id=user.id, entity_type='direct_excel_allocation', entity_id=header.id,
        summary=f'{header.reference}: Direct Entry stock reserved; Pending PO Link.',
        metadata={'mode': 'DIRECT_ENTRY', 'requested': sum(int(r['requested_qty']) for r in rows),
                  'reserved': sum(int(r['qty']) for r in snapshots), 'requirements': snapshots})
    db.session.expire(header, ['lines'])
    return header, [], False


def close(user, allocation_id, action, reason):
    require_access(user, edit=True)
    if action not in ('RELEASED', 'CANCELLED'): raise rules.AllocationError('Choose Release or Cancel.')
    reason = str(reason or '').strip()
    if not reason or len(reason) > 2000: raise rules.AllocationError('Enter a release/cancellation reason (up to 2,000 characters).')
    header = get_record(user, allocation_id, lock=True)
    if header.status in ('RELEASED', 'CANCELLED'): return header, True
    source_ids = sorted({p.inventory_allocation_id for line in header.lines for p in line.positions if p.allocated_qty})
    if source_ids:
        list(db.session.scalars(select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.id.in_(source_ids))
            .order_by(InventoryReceiptLocation.id).with_for_update()))
    active = list(db.session.scalars(select(Position).join(Line, Line.id == Position.line_id)
        .where(Line.allocation_id == header.id).order_by(Position.id).with_for_update(of=Position).execution_options(populate_existing=True)))
    before = [{'position_id': str(p.id), 'source_id': str(p.inventory_allocation_id), 'quantity': int(p.allocated_qty)} for p in active]
    for p in active: p.allocated_qty = 0
    header.status = action; header.close_reason = reason; header.closed_by = user.id; header.closed_at = utcnow()
    add_audit_event(module='auto_allocation', action='direct_excel_allocation.'+action.lower(), actor_id=user.id, entity_type='direct_excel_allocation', entity_id=header.id,
        summary=f'{header.reference}: {action.lower()}. {reason}', metadata={'before': before, 'after_reserved': 0, 'mode': 'DIRECT_ENTRY'})
    db.session.flush(); db.session.expire(header, ['lines'])
    return header, False


def record_rows(header):
    rows = []
    for line in header.lines:
        row = dict(line.snapshot)
        qty = int(row['qty']); requested = line.requested_qty
        row.update(display_batches=presentation.batch_rows(row), active_qty=str(sum(p.allocated_qty for p in line.positions)),
                   unallocated=str(requested-qty), allocation_status='Fully Allocated' if qty==requested else 'Partially Allocated' if qty else 'No Eligible Stock')
        rows.append(row)
    presentation.validate_sources(rows)
    return rows
