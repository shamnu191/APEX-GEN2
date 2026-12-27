"""Approve exact inventory positions using the canonical live ledger.

Only the HTTP transaction owner commits. Neither the request nor the proposal
lines are themselves stock. Immutable movement rows carry the reviewed values.
"""
from decimal import Decimal, localcontext
from hashlib import sha256
from hmac import compare_digest
import json
import os
import re
from uuid import UUID

from flask import abort
from sqlalchemy import case, and_, exists, false, func, or_, select
from sqlalchemy.orm import attributes, contains_eager, lazyload, selectinload

from apex_runtime.submodule_access import submodule_permissions
from ...extensions import db
from ...core.audit import add_audit_event
from ...core.references import next_serial_reference
from ...core.timezone import business_today, utcnow
from ...core.workspaces import access_state
from ..factory.routing import _membership_scope
from ..items.models import Item
from ..inventory.models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position
from ..inventory.models import StockActivity, InventoryStockRemoval, STOCK_ISSUE_ACTIVE
from ..inventory.balances import _ledger_location_balance_subquery
from ..inventory.services import record_stock_activity
from ..locations.models import Location
from ..locations.selection import approved_aisle_clause
from ..warehouses.models import Warehouse
from .models import Adjustment, AdjustmentLine, LIFE, WORKSPACE

ENABLED = os.getenv('APEX_ROLLOUT_STAGE', '').strip().lower() != 'bridge'
MAX_ID = 9223372036854775807
MAX_QTY = Decimal('99999999999999999999.999999999' if LIFE else str(MAX_ID))
LABELS = {'PENDING': 'Pending Approval', 'APPROVED': 'Approved', 'REJECTED': 'Rejected'}


class Invalid(ValueError):
    """A validation message safe to show to the current operator."""


def identifier(value):
    value = str(value)
    if not re.fullmatch('[1-9][0-9]{0,18}', value) or int(value) > MAX_ID:
        raise Invalid('Select a valid record.')
    return int(value)


def quantity(value):
    text = str(value or '').strip()
    if not re.fullmatch(r'[0-9]{1,20}(?:\.[0-9]{1,9})?', text) or not 0 < Decimal(text) <= MAX_QTY:
        raise Invalid('Enter a positive quantity within the supported precision.')
    return Decimal(text)


def number(value):
    text = format(value, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def fingerprint(*values):
    return sha256(json.dumps(values, sort_keys=True, default=str, separators=(',', ':')).encode()).hexdigest()


def grants(user):
    if not ENABLED:
        abort(404)
    return submodule_permissions(user, WORKSPACE, 'stock_adjustment.index')


def reviewer(user):
    return bool(ENABLED and grants(user)['edit'] and access_state(user).get('admin'))


def item_scope(user):
    # Preserve explicit supplier memberships, including the last revoked row.
    return _membership_scope(user.id, Item.supplier_id)


def scoped_request(user):
    return and_(Adjustment.workspace == WORKSPACE, Adjustment.item_id.in_(
        select(Item.id).where(item_scope(user)).correlate(None)))


def review_scope(user):
    return scoped_request(user) if reviewer(user) else false()


def request_scope(user):
    if not grants(user)['view']:
        return false()
    if access_state(user).get('admin'):
        return scoped_request(user)
    return and_(scoped_request(user), Adjustment.requested_by == user.id)


def position_scope():
    # System holdings, unallocated, protected Quarantine and non-storage
    # aisles are never writable positions, including through edited POSTs.
    wh = Warehouse.is_active
    if LIFE:
        from ..warehouses.destinations import destination_warehouse_clause
        wh = destination_warehouse_clause()
    return and_(wh, Location.is_active, or_(Location.location_kind == 'PHYSICAL', approved_aisle_clause()))


def receipt_scope():
    where = [Receipt.stock_issue_status != STOCK_ISSUE_ACTIVE,
             or_(Receipt.exp_date.is_(None), Receipt.exp_date >= business_today()),
             ~exists(select(InventoryStockRemoval.id).where(
                 InventoryStockRemoval.inventory_receipt_id == Receipt.id).correlate(Receipt))]
    if LIFE:
        from ..inventory.sfda import SFDA_ELIGIBLE
        from ..flow.production_models import Batch
        # Manufactured quantities are controlled by QA release, allocation and
        # dispatch. A quantity correction may never create a production release.
        where.extend([Receipt.sfda_status.in_(SFDA_ELIGIBLE), ~Receipt.stock_issue_is_control,
            ~Receipt.inventory_ref.startswith('FG-'),
            ~exists(select(Batch.id).join(Position, Position.id == Batch.inventory_position_id)
                .where(Position.receipt_id == Receipt.id).correlate(Receipt))])
    else:
        from ..inventory.sfda import SFDA_CLEARED
        where.extend([Receipt.sfda_status == SFDA_CLEARED, Receipt.inventory_reset_run_id.is_(None)])
    return and_(*where)


def candidate_positions():
    query = (select(Position.id).join(Location, Location.id == Position.location_id)
             .join(Warehouse, Warehouse.id == Location.warehouse_id)
             .where(Position.receipt_id == Receipt.id, position_scope()).correlate(Receipt))
    if LIFE:
        from ..flow.material_models import RawLot
        from ..flow.material_inventory import eligible_clause
        from ..flow.master_models import FactoryItem
        raw = exists(select(FactoryItem.item_id).where(FactoryItem.kind == 'RAW',
            FactoryItem.item_id == Receipt.item_id).correlate(Receipt))
        query = query.outerjoin(RawLot, RawLot.allocation_id == Position.id).where(
            or_(and_(~raw, RawLot.id.is_(None)), eligible_clause()))
    return query


def picker_scope(user):
    """Read-only companion scope. Never used by submission or approval."""
    from ...independent.models import LifeCustomerOrder
    from ..flow.production import visible_batches
    from ..flow.production_models import Batch, BatchAllocation
    # Retain the independent procurement boundary while consulting signed
    # customer work for multi-order production batches.
    native = or_(Receipt.purchase_order_id.is_(None), Receipt.purchase_order_id.not_in(
        select(LifeCustomerOrder.purchase_order_id).correlate(None)))
    sent = select(func.coalesce(func.sum(BatchAllocation.dispatched_qty), 0)).where(
        BatchAllocation.batch_id == Batch.id).correlate(Batch).scalar_subquery()
    authorized = (select(Batch.id).join(Position, Position.id == Batch.inventory_position_id)
        .where(Position.receipt_id == Receipt.id, Batch.item_id == Receipt.item_id,
               Batch.status == 'COMPLETED', Batch.released_qty > sent,
               Receipt.inventory_ref == func.concat('FG-', Batch.id),
               Batch.batch_number == Receipt.batch, Batch.produced_qty == Receipt.received_qty,
               Batch.exp_date == Receipt.exp_date, Batch.mfg_date == Receipt.mfg_date,
               visible_batches('shipping', uid=user.id)).correlate(Receipt))
    controlled = and_(Receipt.stock_issue_is_control, Receipt.stock_issue_status == STOCK_ISSUE_ACTIVE,
        Receipt.inventory_ref.startswith('FG-'), ~Receipt.stock_removal.has(), authorized.exists())
    return and_(native, or_(receipt_scope(), controlled))


def active_receipts(user):
    return and_(picker_scope(user), exists(candidate_positions()))


def active_item(user):
    scope = and_(item_scope(user), Item.is_active)
    if LIFE:
        from ..items.models import MeasurementUnit
        scope = and_(scope, ~Item.uom_correction_required, Item.uom_id.in_(
            select(MeasurementUnit.id).where(MeasurementUnit.is_active)))
    return scope


def live_unit(receipt, item):
    if LIFE:
        return item.uom.code
    return receipt.stock_uom or item.stock_uom or 'H87'


def unit_display(receipt, item):
    if LIFE:
        return item.uom_display
    from apex_runtime.stock_units import label
    return label(live_unit(receipt, item)) or live_unit(receipt, item)


def lock_receipt(receipt_id):
    # Ordered locks agree with relocation and all physical booking consumers.
    db.session.scalar(select(Receipt.id).where(Receipt.id == receipt_id).with_for_update(of=Receipt))
    ids = list(db.session.scalars(select(Position.id).where(Position.receipt_id == receipt_id)
        .order_by(Position.id).with_for_update(of=Position)))
    for model, relation in ((Location, Position.location_id), (Warehouse, Location.warehouse_id)):
        links = select(relation).select_from(Position).join(Location, Location.id == Position.location_id)
        db.session.execute(select(model.id).where(model.id.in_(links.where(Position.id.in_(ids))))
            .order_by(model.id).with_for_update(read=True, of=model)).all()
    if LIFE:
        from ..flow.material_models import RawLot
        db.session.execute(select(RawLot.id).where(RawLot.allocation_id.in_(ids))
            .order_by(RawLot.id).with_for_update(read=True, of=RawLot)).all()


class Positions(dict):
    """Only usable ledger positions iterate in entry. Keep excluded reasons for review."""
    def __init__(self):
        super().__init__()
        self.excluded = {}


def stock(user, receipt_id, *, lock=False, picker=False):
    """Return live, authorized positions, including confirmed zero balances, on one exact receipt."""
    if lock:
        lock_receipt(receipt_id)
    return stock_set(user, [receipt_id], lock=lock, picker=picker).get(receipt_id, (None, None, {}))


def stock_set(user, receipt_ids, *, lock=False, picker=False):
    """Exact same eligibility and snapshot math for a page or a locked request."""
    if not receipt_ids:
        return {}
    query = (select(Receipt, Item).join(Item, Item.id == Receipt.item_id)
        .options(lazyload('*')).where(Receipt.id.in_(receipt_ids), active_item(user),
            picker_scope(user) if picker and not lock else receipt_scope())
        .execution_options(populate_existing=True))
    if lock:
        query = query.with_for_update(read=True, of=Item)
    if LIFE:
        query = query.options(selectinload(Item.uom))
    found = {r.id: (r, i, Positions()) for r, i in db.session.execute(query)}
    if not found:
        return {}
    allowed = (select(Position, Location, Warehouse)
        .join(Location, Location.id == Position.location_id)
        .join(Warehouse, Warehouse.id == Location.warehouse_id)
        .join(Receipt, Receipt.id == Position.receipt_id)
        .options(lazyload('*'), contains_eager(Location.warehouse)).where(Position.receipt_id.in_(found.keys()), Position.id.in_(candidate_positions()))
        .order_by(Warehouse.warehouse_code, Location.id, Position.id)
        .execution_options(populate_existing=True))
    places = db.session.execute(allowed).all()
    ids = [p.id for p, _, _ in places]
    if not ids:
        return found
    ledger = _ledger_location_balance_subquery('adjustment_live', allocation_ids=ids)
    balances = {b.allocation_id: b for b in db.session.execute(select(ledger))}
    hard = {}
    raw = set()
    if LIFE:
        from ..inventory.stock_actions import _commitments
        from ..flow.material_models import RawLot
        raw = set(db.session.scalars(select(RawLot.allocation_id).where(RawLot.allocation_id.in_(ids))))
        if raw:
            hard, _ = _commitments(ids)
    # Another approved location on this same receipt must not invalidate an
    # unrelated reviewed line. Other activities can span more than one position.
    affected = case((StockActivity.activity_type == 'STOCK_ADJUSTMENT',
                     StockActivity.activity_metadata['adjustment_position_id'].astext))
    revisions = {(rid, pid): last for rid, pid, last in db.session.execute(
        select(StockActivity.inventory_receipt_id, affected, func.max(StockActivity.id))
        .where(StockActivity.inventory_receipt_id.in_(found.keys()))
        .group_by(StockActivity.inventory_receipt_id, affected))}

    with localcontext() as ctx:
        ctx.prec = 64
        for pos, loc, wh in places:
            receipt, item, rows = found[pos.receipt_id]
            revision = max(revisions.get((receipt.id, None), 0),
                           revisions.get((receipt.id, str(pos.id)), 0)) or None
            b = balances.get(pos.id)
            if b is None or b.raw_remaining_qty is None or b.received_location_qty is None:
                rows.excluded[pos.id] = 'No authoritative location balance was found.'
                continue
            if ((b.receipt_id, b.location_id, loc.warehouse_id) != (receipt.id, loc.id, wh.id)
                    or b.received_location_qty != pos.quantity):
                rows.excluded[pos.id] = 'The ledger no longer matches this receipt and location.'
                continue
            before = Decimal(b.raw_remaining_qty)
            if not before.is_finite() or before < 0:
                rows.excluded[pos.id] = 'The ledger balance is negative or invalid. Reconcile this position.'
                continue
            if before == 0 and LIFE and receipt.stock_issue_is_control:
                continue  # read-only manufacturing projection

            available = max(Decimal(0), before - Decimal(b.allocated_qty or 0)
                - Decimal(b.warehouse_held_qty or 0) - hard.get(pos.id, 0))
            if pos.id not in raw:
                available = max(Decimal(0), min(available, Decimal(b.available_qty or 0)))
            precision = 9 if pos.id in raw and live_unit(receipt, item) != 'H87' else 0
            snapshot = fingerprint(WORKSPACE, receipt.id, receipt.inventory_ref, item.id, item.supplier_id,
                receipt.batch, receipt.exp_date, receipt.mfg_date, receipt.sfda_status,
                receipt.stock_issue_status, live_unit(receipt, item), revision, pos.id, wh.id, loc.id,
                number(before), number(available), precision)
            rows[pos.id] = dict(position_id=pos.id, warehouse=wh, location=loc,
                before=before, available=available, snapshot=snapshot, precision=precision)
    return found


def end_balance(row, direction, amount):
    if not row or amount <= 0 or amount > MAX_QTY or direction not in ('INCREASE', 'DECREASE'):
        raise Invalid('This stock position is no longer eligible. Review current stock.')
    with localcontext() as ctx:
        ctx.prec = 64
        if amount.quantize(Decimal(1).scaleb(-row['precision'])) != amount:
            raise Invalid('The quantity exceeds this unit’s precision.')
        if direction == 'DECREASE' and amount > row['available']:
            raise Invalid(f'Cannot decrease by {number(amount)}. Available to reduce is {number(row["available"])}.')
        result = row['before'] + (amount if direction == 'INCREASE' else -amount)
        if not 0 <= result <= MAX_QTY:
            raise Invalid('The resulting stock quantity is outside the supported range.')
        return result


def serialize():
    if LIFE:
        from ..flow.common import serialize as serialize_factory
        serialize_factory()


def audit(user, proposal, action):
    from apex_runtime.notification_changes import adjustment_changed
    adjustment_changed(db.session(), proposal)
    add_audit_event(module='stock_adjustment', action=action,
        summary=f'{proposal.reference} · {LABELS[proposal.status]} · Batch {proposal.batch}',
        entity_type='stock_adjustment', entity_id=proposal.id, reference=proposal.reference,
        metadata=dict(workspace=WORKSPACE, receipt_id=str(proposal.receipt_id), remarks=proposal.remarks,
            requested_by=str(proposal.requested_by), lines=[
                dict(position_id=str(line.position_id), before=number(line.before_qty), direction=line.direction,
                     change=number(line.change_qty), proposed=number(line.after_qty),
                     activity_id=str(line.stock_activity_id) if line.stock_activity_id else None)
                for line in proposal.lines]), actor_id=user.id)


def submit(user, receipt_id, token, changes, remarks=None):
    if not grants(user)['edit']:
        abort(403)
    if not isinstance(remarks, str) or not remarks.strip() or len(remarks)>2000 or '\x00' in remarks:
        raise Invalid('Enter Remarks, up to 2,000 characters.')
    remarks = remarks.strip()
    receipt_id = identifier(receipt_id)
    try:
        token = str(UUID(str(token)))
    except ValueError:
        raise Invalid('Reopen Stock Adjustment to submit this request.') from None
    if not isinstance(changes, list) or not changes:
        raise Invalid('Enter at least one quantity to change.')
    prepared = {}
    for change in changes:
        if not isinstance(change, dict):
            raise Invalid('Invalid location change.')
        pid = identifier(change.get('position'))
        if pid in prepared:
            raise Invalid('A stock position may appear only once.')
        prepared[pid] = (str(change.get('direction')), quantity(change.get('quantity')), str(change.get('snapshot')))
    digest = fingerprint(receipt_id, prepared, remarks)
    serialize()
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('adj:' + token, 0))))
    previous = db.session.scalar(select(Adjustment).where(
        Adjustment.requested_by == user.id, Adjustment.request_token == token, request_scope(user)))
    if previous:
        if previous.digest != digest:
            raise Invalid('This request was already submitted with different changes.')
        return previous
    receipt, item, rows = stock(user, receipt_id, lock=True)
    if not rows:
        raise Invalid('No eligible positions remain on this receipt.')
    proposal = Adjustment(receipt_id=receipt.id, item_id=item.id, batch=receipt.batch,
        uom=live_unit(receipt, item), requested_by=user.id, request_token=token, remarks=remarks,
        digest=digest, status='PENDING', workspace=WORKSPACE)
    for pid, (direction, amount, snapshot) in sorted(prepared.items()):
        row = rows.get(pid)
        if not row or snapshot != row['snapshot']:
            raise Invalid('Stock has changed. Review the current locations before submitting.')
        try:
            after = end_balance(row, direction, amount)
        except Invalid as exc:
            raise Invalid(f"{row['location'].display_name} · position #{pid} · {exc}") from None
        proposal.lines.append(AdjustmentLine(position_id=pid, warehouse_id=row['warehouse'].id,
            location_id=row['location'].id, before_qty=row['before'], available_qty=row['available'],
            direction=direction, change_qty=amount, after_qty=after, snapshot=snapshot))
    proposal.reference = next_serial_reference('SA', pad=7)
    db.session.add(proposal)
    db.session.flush()
    audit(user, proposal, 'submitted')
    return proposal


def review_token(user, identity, digest, snapshots):
    return fingerprint(WORKSPACE, user.id, identity, digest, snapshots)


def blocked_lines(user, requests, live):
    """Explain unavailable links for an authorized review page without granting access."""
    missing = [line.id for proposal in requests for line in proposal.lines
               if line.position_id not in live.get(proposal.receipt_id, (None, None, {}))[2]]
    if not missing:
        return {}
    removed = exists(select(InventoryStockRemoval.id).where(
        InventoryStockRemoval.inventory_receipt_id == Receipt.id).correlate(Receipt))
    reason = case(
        (Receipt.item_id != Adjustment.item_id, 'The original receipt no longer belongs to this item.'),
        (removed, 'The original receipt has been retired.'),
        (~Item.is_active, 'The item is inactive.'),
        (Receipt.exp_date < business_today(), 'The original batch is expired.'),
        (Receipt.stock_issue_status == STOCK_ISSUE_ACTIVE, 'An active stock issue or manufacturing hold blocks this receipt.'),
        (Receipt.sfda_status == 'PENDING', 'The receipt is awaiting clearance.'),
        (Position.receipt_id != Receipt.id, 'The position belongs to a different receipt.'),
        (Position.location_id != AdjustmentLine.location_id, 'The position has moved from its original location.'),
        (Location.warehouse_id != AdjustmentLine.warehouse_id, 'The location no longer belongs to this warehouse.'),
        (~Warehouse.is_active, 'The original warehouse is inactive.'),
        (~Location.is_active, 'The original location is inactive.'),
        (~position_scope(), 'This warehouse or location is protected from adjustment.'),
        (~active_item(user), 'The stock unit or item is no longer eligible.'),
        (~receipt_scope(), 'The original receipt is protected from adjustment.'),
        else_='This position is outside the permitted stock or production scope.')
    statement = (select(AdjustmentLine.id, reason).select_from(AdjustmentLine)
        .join(Adjustment, Adjustment.id == AdjustmentLine.adjustment_id)
        .join(Receipt, Receipt.id == Adjustment.receipt_id)
        .join(Item, Item.id == Adjustment.item_id)
        .join(Position, Position.id == AdjustmentLine.position_id)
        .join(Location, Location.id == AdjustmentLine.location_id)
        .join(Warehouse, Warehouse.id == AdjustmentLine.warehouse_id)
        .where(AdjustmentLine.id.in_(missing), review_scope(user)))
    return dict(db.session.execute(statement).all())


def review(user, proposal, *, lock=False, live=None, blocked=None):
    receipt, item, rows = live if live is not None else stock(user, proposal.receipt_id, lock=lock)
    if blocked is None:
        blocked = blocked_lines(user, [proposal], {proposal.receipt_id: (receipt, item, rows)})
    changes = {}
    changed = False
    problems = set()
    label_ok = bool(receipt and item and proposal.uom == live_unit(receipt, item))
    matching = (proposal.workspace == WORKSPACE and receipt and item
        and receipt.id == proposal.receipt_id and receipt.item_id == proposal.item_id == item.id
        and proposal.batch == receipt.batch and label_ok)
    if not proposal.lines:
        problems.add('This request has no adjustment lines.')
    proof = []
    for line in proposal.lines:
        row = rows.get(line.position_id)
        where = f'Line #{line.id} · warehouse #{line.warehouse_id}, location #{line.location_id} · position #{line.position_id}'
        if not matching:
            reason = ('The original receipt or item is retired, restricted or no longer eligible for adjustment.'
                      if not receipt or not item else 'The receipt, batch, item or unit no longer matches the request.')
            problems.add(f"{where} · {blocked.get(line.id, reason)}")
            continue
        if not row:
            reason = getattr(rows, 'excluded', {}).get(line.position_id) or blocked.get(
                line.id, 'The original position or its location link is missing.')
            problems.add(f'{where} · {reason}')
            continue
        if (line.adjustment_id != proposal.id or line.stock_activity_id is not None
                or line.position_id in changes
                or (row['location'].id, row['warehouse'].id) != (line.location_id, line.warehouse_id)):
            problems.add(f'{where} · The original location or movement link is no longer valid.')
            continue
        row = dict(row)
        changes[line.position_id] = row
        changed |= line.snapshot != row['snapshot']
        try:
            row['after'] = end_balance(row, line.direction, Decimal(line.change_qty))
        except Invalid as exc:
            problems.add(f"Line #{line.id} · {row['location'].display_name} · position #{line.position_id} · {exc}")
            continue
        proof.append((line.id, line.position_id, line.direction, number(line.change_qty),
                      row['snapshot'], number(row['after'])))
    token = review_token(user, proposal.id, proposal.digest, proof) if not problems else ''
    return dict(receipt=receipt, rows=changes, changed=changed, problems=sorted(problems), token=token)


def decide(user, adjustment_id, decision, token, *, bulk=False):
    if not reviewer(user):
        abort(403)
    if decision not in ('APPROVED', 'REJECTED'):
        raise Invalid('Choose Approve or Reject.')
    serialize()
    proposal = db.session.scalar(select(Adjustment).where(
        Adjustment.id == identifier(adjustment_id), review_scope(user))
        .with_for_update(of=Adjustment)
        .execution_options(populate_existing=True))
    if not proposal:
        abort(404)
    if bulk and proposal.status != 'PENDING':
        raise Invalid('Already processed · ' + LABELS.get(proposal.status, proposal.status))
    if proposal.status == decision:
        return proposal
    if proposal.status != 'PENDING':
        raise Invalid('Another reviewer already decided this request.')
    if decision == 'APPROVED':
        locked_lines = list(db.session.scalars(select(AdjustmentLine)
            .where(AdjustmentLine.adjustment_id == proposal.id)
            .order_by(AdjustmentLine.position_id).with_for_update(of=AdjustmentLine)
            .execution_options(populate_existing=True)))
        attributes.set_committed_value(proposal, 'lines', locked_lines)
        current = review(user, proposal, lock=True)
        if current['problems']:
            raise Invalid(' '.join(current['problems']))
        if not current['token'] or not compare_digest(current['token'].encode(), str(token).encode()):
            raise Invalid('Stock or eligibility changed since review. Confirm the updated figures before approving.')
        if not reviewer(user):
            abort(403)
        receipt = current['receipt']
        for line in proposal.lines:
            row = current['rows'][line.position_id]
            increase = line.direction == 'INCREASE'
            activity = record_stock_activity(receipt=receipt, activity_type='STOCK_ADJUSTMENT',
                reason=f'{proposal.reference} · approved {line.direction.lower()}',
                actor_id=user.id, old_quantity=row['before'], new_quantity=row['after'],
                quantity_in=line.change_qty if increase else None, quantity_out=None if increase else line.change_qty,
                from_location_id=None if increase else line.location_id, to_location_id=line.location_id if increase else None,
                metadata=dict(adjustment_position_id=str(line.position_id), adjustment_id=str(proposal.id),
                    adjustment_line_id=str(line.id), adjustment_ref=proposal.reference, direction=line.direction,
                    requested_by=str(proposal.requested_by), requested_at=proposal.created_at.isoformat(),
                    approved_by=str(user.id), remarks=proposal.remarks, inventory_ref=receipt.inventory_ref, batch=receipt.batch, uom=proposal.uom,
                    before=number(row['before']), after=number(row['after']), available=number(row['available']),
                    reviewed_snapshot=row['snapshot'], warehouse_id=str(line.warehouse_id), location_id=str(line.location_id)))
            activity.source_reference = proposal.reference
            if not LIFE:
                activity.stock_uom = proposal.uom
            db.session.flush()
            line.stock_activity_id = activity.id
        db.session.flush()
        # Confirm the combined transaction through the same live ledger. A
        # mismatched position, trigger or amount cancels every movement.
        ledger = _ledger_location_balance_subquery('adjustment_check', allocation_ids=list(current['rows']))
        actual = dict(db.session.execute(select(ledger.c.allocation_id, ledger.c.raw_remaining_qty)).all())
        if actual != {pid: row['after'] for pid, row in current['rows'].items()}:
            failed = [f"position #{pid} · {row['location'].display_name}" for pid, row in current['rows'].items()
                      if actual.get(pid) != row['after']]
            raise Invalid('Ledger verification failed. Nothing was posted. ' + ', '.join(failed))
        if LIFE:
            from ..inventory.stock_actions import _reconcile
            _reconcile(receipt)
    proposal.status = decision
    proposal.decided_by = user.id
    proposal.decided_at = utcnow()
    db.session.flush()
    audit(user, proposal, decision.lower())
    return proposal
