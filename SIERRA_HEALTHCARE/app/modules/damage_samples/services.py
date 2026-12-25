"""Reviewed decreases from authoritative Healthcare positions, in one transaction."""
from decimal import Decimal
from hmac import compare_digest
from uuid import UUID

from flask import abort
from sqlalchemy import and_, false, func, or_, select, text
from sqlalchemy.orm import lazyload, selectinload

from apex_runtime.submodule_access import activity_user_condition, submodule_permissions
from apex_runtime.notification_changes import touch_sources
from ...core.audit import add_audit_event
from ...core.models import User
from ...core.references import next_serial_reference
from ...core.timezone import utcnow
from ...extensions import db
from ..factory.routing import _membership_scope
from ..inventory.balances import _ledger_location_balance_subquery
from ..inventory.models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position, StockActivity
from ..inventory.services import record_stock_activity
from ..items.models import Item
from ..locations.models import Location
from ..warehouses.models import Warehouse
from ..stock_adjustment import services as stock
from ..stock_adjustment.services import Invalid, identifier, fingerprint
from .models import DamageSample as Record, DamageSampleLine as Line

LABELS = {'PENDING': 'Pending Approval', 'APPROVED': 'Approved', 'REJECTED': 'Rejected', 'POSTED': 'Posted'}


def description(record):
    label = f'{record.reference} · {record.kind.title()}'
    return label + (f' · Destruction form {record.serial_number}' if record.serial_number else '')


def grants(user):
    if not stock.ENABLED:
        abort(404)
    return submodule_permissions(user, 'healthcare', 'damage_samples.index')


def scope(user):
    if not grants(user)['view']:
        return false()
    condition = Record.item_id.in_(select(Item.id).where(stock.item_scope(user)).correlate(None))
    if not user.is_admin:
        condition = and_(condition, or_(Record.requested_by == user.id, Record.approver_id == user.id))
    return condition


def review_scope(user):
    if not grants(user)['edit']:
        return false()
    return and_(scope(user), Record.approver_id == user.id, Record.kind == 'SAMPLES',
                Record.requested_by != user.id)


def editors(item):
    return select(User.id, User.username).where(
        User.is_active, User.access_status == 'ACTIVE', ~User.must_change_password,
        or_(User.is_admin, activity_user_condition('healthcare', 'damage_samples', 'edit')),
        _membership_scope(User.id, item.supplier_id))


def authorized(user, item, *, lock=False):
    statement = editors(item).where(User.id == user.id)
    if lock:
        statement = statement.with_for_update(read=True, of=User)
    if not grants(user)['edit'] or not db.session.scalar(statement):
        abort(403)


def item_for(user, item_id):
    item = db.session.scalar(select(Item).where(Item.id == identifier(item_id),
        stock.active_item(user)).options(lazyload('*')).execution_options(populate_existing=True))
    if item is None:
        raise Invalid('Select an eligible item.')
    return item


def positions(user, item_id, receipt_ids=None, *, lock=False):
    """Read a bounded item or receipt ledger, ordered by expiry then physical identity.

    At posting acquire the adjustment workflow's receipt, position, location
    and warehouse locks in receipt ID order before rereading live balances.
    """
    if lock:
        if not receipt_ids:
            raise Invalid('Select a batch to review.')
        for rid in sorted(set(receipt_ids)):
            stock.lock_receipt(rid)
    ledger = _ledger_location_balance_subquery('issue_live', receipt_ids=receipt_ids,
                                                item_ids=[item_id])
    revision = (select(func.max(StockActivity.id)).where(StockActivity.inventory_receipt_id == Receipt.id)
                .correlate(Receipt).scalar_subquery())
    query = (select(Receipt, Item, Position, Location, Warehouse, ledger.c.raw_remaining_qty,
                    ledger.c.available_qty, revision)
        .select_from(Receipt).join(Item, Item.id == Receipt.item_id)
        .join(Position, Position.receipt_id == Receipt.id)
        .join(Location, Location.id == Position.location_id)
        .join(Warehouse, Warehouse.id == Location.warehouse_id)
        .join(ledger, ledger.c.allocation_id == Position.id)
        .where(Receipt.item_id == item_id, stock.active_item(user), stock.receipt_scope(),
               stock.position_scope(), ledger.c.raw_remaining_qty > 0)
        .order_by(Receipt.exp_date.asc().nulls_last(), Receipt.batch, Receipt.mfg_date.asc().nulls_last(),
                  Receipt.id, Location.id, Position.id)
        .options(lazyload('*')).execution_options(populate_existing=True))
    if receipt_ids is not None:
        query = query.where(Receipt.id.in_(receipt_ids))
    if lock:
        query = query.with_for_update(read=True, of=Item)
    rows = {}
    for receipt, item, pos, loc, wh, on_hand, available, rev in db.session.execute(query):
        before, free = int(on_hand), max(0, min(int(available or 0), int(on_hand)))
        unit = stock.live_unit(receipt, item)
        signature = fingerprint(receipt.id, receipt.inventory_ref, receipt.batch, receipt.mfg_date, receipt.exp_date,
            receipt.sfda_status, receipt.stock_issue_status, item.id, item.supplier_id, unit, rev,
            pos.id, loc.id, wh.id, before, free)
        rows[pos.id] = dict(receipt=receipt, position_id=pos.id, warehouse=wh, location=loc, before=before,
            available=free, precision=0, snapshot=signature, unit=unit)
    return rows


def whole(raw):
    amount = stock.quantity(raw)
    if amount != int(amount):
        raise Invalid('Enter positive whole units.')
    return int(amount)


def field(data, name, title, *, required=False, limit=2000):
    value = data.get(name, '')
    if not isinstance(value, str) or '\x00' in value or len(value) > limit:
        raise Invalid(f'Enter {title} as text, up to {limit:,} characters.')
    if required and not value.strip():
        raise Invalid(f'Enter {title}.')
    return value.strip() or None


def normalize(data):
    kind = data.get('kind')
    if kind not in ('DAMAGE', 'SAMPLES'):
        raise Invalid('Choose Damage or Samples.')
    try:
        token = str(UUID(str(data.get('token'))))
    except ValueError:
        raise Invalid('Start a new record to confirm this transaction.') from None
    params = dict(kind=kind, request_token=token, item_id=identifier(data.get('item')),
        remarks=field(data, 'remarks', 'Remarks', required=kind == 'SAMPLES'))
    if data.get('qty') is not None:
        raise Invalid('Select a batch and enter the quantity at each location.')
    if kind == 'DAMAGE':
        params['serial_number'] = field(data, 'serial_number', 'Destruction Form Serial Number', required=True, limit=120)
        if data.get('approver_id'):
            raise Invalid('Damage does not require approval.')
    else:
        if data.get('serial_number'):
            raise Invalid('Samples do not require a destruction form.')
        params['approver_id'] = identifier(data.get('approver_id'))
    rid = identifier(data.get('receipt'))
    changes = {}
    for entry in data.get('changes', []):
        if not isinstance(entry, dict):
            raise Invalid('Invalid location.')
        pid = identifier(entry.get('position'))
        if pid in changes or entry.get('direction', 'DECREASE') != 'DECREASE':
            raise Invalid(f'Position #{pid} may have only one decrease.')
        try:
            changes[pid] = whole(entry.get('quantity'))
        except Invalid as exc:
            raise Invalid(f'Position #{pid} · {exc}') from exc
    if not changes or sum(changes.values()) > stock.MAX_ID:
        raise Invalid('Enter a positive quantity at one or more locations within the supported range.')
    params['qty'] = sum(changes.values())
    return params, rid, changes


def split(user, item, rid, changes, *, lock=False):
    # Never redistribute a shortfall to a different position. A receipt is
    # the immutable batch identity, even when two receipts share a batch label.
    candidates = positions(user, item.id, [rid], lock=lock)
    missing = changes.keys() - candidates.keys()
    if missing:
        raise Invalid(f'Position #{min(missing)} is unavailable for this batch. Review the selected locations.')
    plan = []
    for pid, row in candidates.items():
        if pid not in changes:
            continue
        try:
            after = int(stock.end_balance(row, 'DECREASE', Decimal(changes[pid])))
        except Invalid as exc:
            raise Invalid(f"{row['location'].display_name} · Position #{pid} · Available {row['available']:,}. {exc}") from exc
        plan.append(dict(row, change=changes[pid], after=after))
    return plan


def review(user, record, *, lock=False):
    ids = {line.receipt_id for line in record.lines}
    places = positions(user, record.item_id, sorted(ids), lock=lock) if ids else {}
    rows, problems = {}, set()
    changed = False
    if not record.lines or sum(line.change_qty for line in record.lines) != record.qty:
        problems.add('The stored split is incomplete.')
    from ..items.excel_units import valid_labels
    aliases = valid_labels({(record.item_id, record.uom, r['unit']) for r in places.values()})
    for line in record.lines:
        row = places.get(line.position_id)
        if (not row or (row['unit'] != record.uom and (record.item_id,record.uom,row['unit']) not in aliases)
                or (row['receipt'].id, row['receipt'].batch, row['location'].id, row['warehouse'].id) != (
                    line.receipt_id, line.batch, line.location_id, line.warehouse_id)):
            problems.add(f'Position #{line.position_id} is no longer eligible on the original batch.')
            continue
        rows[line.position_id] = row
        changed |= line.snapshot != row['snapshot']
        try:
            row['after'] = int(stock.end_balance(row, 'DECREASE', Decimal(line.change_qty)))
        except Invalid as exc:
            problems.add(f"{row['location'].display_name} · Position #{line.position_id} · Available {row['available']:,}. {exc}")
    token = fingerprint(user.id, record.digest,
        [(pid, row['snapshot']) for pid, row in rows.items()]) if not problems else ''
    return dict(rows=rows, unit=next((r['unit'] for r in rows.values()), record.uom), changed=changed, problems=sorted(problems), token=token)


def post(user, record, current):
    """Use the canonical exact-position adjustment ledger and projection trigger."""
    for line in record.lines:
        row = current['rows'][line.position_id]
        receipt = row['receipt']
        activity = record_stock_activity(receipt=receipt, activity_type='STOCK_ADJUSTMENT',
            reason=description(record),
            actor_id=user.id, old_quantity=row['before'], new_quantity=row['after'],
            quantity_out=line.change_qty, from_location_id=line.location_id,
            metadata=dict(adjustment_position_id=str(line.position_id), issue_kind=record.kind,
                issue_id=str(record.id), issue_line_id=str(line.id), direction='DECREASE',
                issue_reference=record.reference, destruction_serial=record.serial_number, remarks=record.remarks,
                requested_by=str(record.requested_by), requested_at=record.created_at.isoformat(),
                decided_by=str(user.id), inventory_ref=receipt.inventory_ref, batch=receipt.batch, uom=row['unit'],
                before=str(row['before']), after=str(row['after']), available=str(row['available']),
                reviewed_snapshot=row['snapshot'], warehouse_id=str(line.warehouse_id), location_id=str(line.location_id)))
        activity.source_reference = record.reference
        activity.stock_uom = row['unit']
        db.session.flush()
        line.stock_activity_id = activity.id
    db.session.flush()
    ledger = _ledger_location_balance_subquery('issue_check', allocation_ids=list(current['rows']))
    actual = dict(db.session.execute(select(ledger.c.allocation_id, ledger.c.raw_remaining_qty)).all())
    if actual != {pid: row['after'] for pid, row in current['rows'].items()}:
        raise Invalid('The ledger could not verify every position. No stock was deducted.')


def audit(user, record):
    if record.kind == 'SAMPLES':
        touch_sources(db.session(), damage_samples=[record.id])
        for uid in (record.approver_id, record.requested_by):
            db.session.execute(text("SELECT pg_notify('apex_actions_0337',:hint || txid_current())"),
                dict(hint=f'm:{uid}:{record.id}:'))
    add_audit_event(module='damage_samples', action=record.status.lower(),
        summary=f'{description(record)} · {LABELS[record.status]}',
        entity_type='damage_sample_request', entity_id=record.id, reference=record.reference, actor_id=user.id,
        metadata=dict(kind=record.kind, serial_number=record.serial_number, remarks=record.remarks,
            item_id=str(record.item_id), qty=str(record.qty), uom=record.uom, requested_by=str(record.requested_by),
            approver_id=str(record.approver_id) if record.approver_id else None, lines=[
                dict(receipt_id=str(line.receipt_id), batch=line.batch, position_id=str(line.position_id),
                    warehouse_id=str(line.warehouse_id), location_id=str(line.location_id),
                    before=str(line.before_qty), available=str(line.available_qty), decrease=str(line.change_qty),
                    activity_id=str(line.stock_activity_id) if line.stock_activity_id else None)
                for line in record.lines]))


def prepare(user, data, *, confirm=False):
    params, rid, changes = normalize(data)
    digest = fingerprint(user.id, params, rid, changes)
    if confirm:
        db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('issue:' + params['request_token'], 0))))
        previous = db.session.scalar(select(Record).where(Record.requested_by == user.id,
            Record.request_token == params['request_token'], scope(user)))
        if previous:
            if previous.digest != digest:
                raise Invalid('A different record has already been saved with this token.')
            return previous
    item = item_for(user, params['item_id'])
    authorized(user, item, lock=confirm)
    approver = None
    immediate = params['kind'] == 'DAMAGE'
    if not immediate:
        selector = editors(item).where(User.id != user.id, User.id == params['approver_id'])
        if confirm:
            selector = selector.with_for_update(read=True, of=User)
        approver = db.session.execute(selector).first()
        if not approver:
            raise Invalid('Choose another active user authorized to approve this item.')
    plan = split(user, item, rid, changes, lock=confirm)
    signature = fingerprint(digest, [(row['position_id'], row['snapshot'], row['change']) for row in plan])
    if not confirm:
        return dict(item=item, params=params, receipt_id=rid, plan=plan, approver=approver, review=signature)
    if not compare_digest(str(data.get('review', '')).encode(), signature.encode()):
        raise Invalid('The stock split or entry changed. Review the current split before confirming.')
    if immediate:
        from ..warehouse_receipts import evidence
        try:
            proof = evidence.claim('issue',item.id,user.id,data.get('evidence_id'),data,True)
        except evidence.Invalid as exc:
            raise Invalid(str(exc)) from exc
    now = utcnow()
    record = Record(**params, digest=digest, uom=plan[0]['unit'], requested_by=user.id,
        status='POSTED' if immediate else 'PENDING', created_at=now, decided_by=user.id if immediate else None,
        decided_at=now if immediate else None)
    for row in plan:
        record.lines.append(Line(receipt_id=row['receipt'].id, batch=row['receipt'].batch,
            position_id=row['position_id'], warehouse_id=row['warehouse'].id, location_id=row['location'].id,
            before_qty=row['before'], available_qty=row['available'], change_qty=row['change'], snapshot=row['snapshot']))
    # A damage confirmation must match exactly what was reviewed. Sample
    # submission is a proposal and never reserves stock.
    authorized(user, item)
    record.reference = next_serial_reference('DMG' if immediate else 'SMP', pad=7)
    db.session.add(record)
    db.session.flush()
    if immediate:
        post(user, record, {'rows': {row['position_id']: row for row in plan}})
        evidence.link(proof,issue=record.id)
    audit(user, record)
    return record


def decide(user, record_id, decision, token):
    if not grants(user)['edit']:
        abort(403)
    if decision not in ('APPROVED', 'REJECTED'):
        raise Invalid('Choose Approve or Reject.')
    record = db.session.scalar(select(Record).where(Record.id == identifier(record_id), review_scope(user))
        .with_for_update(of=Record).options(selectinload(Record.lines)).execution_options(populate_existing=True))
    if not record:
        abort(403)
    if record.status == decision:
        return record
    if record.status != 'PENDING':
        raise Invalid('This request has already been decided.')
    if decision == 'APPROVED':
        current = review(user, record, lock=True)
        if current['problems']:
            raise Invalid(' '.join(current['problems']))
        if not current['token'] or not compare_digest(current['token'].encode(), str(token).encode()):
            raise Invalid('Stock or eligibility changed. Review current figures before approving.')
        authorized(user, item_for(user, record.item_id), lock=True)
        post(user, record, current)
    record.status, record.decided_by, record.decided_at = decision, user.id, utcnow()
    db.session.flush()
    audit(user, record)
    return record
