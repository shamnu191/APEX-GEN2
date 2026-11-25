"""Healthcare-only canonical Sales PO/line exclusions.

No stock, booking or Sales quantity writes. Writers and Auto Allocation booking
lock the same Sales PO headers before changing/checking effective exclusion scope.
"""
from hashlib import sha256
from sqlalchemy import select, exists, func, or_, and_
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow, format_business_datetime
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from .exclusion_models import AutoAllocationExcludedPO
from .rules import AllocationError, identity

MAX_PICKER_LINES = 5000
MAX_EXCLUDED_LINES = 1000


def active_predicate(order_id, line_id=None):
    """With a line ID: whole PO OR that exact line. Without it: whole PO only.

    Never interpret a single line-level rule as a whole-PO exclusion.
    """
    scope = AutoAllocationExcludedPO.operations_order_line_id.is_(None)
    if line_id is not None:
        scope = or_(scope, AutoAllocationExcludedPO.operations_order_line_id == line_id)
    return exists(select(AutoAllocationExcludedPO.id).where(
        AutoAllocationExcludedPO.operations_order_id == order_id,
        AutoAllocationExcludedPO.is_active.is_(True), scope))


def active_ids(order_ids):
    """Compatibility accessor: only effective entire-PO exclusions."""
    ids = sorted({int(v) for v in order_ids if v is not None})
    if not ids:
        return set()
    return set(db.session.scalars(select(AutoAllocationExcludedPO.operations_order_id).where(
        AutoAllocationExcludedPO.operations_order_id.in_(ids),
        AutoAllocationExcludedPO.operations_order_line_id.is_(None),
        AutoAllocationExcludedPO.is_active.is_(True))))


def blocked_line_ids(lines):
    """One exact, correlated lookup for an authorized set of canonical lines."""
    ids = sorted({int(line.id) for line in lines})
    if not ids:
        return set()
    return set(db.session.scalars(select(OperationsOrderLine.id).where(
        OperationsOrderLine.id.in_(ids), active_predicate(
            OperationsOrderLine.operations_order_id, OperationsOrderLine.id))))


def _scoped_lines(actor, order_ids, *, open_only=False):
    stmt = select(OperationsOrderLine).join(OperationsOrder,
        OperationsOrder.id == OperationsOrderLine.operations_order_id).where(
        OperationsOrderLine.operations_order_id.in_(order_ids))
    if open_only:
        stmt = stmt.where(OperationsOrder.is_closed.is_(False), OperationsOrder.po_status == 'Active',
            OperationsOrderLine.is_active.is_(True), OperationsOrderLine.is_cancelled.is_(False),
            OperationsOrderLine.line_type == 'NORMAL')
    return apply_operations_scope(stmt, actor)


def _order(actor, po_id, *, lock=False, open_only=False, whole=False):
    po_id = identity(po_id, 'Sales PO')
    # Read scope before taking a lock, then recheck business status under the lock.
    visible = _scoped_lines(actor, [po_id]).with_only_columns(OperationsOrderLine.id)
    if db.session.scalar(visible.limit(1)) is None:
        raise AllocationError('Sales PO is outside your authorized scope.')
    stmt = select(OperationsOrder).where(OperationsOrder.id == po_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    po = db.session.scalar(stmt)
    if po is None or (open_only and (po.is_closed or po.po_status != 'Active')):
        raise AllocationError('The Sales PO is missing or closed.')
    if whole:
        all_ids = set(db.session.scalars(select(OperationsOrderLine.id).where(
            OperationsOrderLine.operations_order_id == po_id, OperationsOrderLine.is_active.is_(True))))
        allowed = set(db.session.scalars(visible))
        if not all_ids.issubset(allowed):
            raise AllocationError('Entire-PO changes require access to all active lines. Choose authorized specific lines instead.')
    return po


def _active(po_id, *, lock=False):
    stmt = select(AutoAllocationExcludedPO).where(
        AutoAllocationExcludedPO.operations_order_id == po_id,
        AutoAllocationExcludedPO.is_active.is_(True)).order_by(AutoAllocationExcludedPO.id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return list(db.session.scalars(stmt))


def _state(rows):
    raw = '|'.join(f'{r.id}:{r.scope}:{r.operations_order_line_id or ""}' for r in rows)
    return sha256(raw.encode()).hexdigest()


def _search(stmt, q):
    if q:
        pattern = '%' + str(q).strip()[:120].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        stmt = stmt.where(or_(*(c.ilike(pattern, escape='\\') for c in (
            OperationsOrder.external_po_number, OperationsOrderLine.hospital, OperationsOrderLine.area))))
    return stmt


def _page(page, total, limit):
    pages = max(1, (total + limit - 1) // limit)
    return max(1, min(int(page or 1), pages)), pages


def search_open(actor, search='', page=1, limit=20):
    """No stock gate: exclusion can be set before an item next receives stock."""
    from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import _bookable_line_base
    stmt = apply_operations_scope(_bookable_line_base(), actor).with_only_columns(
        OperationsOrder.id, OperationsOrder.external_po_number)
    stmt = _search(stmt, search).distinct().order_by(None)
    total = int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    page, pages = _page(page, total, limit)
    rows = list(db.session.execute(stmt.order_by(OperationsOrder.external_po_number, OperationsOrder.id)
        .limit(limit).offset((page - 1) * limit)))
    return {'rows': [{'id': str(row.id), 'po_number': row.external_po_number} for row in rows],
            'page': page, 'pages': pages, 'total': total, 'per_page': limit}


def _open_lines(actor, po_id):
    stmt = _scoped_lines(actor, [po_id], open_only=True).options(
        joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.po_type)).order_by(
        OperationsOrderLine.schedule_date.asc().nullslast(), OperationsOrderLine.line_number,
        OperationsOrderLine.id).limit(MAX_PICKER_LINES + 1)
    rows = list(db.session.scalars(stmt))
    if len(rows) > MAX_PICKER_LINES:
        raise AllocationError(f'This PO has more than {MAX_PICKER_LINES:,} open lines; no truncated selection was used.')
    tracking = tracking_quantity_snapshots_by_line_ids(line.id for line in rows)
    return [(line, tracking[line.id].remaining_qty) for line in rows
            if line.id in tracking and tracking[line.id].remaining_qty > 0]


def po_lines(actor, po_id):
    po = _order(actor, po_id, open_only=True)
    active = _active(po.id)
    whole = next((row for row in active if row.scope == 'PO'), None)
    by_line = {row.operations_order_line_id: row for row in active if row.scope == 'LINE'}
    lines = []
    for line, remaining in _open_lines(actor, po.id):
        rule = whole or by_line.get(line.id)
        lines.append({'id': str(line.id), 'line_number': line.line_number,
            'item_name': line.item.item_name if line.item else line.product_description or '—',
            'item_code': line.item.item_code if line.item else line.item_code or '',
            'nupco_code': line.item.nupco_code if line.item else '',
            'ordered_qty': str(line.quantity or 0), 'remaining_qty': str(remaining),
            'schedule_date': line.schedule_date.isoformat() if line.schedule_date else None,
            'area': line.area or '', 'hospital': line.hospital or '',
            'excluded': rule is not None, 'exclusion_id': str(rule.id) if rule else None})
    visible_ids = set(db.session.scalars(_scoped_lines(actor, [po.id]).with_only_columns(OperationsOrderLine.id)))
    all_active_ids = set(db.session.scalars(select(OperationsOrderLine.id).where(
        OperationsOrderLine.operations_order_id == po.id, OperationsOrderLine.is_active.is_(True))))
    return {'po_id': str(po.id), 'po_number': po.external_po_number, 'lines': lines,
            'active_scope': 'PO' if whole else 'LINE' if active else None,
            'state': _state(active), 'can_exclude_entire': all_active_ids.issubset(visible_ids)}


def _describe(values):
    values = sorted({str(v) for v in values if v})
    return 'Multiple' if len(values) > 1 else (values[0] if values else '—')


def list_excluded(actor, search='', page=1, limit=20):
    # Exact line join: a user seeing sibling A must not receive excluded sibling B.
    visible = apply_operations_scope(select(AutoAllocationExcludedPO.id)
        .join(OperationsOrder, OperationsOrder.id == AutoAllocationExcludedPO.operations_order_id)
        .join(OperationsOrderLine, and_(OperationsOrderLine.operations_order_id == OperationsOrder.id,
            or_(AutoAllocationExcludedPO.operations_order_line_id.is_(None),
                AutoAllocationExcludedPO.operations_order_line_id == OperationsOrderLine.id)))
        .where(AutoAllocationExcludedPO.is_active.is_(True)), actor)
    visible = _search(visible, search).distinct()
    scoped = select(AutoAllocationExcludedPO.operations_order_id.label('po_id'),
        func.max(AutoAllocationExcludedPO.created_at).label('latest')).where(
        AutoAllocationExcludedPO.id.in_(visible)).group_by(AutoAllocationExcludedPO.operations_order_id)
    total = int(db.session.scalar(select(func.count()).select_from(scoped.subquery())) or 0)
    page, pages = _page(page, total, limit)
    ids = [int(row.po_id) for row in db.session.execute(scoped.order_by(
        func.max(AutoAllocationExcludedPO.created_at).desc(), AutoAllocationExcludedPO.operations_order_id.desc())
        .limit(limit).offset((page - 1) * limit))]
    if not ids:
        return {'rows': [], 'page': page, 'pages': pages, 'total': total, 'per_page': limit}
    exclusions = list(db.session.scalars(select(AutoAllocationExcludedPO).where(
        AutoAllocationExcludedPO.operations_order_id.in_(ids), AutoAllocationExcludedPO.id.in_(visible))
        .options(joinedload(AutoAllocationExcludedPO.order), joinedload(AutoAllocationExcludedPO.creator),
                 joinedload(AutoAllocationExcludedPO.line).joinedload(OperationsOrderLine.item))
        .order_by(AutoAllocationExcludedPO.created_at, AutoAllocationExcludedPO.id)))
    by_po = {po_id: [] for po_id in ids}
    for exclusion in exclusions:
        by_po[exclusion.operations_order_id].append(exclusion)
    display_lines = list(db.session.scalars(_scoped_lines(actor, ids).where(
        OperationsOrderLine.is_active.is_(True)).options(joinedload(OperationsOrderLine.po_type))))
    line_by_po = {po_id: [] for po_id in ids}
    for line in display_lines:
        line_by_po[line.operations_order_id].append(line)
    output = []
    for po_id in ids:
        group = by_po[po_id]
        po, lines = group[0].order, line_by_po[po_id]
        whole = next((r for r in group if r.scope == 'PO'), None)
        detail = []
        for row in group:
            line = row.line
            detail.append({'id': str(row.id), 'line_id': str(row.operations_order_line_id) if line else None,
                'line_number': line.line_number if line else None,
                'item_name': (line.item.item_name if line.item else line.product_description or '—') if line else None,
                'nupco_code': (line.item.nupco_code if line.item else '') if line else None,
                'reason': row.reason or '', 'author': row.creator.username if row.creator else 'Former user',
                'created_at': format_business_datetime(row.created_at)})
        output.append({'po_id': str(po.id), 'po_number': po.external_po_number,
            'scope': 'PO' if whole else 'LINE', 'scope_label': 'Entire PO Excluded' if whole else 'Specific PO Lines Excluded',
            'status': 'Closed' if po.is_closed else 'Open',
            'area': _describe(line.area for line in lines), 'hospital': _describe(line.hospital for line in lines),
            'po_type': _describe(line.po_type.name if line.po_type else line.type for line in lines),
            'rules': detail})
    return {'rows': output, 'page': page, 'pages': pages, 'total': total, 'per_page': limit}


def _retire(actor, row, po, *, cause='restored'):
    if not row.is_active:
        return False
    row.is_active = False
    row.removed_by, row.removed_at = actor.id, utcnow()
    add_audit_event(module='operations', action='auto_allocation_exclusion_removed',
        entity_type='auto_allocation_excluded_po', entity_id=row.id, reference=po.external_po_number,
        actor_id=actor.id, summary=f'{po.external_po_number}: {row.scope} exclusion {cause}.',
        metadata={'sales_po_id': str(po.id), 'sales_po_line_id': str(row.operations_order_line_id) if row.operations_order_line_id else None,
                  'scope': row.scope, 'reason': row.reason, 'cause': cause})
    return True


def add_scope(actor, po_id, scope, line_ids=None, reason='', *, expected_state=None, confirm_conversion=False):
    if scope not in ('PO', 'LINE'):
        raise AllocationError('Choose Exclude Entire PO or Exclude Specific PO Lines.')
    if not isinstance(line_ids or [], list) or len(line_ids or []) > MAX_EXCLUDED_LINES:
        raise AllocationError(f'Choose at most {MAX_EXCLUDED_LINES:,} Sales PO lines.')
    chosen = {identity(v, 'Sales PO line') for v in (line_ids or [])}
    if scope == 'LINE' and not chosen:
        raise AllocationError('Select at least one open PO line.')
    if scope == 'PO' and chosen:
        raise AllocationError('Entire PO mode must not contain a hidden line selection.')
    reason = str(reason or '').strip()
    if len(reason) > 2000:
        raise AllocationError('Exclusion reason must be 2,000 characters or fewer.')
    po = _order(actor, po_id, lock=True, open_only=True, whole=scope == 'PO')
    active = _active(po.id, lock=True)
    if expected_state is None or expected_state != _state(active):
        raise AllocationError('Exclusion settings changed or were not reviewed. Select the PO again before confirming.')
    previous_scope = 'PO' if any(r.scope == 'PO' for r in active) else 'LINE' if active else None
    conversion = previous_scope is not None and previous_scope != scope
    if conversion and confirm_conversion is not True:
        raise AllocationError('Confirm the scope conversion before replacing the existing exclusion rules.')
    if conversion:
        _order(actor, po.id, whole=True)  # conversion must not silently touch hidden sibling lines
    eligible = {line.id for line, remaining in _open_lines(actor, po.id)}
    if not eligible:
        raise AllocationError('The Sales PO has no authorized positive open requirement.')
    if scope == 'LINE' and not chosen.issubset(eligible):
        raise AllocationError('Every selected line must belong to this PO, be authorized, and have an open requirement.')
    if conversion:
        for row in active:
            _retire(actor, row, po, cause=f'converted to {scope}')
        db.session.flush()  # deactivation precedes inserts; no overlapping active scope
        active = []
    desired = {None} if scope == 'PO' else chosen
    existing = {row.operations_order_line_id for row in active}
    added = []
    for line_id in sorted(desired - existing, key=lambda value: value or 0):
        row = AutoAllocationExcludedPO(operations_order_id=po.id, operations_order_line_id=line_id,
            scope=scope, is_active=True, reason=reason or None, created_by=actor.id, created_at=utcnow())
        db.session.add(row)
        db.session.flush()
        add_audit_event(module='operations', action='auto_allocation_exclusion_added',
            entity_type='auto_allocation_excluded_po', entity_id=row.id, reference=po.external_po_number,
            actor_id=actor.id, summary=f'{po.external_po_number}: {scope} excluded from future Auto Allocation.',
            metadata={'sales_po_id': str(po.id), 'sales_po_line_id': str(line_id) if line_id else None,
                      'scope': scope, 'reason': row.reason, 'scope_conversion': conversion})
        added.append(str(row.id))
    return added


def remove(actor, exclusion_id):
    row = db.session.get(AutoAllocationExcludedPO, identity(exclusion_id, 'Exclusion'))
    if row is None:
        raise AllocationError('Exclusion not found.')
    po = _order(actor, row.operations_order_id, lock=True, whole=row.scope == 'PO')
    if row.operations_order_line_id is not None:
        allowed = db.session.scalar(_scoped_lines(actor, [po.id]).with_only_columns(OperationsOrderLine.id)
            .where(OperationsOrderLine.id == row.operations_order_line_id))
        if allowed is None:
            raise AllocationError('The excluded line is outside your authorized scope.')
    row = db.session.scalar(select(AutoAllocationExcludedPO).where(AutoAllocationExcludedPO.id == row.id)
        .with_for_update().execution_options(populate_existing=True))
    return _retire(actor, row, po)


def restore_lines(actor, po_id):
    po = _order(actor, po_id, lock=True)
    allowed = set(db.session.scalars(_scoped_lines(actor, [po.id]).with_only_columns(OperationsOrderLine.id)))
    active = _active(po.id, lock=True)
    if any(row.scope == 'PO' for row in active):
        raise AllocationError('This PO has an Entire PO exclusion. Use Remove Entire PO Exclusion instead.')
    # Never erase exclusions on unauthorized sibling lines.
    rows = [row for row in active if row.operations_order_line_id in allowed]
    for row in rows:
        _retire(actor, row, po)
    return len(rows)


def lock_and_recheck_for_booking(actor, lines):
    ids = sorted({int(line.operations_order_id) for line in lines})
    if not ids:
        return
    list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.id.in_(ids))
        .order_by(OperationsOrder.id).with_for_update()))
    if blocked_line_ids(lines):
        raise AllocationError('A selected Sales PO or PO line is excluded from Auto Allocation. Recalculate and review before booking.')
