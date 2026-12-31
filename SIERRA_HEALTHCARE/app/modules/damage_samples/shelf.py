"""Exact-position set-asides. The route owns the single commit for each action."""
from collections import defaultdict
from hmac import compare_digest
from uuid import UUID

from flask import abort
from sqlalchemy import and_, exists, false, func, or_, select, text
from sqlalchemy.orm import lazyload

from ...core.audit import add_audit_event
from ...core.models import User
from ...core.references import next_serial_reference, reserve_serial_references
from ...core.timezone import utcnow
from ...extensions import db
from ..hospitals.models import Hospital
from ..inventory.balances import live_position_balances
from ..inventory.models import (InventoryReceipt as Receipt, InventoryReceiptLocation as Position,
                                InventoryStockRemoval, StockActivity)
from ..items.models import Item
from ..items.excel_units import valid_labels
from ..locations.models import Location
from ..stock_adjustment import services as stock
from ..warehouses.models import Warehouse
from . import services as old
from .models import ShelfRecord as Record, ShelfPosition as Line, ShelfEvent as Event, ShelfEventLine as Part
from .services import Invalid, identifier, fingerprint, field

LABELS = {**old.LABELS, 'PENDING_CLEARANCE':'Pending Clearance', 'RESERVED':'Set Aside',
          'DELIVERED':'Delivered', 'RELEASED':'Released', 'CLEARED':'Cleared from Warehouse'}
ACTIONS = {'MARK':'Set aside', 'CLEAR':'Cleared from warehouse', 'RELEASE':'Released',
           'DELIVER':'Samples delivered', 'UNDO':'Delivery reversed'}


class RowError(Invalid):
    def __init__(self, position, message):
        self.position = str(position)
        super().__init__(f'Position #{position} · {message}')


def scope(user):
    if not old.grants(user)['view']:
        return false()
    conditions = [Record.item_id.in_(select(Item.id).where(stock.item_scope(user)).correlate(None))]
    if not user.is_admin:
        conditions.append(Record.requested_by == user.id)
    warehouses = getattr(user, 'warehouse_ids', None)
    if warehouses is not None:
        conditions.append(~exists(select(Line.id).where(Line.record_id == Record.id,
                            Line.warehouse_id.not_in(warehouses)).correlate(Record)))
    return and_(*conditions)


def authorized_record(user, record_id, edit=False, *, lock=False):
    if edit and not old.grants(user)['edit']:
        abort(403)
    stmt = select(Record).where(Record.id == identifier(record_id), scope(user))
    if lock:
        stmt = stmt.with_for_update(of=Record).execution_options(populate_existing=True)
    record = db.session.scalar(stmt)
    if record is None:
        abort(403)
    return record


def staff():
    return select(User.id, User.username.label('name')).where(User.is_active,
        User.access_status == 'ACTIVE', User.staff_access, ~User.is_factory_account)


def _token(data):
    try:
        return str(UUID(str(data.get('token'))))
    except ValueError:
        raise Invalid('Start a new operation to confirm this transaction.') from None


def _changes(data):
    entries = data.get('changes')
    if not isinstance(entries, list) or not entries:
        raise Invalid('Select at least one location.')
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'position', 'quantity'}:
            raise Invalid('Check each selected location and quantity.')
        pid = identifier(entry['position'])
        if pid in result:
            raise RowError(pid, 'Choose this position only once.')
        try:
            result[pid] = old.whole(entry['quantity'])
        except Invalid as exc:
            raise RowError(pid, str(exc)) from exc
    if sum(result.values()) > stock.MAX_ID:
        raise Invalid('The total quantity exceeds the supported range.')
    return result


def _plan(user, data, *, lock=False):
    kind = data.get('kind')
    if data.get('action') != 'MARK' or kind not in ('DAMAGE', 'SAMPLES'):
        raise Invalid('Choose Damage or Samples.')
    if kind == 'SAMPLES' and data.get('proofs'):
        raise Invalid('Damage evidence cannot be linked to samples.')
    item = old.item_for(user, data.get('item'))
    rid = identifier(data.get('receipt'))
    changes = _changes(data)
    remarks = field(data, 'remarks', 'Remarks')
    candidates = old.positions(user, item.id, [rid], lock=lock)
    plan = {}
    for pid, amount in sorted(changes.items()):
        row = candidates.get(pid)
        if not row:
            raise RowError(pid, 'This position is unavailable for the selected batch.')
        if amount > row['available']:
            raise RowError(pid, f"Only {row['available']:,} available.")
        plan[pid] = dict(row, change=amount)
    old.authorized(user, item, lock=lock)
    receipt = next(iter(plan.values()))['receipt']
    review = fingerprint(user.id, _token(data), kind, item.id, rid, receipt.flavour_id, remarks,
                         [(pid, r['snapshot'], r['change']) for pid,r in plan.items()])
    return item, receipt, plan, remarks, review


def preview(user, data):
    return _plan(user, data)[-1]


def _mark(user, data):
    item, receipt, plan, remarks, review = _plan(user, data, lock=True)
    if not compare_digest(str(data.get('review','')).encode(), review.encode()):
        raise Invalid('The selected stock changed. Review the batch and quantities again.')
    damage = data['kind'] == 'DAMAGE'
    qty = sum(r['change'] for r in plan.values())
    record = Record(reference=next_serial_reference('DMG' if damage else 'SMP', pad=7),
        item_id=item.id, receipt_id=receipt.id, requested_by=user.id, kind=data['kind'],
        qty=qty, remaining_qty=qty, uom=stock.live_unit(receipt,item), batch=receipt.batch,
        version=1, status='PENDING_CLEARANCE' if damage else 'RESERVED', remarks=remarks)
    db.session.add(record)
    db.session.flush()
    lines = {pid:Line(record_id=record.id, kind=record.kind, position_id=pid,
                      location_id=r['location'].id, warehouse_id=r['warehouse'].id,
                      qty=r['change'], remaining_qty=r['change'], delivered_qty=0,
                      released_qty=0, cleared_qty=0) for pid,r in plan.items()}
    db.session.add_all(lines.values())
    db.session.flush()
    return record, receipt, lines, {pid:r['change'] for pid,r in plan.items()}, {
        pid:r['before'] for pid,r in plan.items()}, {}


def _recipient(data):
    uid = identifier(data.get('requester'))
    if not db.session.scalar(staff().where(User.id==uid).with_for_update(read=True, of=User)):
        raise Invalid('Select an active staff member in Requested By.')
    customer = field(data, 'customer', 'a customer', required=True, limit=300)
    customer_id = None
    if data.get('customer_id'):
        customer_id = identifier(data['customer_id'])
        name = db.session.scalar(select(Hospital.name).where(Hospital.id==customer_id,
            Hospital.is_active).with_for_update(read=True, of=Hospital))
        if name != customer:
            raise Invalid('Select the customer again or enter the direct customer name.')
    return dict(requester_id=uid, customer=customer, customer_id=customer_id)


def _original(record, data, lines):
    delivery = db.session.scalar(select(Event).where(Event.id == identifier(data.get('delivery')),
        Event.record_id == record.id, Event.action == 'DELIVER').with_for_update(of=Event))
    if not delivery or db.session.scalar(select(Event.id).where(Event.reverses_id == delivery.id)):
        raise Invalid('This sample delivery has already been reversed or is unavailable.')
    entries = dict(db.session.execute(select(Part.shelf_position_id, Part.qty).where(
        Part.event_id == delivery.id, Part.stock_activity_id.is_not(None))).all())
    changes = {pid:entries[line.id] for pid,line in lines.items() if line.id in entries}
    if len(changes) != len(entries) or sum(changes.values()) != delivery.qty:
        raise Invalid('Check the original delivery movements before reversing.')
    return changes, dict(reverses_id=delivery.id)


def _decide(user, data):
    record = authorized_record(user, data.get('record'), edit=True, lock=True)
    if record.version != identifier(data.get('version')):
        raise Invalid('This record changed. Reopen it and review the remaining quantities.')
    action = data['action']
    if action != 'RELEASE' and (action == 'CLEAR') != (record.kind == 'DAMAGE'):
        raise Invalid('Choose an action for this record type.')
    stock.lock_receipt(record.receipt_id)
    receipt = db.session.scalar(select(Receipt).where(Receipt.id==record.receipt_id,
        Receipt.item_id==record.item_id, Receipt.batch==record.batch, Receipt.inventory_reset_run_id.is_(None),
        ~exists(select(InventoryStockRemoval.id).where(
            InventoryStockRemoval.inventory_receipt_id==Receipt.id)).correlate(Receipt),
        stock.receipt_scope() if action=='DELIVER' else True).options(lazyload('*'))
        .execution_options(populate_existing=True))
    if not receipt:
        raise Invalid('This batch is unavailable. Expired or restricted samples cannot be delivered.')
    item = db.session.scalar(select(Item).where(Item.id==record.item_id,
        stock.active_item(user) if action=='DELIVER' else stock.item_scope(user))
        .with_for_update(read=True, of=Item).options(lazyload('*')).execution_options(populate_existing=True))
    if item is None:
        raise Invalid('Check item access and current eligibility.')
    old.authorized(user, item, lock=True)
    unit = stock.live_unit(receipt,item)
    if unit != record.uom and not valid_labels({(item.id, record.uom, unit)}):
        raise Invalid('Review the receipt unit before moving this stock.')
    stmt = (select(Line).join(Position, and_(Position.id==Line.position_id, Position.receipt_id==receipt.id,
            Position.location_id==Line.location_id)).join(Location, Location.id==Position.location_id)
        .join(Warehouse, Warehouse.id==Location.warehouse_id)
        .where(Line.record_id==record.id, Line.kind==record.kind, Warehouse.id==Line.warehouse_id,
               stock.position_scope() if action=='DELIVER' else True)
        .order_by(Line.position_id).with_for_update(of=Line).execution_options(populate_existing=True))
    lines = {line.position_id:line for line in db.session.scalars(stmt)}
    if sum(x.qty for x in lines.values()) != record.qty or sum(x.remaining_qty for x in lines.values()) != record.remaining_qty:
        raise Invalid('Check the original locations and remaining balances for this record.')
    extra = {}
    if action=='DELIVER':
        changes = _changes(data)
        if sum(changes.values()) != old.whole(data.get('qty')):
            raise Invalid('The selected locations must add up to Quantity to Deliver.')
        extra = _recipient(data)
    elif action=='UNDO':
        changes, extra = _original(record, data, lines)
    else:
        changes = {pid:x.remaining_qty for pid,x in lines.items() if x.remaining_qty}
        if not changes:
            raise Invalid('This record has no remaining quantity.')
        if action=='CLEAR':
            if data.get('removed') is not True:
                raise Invalid('Confirm the listed goods were physically removed.')
            record.serial_number = field(data, 'serial_number','Destruction Form Serial Number', required=True, limit=120)
    for pid, qty in changes.items():
        line = lines.get(pid)
        if not line or qty > (line.delivered_qty if action=='UNDO' else line.remaining_qty):
            raise RowError(pid, 'Check the remaining balance on this record.')
    physical = _balances(changes)
    for pid, qty in changes.items():
        if pid not in physical or physical[pid]<lines[pid].remaining_qty:
            raise RowError(pid, 'Check the physical ledger at this location.')
    return record, receipt, lines, changes, physical, extra


def _balances(changes):
    balance = live_position_balances('shelf_verify', allocation_ids=list(changes))
    return {row.allocation_id:int(row.raw_remaining_qty) for row in db.session.execute(
        select(balance.c.allocation_id, balance.c.raw_remaining_qty))}


def _write_ledger(user, record, receipt, event, lines, changes, physical):
    """Batch reserve references and append canonical 0337 exact-position adjustments."""
    incoming = event.action=='UNDO'
    refs = reserve_serial_references('STA', len(changes), pad=6)
    movements, expected = {}, {}
    for ref,pid in zip(refs, sorted(changes)):
        line, qty, before = lines[pid], changes[pid], physical[pid]
        after = before + (qty if incoming else -qty)
        if not 0 <= after <= stock.MAX_ID:
            raise RowError(pid, 'The resulting physical quantity is outside the supported range.')
        expected[pid] = after
        movements[pid] = StockActivity(activity_ref=ref, item_id=record.item_id,
            inventory_receipt_id=receipt.id, activity_type='STOCK_ADJUSTMENT',
            reason=f'{record.reference} · {ACTIONS[event.action]} · {event.reference}',
            old_quantity=before, new_quantity=after, stock_uom=record.uom, performed_by=user.id,
            purchase_order_id=receipt.purchase_order_id, shipment_id=receipt.shipment_id,
            dispatch_id=receipt.dispatch_id, warehouse_receipt_id=receipt.warehouse_receipt_id,
            source_reference=event.reference, created_at=event.created_at,
            quantity_in=qty if incoming else None, quantity_out=None if incoming else qty,
            from_location_id=None if incoming else line.location_id, to_location_id=line.location_id if incoming else None,
            activity_metadata=dict(adjustment_position_id=str(pid), shelf_record_id=str(record.id),
                shelf_event_id=str(event.id), shelf_position_id=str(line.id), issue_kind=record.kind,
                issue_reference=record.reference, batch=record.batch, uom=record.uom,
                flavour_id=str(receipt.flavour_id) if receipt.flavour_id else None,
                direction='INCREASE' if incoming else 'DECREASE', destruction_serial=record.serial_number,
                warehouse_id=str(line.warehouse_id), location_id=str(line.location_id)))
    db.session.add_all(movements.values())
    db.session.flush()
    # Match the physical projection invalidation in apx_adjustment_dirty_0337.
    db.session.execute(text("""INSERT INTO stock_position_balances(allocation_id)
        SELECT x FROM unnest(CAST(:keys AS bigint[])) x ORDER BY x
        ON CONFLICT(allocation_id) DO UPDATE SET verified_at=NULL,valid_until=NULL"""),
        dict(keys=sorted(changes)))
    if _balances(changes) != expected:
        raise Invalid('The physical movements did not reconcile. No quantities were changed.')
    return movements


def post(user, data):
    action = data.get('action')
    if not isinstance(action, str) or action not in ACTIONS:
        raise Invalid('Choose a current Damage and Samples action.')
    allowed = {'action','token','record','version'}
    if action=='MARK':
        allowed = {'action','token','item','receipt','kind','remarks','changes','review','proofs'}
    if action=='DELIVER':
        allowed |= {'changes','qty','customer','customer_id','requester'}
    if action=='UNDO':
        allowed.add('delivery')
    if action=='CLEAR':
        allowed |= {'serial_number','removed','proofs'}
    if set(data) - allowed:
        raise Invalid('Review the submitted fields for this action.')
    if not old.grants(user)['edit']:
        abort(403)
    token = _token(data)
    digest = fingerprint(user.id, data)
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('shelf:' + token, 0))))
    previous = db.session.scalar(select(Event).where(Event.token==token))
    if previous:
        if previous.actor_id!=user.id or previous.digest!=digest:
            raise Invalid('This operation was already used. Review the saved record.')
        return authorized_record(user, previous.record_id, edit=True)
    record, receipt, lines, changes, physical, extra = (
        _mark(user,data) if action=='MARK' else _decide(user,data))
    if action!='MARK':
        record.version += 1
    now = utcnow()
    event = Event(record_id=record.id, version=record.version, action=action, qty=sum(changes.values()),
        actor_id=user.id, created_at=now, token=token, digest=digest,
        reference=next_serial_reference({'DELIVER':'SDV','UNDO':'SRV','CLEAR':'DCL',
            'MARK':'DSM','RELEASE':'DSR'}[action], pad=7), **extra)
    db.session.add(event)
    db.session.flush()
    if record.kind=='DAMAGE' and action in ('MARK','CLEAR'):
        from .proofs import link
        link(user,record,event,data)
    movements = {}
    if action in ('DELIVER','CLEAR','UNDO'):
        movements = _write_ledger(user,record,receipt,event,lines,changes,physical)
    entries = []
    for pid,qty in sorted(changes.items()):
        line = lines[pid]
        prior = 0 if action=='MARK' else line.remaining_qty
        if action=='UNDO':
            line.remaining_qty += qty
            line.delivered_qty -= qty
        elif action!='MARK':
            line.remaining_qty -= qty
            if action=='DELIVER':
                line.delivered_qty += qty
            elif action=='CLEAR':
                line.cleared_qty += qty
            else:
                line.released_qty += qty
        check = (line.delivered_qty, line.released_qty, line.cleared_qty, line.remaining_qty)
        if min(check)<0 or sum(check)!=line.qty:
            raise RowError(pid, 'The position quantities could not be reconciled.')
        movement_id = movements[pid].id if pid in movements else None
        db.session.add(Part(event_id=event.id, shelf_position_id=line.id, qty=qty,
            physical_before=physical[pid], remaining_before=prior, remaining_after=line.remaining_qty,
            stock_activity_id=movement_id))
        entries.append(dict(position=str(pid), location=str(line.location_id), warehouse=str(line.warehouse_id),
            quantity=str(qty), before=str(prior), after=str(line.remaining_qty),
            stock_activity_id=str(movement_id) if movement_id else None))
    record.remaining_qty = sum(line.remaining_qty for line in lines.values())
    if record.remaining_qty:
        record.status = 'RESERVED' if record.kind=='SAMPLES' else 'PENDING_CLEARANCE'
    else:
        record.status = {'RELEASE':'RELEASED','CLEAR':'CLEARED','DELIVER':'DELIVERED'}[action]
    add_audit_event(module='damage_samples',action=action.lower(),
        summary=f'{record.reference} · {ACTIONS[action]} · {event.reference}',
        entity_type='damage_shelf_record', entity_id=record.id, actor_id=user.id,reference=record.reference,
        metadata=dict(event_id=str(event.id), event_reference=event.reference, kind=record.kind,
            item_id=str(record.item_id), receipt_id=str(receipt.id), batch=receipt.batch,
            flavour_id=str(receipt.flavour_id) if receipt.flavour_id else None,
            status=record.status, serial_number=record.serial_number, qty=str(event.qty),
            uom=record.uom, delivery_customer=event.customer,
            requester=str(event.requester_id) if event.requester_id else None,
            reversed_event=str(event.reverses_id) if event.reverses_id else None, positions=entries))
    db.session.flush()
    return record
