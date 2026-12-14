"""Canonical Life Inventory controls over exact, permanent stock identities.

Stock remains in the existing Inventory ledger. A removal is an immutable stock
activity at one position; it never deletes or rewrites the source receipt.
Callers own commit/rollback. Shared stock serialization precedes all row locks.
"""
from decimal import Decimal, InvalidOperation, localcontext
from functools import wraps
from hashlib import sha256
import json
from uuid import UUID

from flask import abort, has_request_context
from flask_login import current_user
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from ...core.audit import add_audit_event
from ...core.security import module_permissions
from ...core.timezone import utcnow
from ...extensions import db
from ..locations.display import location_display_name
from ..locations.models import Location
from .balances import inventory_location_balance_subquery
from .models import (InventoryReceipt, InventoryReceiptLocation, StockActivity,
                     STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR, STOCK_ISSUE_RESOLVED)

CONTROL_REASON = 'Factory-controlled lot. Use Quarantine & Quality / Finished Goods.'
ZERO = Decimal(0)

def _precise(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        with localcontext() as ctx:
            ctx.prec = 64
            return fn(*args, **kwargs)
    return call


def _error(message):
    from .services import InventoryValidationError
    return InventoryValidationError(message)


def identity(value, label='Stock identity'):
    text = str(value or '').strip()
    if not text.isascii() or not text.isdigit() or not 0 < int(text) <= 9223372036854775807:
        raise _error(f'{label} is invalid. Select the current stock record again.')
    return int(text)


@_precise
def quantity(value):
    try:
        if isinstance(value, bool):
            raise ValueError()
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount <= 0 or amount >= Decimal('1e20') or amount != amount.quantize(Decimal('.000000001')):
            raise ValueError()
        return amount
    except (InvalidOperation, ValueError, TypeError):
        raise _error('Removal Qty must be positive with no more than 9 decimal places.') from None


def exact(value):
    result = format(Decimal(value or 0), 'f')
    return result.rstrip('0').rstrip('.') if '.' in result else result


def flagged(receipt):
    return receipt.stock_issue_status == STOCK_ISSUE_ACTIVE and not receipt.stock_issue_is_control


def _reason(value):
    reason = str(value or '').strip()
    if not reason or len(reason) > 2000:
        raise _error('Enter a reason between 1 and 2000 characters.')
    return reason


def _authorization(actor_id=None):
    if not has_request_context() or not current_user.is_authenticated:
        abort(403)
    if actor_id is not None and int(current_user.id) != int(actor_id):
        abort(403)
    if not module_permissions(current_user, 'inventory').edit:
        abort(403)


def _action_identity(request_id, actor_id, receipt_id, action, payload):
    try:
        token = str(UUID(str(request_id or '')))
    except (ValueError, TypeError, AttributeError):
        raise _error('The action identity is missing or invalid. Reopen the stock action.') from None
    key = sha256(f'life:inventory:{actor_id}:{receipt_id}:{token}'.encode()).hexdigest()
    digest = sha256(json.dumps(dict(action=action, **payload), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return key, digest


def _existing(key, digest):
    row = db.session.scalar(select(StockActivity).where(StockActivity.action_key == key))
    if row is not None and (row.activity_metadata or {}).get('request_digest') != digest:
        raise _error('This action identity was already used for different values. Reopen the action for a new change.')
    return row


def _lock(receipt_id, position_id=None):
    from ..flow.common import serialize
    serialize()
    receipt = db.session.scalar(select(InventoryReceipt).where(InventoryReceipt.id == receipt_id)
        .with_for_update().execution_options(populate_existing=True))
    if receipt is None:
        raise _error('Inventory receipt was not found.')
    if receipt.stock_removed:
        raise _error('This receipt was already removed. Its original stock and removal history are preserved.')
    stmt = select(InventoryReceiptLocation).where(InventoryReceiptLocation.receipt_id == receipt_id)
    if position_id is not None:
        stmt = stmt.where(InventoryReceiptLocation.id == position_id)
    rows = list(db.session.scalars(stmt.order_by(InventoryReceiptLocation.id)
        .with_for_update().execution_options(populate_existing=True)))
    if not rows:
        raise _error('The selected stock position does not belong to this receipt or no longer exists.')
    return receipt, rows


def _batch(receipt):
    from ..flow.production_models import Batch
    batch = db.session.scalar(select(Batch).join(InventoryReceiptLocation,
        InventoryReceiptLocation.id == Batch.inventory_position_id)
        .where(InventoryReceiptLocation.receipt_id == receipt.id))
    if batch is None:
        if receipt.stock_issue_is_control or receipt.inventory_ref.startswith('FG-'):
            raise _error('The finished-product receipt identity needs authorized reconciliation before stock changes.')
        return None
    from ..flow.common import _team
    if batch.line_id not in _team():
        abort(403)
    from ..flow.production import visible_batches
    from ...independent.ownership import controlled_material_projection
    with controlled_material_projection():
        if not db.session.scalar(select(Batch.id).where(Batch.id == batch.id, visible_batches())):
            abort(403)
    if (receipt.inventory_ref != 'FG-' + str(batch.id) or receipt.item_id != batch.item_id or
        receipt.batch != batch.batch_number or receipt.received_qty != batch.produced_qty or
        receipt.mfg_date != batch.mfg_date or receipt.exp_date != batch.exp_date):
        raise _error('The finished-product receipt and production batch do not agree. Review the exact stock identity.')
    return batch


def _balances(receipt_id, position_ids=None):
    table = inventory_location_balance_subquery('stock_action_live', receipt_ids=[receipt_id], allocation_ids=position_ids)
    return {row.allocation_id: row._mapping for row in db.session.execute(select(table))}


def _commitments(position_ids):
    """One grouped query per existing commitment class; never per position."""
    from ..flow.material_models import RawLot, Reservation, Requirement
    from ..flow.production_order_models import ProductionBooking, ProductionOrder
    totals, references = {}, []
    pending = db.session.execute(select(RawLot.allocation_id, ProductionOrder.id, func.sum(ProductionBooking.qty))
        .join(ProductionBooking, ProductionBooking.lot_id == RawLot.id)
        .join(ProductionOrder, ProductionOrder.id == ProductionBooking.order_id)
        .where(RawLot.allocation_id.in_(position_ids), ProductionOrder.status == 'PENDING')
        .group_by(RawLot.allocation_id, ProductionOrder.id))
    for position, order, amount in pending:
        totals[position] = totals.get(position, ZERO) + Decimal(amount)
        if len(references) < 8:
            references.append(f'Pending Production #{order} ({exact(amount)})')
    hard = db.session.execute(select(RawLot.allocation_id, Requirement.work_id, func.sum(Reservation.qty))
        .join(Reservation, Reservation.lot_id == RawLot.id)
        .join(Requirement, Requirement.id == Reservation.requirement_id)
        .where(RawLot.allocation_id.in_(position_ids), Reservation.provisional.is_(False), Reservation.qty > 0)
        .group_by(RawLot.allocation_id, Requirement.work_id))
    for position, work, amount in hard:
        totals[position] = totals.get(position, ZERO) + Decimal(amount)
        if len(references) < 8:
            references.append(f'Committed work #{work} ({exact(amount)})')
    return totals, references


def _reconcile(receipt):
    from ..flow.material_models import RawLot
    has_raw = db.session.scalar(select(RawLot.id).join(InventoryReceiptLocation,
        InventoryReceiptLocation.id == RawLot.allocation_id)
        .where(InventoryReceiptLocation.receipt_id == receipt.id).limit(1))
    if has_raw:
        from ..flow import materials
        from ...independent.ownership import controlled_material_projection
        db.session.flush()
        with controlled_material_projection():
            materials.reconcile(material_ids={receipt.item_id})


def _write(receipt, *, action, reason, actor_id, before, after, key, digest, metadata, position=None, amount=None):
    from .services import record_stock_activity
    details = dict(inventory_receipt_id=str(receipt.id), inventory_ref=receipt.inventory_ref,
        item_id=str(receipt.item_id), batch=receipt.batch,
        mfg_date=receipt.mfg_date.isoformat() if receipt.mfg_date else None,
        exp_date=receipt.exp_date.isoformat() if receipt.exp_date else None,
        request_digest=digest, **metadata)
    activity = record_stock_activity(receipt=receipt, activity_type=action, reason=reason,
        actor_id=actor_id, old_quantity=before, new_quantity=after,
        metadata=details, quantity_out=amount,
        from_location_id=position.location_id if position else None)
    activity.action_key = key
    activity.balance_allocation_id = position.id if position else None
    receipt.updated_by, receipt.updated_at = actor_id, utcnow()
    db.session.flush()
    add_audit_event(module='inventory', action=action.lower(),
        summary=f'Inventory {receipt.inventory_ref} / Batch {receipt.batch}: {action.replace("_", " ").lower()}.',
        entity_type='stock_activity', entity_id=activity.id, reference=receipt.inventory_ref,
        metadata=dict(details, stock_activity_id=str(activity.id), stock_activity_ref=activity.activity_ref,
                      old_quantity=exact(before), new_quantity=exact(after)), actor_id=actor_id)
    if action in {'STOCK_ISSUE_FLAGGED', 'STOCK_ISSUE_RESOLVED'}:
        from ..notifications.services import emit_permission_event
        emit_permission_event(event_code=action, permission_key='inventory', capability='view',
            exclude_user_ids=(actor_id,), message=f'{receipt.inventory_ref} / Batch {receipt.batch}: ' +
            ('flagged; physical Qty is unchanged.' if action == 'STOCK_ISSUE_FLAGGED' else 'unflagged; normal eligibility rules apply.'),
            source_type='INVENTORY', source_id=receipt.id, target_action='INVENTORY_DETAIL',
            event_key=f'inventory-control:{activity.id}', reference=receipt.inventory_ref)
    _reconcile(receipt)
    return activity


@_precise
def set_flag(*, receipt_id, actor_id, reason, request_id, resolve=False):
    _authorization(actor_id)
    rid, reason = identity(receipt_id, 'Receipt ID'), _reason(reason)
    action = 'STOCK_ISSUE_RESOLVED' if resolve else 'STOCK_ISSUE_FLAGGED'
    key, digest = _action_identity(request_id, actor_id, rid, action, dict(reason=reason))
    from ..flow.common import serialize
    serialize()
    existing = _existing(key, digest)
    if existing:
        receipt = db.session.get(InventoryReceipt, rid)
        _batch(receipt)
        return receipt
    receipt, positions = _lock(rid)
    batch = _batch(receipt)
    if resolve != flagged(receipt):
        raise _error('This stock is already unflagged.' if resolve else 'This exact receipt is already flagged.')
    balances = _balances(rid)
    on_hand = sum((Decimal(row['remaining_qty']) for row in balances.values()), ZERO)
    if on_hand <= 0:
        raise _error('There is no current physical Qty to flag or unflag.')
    if not resolve:
        hard, refs = _commitments([p.id for p in positions])
        generic = sum((Decimal(row['allocated_qty'] or 0) + Decimal(row['warehouse_held_qty'] or 0)
                       for row in balances.values()), ZERO)
        ready = ZERO
        if batch:
            from ..flow.production_models import BatchAllocation
            rows = db.session.execute(select(BatchAllocation.work_id, BatchAllocation.ready_qty)
                .where(BatchAllocation.batch_id == batch.id, BatchAllocation.ready_qty > 0))
            for work_id, qty in rows:
                ready += Decimal(qty)
                if len(refs) < 8:
                    refs.append(f'Ready to Dispatch work #{work_id} ({qty})')
        committed = sum(hard.values(), ZERO) + generic + ready
        if committed > 0:
            detail = '; '.join(refs) or 'existing Operations allocation / warehouse holding'
            raise _error(f'Cannot flag: {exact(committed)} is committed to {detail}. Use the authorized cancellation or replan before flagging; no commitments were changed.')
    before_status, before_reason = receipt.stock_issue_status, receipt.stock_issue_reason
    receipt.stock_issue_status = STOCK_ISSUE_ACTIVE if batch or not resolve else STOCK_ISSUE_RESOLVED
    receipt.stock_issue_is_control = bool(batch and resolve)
    receipt.stock_issue_reason = CONTROL_REASON if batch and resolve else before_reason if resolve else reason
    _write(receipt, action=action, reason=reason, actor_id=actor_id, before=on_hand, after=on_hand,
        key=key, digest=digest, metadata=dict(scope='all_positions_of_exact_receipt',
            previous_stock_issue_status=before_status, previous_issue_reason=before_reason,
            new_stock_issue_status=receipt.stock_issue_status,
            affected_location_allocation_ids=[str(p.id) for p in positions]))
    return receipt


@_precise
def remove_position(*, receipt_id, position_id, actor_id, amount, reason, request_id):
    _authorization(actor_id)
    rid, pid, amount, reason = identity(receipt_id, 'Receipt ID'), identity(position_id, 'Position ID'), quantity(amount), _reason(reason)
    key, digest = _action_identity(request_id, actor_id, rid, 'REMOVED',
        dict(position_id=str(pid), quantity=exact(amount), reason=reason))
    from ..flow.common import serialize
    serialize()
    existing = _existing(key, digest)
    if existing:
        _batch(db.session.get(InventoryReceipt, rid))
        return existing
    receipt, positions = _lock(rid, pid)
    position = positions[0]
    batch = _batch(receipt)
    from ..flow.material_models import RawLot
    lot = db.session.scalar(select(RawLot).where(RawLot.allocation_id == pid))
    if lot and (lot.owner != 'FACTORY' or lot.customer_id is not None):
        raise _error('This position has third-party ownership. An authorized ownership/disposal review is required; no quantity was changed.')
    if batch and amount != amount.to_integral_value():
        raise _error('Finished-product removal Qty must be a whole number of pieces.')
    live = _balances(rid, [pid])[pid]
    on_hand = Decimal(live['remaining_qty'])
    hard, refs = _commitments([pid])
    committed = hard.get(pid, ZERO) + Decimal(live['allocated_qty'] or 0) + Decimal(live['warehouse_held_qty'] or 0)
    available = max(ZERO, on_hand - committed)
    if batch:
        from ..flow.production_models import BatchAllocation
        if batch.managed_quarantine and pid == batch.inventory_position_id:
            from ..flow.common import can
            if not can('release', edit=True, line_id=batch.line_id):
                abort(403)
            # Only an actual recorded rejection may be disposed from Quarantine.
            available = min(available, max(ZERO, Decimal(batch.rejected_qty) - Decimal(live['removed_qty'])))
        else:
            ready = Decimal(db.session.scalar(select(func.coalesce(func.sum(BatchAllocation.ready_qty), 0))
                .where(BatchAllocation.batch_id == batch.id)) or 0)
            pool = _balances(rid)
            from ..locations.selection import storage_eligible
            physical_ids = {p.id for p in db.session.scalars(select(InventoryReceiptLocation)
                .where(InventoryReceiptLocation.receipt_id == rid)
                .options(joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse)))
                if p.location and p.location.is_active and p.location.warehouse and p.location.warehouse.is_active
                and p.location.warehouse.warehouse_code != 'SL-QUARANTINE'
                and (p.location.location_kind == 'PHYSICAL' or storage_eligible(p.location))}
            if pid not in physical_ids:
                raise _error('Allocate released finished stock to an authorized physical warehouse position before removal. Rejected Quarantine stock uses its exact source position.')
            physical = sum((Decimal(v['remaining_qty']) for p, v in pool.items() if p in physical_ids), ZERO)
            available = min(available, max(ZERO, physical - ready))
            if not batch.managed_quarantine:
                # Historical single-position batches also contain unreleased
                # material; ordinary removal may use only their released pool.
                available = min(available, max(ZERO, Decimal(batch.released_qty - batch.dispatched_qty) - Decimal(live['removed_qty']) - ready))
    if amount > available:
        details = (' Affected: ' + '; '.join(refs) + '.') if refs else ''
        raise _error(f'Removal Qty exceeds the live uncommitted removable balance ({exact(available)}).{details} Refresh the selected position or safely reconcile its commitments; no stock was changed.')
    return _write(receipt, action='REMOVED', reason=reason, actor_id=actor_id, before=on_hand,
        after=on_hand-amount, key=key, digest=digest, position=position, amount=amount,
        metadata=dict(scope='exact_position', position_id=str(pid), location_id=str(position.location_id),
            location=location_display_name(position.location), quantity_removed=exact(amount),
            original_position_quantity=exact(position.quantity), password_verified=True,
            allocations=[dict(allocation_id=str(pid), location_id=str(position.location_id),
                location=location_display_name(position.location), quantity=exact(amount))]))


@_precise
def action_context(receipt_id, *, position_id=None, page=1, per_page=10):
    """Fresh bounded action picker; read data never authorizes the later write."""
    _authorization()
    rid = identity(receipt_id, 'Receipt ID')
    receipt = db.session.get(InventoryReceipt, rid)
    if receipt is None:
        abort(404)
    batch = _batch(receipt)
    page, per_page = max(1, int(page)), min(100, max(1, int(per_page)))
    stmt = select(InventoryReceiptLocation).where(InventoryReceiptLocation.receipt_id == rid)
    if position_id:
        stmt = stmt.where(InventoryReceiptLocation.id == identity(position_id, 'Position ID'))
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = list(db.session.scalars(stmt.options(joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))
        .order_by(InventoryReceiptLocation.id).offset((page-1)*per_page).limit(per_page)))
    balances = _balances(rid, [r.id for r in rows]) if rows else {}
    return dict(ok=True, receipt_id=str(rid), item_id=str(receipt.item_id), inventory_ref=receipt.inventory_ref,
        item_code=receipt.item.item_code, batch=receipt.batch,
        mfg_date=str(receipt.mfg_date or ''), exp_date=str(receipt.exp_date or ''), unit=receipt.item.uom_display,
        flagged=flagged(receipt), flag_reason=receipt.stock_issue_reason if flagged(receipt) else '',
        flag_scope='All positions of this exact receipt only',
        stock_removed=bool(receipt.stock_removed), page=page, per_page=per_page, total=total,
        rows=[dict(position_id=str(row.id), receipt_id=str(rid), location=location_display_name(row.location),
                   qty=exact(balances[row.id]['remaining_qty']),
                   scope='Rejected Quarantine quantity only' if batch and batch.managed_quarantine and row.id == batch.inventory_position_id else 'Exact position')
              for row in rows])
