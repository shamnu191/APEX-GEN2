"""Healthcare authorization, live positions and pre-0398 sample decisions."""
from decimal import Decimal
from hmac import compare_digest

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
from ..inventory.balances import live_position_balances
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
    if getattr(user,'warehouse_ids',None) is not None:
        condition = and_(condition, ~select(Line.id).where(Line.request_id==Record.id,
            Line.warehouse_id.not_in(user.warehouse_ids)).correlate(Record).exists())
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
    ledger = live_position_balances('issue_live', receipt_ids=receipt_ids,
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
    if getattr(user,'warehouse_ids',None) is not None:
        query = query.where(Warehouse.id.in_(user.warehouse_ids))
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
    ledger = live_position_balances('issue_check', allocation_ids=list(current['rows']))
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
    # Retain the old call signature so a stale evidence request fails closed.
    raise Invalid('Reopen Damage and Samples and choose New Record.')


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
