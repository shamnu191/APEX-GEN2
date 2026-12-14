"""Reviewed, permission-scoped Ready staging and atomic canonical Dispatch.

All writes acquire the canonical PO headers and lines before reading quantity
balances. Existing Factory/international services own actual Dispatch creation;
this module owns the outer transaction and exact source allocations.
"""
from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

from collections import defaultdict
from datetime import date
from hashlib import sha256
import json
from math import ceil

from flask import current_app, g, has_request_context
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import String, cast, and_, case, false, func, literal, or_, select, text, union_all
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.extensions import db
from .confirmation_rules import exact_qty, idempotency_key, MAX_BIGINT
from .local_routing import is_sierra_supplier, sierra_supplier_condition
from .models import PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch, PurchaseOrderDispatchLine
from .ready_models import ReadyToShip, ReadyToShipLine, ReadyToShipRelease, ReadyDispatchBatch, ReadyDispatchAllocation
from .ready_queries import ready_record_scope, ready_line_balances, raw_ready_by_po_line, authoritative_line_values, ready_details_statement
from .ready_queries import FACTORY_PACK_UNITS, order_unit_column
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.items.models import Item

PERMISSIONS = {'view': 'procurement_ready_to_ship', 'stage': 'procurement_ready_stage',
    'release': 'procurement_ready_release', 'dispatch': 'procurement_ready_dispatch',
    'multi': 'procurement_ready_multi_dispatch', 'history': 'procurement_ready_history'}
MAX_LINES = 200
MAX_HEADERS = 50
MAX_SOURCE_LINES = 5000
READY_UNITS = ('PCS', *FACTORY_PACK_UNITS)


class ReadyValidationError(ValueError):
    pass


class ReadyConflictError(ReadyValidationError):
    pass


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _fresh_actor(actor):
    actor = db.session.get(User, int(actor.id), populate_existing=True) if actor is not None else None
    if actor is not None and has_request_context():
        cache_key = f'user_permission_map_{actor.id}'
        if hasattr(g, cache_key): delattr(g, cache_key)
    return actor


def require_actor(actor, action='view'):
    if not actor or not actor.is_active or actor.access_status != 'ACTIVE' or getattr(actor, 'must_change_password', False):
        raise PermissionError('An active authorized ERP account is required.')
    from SIERRA_HEALTHCARE.app.modules.factory.routing import require_factory_actor
    factory_capability = 'view' if action in ('view', 'history') else 'edit'
    if getattr(module_permissions(actor, 'factory_confirmed_orders'), factory_capability):
        try:
            require_factory_actor(actor, edit=factory_capability == 'edit', permission_key='factory_confirmed_orders')
            return
        except PermissionError:
            pass
    if not module_permissions(actor, PERMISSIONS['view']).view:
        raise PermissionError('Ready to Ship access is not authorized.')
    if action != 'view' and not getattr(module_permissions(actor, PERMISSIONS[action]), 'view' if action == 'history' else 'edit'):
        raise PermissionError('This Ready to Ship action is not authorized.')
    if action in ('stage', 'release') and not module_permissions(actor, 'procurement_open_orders').edit:
        raise PermissionError('Procurement Open Orders edit access is required for staging or release.')


def _ids(values, maximum=MAX_LINES):
    if not isinstance(values, (list, tuple)) or not values or len(values) > maximum:
        raise ReadyValidationError(f'Select between 1 and {maximum} records.')
    try: result = [exact_qty(value, 'Record', positive=True) for value in values]
    except ValueError as exc: raise ReadyValidationError(str(exc)) from exc
    if len(set(result)) != len(result): raise ReadyValidationError('A record was selected more than once.')
    return tuple(sorted(result))


def _rows(rows, key, *, maximum=MAX_LINES):
    if not isinstance(rows, list) or not rows or len(rows) > maximum:
        raise ReadyValidationError(f'Select between 1 and {maximum} lines.')
    result = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) - {key, 'quantity'}:
            raise ReadyValidationError('Only a selected line and its quantity may be submitted.')
        try:
            identifier = exact_qty(row.get(key), 'Selected line', positive=True)
            quantity = exact_qty(row.get('quantity'), 'Quantity', positive=True)
        except ValueError as exc: raise ReadyValidationError(str(exc)) from exc
        if identifier in result: raise ReadyValidationError('A line was submitted more than once.')
        result[identifier] = quantity
    if sum(result.values()) > MAX_BIGINT: raise ReadyValidationError('The selected quantity exceeds the supported range.')
    return result


def _dispatch_rows(rows, key):
    from .dispatch_batches import normalize_dispatch_batches
    if not isinstance(rows, list) or not rows or len(rows) > MAX_LINES:
        raise ReadyValidationError(f'Select between 1 and {MAX_LINES} lines.')
    clean = []
    for row in rows:
        if not isinstance(row, dict) or set(row) - {key, 'quantity', 'batches'}:
            raise ReadyValidationError('Submit a selected Ready line, Dispatch quantity and its batch details.')
        clean.append({key: row.get(key), 'quantity': row.get('quantity')})
    amounts = _rows(clean, key)
    batches = {}
    for row in rows:
        identifier = exact_qty(row[key], 'Selected line', positive=True)
        batches[identifier] = normalize_dispatch_batches(row.get('batches'),
            dispatch_qty=amounts[identifier], required=True)
    return amounts, batches


def _signed_dispatch_batches(intent, amounts):
    """Recheck signed batch totals before any canonical Dispatch is created."""
    from .dispatch_batches import normalize_dispatch_batches
    saved = intent.get('source_batches')
    if not isinstance(saved, list) or len(saved) != len(amounts):
        raise ReadyConflictError('This Dispatch review predates required batch details. Review again with Batch Number, MFG, EXP and Batch Quantity.')
    batches = {}
    for row in saved:
        if not isinstance(row, dict) or set(row) != {'ready_line_id', 'batches'}:
            raise ReadyConflictError('The reviewed Dispatch batch details are incomplete.')
        identifier = exact_qty(row['ready_line_id'], 'Ready line', positive=True)
        if identifier in batches or identifier not in amounts:
            raise ReadyConflictError('The reviewed batches do not match the selected Ready entries.')
        batches[identifier] = normalize_dispatch_batches(row['batches'], dispatch_qty=amounts[identifier], required=True)
    return batches


def _ready_day(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ReadyValidationError('Ready Date is required for every selected line.')
    try:
        result = date.fromisoformat(value)
        if result.isoformat() != value: raise ValueError()
    except ValueError:
        raise ReadyValidationError('Enter a valid Ready Date in YYYY-MM-DD format.') from None
    return result


def _stage_rows(rows, ready_date=None):
    if not isinstance(rows, list) or not rows or len(rows) > MAX_LINES:
        raise ReadyValidationError(f'Select between 1 and {MAX_LINES} lines.')
    stripped, dates = [], {}
    for row in rows:
        if not isinstance(row, dict) or set(row) - {'purchase_order_line_id', 'quantity', 'ready_date'}:
            raise ReadyValidationError('Only a selected PO line, quantity and Ready Date may be submitted.')
        line = {key: row.get(key) for key in ('purchase_order_line_id', 'quantity')}
        identifier = _rows([line], 'purchase_order_line_id')
        day = _ready_day(row.get('ready_date', ready_date))
        dates[next(iter(identifier))] = day
        stripped.append(line)
    return _rows(stripped, 'purchase_order_line_id'), dates


def _note(value, *, required=False):
    result = str(value or '').strip()
    if len(result) > 2000 or (required and not result):
        raise ReadyValidationError('Enter a reason of at most 2,000 characters.' if required else 'Remarks must be at most 2,000 characters.')
    return result


def _request_key(value):
    try: return idempotency_key(value)
    except ValueError as exc: raise ReadyValidationError(str(exc)) from exc


def _po_scope(actor, po_ids, *, lock=False):
    stmt = select(PurchaseOrder).where(PurchaseOrder.id.in_(tuple(po_ids)), ready_record_scope(actor)).order_by(PurchaseOrder.id)
    if lock: stmt = stmt.with_for_update().execution_options(populate_existing=True)
    pos = list(db.session.scalars(stmt))
    if {int(po.id) for po in pos} != set(po_ids):
        raise PermissionError('One or more Purchase Orders are outside your authorized scope.')
    return pos


def _lock_lines(actor, line_ids):
    ownership = list(db.session.execute(select(PurchaseOrderLine.id, PurchaseOrderLine.purchase_order_id)
        .where(PurchaseOrderLine.id.in_(tuple(line_ids)))))
    if len(ownership) != len(line_ids): raise ReadyValidationError('A selected PO line no longer exists.')
    po_ids = tuple(sorted({int(row.purchase_order_id) for row in ownership}))
    pos = _po_scope(actor, po_ids, lock=True)
    list(db.session.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.id.in_(tuple(line_ids)))
        .order_by(PurchaseOrderLine.id).with_for_update().execution_options(populate_existing=True)))
    return pos


def _key_lock(kind, key):
    lock_id = int.from_bytes(sha256(f'apex.ready:{kind}:{key}'.encode()).digest()[:8], 'big', signed=True)
    db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': lock_id})


def _sign(operation, actor, intent, snapshot):
    return URLSafeTimedSerializer(business_signing_key(), salt='apex-ready-review-0126').dumps(
        {'operation': operation, 'actor_id': str(actor.id), 'intent': intent, 'snapshot': snapshot})


def _load(operation, actor, token):
    if not isinstance(token, str) or len(token) > 150000: raise ReadyConflictError('Review the current quantities before confirming.')
    try: value = URLSafeTimedSerializer(business_signing_key(), salt='apex-ready-review-0126').loads(token, max_age=3600)
    except BadData: raise ReadyConflictError('This review expired. Review current quantities again.') from None
    if not isinstance(value, dict) or value.get('operation') != operation or value.get('actor_id') != str(actor.id):
        raise ReadyConflictError('This review belongs to a different action or account.')
    return value


def _snapshot(rows):
    fields = ('ready_line_id', 'ready_id', 'line_id', 'po_id', 'item_id', 'header_supplier_id',
        'po_ref', 'line_number', 'item_code', 'item_name', 'nupco_code', 'supplier_id', 'supplier_name', 'workflow', 'active_ordered_qty',
        'accepted_confirmed_qty', 'committed_qty', 'remaining_capacity', 'raw_ready_qty', 'active_ready_qty',
        'already_ready_qty', 'eligible_qty', 'document_version', 'issued_version', 'po_updated_at',
        'response_updated_at', 'factory_review_status', 'ready_date')
    return _digest([{key: str(row[key]) if row[key] is not None else None for key in fields if key in row}
        for row in sorted(rows, key=lambda row: int(row.get('ready_line_id', row['line_id'])) )])


def _page(statement, page=1):
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    try: number = max(1, int(page))
    except (TypeError, ValueError): number = 1
    total = int(db.session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())))
    pages = max(1, ceil(total / per_page))
    if number > pages: number = 1
    return {'rows': [dict(row) for row in db.session.execute(statement.limit(per_page).offset((number - 1) * per_page)).mappings()],
        'per_page': per_page, 'page': number, 'pages': pages, 'total': total, 'has_next': number < pages, 'has_prev': number > 1}


def _serial_line(row):
    value = dict(row)
    value['purchase_order_line_id'] = str(value['line_id'])
    for key in tuple(value):
        if key.endswith('_id') or key.endswith('_qty') or key in ('line_id', 'remaining_capacity', 'document_version', 'issued_version'):
            value[key] = str(value[key]) if value[key] is not None else None
        elif hasattr(value[key], 'isoformat'): value[key] = value[key].isoformat()
    value.setdefault('unit', 'PCS')
    value['available_qty'] = value.get('active_ready_qty', value.get('eligible_qty', '0'))
    value['status'] = ('Review Required' if int(value.get('raw_ready_qty', 0)) > int(value.get('active_ready_qty', value.get('raw_ready_qty', 0)))
        else 'Ready' if int(value.get('active_ready_qty', value.get('eligible_qty', 0))) > 0
        else 'Dispatched' if int(value.get('dispatched_qty', 0)) > 0 else 'Released' if int(value.get('released_qty', 0)) > 0 else 'Not Eligible')
    return value


def _stage_values(actor, po_id, line_ids=None):
    require_actor(actor, 'stage')
    po = _po_scope(actor, (int(po_id),))[0]
    from ..procurement.factory_progress import managed
    if managed(po.id):
        raise ReadyValidationError('Select released batches in Sierra Life → Factory → Ready to Dispatch.')
    if is_sierra_supplier(po.supplier):
        from SIERRA_HEALTHCARE.app.modules.factory.dispatch import authorized_dispatch_po, require_dispatchable_order
        authorized_dispatch_po(actor, po.id)
        require_dispatchable_order(po, actor)
    authority = authoritative_line_values(line_ids, (int(po_id),)).subquery('rts_stage_authority')
    reservations = raw_ready_by_po_line(select(PurchaseOrderLine.id).where(PurchaseOrderLine.purchase_order_id == int(po_id)))
    ready = func.coalesce(reservations.c.raw_ready_qty, 0)
    return (select(authority, ready.label('already_ready_qty'),
        func.greatest(authority.c.remaining_capacity - ready, 0).label('eligible_qty'))
        .outerjoin(reservations, reservations.c.line_id == authority.c.line_id))


def has_stage_eligible_lines(actor, po_id):
    """Read-only PO View gate; the actual staging write validates again."""
    try:
        source = _stage_values(actor, int(po_id)).subquery('rts_stage_eligible')
    except (PermissionError, ReadyValidationError):
        return False
    return bool(db.session.scalar(select(select(source.c.line_id).where(source.c.eligible_qty > 0).exists())))


def staging_payload(actor, po_id, page=1, q=''):
    try: identifier = exact_qty(po_id, 'PO', positive=True)
    except ValueError as exc: raise ReadyValidationError(str(exc)) from exc
    stmt = _stage_values(actor, identifier)
    if q:
        pattern = '%' + str(q).strip()[:160] + '%'
        source = stmt.subquery('rts_stage_search')
        stmt = select(source).where(or_(source.c.item_code.ilike(pattern), source.c.item_name.ilike(pattern), source.c.nupco_code.ilike(pattern), source.c.line_number.ilike(pattern)))
    result = _page(stmt.order_by('line_id'), page)
    result['rows'] = [_serial_line(row) for row in result['rows']]
    po = _po_scope(actor, (identifier,))[0]
    supplier = db.session.get(Supplier, po.supplier_id)
    result.update(po_id=str(po.id), po_ref=po.po_ref, po={'id': str(po.id), 'po_ref': po.po_ref,
        'supplier_name': supplier.name, 'workflow': 'LOCAL' if is_sierra_supplier(supplier) else 'INTERNATIONAL'})
    result['lines'] = result['rows']
    return result


def full_po_ready_payload(actor, po_id):
    """One read-only canonical snapshot, independent of the visible page/search."""
    from .receiving_balance import require_resolved_receipt_lineage
    identifier = _ids([po_id], 1)[0]
    source = _stage_values(actor, identifier).subquery('rts_full_po')
    po = _po_scope(actor, (identifier,))[0]
    if is_sierra_supplier(po.supplier):
        raise PermissionError('Sierra readiness is managed in Factory Confirmed Orders.')
    require_resolved_receipt_lineage((identifier,))
    values = list(db.session.execute(select(source).where(source.c.eligible_qty > 0)
        .order_by(source.c.line_id).limit(MAX_LINES + 1)).mappings())
    if len(values) > MAX_LINES:
        raise ReadyValidationError(f'This PO has more than {MAX_LINES} eligible lines. Use reviewed staging in groups of up to {MAX_LINES}; no partial Full PO selection was made.')
    return {'po_id': str(po.id), 'po_ref': po.po_ref, 'supplier_name': po.supplier.name,
        'lines': [_serial_line(row) for row in values], 'line_count': len(values),
        'total_quantity': str(sum(int(row['eligible_qty']) for row in values)),
        'message': '' if values else 'This PO has no remaining confirmed quantity eligible for Ready to Ship.'}


def _stage_review(actor, po_id, amounts):
    from .receiving_balance import require_resolved_receipt_lineage
    statement = _stage_values(actor, po_id, tuple(amounts))
    require_resolved_receipt_lineage((po_id,))
    values = [dict(row) for row in db.session.execute(statement).mappings()]
    if {int(row['line_id']) for row in values} != set(amounts): raise ReadyValidationError('Selected PO lines do not belong to this Purchase Order.')
    for row in values:
        if amounts[int(row['line_id'])] > int(row['eligible_qty']):
            raise ReadyValidationError(f"Ready quantity changed. Review the latest available-to-stage quantities. {row['po_ref']} / {row['line_number']}: only {int(row['eligible_qty']):,} accepted uncommitted units are eligible to stage.")
    return values


def review_stage(actor, po_id, rows, request_key, remarks='', ready_date=None):
    po_id = _ids([po_id], 1)[0]
    amounts, dates = _stage_rows(rows, ready_date)
    values = _stage_review(actor, int(po_id), amounts)
    intent = {'po_id': str(po_id), 'rows': [{'purchase_order_line_id': str(k), 'quantity': str(v),
        'ready_date': dates[k].isoformat()} for k, v in sorted(amounts.items())],
        'request_key': _request_key(request_key), 'remarks': _note(remarks)}
    preview = [_serial_line({**row, 'quantity': str(amounts[int(row['line_id'])]),
        'ready_date': dates[int(row['line_id'])]}) for row in values]
    return {'state_token': _sign('stage', actor, intent, _snapshot(values)), 'review': {'lines': preview, 'remarks': intent['remarks'], 'operation': 'stage', 'supplier_name': values[0]['supplier_name'], 'total_quantity': str(sum(amounts.values())), 'line_count': len(amounts)}}


def confirm_stage(actor, state_token):
    require_actor(actor, 'stage'); reviewed = _load('stage', actor, state_token)
    intent = reviewed['intent']; amounts, dates = _stage_rows(intent['rows'])
    digest = _digest({'actor_id': str(actor.id), **intent})
    try:
        _key_lock('stage', intent['request_key'])
        pos = _lock_lines(actor, tuple(amounts)); actor = _fresh_actor(actor); require_actor(actor, 'stage')
        _po_scope(actor, tuple(po.id for po in pos))
        prior = db.session.scalar(select(ReadyToShip).where(ReadyToShip.request_key == intent['request_key']))
        if prior:
            if prior.created_by_user_id != actor.id or prior.payload_sha256 != digest:
                raise ReadyConflictError('This staging token was already used with different values.')
            db.session.commit(); return {'ready_id': str(prior.id), 'ready_ref': prior.ready_ref, 'replayed': True}
        try: values = _stage_review(actor, int(intent['po_id']), amounts)
        except ReadyValidationError as exc: raise ReadyConflictError(str(exc) + ' Review current staging quantities again.') from exc
        if _snapshot(values) != reviewed['snapshot']: raise ReadyConflictError('Ready quantity changed. Review the latest available-to-stage quantities.')
        po = next(po for po in pos if po.id == int(intent['po_id']))
        header = ReadyToShip(ready_ref=next_serial_reference('RTS'), purchase_order_id=po.id, supplier_id=po.supplier_id,
            created_by_user_id=actor.id, request_key=intent['request_key'], payload_sha256=digest, remarks=intent['remarks'] or None)
        db.session.add(header); db.session.flush()
        created = []
        for row in values:
            line = ReadyToShipLine(ready_id=header.id, purchase_order_line_id=int(row['line_id']), item_id=int(row['item_id']),
                staged_qty=amounts[int(row['line_id'])], ready_date=dates[int(row['line_id'])])
            db.session.add(line); created.append(line)
        db.session.flush()
        old_reserved = {int(row['line_id']): int(row['already_ready_qty']) for row in values}
        add_audit_event(module='procurement', action='ready_to_ship_staged', summary=f'{header.ready_ref}: staged {len(created)} PO lines for {po.po_ref}.',
            entity_type='ready_to_ship', entity_id=header.id, reference=header.ready_ref, actor_id=actor.id,
            metadata={'purchase_order_id': po.id, 'remarks': intent['remarks'], 'lines': [{'ready_line_id': x.id,
                'purchase_order_line_id': x.purchase_order_line_id, 'item_id': x.item_id, 'quantity': x.staged_qty,
                'ready_date': x.ready_date.isoformat(),
                'previous_reserved_qty': old_reserved[x.purchase_order_line_id],
                'new_reserved_qty': old_reserved[x.purchase_order_line_id] + x.staged_qty} for x in created], 'inventory_changed': False})
        db.session.commit(); return {'ready_id': str(header.id), 'ready_ref': header.ready_ref, 'replayed': False}
    except IntegrityError:
        db.session.rollback(); raise ReadyConflictError('Staging failed a database integrity check. Nothing was saved.') from None
    except Exception:
        db.session.rollback(); raise


def _authorize_headers(actor, ready_ids):
    require_actor(actor)
    headers = list(db.session.scalars(select(ReadyToShip).join(PurchaseOrder, PurchaseOrder.id == ReadyToShip.purchase_order_id)
        .where(ReadyToShip.id.in_(ready_ids), ready_record_scope(actor)).order_by(ReadyToShip.id)))
    if {int(row.id) for row in headers} != set(ready_ids):
        raise PermissionError('A Ready to Ship record is outside your authorized scope.')
    return headers


def _header_summary(row):
    raw, active = int(row.get('raw_ready_qty', 0)), int(row.get('active_ready_qty', 0))
    dispatched = int(row.get('dispatched_qty', 0))
    status = ('REVIEW_REQUIRED' if raw > active else 'READY' if active > 0 and dispatched == 0
        else 'PARTIALLY_DISPATCHED' if active > 0 else 'DISPATCHED' if dispatched > 0 else 'RELEASED')
    return {'id': str(row['id']), 'ready_ref': row['ready_ref'], 'po_id': str(row['po_id']), 'po_ref': row['po_ref'],
        'supplier_id': str(row['supplier_id']), 'supplier_name': row['supplier_name'],
        'item_count': int(row['item_count']), 'status': status, 'status_label': status.replace('_', ' ').title(),
        'workflow': row['workflow'], 'created_at': row['created_at'].isoformat(),
        'remarks': row.get('remarks') or '', 'has_active': active > 0, 'has_unreleased': raw > 0,
        'unit_totals': [{'quantity': str(row['qty_' + unit]), 'unit': unit}
                        for unit in READY_UNITS if row.get('qty_' + unit) is not None]}


def _header_list_statement(actor, q='', status='ACTIVE', supplier_id=None, *, ready_ids=None):
    require_actor(actor)
    details = ready_details_statement(ready_ids=ready_ids).subquery('rts_list_values')
    totals = (select(details.c.ready_id, func.count(details.c.ready_line_id).label('item_count'),
        *(func.sum(details.c.active_ready_qty).filter(details.c.unit == unit).label('qty_' + unit)
          for unit in READY_UNITS),
        func.sum(details.c.raw_ready_qty).label('raw_ready_qty'), func.sum(details.c.active_ready_qty).label('active_ready_qty'),
        func.sum(details.c.dispatched_qty).label('dispatched_qty')).group_by(details.c.ready_id).subquery('rts_list_totals'))
    stmt = (select(ReadyToShip.id, ReadyToShip.ready_ref, ReadyToShip.created_at, ReadyToShip.remarks,
        PurchaseOrder.id.label('po_id'), PurchaseOrder.po_ref, PurchaseOrder.supplier_id, Supplier.name.label('supplier_name'),
        case((Supplier.name.ilike('%sierra%'), 'LOCAL'), else_='INTERNATIONAL').label('workflow'), totals)
        .join(PurchaseOrder, PurchaseOrder.id == ReadyToShip.purchase_order_id).join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(totals, totals.c.ready_id == ReadyToShip.id).where(ready_record_scope(actor)))
    code = str(status or 'ACTIVE').upper()
    if code == 'ACTIVE': stmt = stmt.where(totals.c.raw_ready_qty > 0)
    elif code == 'READY': stmt = stmt.where(totals.c.active_ready_qty > 0)
    elif code == 'REVIEW_REQUIRED': stmt = stmt.where(totals.c.raw_ready_qty > totals.c.active_ready_qty)
    elif code == 'COMPLETED': stmt = stmt.where(totals.c.raw_ready_qty == 0)
    elif code != 'ALL': raise ReadyValidationError('Choose a valid Ready status.')
    if q:
        pattern = '%' + str(q).strip()[:160] + '%'
        stmt = stmt.where(or_(ReadyToShip.ready_ref.ilike(pattern), PurchaseOrder.po_ref.ilike(pattern), Supplier.name.ilike(pattern)))
    if supplier_id:
        try: supplier = exact_qty(supplier_id, 'Supplier', positive=True)
        except ValueError as exc: raise ReadyValidationError(str(exc)) from exc
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier)
    return stmt.order_by(ReadyToShip.created_at.desc(), ReadyToShip.id.desc())


def _dispatch_scope(actor):
    """SQL scope for actual dispatch rights, independent of broader queue view."""
    allowed = []
    if module_permissions(actor, 'procurement_open_orders').edit:
        allowed.append(~sierra_supplier_condition())
    if module_permissions(actor, 'factory_confirmed_orders').edit:
        from SIERRA_HEALTHCARE.app.modules.factory.routing import supplier_scope
        allowed.append(and_(sierra_supplier_condition(), supplier_scope(actor)))
    return or_(*allowed) if allowed else false()


def _item_group_statement(actor, po_line_ids=None):
    require_actor(actor)
    source = ready_details_statement(po_line_ids=po_line_ids).subquery('rts_item_sources')
    identities = ('line_id', 'po_id', 'po_ref', 'line_number', 'item_code', 'item_name',
        'nupco_code', 'supplier_id', 'supplier_name', 'workflow', 'unit', 'confirmed_qty', 'accepted_confirmed_qty')
    group = (select(*(source.c[key] for key in identities),
        func.min(source.c.ready_id).label('ready_id'), func.min(source.c.ready_line_id).label('first_source_id'),
        func.max(source.c.staged_at).label('created_at'), func.count(source.c.ready_line_id).label('source_count'),
        *(func.sum(source.c[key]).label(key) for key in ('staged_qty', 'raw_ready_qty', 'active_ready_qty',
            'dispatched_qty', 'released_qty')),
        func.min(source.c.ready_date).filter(source.c.active_ready_qty > 0).label('ready_date'),
        func.count(func.distinct(source.c.ready_date)).filter(source.c.active_ready_qty > 0).label('known_date_count'),
        func.coalesce(func.bool_or(source.c.ready_date.is_(None)).filter(source.c.active_ready_qty > 0), False).label('has_unknown_date'))
        .group_by(*(source.c[key] for key in identities)).subquery('rts_item_groups'))
    return (select(group, PurchaseOrderLine.item_id, ReadyToShip.ready_ref,
        and_(literal(bool(module_permissions(actor, PERMISSIONS['dispatch']).edit)), _dispatch_scope(actor)).label('can_dispatch'))
        .join(ReadyToShip, ReadyToShip.id == group.c.ready_id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == group.c.line_id)
        .join(PurchaseOrder, PurchaseOrder.id == group.c.po_id)
        .join(Supplier, Supplier.id == group.c.supplier_id)
        .where(ready_record_scope(actor)))


def _group_list_statement(actor, q='', status='ACTIVE', supplier_id=None, *, po_line_ids=None, dispatch_only=False):
    source = _item_group_statement(actor, po_line_ids).subquery('rts_item_list')
    stmt = select(source)
    code = str(status or 'ACTIVE').upper()
    if code in ('ACTIVE', 'READY'): stmt = stmt.where(source.c.active_ready_qty > 0)
    elif code == 'REVIEW_REQUIRED': stmt = stmt.where(source.c.raw_ready_qty > source.c.active_ready_qty)
    elif code == 'COMPLETED': stmt = stmt.where(source.c.raw_ready_qty == 0)
    elif code != 'ALL': raise ReadyValidationError('Choose a valid Ready status.')
    if dispatch_only: stmt = stmt.where(source.c.can_dispatch.is_(True))
    if q:
        pattern = '%' + str(q).strip()[:160] + '%'
        # Search source references too, including later staging for this group.
        source_match = select(ReadyToShipLine.purchase_order_line_id).join(ReadyToShip,
            ReadyToShip.id == ReadyToShipLine.ready_id).where(ReadyToShip.ready_ref.ilike(pattern))
        stmt = stmt.where(or_(source.c.ready_ref.ilike(pattern), source.c.po_ref.ilike(pattern),
            source.c.supplier_name.ilike(pattern), source.c.item_code.ilike(pattern), source.c.item_name.ilike(pattern),
            source.c.nupco_code.ilike(pattern), source.c.line_number.ilike(pattern), source.c.line_id.in_(source_match)))
    if supplier_id is not None:
        try: supplier = exact_qty(supplier_id, 'Supplier', positive=True)
        except ValueError as exc: raise ReadyValidationError(str(exc)) from exc
        stmt = stmt.where(source.c.supplier_id == supplier)
    return stmt.order_by(source.c.created_at.desc(), source.c.first_source_id.desc(), source.c.line_id.desc())


def list_statement(actor, q='', status='ACTIVE', supplier_id=None, *, po_line_ids=None,
                   ready_line_ids=None, dispatch_only=False):
    """One row per actual staging entry; repeated PO items never collapse.

    Quantity authority still uses the existing PO-line window calculation. Only
    the operational presentation changes: a source retains its own reference,
    date and undispatched balance, including after a Dispatch is voided.
    """
    require_actor(actor)
    source = ready_details_statement(po_line_ids=po_line_ids,
                                     ready_line_ids=ready_line_ids).subquery('rts_entry_list')
    can_dispatch = and_(literal(bool(module_permissions(actor, PERMISSIONS['dispatch']).edit)),
                        _dispatch_scope(actor))
    stmt = (select(source, source.c.staged_at.label('created_at'),
        source.c.ready_line_id.label('first_source_id'), literal(1).label('source_count'),
        case((source.c.ready_date.is_not(None), 1), else_=0).label('known_date_count'),
        source.c.ready_date.is_(None).label('has_unknown_date'), can_dispatch.label('can_dispatch'))
        .join(PurchaseOrder, PurchaseOrder.id == source.c.po_id)
        .join(Supplier, Supplier.id == source.c.supplier_id)
        .where(ready_record_scope(actor)))
    code = str(status or 'ACTIVE').upper()
    if code in ('ACTIVE', 'READY'): stmt = stmt.where(source.c.active_ready_qty > 0)
    elif code == 'REVIEW_REQUIRED': stmt = stmt.where(source.c.raw_ready_qty > source.c.active_ready_qty)
    elif code == 'COMPLETED': stmt = stmt.where(source.c.raw_ready_qty == 0)
    elif code != 'ALL': raise ReadyValidationError('Choose a valid Ready status.')
    if dispatch_only: stmt = stmt.where(can_dispatch)
    if q:
        pattern = '%' + str(q).strip()[:160] + '%'
        stmt = stmt.where(or_(*(source.c[key].ilike(pattern) for key in
            ('ready_ref', 'po_ref', 'supplier_name', 'item_code', 'item_name', 'nupco_code', 'line_number'))))
    if supplier_id is not None:
        try: supplier = exact_qty(supplier_id, 'Supplier', positive=True)
        except ValueError as exc: raise ReadyValidationError(str(exc)) from exc
        stmt = stmt.where(source.c.supplier_id == supplier)
    return action_destination((stmt.order_by(source.c.staged_at.desc(), source.c.ready_line_id.desc())), 'ready_line', source.c.ready_line_id, user=actor)


def _item_summary(row):
    value = _serial_line(row)
    value['id'] = value.get('ready_line_id', value['purchase_order_line_id'])
    value['ready_id'] = str(row['ready_id'])
    value['source_count'] = int(row['source_count'])
    value['ready_date_count'] = int(row['known_date_count']) + int(bool(row['has_unknown_date']))
    value['has_unknown_date'] = bool(row['has_unknown_date'])
    if value['ready_date_count'] != 1 or value['has_unknown_date']: value['ready_date'] = None
    value['can_dispatch'] = bool(row['can_dispatch']) and int(row['active_ready_qty']) > 0
    if value.get('ready_line_id') and int(row['raw_ready_qty']) == 0 and int(row['dispatched_qty']) == 0 and int(row['released_qty']) > 0:
        value['status'] = 'Voided'
    return value


def _attach_date_breakdowns(rows):
    if not rows: return rows
    ids = [int(row['purchase_order_line_id']) for row in rows]
    source = ready_details_statement(po_line_ids=ids).subquery('rts_dates_source')
    dates = (select(source.c.line_id, source.c.ready_date, func.sum(source.c.active_ready_qty).label('quantity'))
        .where(source.c.active_ready_qty > 0).group_by(source.c.line_id, source.c.ready_date).subquery('rts_dates'))
    ranked = select(dates, func.row_number().over(partition_by=dates.c.line_id,
        order_by=dates.c.ready_date.asc().nullsfirst()).label('date_number')).subquery('rts_ranked_dates')
    by_line = defaultdict(list)
    for result in db.session.execute(select(ranked).where(ranked.c.date_number <= 11)
            .order_by(ranked.c.line_id, ranked.c.date_number)).mappings():
        by_line[int(result['line_id'])].append({'ready_date': result['ready_date'].isoformat() if result['ready_date'] else None,
            'quantity': str(result['quantity'])})
    for row in rows:
        dates = by_line[int(row['purchase_order_line_id'])]
        row['ready_dates'], row['has_more_dates'] = dates[:10], len(dates) > 10
    return rows


def list_payload(actor, q='', status='ACTIVE', page=1, supplier_id=None):
    result = _page(list_statement(actor, q, status, supplier_id), page)
    result['rows'] = [_item_summary(row) for row in result['rows']]
    return result


def active_supplier_statement(actor, q=''):
    """Distinct suppliers from the same authorized, active item-wise register."""
    source = list_statement(actor, q=q, status='ACTIVE').order_by(None).subquery('ready_filter_suppliers')
    return select(cast(source.c.supplier_id, String).label('value'), source.c.supplier_name.label('label')).distinct().order_by(source.c.supplier_name, cast(source.c.supplier_id, String))


def export_detail_rows(actor, q='', supplier_id=None, *, status='ACTIVE', include_identity=False):
    """Stream all matching entries, preserving Ready/line identities and scope."""
    statement = list_statement(actor, q=q, status=status, supplier_id=supplier_id)
    for row in db.session.execute(statement.execution_options(yield_per=500)).mappings():
        value = _item_summary(row)
        values = [str(row[key] or '') for key in ('ready_ref','po_ref','line_number','supplier_name','item_code','nupco_code','item_name')] + [
            int(row['staged_qty']), int(row['active_ready_qty']), row['ready_date'],
            int(row['dispatched_qty']), int(row['raw_ready_qty']), value['status']]
        yield ((int(row['po_id']), int(row['line_id'])), values) if include_identity else values


def group_sources_payload(actor, po_line_id, page=1):
    identifier = _ids([po_line_id], 1)[0]
    row = db.session.execute(_group_list_statement(actor, status='ALL', po_line_ids=(identifier,))).mappings().one_or_none()
    if row is None: raise PermissionError('This Ready item is outside your authorized scope.')
    group = _item_summary(row)
    result = _page(ready_details_statement(po_line_ids=(identifier,)).order_by('ready_line_id'), page)
    result['rows'] = [_serial_line(source) for source in result['rows']]
    result['lines'], result['group'] = result['rows'], group
    return result


def supplier_lookup(actor, q='', page=1):
    require_actor(actor, 'dispatch')
    source = list_statement(actor, status='ACTIVE', dispatch_only=True).order_by(None).subquery('rts_supplier_items')
    stmt = select(source.c.supplier_id, source.c.supplier_name).distinct()
    if q: stmt = stmt.where(source.c.supplier_name.ilike('%' + str(q).strip()[:160] + '%'))
    try: number = max(1, int(page))
    except (TypeError, ValueError): number = 1
    total=int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    pages=max(1,(total+19)//20)
    if number>pages:number=1
    values = list(db.session.execute(stmt.order_by(source.c.supplier_name, source.c.supplier_id)
        .offset((number - 1) * 20).limit(20)).mappings())
    return {'items': [{'id': str(row['supplier_id']), 'text': row['supplier_name']} for row in values[:20]],
        'page': number, 'pages': pages, 'total': total, 'per_page': 20, 'has_more': number < pages}


def supplier_dispatch_payload(actor, supplier_id, po_line_ids=None, page=1, q='', ready_line_ids=None):
    require_actor(actor, 'dispatch')
    supplier_id = _ids([supplier_id], 1)[0]
    ids = _ids(po_line_ids) if po_line_ids is not None else None
    entry_ids = _ids(ready_line_ids) if ready_line_ids is not None else None
    stmt = list_statement(actor, q=q, status='ACTIVE', supplier_id=supplier_id,
                          po_line_ids=ids, ready_line_ids=entry_ids, dispatch_only=True)
    result = _page(stmt, page)
    if not result['total']:
        raise ReadyValidationError('This Supplier has no active Ready items available within your Dispatch permissions.')
    if ids is not None:
        selected = list_statement(actor, status='ACTIVE', supplier_id=supplier_id, po_line_ids=ids, dispatch_only=True).order_by(None).subquery('rts_selected_item_ids')
        if set(db.session.scalars(select(selected.c.line_id))) != set(ids):
            raise PermissionError('A selected Ready item is unavailable or belongs to another Supplier.')
    if entry_ids is not None:
        selected = list_statement(actor, status='ACTIVE', supplier_id=supplier_id,
            ready_line_ids=entry_ids, dispatch_only=True).order_by(None).subquery('rts_selected_entries')
        if set(db.session.scalars(select(selected.c.ready_line_id))) != set(entry_ids):
            raise PermissionError('A selected Ready entry is unavailable or belongs to another Supplier.')
    rows = [_item_summary(row) for row in result['rows']]
    source = rows[0]
    result.update(rows=rows, lines=rows, supplier_id=str(supplier_id), supplier_name=source['supplier_name'],
        workflow=source['workflow'], po_line_ids=[str(value) for value in ids] if ids else [],
        ready_line_ids=[str(value) for value in entry_ids] if entry_ids else [],
        po_count=None, item_count=result['total'])
    return result


def history_payload(actor, ready_id, page=1, ready_line_id=None):
    ready_id = _ids([ready_id], 1)[0]
    require_actor(actor, 'history'); _authorize_headers(actor, (int(ready_id),))
    dispatches = (select(ReadyDispatchAllocation.id, ReadyDispatchAllocation.ready_line_id,
        ReadyDispatchAllocation.quantity, ReadyDispatchAllocation.created_at,
        ReadyDispatchBatch.batch_ref.label('reference'), literal('Dispatch').label('action'),
        PurchaseOrderDispatch.id.label('dispatch_id'), PurchaseOrderDispatch.dispatch_ref,
        PurchaseOrder.po_ref, PurchaseOrderLine.line_number, Item.item_name, order_unit_column(),
        case((PurchaseOrderDispatch.is_active.is_(True), 'Dispatched'), else_='Voided').label('status'), ReadyDispatchBatch.remarks)
        .join(ReadyDispatchBatch, ReadyDispatchBatch.id == ReadyDispatchAllocation.batch_id)
        .join(ReadyToShipLine, ReadyToShipLine.id == ReadyDispatchAllocation.ready_line_id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == ReadyToShipLine.purchase_order_line_id)
        .join(Item, Item.id == ReadyToShipLine.item_id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(PurchaseOrderDispatchLine, PurchaseOrderDispatchLine.id == ReadyDispatchAllocation.dispatch_line_id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(ReadyToShipLine.ready_id == int(ready_id)))
    releases = (select(ReadyToShipRelease.id, ReadyToShipRelease.ready_line_id,
        ReadyToShipRelease.released_qty.label('quantity'), ReadyToShipRelease.created_at,
        ReadyToShip.ready_ref.label('reference'), literal('Release').label('action'),
        literal(None).cast(PurchaseOrderDispatch.id.type).label('dispatch_id'), literal(None).label('dispatch_ref'),
        PurchaseOrder.po_ref, PurchaseOrderLine.line_number, Item.item_name, order_unit_column(),
        literal('Released').label('status'), ReadyToShipRelease.remarks)
        .join(ReadyToShipLine, ReadyToShipLine.id == ReadyToShipRelease.ready_line_id)
        .join(ReadyToShip, ReadyToShip.id == ReadyToShipLine.ready_id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == ReadyToShipLine.purchase_order_line_id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(Item, Item.id == ReadyToShipLine.item_id).where(ReadyToShipLine.ready_id == int(ready_id)))
    events = union_all(dispatches, releases).subquery('rts_history')
    stmt = select(events).order_by(events.c.created_at.desc(), events.c.id.desc(), events.c.action)
    if ready_line_id is not None:
        stmt = stmt.where(events.c.ready_line_id == int(ready_line_id))
    result = _page(stmt, page)
    result['rows'] = [{key: value.isoformat() if hasattr(value, 'isoformat') else str(value) if isinstance(value, int) and not isinstance(value, bool) else value
        for key, value in row.items()} for row in result['rows']]
    return result


def detail_payload(actor, ready_id, page=1, history_page=1):
    ready_id = _ids([ready_id], 1)[0]
    headers = _authorize_headers(actor, (int(ready_id),))
    stmt = ready_details_statement(ready_ids=(int(ready_id),)).order_by('ready_line_id')
    result = _page(stmt, page)
    result['rows'] = [_serial_line(row) for row in result['rows']]
    result['lines'] = result['rows']
    header_stmt = _header_list_statement(actor, status='ALL', ready_ids=(int(ready_id),))
    summary = db.session.execute(header_stmt).mappings().one()
    result['ready'] = _header_summary(dict(summary))
    result['can_view_history'] = bool(module_permissions(actor, PERMISSIONS['history']).view)
    if module_permissions(actor, PERMISSIONS['history']).view:
        history = history_payload(actor, ready_id, history_page)
        result['history'], result['history_page'] = history['rows'], {key: value for key, value in history.items() if key != 'rows'}
    else: result['history'], result['history_page'] = [], {'page': 1, 'pages': 1, 'total': 0, 'has_next': False, 'has_prev': False}
    return result


def entry_payload(actor, ready_line_id, history_page=1):
    identifier = _ids([ready_line_id], 1)[0]
    row = db.session.execute(list_statement(actor, status='ALL',
        ready_line_ids=(identifier,))).mappings().one_or_none()
    if row is None: raise PermissionError('This Ready entry is outside your authorized scope.')
    entry = _item_summary(row)
    header = _authorize_headers(actor, (int(entry['ready_id']),))[0]
    creator = db.session.scalar(select(User.username).where(User.id == header.created_by_user_id))
    entry.update(created_by_user_id=str(header.created_by_user_id), created_by=creator or '—', remarks=header.remarks or '')
    # Deletion voids an entire undispatched entry. A partly dispatched entry has
    # the separate, existing permission-controlled release operation instead.
    entry['can_delete'] = int(entry['raw_ready_qty']) > 0 and int(entry['dispatched_qty']) == 0
    entry['can_release'] = int(entry['raw_ready_qty']) > 0 and int(entry['dispatched_qty']) > 0
    history = {'rows': [], 'page': 1, 'pages': 1, 'total': 0, 'has_next': False, 'has_prev': False}
    can_history = bool(module_permissions(actor, PERMISSIONS['history']).view)
    if can_history: history = history_payload(actor, header.id, history_page, identifier)
    return {'entry': entry, 'can_view_history': can_history, 'history': history['rows'],
            'history_page': {key: value for key, value in history.items() if key != 'rows'}}


def _dispatch_permissions(actor, po_ids, workflow, supplier_id):
    require_actor(actor, 'dispatch')
    if len(po_ids) > 1: require_actor(actor, 'multi')
    if workflow == 'LOCAL':
        from SIERRA_HEALTHCARE.app.modules.factory.routing import supplier_scope
        if not module_permissions(actor, 'factory_confirmed_orders').edit:
            raise PermissionError('Factory Confirmed Orders edit permission is required for Sierra Dispatch.')
        allowed = set(db.session.scalars(select(PurchaseOrder.id).where(PurchaseOrder.id.in_(tuple(po_ids)), supplier_scope(actor))))
        if allowed != set(po_ids): raise PermissionError('A Sierra Purchase Order is outside your Factory supplier scope.')
    elif not module_permissions(actor, 'procurement_open_orders').edit:
        raise PermissionError('International Dispatch requires Procurement Open Orders edit permission.')


def dispatch_payload(actor, ready_ids, page=1, q=''):
    ids = _ids(ready_ids, MAX_HEADERS); headers = _authorize_headers(actor, ids)
    po_ids = {int(row.purchase_order_id) for row in headers}
    pos = _po_scope(actor, tuple(po_ids))
    suppliers = list(db.session.scalars(select(Supplier).where(Supplier.id.in_({po.supplier_id for po in pos}))))
    if len(suppliers) != 1: raise ReadyValidationError('Select Ready records for one Supplier and one dispatch workflow. Process different Suppliers separately.')
    supplier = suppliers[0]; workflow = 'LOCAL' if is_sierra_supplier(supplier) else 'INTERNATIONAL'
    _dispatch_permissions(actor, po_ids, workflow, supplier.id)
    stmt = ready_details_statement(ready_ids=ids)
    if q:
        values = stmt.subquery('rts_dispatch_search'); pattern = '%' + str(q).strip()[:160] + '%'
        stmt = select(values).where(or_(values.c.po_ref.ilike(pattern), values.c.item_code.ilike(pattern), values.c.item_name.ilike(pattern), values.c.line_number.ilike(pattern), values.c.nupco_code.ilike(pattern)))
    result = _page(stmt.order_by('po_id', 'line_id', 'ready_line_id'), page)
    result['rows'] = [_serial_line(row) for row in result['rows']]; result['lines'] = result['rows']
    result.update(workflow=workflow, supplier_id=str(supplier.id), supplier_name=supplier.name,
        ready_ids=[str(value) for value in ids], po_count=len(po_ids))
    return result


def _selected_values(actor, amounts, *, action, lock=False, grouped=False):
    ownership = list(db.session.execute(select(ReadyToShipLine.id, ReadyToShipLine.purchase_order_line_id, ReadyToShipLine.ready_id)
        .where(ReadyToShipLine.id.in_(tuple(amounts)))))
    if len(ownership) != len(amounts): raise ReadyValidationError('A selected Ready line no longer exists.')
    headers = _authorize_headers(actor, tuple({int(row.ready_id) for row in ownership}))
    from ..procurement.factory_progress import managed_many
    if managed_many({h.purchase_order_id for h in headers}):
        raise ReadyValidationError('Use Sierra Life → Factory → Ready to Dispatch to manage released production batches.')
    if len(headers) > (MAX_SOURCE_LINES if grouped else MAX_HEADERS):
        raise ReadyValidationError('This operation exceeds the supported staging-source batch size.')
    if lock:
        _lock_lines(actor, tuple({int(row.purchase_order_line_id) for row in ownership}))
        list(db.session.scalars(select(ReadyToShipLine).where(ReadyToShipLine.id.in_(tuple(amounts)))
            .order_by(ReadyToShipLine.id).with_for_update().execution_options(populate_existing=True)))
        actor = _fresh_actor(actor)
        _authorize_headers(actor, tuple({int(row.ready_id) for row in ownership}))
    values = [dict(row) for row in db.session.execute(ready_details_statement(ready_line_ids=tuple(amounts))).mappings()]
    if action == 'release': require_actor(actor, 'release')
    else:
        suppliers, workflows = {int(row['supplier_id']) for row in values}, {row['workflow'] for row in values}
        if len(suppliers) != 1 or len(workflows) != 1:
            raise ReadyValidationError('Different Suppliers or dispatch workflows must be processed in separate batches.')
        _dispatch_permissions(actor, {int(row['po_id']) for row in values}, next(iter(workflows)), next(iter(suppliers)))
    for row in values:
        quantity = amounts[int(row['ready_line_id'])]
        available = int(row['raw_ready_qty'] if action == 'release' else row['active_ready_qty'])
        if quantity > available:
            raise ReadyValidationError(f"{row['ready_ref']} / {row['line_number']}: only {available:,} units are available for {action}.")
    return values


def _validate_entry_deletion(values, amounts):
    if len(values) != 1:
        raise ReadyValidationError('Delete one Ready entry at a time from its View page.')
    row = values[0]
    if int(row['dispatched_qty']) > 0:
        raise ReadyValidationError('This entry has already been dispatched. Use the authorized Release Remaining Quantity action for its undispatched balance.')
    if amounts[int(row['ready_line_id'])] != int(row['raw_ready_qty']):
        raise ReadyValidationError('Delete Ready Item must void the full current undispatched entry. Review its current balance again.')


def review_release(actor, rows, request_key, remarks='', *, delete_entry=False):
    amounts = _rows(rows, 'ready_line_id'); values = _selected_values(actor, amounts, action='release')
    if delete_entry: _validate_entry_deletion(values, amounts)
    operation = 'delete_ready' if delete_entry else 'release'
    intent = {'rows': [{'ready_line_id': str(k), 'quantity': str(v)} for k, v in sorted(amounts.items())],
        'request_key': _request_key(request_key), 'remarks': _note(remarks, required=True)}
    return {'state_token': _sign(operation, actor, intent, _snapshot(values)), 'review': {'operation': operation, 'remarks': intent['remarks'],
        'lines': [_serial_line({**row, 'quantity': str(amounts[int(row['ready_line_id'])])}) for row in values]}}


def confirm_release(actor, state_token, *, delete_entry=False):
    operation = 'delete_ready' if delete_entry else 'release'
    require_actor(actor, 'release'); reviewed = _load(operation, actor, state_token); intent = reviewed['intent']
    amounts = _rows(intent['rows'], 'ready_line_id')
    digest = _digest({'actor_id': str(actor.id), **intent, **({'operation': operation} if delete_entry else {})})
    try:
        _key_lock('release', intent['request_key'])
        actor = _fresh_actor(actor); require_actor(actor, 'release')
        prior = list(db.session.scalars(select(ReadyToShipRelease).where(ReadyToShipRelease.request_key == intent['request_key'])))
        if prior:
            if any(row.actor_id != actor.id or row.payload_sha256 != digest for row in prior): raise ReadyConflictError('This release token was already used with different values.')
            source = list(db.session.scalars(select(ReadyToShipLine.ready_id).where(ReadyToShipLine.id.in_([row.ready_line_id for row in prior])).distinct()))
            _authorize_headers(actor, tuple(source)); db.session.commit()
            return {'ready_id': str(source[0]), 'ready_ids': [str(x) for x in source], 'replayed': True}
        try: values = _selected_values(actor, amounts, action='release', lock=True)
        except ReadyValidationError as exc: raise ReadyConflictError(str(exc) + ' Review the release again.') from exc
        if _snapshot(values) != reviewed['snapshot']: raise ReadyConflictError('Ready quantities or PO authority changed. Review the release again.')
        if delete_entry: _validate_entry_deletion(values, amounts)
        for row in values:
            saved = ReadyToShipRelease(ready_line_id=int(row['ready_line_id']), released_qty=amounts[int(row['ready_line_id'])],
                actor_id=actor.id, request_key=intent['request_key'], payload_sha256=digest, remarks=intent['remarks'])
            db.session.add(saved)
        db.session.flush()
        ids = sorted({int(row['ready_id']) for row in values})
        add_audit_event(module='procurement', action='ready_to_ship_entry_voided' if delete_entry else 'ready_to_ship_released',
            summary=f"Voided undispatched Ready entry {values[0]['ready_ref']} / {values[0]['line_number']}." if delete_entry else f'Released undispatched staging from {len(ids)} Ready record(s).',
            entity_type='ready_to_ship', entity_id=ids[0], reference=values[0]['ready_ref'], actor_id=actor.id,
            metadata={'remarks': intent['remarks'], 'lines': [{'ready_line_id': int(row['ready_line_id']),
                'purchase_order_id': int(row['po_id']), 'purchase_order_line_id': int(row['line_id']), 'item_id': int(row['item_id']),
                'released_qty': amounts[int(row['ready_line_id'])], 'previous_undispatched_qty': int(row['raw_ready_qty']),
                'remaining_undispatched_qty': int(row['raw_ready_qty']) - amounts[int(row['ready_line_id'])]} for row in values],
                'ready_ids': ids, 'operation': operation, 'inventory_changed': False})
        db.session.commit(); return {'ready_id': str(ids[0]), 'ready_ids': [str(x) for x in ids], 'replayed': False}
    except IntegrityError:
        db.session.rollback(); raise ReadyConflictError('Release failed a database integrity check. Nothing was changed.') from None
    except Exception:
        db.session.rollback(); raise


def _dispatch_fields(values, dispatch_date, transport_mode, expected_arrival_date, bl_number, container_number, remarks):
    workflow = values[0]['workflow']
    try:
        from apex_runtime.business_dates import actual
        day = actual(dispatch_date,'Dispatch Date')
        if len(str(dispatch_date)) != 10: raise ValueError()
    except ValueError as error: raise ReadyValidationError(str(error)) from None
    if workflow == 'LOCAL':
        if str(transport_mode or 'LOCAL').upper() != 'LOCAL' or any(str(value or '').strip() for value in (expected_arrival_date, bl_number, container_number)):
            raise ReadyValidationError('Sierra local Dispatch does not use international transport, ETA, BL or container fields.')
        mode, eta, bl, container = 'LOCAL', None, None, None
    else:
        mode = str(transport_mode or '').strip().upper()
        if mode not in ('AIR', 'SEA'): raise ReadyValidationError('Choose Air or Sea for this international Dispatch.')
        try:
            arrival = date.fromisoformat(str(expected_arrival_date or ''))
            if len(str(expected_arrival_date)) != 10 or arrival < day: raise ValueError()
        except ValueError: raise ReadyValidationError('Enter an ETA on or after the Dispatch Date.') from None
        from .services import _shipment_identifiers
        bl, container = _shipment_identifiers(bl_number, container_number, require_bl=True)
        eta = arrival.isoformat()
    return {'workflow': workflow, 'supplier_id': str(values[0]['supplier_id']), 'dispatch_date': day.isoformat(),
        'transport_mode': mode, 'expected_arrival_date': eta, 'bl_number': bl, 'container_number': container,
        'remarks': _note(remarks)}


def review_dispatch(actor, rows, request_key, dispatch_date, transport_mode=None,
                    expected_arrival_date=None, bl_number=None, container_number=None, remarks='', *, supplier_id=None):
    require_actor(actor, 'dispatch')
    amounts, batches = _dispatch_rows(rows, 'ready_line_id')
    values = _selected_values(actor, amounts, action='dispatch')
    if supplier_id is not None and {int(row['supplier_id']) for row in values} != set(_ids([supplier_id], 1)):
        raise ReadyValidationError('Every selected Ready entry must belong to the selected Supplier.')
    fields = _dispatch_fields(values, dispatch_date, transport_mode, expected_arrival_date, bl_number, container_number, remarks)
    intent = {**fields, 'rows': [{'ready_line_id': str(k), 'quantity': str(v)} for k,v in sorted(amounts.items())],
        'source_batches': [{'ready_line_id': str(k), 'batches': batches[k]} for k in sorted(amounts)],
        'request_key': _request_key(request_key)}
    return {'state_token': _sign('dispatch', actor, intent, _snapshot(values)), 'review': {**fields,
        'operation': 'dispatch', 'supplier_name': values[0]['supplier_name'],
        'po_count': len({int(row['po_id']) for row in values}),
        'lines': [_serial_line({**row, 'quantity': str(amounts[int(row['ready_line_id'])]),
            'batches': batches[int(row['ready_line_id'])]}) for row in values]}}


def _group_dispatch_values(actor, supplier_id, line_ids):
    require_actor(actor, 'dispatch')
    ownership = list(db.session.execute(select(PurchaseOrderLine.id, PurchaseOrderLine.purchase_order_id)
        .where(PurchaseOrderLine.id.in_(tuple(line_ids)))))
    if {int(row.id) for row in ownership} != set(line_ids):
        raise ReadyValidationError('A selected PO line no longer exists.')
    po_ids = {int(row.purchase_order_id) for row in ownership}
    pos = _po_scope(actor, tuple(po_ids))
    if any(int(po.supplier_id) != int(supplier_id) for po in pos):
        raise ReadyValidationError('Every selected item must belong to the selected Supplier.')
    supplier = db.session.get(Supplier, int(supplier_id))
    if supplier is None or not supplier.is_active: raise ReadyValidationError('Choose an active eligible Supplier.')
    workflow = 'LOCAL' if is_sierra_supplier(supplier) else 'INTERNATIONAL'
    _dispatch_permissions(actor, po_ids, workflow, supplier.id)
    source = ready_details_statement(po_line_ids=tuple(line_ids)).subquery('rts_group_review')
    values = [dict(row) for row in db.session.execute(select(source).where(source.c.raw_ready_qty > 0)
        .order_by(source.c.line_id, source.c.ready_line_id).limit(MAX_SOURCE_LINES + 1)).mappings()]
    if len(values) > MAX_SOURCE_LINES:
        raise ReadyValidationError('This selection has more than 5,000 outstanding staging sources. Process fewer items per operation.')
    if {int(row['line_id']) for row in values} != set(line_ids):
        raise ReadyValidationError('A selected PO item has no undispatched staging.')
    return values


def _allocate_item_quantities(values, groups):
    remaining = dict(groups)
    allocations = {}
    for row in values:
        line = int(row['line_id'])
        amount = min(remaining[line], int(row['active_ready_qty']))
        if amount:
            allocations[int(row['ready_line_id'])] = amount
            remaining[line] -= amount
    if any(remaining.values()):
        raise ReadyValidationError('A submitted item quantity exceeds its current active Ready to Ship balance.')
    return allocations


def review_item_dispatch(actor, supplier_id, rows, request_key, dispatch_date, transport_mode=None,
                         expected_arrival_date=None, bl_number=None, container_number=None, remarks=''):
    """One user quantity per canonical PO line, consumed once across its events."""
    require_actor(actor, 'dispatch')
    supplier = _ids([supplier_id], 1)[0]
    groups, group_batches = _dispatch_rows(rows, 'purchase_order_line_id')
    all_values = _group_dispatch_values(actor, supplier, tuple(groups))
    amounts = _allocate_item_quantities(all_values, groups)
    values = _selected_values(actor, amounts, action='dispatch', grouped=True)
    # Older callers may submit a PO-line quantity. Preserve exact batch/source
    # lineage when allocating that quantity; current forms select Ready entries.
    remaining_batches = {key: [dict(batch) for batch in rows] for key, rows in group_batches.items()}
    batches = {}
    for source in sorted(values, key=lambda value: int(value['ready_line_id'])):
        identifier, line_id = int(source['ready_line_id']), int(source['line_id'])
        pending = amounts[identifier]
        batches[identifier] = []
        while pending:
            batch = remaining_batches[line_id][0]
            count = min(pending, int(batch['qty']))
            batches[identifier].append({**batch, 'qty': str(count)})
            pending -= count
            batch['qty'] = str(int(batch['qty']) - count)
            if int(batch['qty']) == 0: remaining_batches[line_id].pop(0)
    fields = _dispatch_fields(values, dispatch_date, transport_mode, expected_arrival_date, bl_number, container_number, remarks)
    intent = {**fields,
        'rows': [{'ready_line_id': str(k), 'quantity': str(v)} for k, v in sorted(amounts.items())],
        'source_batches': [{'ready_line_id': str(k), 'batches': batches[k]} for k in sorted(amounts)],
        'group_rows': [{'purchase_order_line_id': str(k), 'quantity': str(v)} for k, v in sorted(groups.items())],
        'group_snapshot': _snapshot(all_values), 'request_key': _request_key(request_key)}
    grouped = list(db.session.execute(_group_list_statement(actor, status='ALL', supplier_id=supplier,
        po_line_ids=tuple(groups), dispatch_only=True)).mappings())
    preview = _attach_date_breakdowns([_item_summary(row) for row in grouped])
    for row in preview:
        row['quantity'] = str(groups[int(row['purchase_order_line_id'])])
        row['allocated_sources'] = sum(1 for source in values if int(source['line_id']) == int(row['purchase_order_line_id']))
        row['batches'] = group_batches[int(row['purchase_order_line_id'])]
    return {'state_token': _sign('dispatch', actor, intent, _snapshot(values)),
        'review': {**fields, 'operation': 'dispatch', 'supplier_name': values[0]['supplier_name'],
            'po_count': len({int(row['po_id']) for row in values}), 'lines': preview}}


def _dispatch_result(batch, *, replayed):
    rows = list(db.session.execute(select(PurchaseOrderDispatch.id, PurchaseOrderDispatch.dispatch_ref,
        PurchaseOrderDispatch.transport_mode, PurchaseOrderDispatch.is_active).join(PurchaseOrderDispatchLine, PurchaseOrderDispatchLine.dispatch_id == PurchaseOrderDispatch.id)
        .join(ReadyDispatchAllocation, ReadyDispatchAllocation.dispatch_line_id == PurchaseOrderDispatchLine.id)
        .where(ReadyDispatchAllocation.batch_id == batch.id).distinct().order_by(PurchaseOrderDispatch.id)))
    return {'batch_id': str(batch.id), 'batch_ref': batch.batch_ref, 'replayed': replayed,
        'dispatches': [{'id': str(row.id), 'dispatch_ref': row.dispatch_ref, 'transport_mode': row.transport_mode,
            'status': 'DISPATCHED' if row.is_active else 'VOIDED'} for row in rows],
        'message': (f'{batch.batch_ref}: this request was already processed; {sum(bool(row.is_active) for row in rows)} of {len(rows)} Dispatch records remain active.'
            if replayed else f'{batch.batch_ref}: {len(rows)} canonical Dispatch record(s) confirmed. Warehouse Receiving remains a separate operation.')}


def confirm_dispatch(actor, state_token):
    require_actor(actor)
    reviewed = _load('dispatch', actor, state_token); intent = reviewed['intent']
    grouped = 'group_rows' in intent
    amounts = _rows(intent['rows'], 'ready_line_id', maximum=MAX_SOURCE_LINES if grouped else MAX_LINES)
    batches = _signed_dispatch_batches(intent, amounts)
    digest = _digest({'actor_id': str(actor.id), **intent})
    try:
        _key_lock('dispatch', intent['request_key']); actor = _fresh_actor(actor); require_actor(actor)
        prior = db.session.scalar(select(ReadyDispatchBatch).where(ReadyDispatchBatch.request_key == intent['request_key']))
        if prior:
            if prior.actor_id != actor.id or prior.payload_sha256 != digest:
                raise ReadyConflictError('This Dispatch token was already used with different values.')
            headers = list(db.session.scalars(select(ReadyToShipLine.ready_id).where(ReadyToShipLine.id.in_(tuple(amounts))).distinct()))
            authorized = _authorize_headers(actor, tuple(headers))
            _dispatch_permissions(actor, {int(h.purchase_order_id) for h in authorized}, prior.workflow, prior.supplier_id)
            result = _dispatch_result(prior, replayed=True); db.session.commit(); return result
        try:
            values = _selected_values(actor, amounts, action='dispatch', lock=True, grouped=grouped)
            if grouped:
                groups = _rows(intent['group_rows'], 'purchase_order_line_id')
                current = _group_dispatch_values(actor, int(intent['supplier_id']), tuple(groups))
                if _snapshot(current) != intent['group_snapshot'] or _allocate_item_quantities(current, groups) != amounts:
                    raise ReadyConflictError('Combined Ready item quantities or their source dates changed. Review Dispatch again.')
        except ReadyValidationError as exc: raise ReadyConflictError(str(exc) + ' Review Dispatch again.') from exc
        if _snapshot(values) != reviewed['snapshot']:
            raise ReadyConflictError('Ready quantities, confirmation or PO authority changed. Review Dispatch again.')
        fields = _dispatch_fields(values, intent['dispatch_date'], intent['transport_mode'], intent['expected_arrival_date'],
            intent['bl_number'], intent['container_number'], intent['remarks'])
        if fields != {key:intent[key] for key in fields}: raise ReadyConflictError('Dispatch scope changed. Review again.')
        from .receiving_balance import require_resolved_receipt_lineage
        po_ids = sorted({int(row['po_id']) for row in values})
        require_resolved_receipt_lineage(po_ids)
        quantities = defaultdict(int); by_po = defaultdict(dict)
        for row in values:
            line_id=int(row['line_id']); quantity=amounts[int(row['ready_line_id'])]
            quantities[line_id]+=quantity; by_po[int(row['po_id'])][line_id]=quantities[line_id]
        batch=ReadyDispatchBatch(batch_ref=next_serial_reference('RTD'), actor_id=actor.id,
            supplier_id=int(intent['supplier_id']), workflow=intent['workflow'], request_key=intent['request_key'],
            payload_sha256=digest, remarks=intent['remarks'] or None)
        db.session.add(batch); db.session.flush()
        dispatch_ids=[]
        if intent['workflow']=='LOCAL':
            from SIERRA_HEALTHCARE.app.modules.factory.dispatch import create_factory_dispatch, dispatch_form_token
            for po_id in po_ids:
                po=db.session.get(PurchaseOrder,po_id)
                lines=[{'purchase_order_line_id':str(line_id),'dispatched_qty':str(quantity)} for line_id,quantity in sorted(by_po[po_id].items())]
                result=create_factory_dispatch(po_id=po_id,actor_id=actor.id,lines=lines,dispatch_date=intent['dispatch_date'],
                    remarks=intent['remarks'],request_key=_digest({'ready_request':intent['request_key'],'po_id':po_id}),
                    state_token=dispatch_form_token(po,actor,tuple(by_po[po_id])),_commit=False,_ready_allowance=by_po[po_id])
                dispatch_ids.append(int(result.dispatch.id))
        else:
            from .services import create_multi_po_dispatch
            dispatch, shipment=create_multi_po_dispatch(actor_id=actor.id,supplier_id=int(intent['supplier_id']),
                lines=[{'purchase_order_line_id':line_id,'dispatched_qty':quantity} for line_id,quantity in sorted(quantities.items())],
                transport_mode=intent['transport_mode'],dispatch_date=intent['dispatch_date'],expected_arrival_date=intent['expected_arrival_date'],
                bl_number=intent['bl_number'],container_number=intent['container_number'],_commit=False,_ready_allowance=dict(quantities))
            dispatch_ids.append(int(dispatch.id))
        canonical={int(row.purchase_order_line_id):row for row in db.session.scalars(select(PurchaseOrderDispatchLine)
            .where(PurchaseOrderDispatchLine.dispatch_id.in_(dispatch_ids)))}
        if set(canonical)!=set(quantities): raise ReadyConflictError('Canonical Dispatch lines did not match the approved staging.')
        allocations = {}
        for row in values:
            allocation = ReadyDispatchAllocation(batch_id=batch.id,ready_line_id=int(row['ready_line_id']),
                dispatch_line_id=canonical[int(row['line_id'])].id,quantity=amounts[int(row['ready_line_id'])])
            db.session.add(allocation); allocations[int(row['ready_line_id'])] = allocation
        db.session.flush()
        from .dispatch_batches import persist_dispatch_batch_groups
        persist_dispatch_batch_groups([{'dispatch_line': canonical[int(row['line_id'])],
            'batches': batches[int(row['ready_line_id'])],
            'ready_allocation': allocations[int(row['ready_line_id'])]} for row in values])
        db.session.flush()
        add_audit_event(module='procurement',action='ready_to_ship_dispatched',summary=f'{batch.batch_ref}: approved Ready quantities dispatched for {len(po_ids)} Purchase Order(s).',
            entity_type='ready_dispatch_batch',entity_id=batch.id,reference=batch.batch_ref,actor_id=actor.id,
            metadata={'purchase_order_ids':po_ids,'dispatch_ids':dispatch_ids,'remarks':intent['remarks'],
                'source_lines':[{'ready_line_id': int(row['ready_line_id']), 'purchase_order_id': int(row['po_id']),
                    'purchase_order_line_id': int(row['line_id']), 'item_id': int(row['item_id']),
                    'ready_date': row['ready_date'].isoformat() if row['ready_date'] else None,
                    'dispatch_line_id': int(canonical[int(row['line_id'])].id), 'dispatched_qty': amounts[int(row['ready_line_id'])],
                    'batches': batches[int(row['ready_line_id'])],
                    'previous_undispatched_qty': int(row['raw_ready_qty']),
                    'remaining_undispatched_qty': int(row['raw_ready_qty']) - amounts[int(row['ready_line_id'])]} for row in values],
                'inventory_changed':False,'workflow':intent['workflow']})
        result=_dispatch_result(batch,replayed=False); db.session.commit(); return result
    except IntegrityError:
        db.session.rollback(); raise ReadyConflictError('Dispatch failed a database integrity check. Nothing was created.') from None
    except Exception:
        db.session.rollback(); raise
