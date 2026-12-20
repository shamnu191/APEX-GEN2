"""Transactional execution, inspection, release and factory stock allocation.

Callers own commit. The flow coordinator serializes changes with a transaction
advisory lock. Row locks also guard direct shipping and material service calls.
"""
from datetime import date, datetime
from hashlib import sha256
import json
from zoneinfo import ZoneInfo
from flask import abort, current_app
from flask_login import current_user
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from ...core.timezone import utcnow
from ...extensions import db
from ..inventory.models import (InventoryReceipt, InventoryReceiptLocation,
                                STOCK_ISSUE_ACTIVE)
from ...core.references import reserve_serial_references
from ..inventory.models import StockActivity
from ..items.models import Item
from ..locations.models import Location
from ..locations.selection import approved_aisle_clause, storage_eligible
from ..warehouses.models import Warehouse
from ..warehouses.destinations import protected_quarantine, destination_warehouse_clause
from .common import (audit, files, require, scope, serialize, tr, work_for, work_scope,
    quality_line_scope, quality_work_scope, unrestricted_quality_opening, warehouse_work_scope, unrestricted_warehouse_opening)
from .master_models import FactoryItem, Bom, ProductionLine
from .models import Work
from .planning_models import Slot
from .qa_models import QualityApproval, QualityApprovalPart, QualityApprovalUse
from .production_models import (Batch, BatchAllocation, CheckDefinition, QualityCheck,
                                QualityDecision, ProductionEvent)

QA = ('quality', 'release')
FLOOR = 'production'
GOODS = 'finished'


def zone():
    return ZoneInfo(current_app.config.get('APP_TIMEZONE') or 'Asia/Riyadh')


def today():
    return utcnow().astimezone(zone()).date()


def _whole(value, maximum=9223372036854775807, minimum=0):
    s = str(value).strip()
    if not (s.isascii() and s.isdigit() and len(s) <= 19 and minimum <= int(s) <= maximum):
        raise ValueError(tr('Enter a whole quantity within the remaining balance.',
                            'أدخل كمية صحيحة ضمن الرصيد المتبقي.'))
    return int(s)


def _text(value, limit=2000, required=True):
    s = str(value or '').strip()
    if (required and not s) or len(s) > limit or '\x00' in s:
        raise ValueError(tr('Check required fields and text length.', 'تحقق من الحقول المطلوبة وطول النص.'))
    return s


def _date(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(tr('Enter a valid date.', 'أدخل تاريخاً صحيحاً.')) from None


def _state(b):
    return dict(batch=b.batch_number, status=b.status, revision=b.revision,
                planned=b.planned_qty, produced=b.produced_qty, loss=b.loss_qty,
                released=b.released_qty, rejected=b.rejected_qty, held=b.held,
                quarantine_location=str(b.location_id or ''),
                released_position=str(b.released_position_id or ''),
                expected_release=str(b.expected_release_date or ''),
                parts={str(a.work_id): [a.produced_qty, a.released_qty, a.rejected_qty]
                       for a in b.allocations})


def _record(b, action, before, reason, obj=None, downtime=0, extra=None):
    b.revision += 1
    log = ProductionEvent(batch_id=b.id, action=action, remarks=reason,
                          downtime_minutes=downtime, actor_id=current_user.id)
    db.session.add(log)
    if action.startswith('Production') or action == 'Rework':
        obj = log
    db.session.flush()
    after = _state(b)
    if b.direct_output:
        after['direct_reference'] = 'PRD-D' + str(b.direct_output.order_id)
    after.update(extra or {})
    for work_id in [a.work_id for a in b.allocations] or [None]:
        audit(action, obj or b, before=before, after=after, reason=reason,
              work_id=work_id, line_id=b.line_id)


def progress(work_ids):
    """Projection for signed customer updates. No recipes or confidential test data."""
    a = BatchAllocation
    remaining = a.produced_qty - a.released_qty - a.rejected_qty
    cols = dict(produced=a.produced_qty, quarantine=remaining, released=a.released_qty,
                rejected=a.rejected_qty, hold=case((Batch.held, remaining + a.released_qty - a.dispatched_qty), else_=0),
                ready=a.ready_qty, dispatched=a.dispatched_qty)
    q = (select(a.work_id, *(func.sum(v) for v in cols.values())).join(Batch, Batch.id == a.batch_id)
         .where(a.work_id.in_(work_ids), Batch.status == 'COMPLETED').group_by(a.work_id))
    return {r[0]: dict(zip(cols, map(int, r[1:]))) for r in db.session.execute(q)}


def visible_batches(role=None, uid=None):
    # A shared batch may never disclose a sibling customer's information.
    quality = role in ('quality', 'release') or (isinstance(role, (tuple, list, set)) and
               any(r in ('quality', 'release') for r in role))
    warehouse = role in ('shipping', 'dispatch_requests', 'dispatched')
    legal_work = select(Work.id).where(quality_work_scope(uid) if quality else
        warehouse_work_scope(uid) if warehouse else work_scope(uid)).correlate(None)
    visible = ~Batch.allocations.any(~BatchAllocation.work_id.in_(legal_work))
    if quality:
        return quality_line_scope(Batch.line_id, uid) & visible & (Batch.allocations.any() | unrestricted_quality_opening(uid))
    if warehouse:
        return visible & (Batch.allocations.any() | unrestricted_warehouse_opening(uid))
    return scope(Batch.line_id, uid) & visible


def _works(ids, lock=True, role=None):
    q = select(Work).where(Work.id.in_(ids), quality_work_scope() if role in QA else
        warehouse_work_scope() if role == 'shipping' else work_scope()).order_by(Work.id)
    if lock:
        q = q.with_for_update(of=Work).execution_options(populate_existing=True)
    works = {w.id: w for w in db.session.scalars(q)}
    if set(works) != set(ids):
        abort(403)
    return works


def read_batch(batch_id, role, edit=False, revision=None, request_key=None):
    require(role, edit=edit)
    q = select(Batch).where(Batch.id == _whole(batch_id, minimum=1), visible_batches(role))
    if edit:
        q = q.with_for_update(of=Batch).execution_options(populate_existing=True)
    w = selectinload(Batch.allocations).joinedload(BatchAllocation.work)
    b = db.session.scalar(q.options(joinedload(Batch.direct_output),w.joinedload(Work.child), w.joinedload(Work.po_line),
                                   selectinload(Batch.checks), joinedload(Batch.operator),
                                   joinedload(Batch.line), joinedload(Batch.item).joinedload(Item.uom),
                                   joinedload(Batch.location).joinedload(Location.warehouse),
                                   joinedload(Batch.released_position).joinedload(InventoryReceiptLocation.location)
                                   .joinedload(Location.warehouse)))
    if not b:
        abort(404)
    require(role, edit=edit, line_id=b.line_id)
    if edit and _whole(revision) != b.revision:
        replay = (role == 'release' and request_key and any(db.session.scalar(select(model.id).where(
            model.batch_id == b.id, model.request_key == str(request_key), model.approver_id == current_user.id))
            for model in (QualityApproval, QualityDecision)))
        if not replay:
            raise ValueError(tr('The batch changed. Refresh and review the latest quantities.',
                                'تغيرت الدفعة. حدّث الصفحة وراجع الكميات الحالية.'))
    return b


def _batch_number(item_id, value):
    number = _text(value, 128).upper()
    if len(number) > 128 or not number.isprintable():
        raise ValueError(tr('Check batch number.', 'تحقق من رقم الدفعة.'))
    if db.session.scalar(select(Batch.id).where(Batch.item_id == item_id, Batch.batch_number == number)) or \
            db.session.scalar(select(InventoryReceipt.id).where(InventoryReceipt.item_id == item_id,
                                                               func.upper(InventoryReceipt.batch) == number).limit(1)):
        raise ValueError(tr('This product and batch already exist in inventory or production.',
                            'هذا المنتج ورقم الدفعة موجودان في المخزون أو الإنتاج.'))
    return number


def start(data):
    from . import materials, planning
    require('production', edit=True)
    slot = planning.start_slot(_whole(data.get('slot_id')), _whole(data.get('work_id')),
                               _whole(data.get('planned_qty'), minimum=1))
    require('production', edit=True, line_id=slot.line_id)
    allocations = planning.slot_parts(slot)
    versions = planning.slot_boms(slot)
    works = _works(allocations)
    main = works[slot.work_id]
    from .production_orders import active_work_qty
    added=active_work_qty(works)
    if any(w.produced + allocations[w.id] + added.get(w.id,0) > w.confirmed for w in works.values()):
        raise ValueError(tr("This quantity is already booked. Start it from the Production order.", "هذه الكمية محجوزة بالفعل. ابدأ من أمر الإنتاج."))
    bom = db.session.get(Bom, versions.get(main.id)) if versions.get(main.id) else None
    if (not bom or bom.item_id != main.item_id or not bom.approved_at or
            bom.status not in ('APPROVED', 'RETIRED') or not main.item.is_active or
            sum(allocations.values()) != slot.qty or
            any(versions.get(w.id) != versions.get(main.id) or w.item_id != main.item_id or w.line_id != slot.line_id or
                w.po_id != main.po_id or w.status in ('SETUP', 'CANCELLED', 'REJECTED') or
                w.confirmed - w.produced < allocations[w.id] for w in works.values())):
        raise ValueError(tr('Check confirmed quantities, product and approved BOM version for this slot.',
                            'راجع الكميات المؤكدة والمنتج وإصدار المكونات المعتمد لهذا الموعد.'))
    number = _batch_number(main.item_id, data.get('batch_number'))
    b = Batch(slot_id=slot.id, line_id=slot.line_id, item_id=main.item_id, batch_number=number,
              started_at=slot.started_at, planned_qty=slot.qty, status='RUNNING',
              operator_id=current_user.id, remarks=_text(data.get('remarks'), required=False))
    b.allocations = [BatchAllocation(work_id=k,bom_id=versions[k],planned_qty=qty) for k,qty in sorted(allocations.items())]
    db.session.add(b)
    db.session.flush()
    materials.issue(b.id, allocations,bom_ids=versions)
    _record(b, 'Production started', None, b.remarks or 'Started confirmed production slot')
    return b


def event(b, data):
    action = data.get('action')
    reason = _text(data.get('remarks'))
    before = _state(b)
    downtime = _whole(data.get('minutes') or 0, 2147483647)
    if b.status == 'COMPLETED':
        raise ValueError(tr('This batch is complete.', 'اكتمل إنتاج الدفعة.'))
    if action == 'pause' and b.status == 'RUNNING':
        b.status = 'PAUSED'
    elif action == 'resume' and b.status == 'PAUSED':
        b.status = 'RUNNING'
    elif action not in ('incident', 'update', 'rework', 'delay'):
        raise ValueError(tr('Invalid status change.', 'تغيير حالة غير صالح.'))
    _record(b, {'pause': 'Production paused', 'resume': 'Production resumed', 'update': 'Production update',
                'incident': 'Production incident', 'delay': 'Production delayed', 'rework': 'Rework'}[action],
            before, reason, downtime=downtime, extra={'downtime_minutes': downtime})


def _inventory(b, data):
    """Create one physical receipt per completed lot. Quality never adds a second receipt."""
    with db.session.no_autoflush:
        _register_lot(b, data)


def _register_lot(b, data):
    b.mfg_date, b.exp_date = _date(data.get('mfg_date')), _date(data.get('exp_date'))
    if b.mfg_date > today() or b.exp_date <= b.mfg_date:
        raise ValueError(tr('Manufacture cannot be in the future. Expiry must follow manufacture.',
                            'لا يمكن أن يكون الإنتاج في المستقبل. يجب أن يكون الانتهاء بعد تاريخ الإنتاج.'))
    if b.production_order_id or b.slot_id or b.direct_output:
        # Production output always enters Quarantine. A stale browser cannot
        # bypass this path by supplying a former warehouse location field.
        location = _quarantine_location()
        b.managed_quarantine = True
    else:
        # Opening stock already has a real physical location. Preserve that
        # established path, including its manual Quality review.
        ref = _text(data.get('location'), 32)
        location = db.session.scalar(select(Location).join(Warehouse).where(
            Location.location_ref == ref, Location.is_active, destination_warehouse_clause(),
            (Location.location_kind == 'PHYSICAL') |
            approved_aisle_clause()
        ).with_for_update(of=Location))
        if not location:
            raise ValueError(tr('Choose an active warehouse location.', 'اختر موقع مستودع نشط.'))
    b.location, b.location_id = location, location.id
    db.session.flush()
    r = InventoryReceipt(inventory_ref='FG-' + str(b.id), item_id=b.item_id,
                         batch=b.batch_number, received_qty=b.produced_qty,
                         mfg_date=b.mfg_date, exp_date=b.exp_date,
                         stock_issue_status=STOCK_ISSUE_ACTIVE, stock_issue_is_control=True,
                         stock_issue_reason='Factory-controlled lot. Use Quarantine & Quality / Finished Goods.',
                         created_by=current_user.id)
    pos = InventoryReceiptLocation(quantity=b.produced_qty, location_id=location.id, receipt=r)
    db.session.add(pos)
    db.session.flush()
    b.inventory_position_id = pos.id
    _movement(b, r, 'FG_RECEIPT', 0, b.produced_qty, b.remarks or 'Quarantine entry')
    for template in db.session.scalars(select(CheckDefinition).where(CheckDefinition.item_id == b.item_id,
                                                                    CheckDefinition.active)):
        b.checks.append(QualityCheck(definition_id=template.id, name=template.name,
                                     evidence_required=False))
    add_standards(b)


def _quarantine_location():
    """Create the protected Life Quarantine destination in this transaction.

    The namespace is deliberately separate from user warehouses and a
    conflicting or disabled record fails closed; it is never silently reused
    or reactivated. The position is system Holding and the receipt is also
    factory-controlled, so general Inventory allocation cannot use its stock.
    """
    marker = 'APEX_FACTORY_QUARANTINE_V1'
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(marker, 0))))
    warehouse = db.session.scalar(select(Warehouse).where(Warehouse.warehouse_code == 'SL-QUARANTINE')
                                  .with_for_update())
    if warehouse is None:
        warehouse = Warehouse(warehouse_code='SL-QUARANTINE', warehouse_name='Sierra Life Quarantine',
                              is_rack_based=False, is_3d_enabled=False, is_active=True,
                              description=marker, created_by=current_user.id, updated_by=current_user.id)
        db.session.add(warehouse)
        # The output Batch has not received its required location yet.
        db.session.flush([warehouse])
    elif not warehouse.is_active or warehouse.description != marker:
        raise ValueError(tr('The protected Quarantine warehouse needs administrator review.',
                            'يحتاج مستودع الحجر المحمي إلى مراجعة المسؤول.'))
    location = db.session.scalar(select(Location).where(Location.location_ref == 'FG-QUARANTINE')
                                 .with_for_update())
    if location is None:
        location = Location(location_ref='FG-QUARANTINE', warehouse_id=warehouse.id,
                            warehouse=warehouse, main_location=warehouse.warehouse_code,
                            location_kind='WAREHOUSE_HOLDING', is_system=True,
                            is_active=True, allocation_eligible=False, rack=None, level=None,
                            created_by=current_user.id, updated_by=current_user.id)
        db.session.add(location)
        db.session.flush([location])
    elif (location.warehouse_id != warehouse.id or not location.is_active or not location.is_system or
          location.location_kind != 'WAREHOUSE_HOLDING' or location.allocation_eligible):
        raise ValueError(tr('The protected Quarantine location needs administrator review.',
                            'يحتاج موقع الحجر المحمي إلى مراجعة المسؤول.'))
    return location


def _movement(b, receipt, action, old, new, reason, ref=None, location_id=None):
    db.session.add(StockActivity(
        activity_ref=ref or reserve_serial_references('STA', 1)[0],
        inventory_receipt_id=receipt.id, item_id=b.item_id, activity_type=action,
        source_reference=receipt.inventory_ref, reason=reason, performed_by=current_user.id,
        old_quantity=old, new_quantity=new,
        quantity_in=max(new - old, 0) or None, quantity_out=max(old - new, 0) or None,
        from_location_id=(location_id or b.location_id) if new < old else None,
        to_location_id=(location_id or b.location_id) if new > old else None,
        activity_metadata={'batch_id': str(b.id), 'batch': b.batch_number}))


def _positions(batches):
    """Validate the single FG receipt across Quarantine, Pending and shelves."""
    from .common import serialize
    serialize()
    source_ids = {b.inventory_position_id for b in batches}
    receipt_ids = select(InventoryReceiptLocation.receipt_id).where(
        InventoryReceiptLocation.id.in_(source_ids))
    stmt = (select(InventoryReceiptLocation, InventoryReceipt)
            .join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id)
            .where(InventoryReceiptLocation.receipt_id.in_(receipt_ids),
                   ~InventoryReceipt.stock_removal.has())
            .options(joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))
            .order_by(InventoryReceiptLocation.id).with_for_update(of=(InventoryReceiptLocation, InventoryReceipt))
            .execution_options(populate_existing=True))
    rows = {p.id: (p, r) for p, r in db.session.execute(stmt)}
    for b in batches:
        pos, r = rows.get(b.inventory_position_id, (None, None))
        expected = b.produced_qty - (b.released_qty if b.managed_quarantine else b.dispatched_qty)
        if not pos or pos.location_id != b.location_id or pos.quantity != expected:
            raise ValueError(tr('Factory inventory requires reconciliation.', 'يتطلب مخزون المصنع المطابقة.'))
        if (not r or r.item_id != b.item_id or r.batch != b.batch_number or r.received_qty != b.produced_qty or
                r.mfg_date != b.mfg_date or r.exp_date != b.exp_date or r.inventory_ref != 'FG-' + str(b.id) or
                r.stock_issue_status != STOCK_ISSUE_ACTIVE or not r.stock_issue_is_control or r.sfda_status != 'CLEARED'):
            raise ValueError(tr('Factory receipt or location is blocked.', 'إيصال المصنع أو الموقع محظور.'))
        if b.managed_quarantine:
            released_positions = [(p, rec) for p, rec in rows.values() if rec.id == r.id and p.id != pos.id]
            if sum(p.quantity for p, _ in released_positions) != b.released_qty - b.dispatched_qty:
                raise ValueError(tr('Released factory stock requires reconciliation.',
                                    'يتطلب المخزون المفرج عنه المطابقة.'))
            if b.released_position_id:
                dest, rec = rows.get(b.released_position_id, (None, None))
                if not dest or rec.id != r.id or dest.id == pos.id:
                    raise ValueError('Released factory stock position identity requires review.')
            elif b.released_qty or b.dispatched_qty:
                raise ValueError('Released factory stock has no Pending Allocation or warehouse position.')
    from ..inventory.balances import inventory_location_balance_subquery
    if rows:
        balance = inventory_location_balance_subquery('factory_exact_positions', allocation_ids=list(rows), include_reservations=True)
        for pid, remaining, allocated, held in db.session.execute(select(balance.c.allocation_id, balance.c.remaining_qty, balance.c.allocated_qty, balance.c.warehouse_held_qty)):
            # A transaction-local live annotation, never a second stock ledger.
            rows[pid][0]._flow_physical_quantity = remaining
            rows[pid][0]._flow_pickable_quantity = max(0, remaining - allocated - held)
    return rows


def _physical_positions(b, rows):
    """Controlled stock can ship only after physical warehouse placement."""
    source, receipt = rows[b.inventory_position_id]
    candidates = [(source,receipt)] if not b.managed_quarantine else [
        (p,rec) for p,rec in rows.values() if rec.id==receipt.id and p.id!=source.id]
    return [(p,rec) for p,rec in candidates if p.location and
            p.location.is_active and p.location.warehouse and p.location.warehouse.is_active and
            not protected_quarantine(p.location.warehouse) and
            (p.location.location_kind == 'PHYSICAL' or storage_eligible(p.location))]


def _position(b):
    return _positions([b])[b.inventory_position_id]


def finish(b, data):
    from . import materials, planning
    if b.status != 'RUNNING':
        raise ValueError(tr('Only a running batch can be completed.', 'يمكن إكمال دفعة قيد التشغيل فقط.'))
    before = _state(b)
    works = _works([a.work_id for a in b.allocations])
    for a in b.allocations:
        w = works[a.work_id]
        if w.status in ('CANCELLED', 'REJECTED', 'SETUP') or w.confirmed < w.produced:
            raise ValueError(tr('Review order before completing production.', 'راجع الطلب قبل إكمال الإنتاج.'))
        a.produced_qty = _whole(data.get('output_' + str(a.id)), min(a.planned_qty, w.confirmed - w.produced))
        w.produced += a.produced_qty
    b.produced_qty = sum(a.produced_qty for a in b.allocations)
    b.loss_qty = _whole(data.get('loss_qty'), b.planned_qty - b.produced_qty)
    b.remarks = _text(data.get('remarks'), required=(b.produced_qty < b.planned_qty))
    _settle(b, data, None)
    planning.finish_slot(b.slot_id)
    b.completed_at, b.status = utcnow(), 'COMPLETED'
    if b.produced_qty:
        b.quarantine_at = b.completed_at
        _inventory(b, data)
    db.session.flush()
    materials.reconcile(list(works))
    _record(b, 'Batch entered quarantine' if b.produced_qty else 'Production loss', before,
            b.remarks or 'Production completed')


def _settle(b, data, reason):
    from . import materials
    from .material_models import MaterialUsage
    ids = list(db.session.scalars(select(MaterialUsage.id).where(MaterialUsage.batch_id == b.id)))
    if not ids:
        raise ValueError(tr('No material issues found.', 'لم يتم العثور على مواد مصروفة.'))
    entries = [dict(id=i, unit=data.get(f'usage_unit_{i}'), **{k: _text(data.get(f'{k}_{i}'), 40) for k in ('consumed', 'returned', 'loss')})
               for i in ids]
    materials.consume(b.id, entries, correction_reason=reason)


def correct(b, data):
    from . import materials
    require('finished', edit=True, line_id=b.line_id)
    require('materials', edit=True, line_id=b.line_id)
    if b.status != 'COMPLETED' or not b.slot_id:
        raise ValueError(tr('Choose a completed production batch.', 'اختر دفعة إنتاج مكتملة.'))
    reason = _text(data.get('remarks'))
    _settle(b, data, reason)
    db.session.flush()
    materials.reconcile([a.work_id for a in b.allocations])
    _invalidate_approval(b, 'Consumption corrected')
    _record(b, 'Consumption corrected', _state(b), reason)


def _product(value, *, quality=False):
    code = _text(value, 100)
    prod = db.session.scalar(select(FactoryItem).join(Item, Item.id == FactoryItem.item_id)
        .join(ProductionLine, ProductionLine.id == FactoryItem.line_id).where(
            Item.item_code == code, Item.is_active, FactoryItem.kind == 'FINISHED', ProductionLine.active,
            (True if quality else scope(FactoryItem.line_id))).with_for_update(of=FactoryItem))
    if not prod:
        raise ValueError(tr('Enter the exact active finished product code.', 'أدخل رمز المنتج النهائي النشط بدقة.'))
    return prod


def opening(data):
    """Existing released stock still needs its documented manual Quality sign-off."""
    prod = _product(data.get('code'))
    require('finished', edit=True, line_id=prod.line_id)
    require('materials', edit=True, line_id=prod.line_id)
    qty = _whole(data.get('qty'), minimum=1)
    now = utcnow()
    since = datetime.fromisoformat(_text(data.get('since'), 32))
    if since.tzinfo is None:
        since = since.replace(tzinfo=zone())
    if since > now or since.astimezone(zone()).date() < _date(data.get('mfg_date')):
        raise ValueError(tr('Specify the actual quarantine start time.', 'حدد وقت بدء الحجر الفعلي.'))
    b = Batch(line_id=prod.line_id, item_id=prod.item_id, operator_id=current_user.id,
              batch_number=_batch_number(prod.item_id, data.get('batch_number')), planned_qty=qty,
              produced_qty=qty, status='COMPLETED', completed_at=since, quarantine_at=since,
              held=data.get('held') == '1', remarks=_text(data.get('remarks')))
    db.session.add(b)
    _inventory(b, data)
    _record(b, 'Opening stock entered quarantine', None, b.remarks)
    return b


def assign_opening(b, data, *, for_dispatch=False):
    from . import materials, planning
    if for_dispatch:
        require('shipping', edit=True, line_id=b.line_id)
    else:
        require('finished', edit=True, line_id=b.line_id)
        require('materials', edit=True, line_id=b.line_id)
    before = _state(b)
    if b.slot_id or b.production_order_id or b.direct_output:
        raise ValueError(tr('Only opening stock may be assigned here.', 'يمكن تخصيص الرصيد الافتتاحي فقط هنا.'))
    _clear(b)
    _position(b)
    work_id = _whole(data.get('work_id'), minimum=1)
    w = _works([work_id], role='shipping')[work_id] if for_dispatch else work_for(work_id, lock=True)
    if (w.item_id != b.item_id or w.line_id != b.line_id or w.status != 'CONFIRMED' or w.error or
            any(a.work.po_id != w.po_id for a in b.allocations)):
        raise ValueError(tr('Select a confirmed line of the same product and PO.', 'اختر بنداً مؤكداً لنفس المنتج والطلب.'))
    left = min(b.released_qty - sum(a.released_qty for a in b.allocations),
               w.confirmed - w.produced - planning.committed_qty(w.id))
    schedule_id = None
    if for_dispatch:
        from .models import Schedule
        from .production_orders import committed_schedule_qty
        schedule = db.session.scalar(select(Schedule).where(Schedule.id==_whole(data.get('schedule_id'),minimum=1),
            Schedule.work_id==w.id,Schedule.status=='APPROVED').with_for_update(of=Schedule))
        if not schedule:
            raise ValueError('Choose the exact approved customer schedule for this finished product.')
        assigned = db.session.scalar(select(func.coalesce(func.sum(BatchAllocation.produced_qty-BatchAllocation.rejected_qty),0))
            .join(Batch,Batch.id==BatchAllocation.batch_id).where(BatchAllocation.schedule_id==schedule.id,
                Batch.production_order_id.is_(None)))
        left = min(left,schedule.qty-int(committed_schedule_qty([schedule.id]).get(schedule.id,0))-int(assigned))
        schedule_id = schedule.id
    qty = _whole(data.get('qty'), left, 1)
    reason = _text(data.get('remarks'))
    alloc = next((a for a in b.allocations if a.work_id == w.id), None)
    if alloc and for_dispatch and alloc.schedule_id != schedule_id:
        raise ValueError('This batch has an earlier schedule attribution. Review that history before adding to it.')
    if alloc:
        alloc.planned_qty += qty
        alloc.produced_qty += qty
        alloc.released_qty += qty
    else:
        b.allocations.append(BatchAllocation(work_id=w.id,schedule_id=schedule_id,bom_id=w.bom_id,
            planned_qty=qty,produced_qty=qty,released_qty=qty))
    w.produced += qty
    db.session.flush()
    materials.reconcile([w.id])
    from .sales import sync_sales_quantities
    sync_sales_quantities([w.id])
    _record(b, 'Opening stock assigned', before, reason)
    return w


def definition(data):
    require('quality', edit=True)
    prod = _product(data.get('code'), quality=True)
    require('quality', edit=True, line_id=prod.line_id)
    name = _text(data.get('name'), 180)
    obj = db.session.scalar(select(CheckDefinition).where(CheckDefinition.item_id == prod.item_id,
                                                          CheckDefinition.name == name).with_for_update())
    if obj is None:
        if data.get('active') != '1':
            raise ValueError(tr('Unknown check.', 'فحص غير معروف.'))
        obj = CheckDefinition(item_id=prod.item_id, name=name)
        db.session.add(obj)
        before = None
    else:
        before = dict(active=obj.active, evidence=obj.evidence_required)
    obj.active = data.get('active') == '1'
    obj.evidence_required = False
    db.session.flush()
    audit('Quality check configuration', obj, before=before, after=dict(
        name=name, item=str(prod.item_id), active=obj.active, evidence=obj.evidence_required),
        reason=_text(data.get('remarks')), line_id=prod.line_id)


STANDARD = ('Packaging & label inspection', 'Finished product quality test', 'Batch documentation review')


def standards(b):
    names = {c.name.strip().casefold() for c in b.checks}
    return [name for name in STANDARD if name.casefold() not in names]


def add_standards(b):
    for name in standards(b):
        b.checks.append(QualityCheck(name=name, status='PENDING', evidence_required=False))


def inspection_state(c):
    return 'ON_HOLD' if c.inspection_hold else c.status


def inspections_passed(b):
    """Read the current result of every test, including independent retests."""
    return not standards(b) and all(inspection_state(c) == 'PASSED' for c in b.checks)


def _verification(b, check_hold=True):
    if check_hold and b.held:
        raise ValueError(tr('Active Quality hold. Investigate before clearing it.', 'يوجد حجز جودة. تحقق قبل رفعه.'))
    if not inspections_passed(b):
        raise ValueError(tr('Resolve pending or failed quality checks.',
                            'أكمل فحوصات الجودة المعلقة أو الراسبة.'))


def _clear(b):
    if b.status != 'COMPLETED' or not b.exp_date or b.exp_date <= today() or not b.item.is_active:
        raise ValueError(tr('Use a completed, active, unexpired lot.', 'اختر دفعة مكتملة ونشطة وسارية الصلاحية.'))
    _verification(b)
    if not b.location or not b.location.is_active or not b.location.warehouse or not b.location.warehouse.is_active:
        raise ValueError(tr('Storage location is inactive.', 'موقع التخزين غير نشط.'))


def release_locations_statement():
    """The shared lookup and write policy for a physical release destination."""
    from ..locations.selection import approved_aisle_clause
    physical = and_(Location.location_kind == 'PHYSICAL', ~Location.is_system,
                    or_(~Warehouse.is_rack_based, and_(Location.rack.is_not(None), Location.level.is_not(None))))
    return (select(Location).join(Warehouse).where(Location.is_active, Warehouse.is_active,
            destination_warehouse_clause(), or_(physical, approved_aisle_clause()))
            .options(joinedload(Location.warehouse)))


def _release_destination(location_id, warehouse_id=None):
    try:
        selected_location = _whole(location_id, minimum=1)
        selected_warehouse = _whole(warehouse_id, minimum=1) if warehouse_id is not None else None
    except ValueError:
        raise ValueError(tr('Select the actual Life warehouse and storage location for this release.',
                            'اختر مستودع سييرا لايف وموقع التخزين الفعلي لهذا الإفراج.')) from None
    query = release_locations_statement().where(Location.id == selected_location)
    if selected_warehouse is not None:
        query = query.where(Location.warehouse_id == selected_warehouse)
    location = db.session.scalar(query.with_for_update(of=(Location, Warehouse)))
    if not location:
        raise ValueError(tr('Select an active storage location belonging to the selected Life warehouse.',
                            'اختر موقع تخزين نشطاً تابعاً لمستودع سييرا لايف المحدد.'))
    return location


def _move_released(b, amount, data, reason):
    """Release into the canonical unallocated position on the same FG receipt.

    The existing system Quarantine warehouse owns this pending position only as
    a stock-control namespace. Warehouse staff select a real physical location
    in Pending Allocation. A request-supplied location never changes this route.
    """
    if not b.managed_quarantine:
        _route_legacy_quarantine(b, reason)
    rows = _positions([b])
    source, receipt = rows[b.inventory_position_id]
    from .pending_allocation import protected_pending_location, queue_release
    location = protected_pending_location(b.location)
    target = db.session.scalar(select(InventoryReceiptLocation).where(
        InventoryReceiptLocation.receipt_id == receipt.id,
        InventoryReceiptLocation.location_id == location.id).with_for_update())
    if target is None:
        target = InventoryReceiptLocation(receipt_id=receipt.id, location_id=location.id,
                                           location=location, quantity=0)
        db.session.add(target)
        db.session.flush([target])
    b.released_position, b.released_position_id = target, target.id
    before_source, before_target = int(source.quantity), int(target.quantity)
    if amount <= 0 or amount > getattr(source, '_flow_physical_quantity', 0) or source.id == target.id:
        raise ValueError(tr('Released quantity exceeds the physical Quarantine balance.',
                            'كمية الإفراج تتجاوز الرصيد الفعلي في الحجر.'))
    source.quantity = before_source - amount
    target.quantity = before_target + amount
    source.updated_at = target.updated_at = utcnow()
    db.session.add(StockActivity(activity_ref=reserve_serial_references('STA', 1)[0],
        inventory_receipt_id=receipt.id, item_id=b.item_id, activity_type='FG_RELEASE',
        source_reference=receipt.inventory_ref, reason=reason, performed_by=current_user.id,
        old_quantity=amount, new_quantity=amount, from_location_id=source.location_id,
        to_location_id=target.location_id,
        activity_metadata={'batch_id': str(b.id), 'batch': b.batch_number, 'quantity': amount,
            'source_position_id': str(source.id), 'destination_position_id': str(target.id),
            'destination_state': 'PENDING_ALLOCATION',
            'quarantine_before': before_source, 'quarantine_after': int(source.quantity),
            'pending_before': before_target, 'pending_after': int(target.quantity)}))
    queue_release(b, receipt, b.released_qty + amount)


def _route_legacy_quarantine(b, reason):
    """Adopt the new release route without moving already released stock.

    Historical lots retained all quantities at one physical position. Convert
    only their still-controlled balance when a new release is requested; prior
    released/ready/dispatched stock keeps its original physical position.
    """
    rows = _positions([b])
    old, receipt = rows[b.inventory_position_id]
    location = _quarantine_location()
    if old.location_id == location.id:
        raise ValueError('Historical Quarantine position requires reconciliation before release.')
    target = db.session.scalar(select(InventoryReceiptLocation).where(
        InventoryReceiptLocation.receipt_id == receipt.id,
        InventoryReceiptLocation.location_id == location.id).with_for_update())
    if target is not None and target.quantity:
        raise ValueError('Historical Quarantine position already contains stock. Review its lineage.')
    if target is None:
        target = InventoryReceiptLocation(receipt_id=receipt.id, location_id=location.id,
                                           location=location, quantity=0)
        db.session.add(target)
        db.session.flush([target])
    remaining = b.produced_qty - b.released_qty
    old.quantity = b.released_qty - b.dispatched_qty
    target.quantity = remaining
    b.inventory_position = target
    b.inventory_position_id = target.id
    b.location, b.location_id = location, location.id
    b.managed_quarantine = True
    b.released_position = old if b.released_qty else None
    b.released_position_id = old.id if b.released_qty else None
    db.session.add(StockActivity(activity_ref=reserve_serial_references('STA', 1)[0],
        inventory_receipt_id=receipt.id, item_id=b.item_id, activity_type='FG_QUARANTINE_ROUTED',
        source_reference=receipt.inventory_ref, reason=reason, performed_by=current_user.id,
        old_quantity=remaining, new_quantity=remaining, from_location_id=old.location_id,
        to_location_id=target.location_id, activity_metadata={'batch_id': str(b.id),
            'quantity': remaining, 'previously_released': b.released_qty,
            'previously_dispatched': b.dispatched_qty, 'legacy_position_id': str(old.id)}))
    db.session.flush()
    _positions([b])


def inspect(b, data):
    require('quality', edit=True, line_id=b.line_id)
    if b.status != 'COMPLETED' or b.is_run or b.quarantine_qty <= 0:
        raise ValueError(tr('Select a completed lot.', 'اختر دفعة مكتملة.'))
    action = data.get('action')
    reason = _text(data.get('remarks'), required=action != 'test')
    if 'document_id' in data:
        raise ValueError('Use the inspection result and notes.')
    add_standards(b)
    before, extra = _state(b), {}
    obj = None
    if action == 'hold' and not b.held:
        b.held, label = True, 'Quality hold'
    elif action == 'clear' and b.held:
        _verification(b, check_hold=False)
        b.held, label = False, 'Quality hold cleared'
    elif action in ('investigate', 'qa_rework'):
        label = 'Quality investigation' if action == 'investigate' else 'Quality rework'
    elif action == 'estimate':
        b.expected_release_date = _date(data.get('estimate'))
        label = 'Quality estimate updated'
    elif action == 'add_check':
        name = _text(data.get('name'), 180)
        if any(c.name.casefold() == name.casefold() for c in b.checks):
            raise ValueError(tr('Use the existing check to record a retest.', 'سجل إعادة الاختبار ضمن الفحص الحالي.'))
        obj = QualityCheck(name=name, evidence_required=False)
        b.checks.append(obj)
        extra.update(name=name, evidence=obj.evidence_required)
        label = 'Quality test pending'
    elif action == 'test':
        key = str(data.get('check_id'))
        obj = next((c for c in b.checks if (str(c.id) if c.id else 'standard-' + str(STANDARD.index(c.name))) == key), None)
        result = data.get('result')
        if not obj or result not in ('PASSED','FAILED','ON_HOLD','PENDING'):
            raise ValueError('Select an inspection and a result.')
        previous = inspection_state(obj)
        before.update(test=obj.name, result=obj.result, test_status=previous, document=str(obj.document_id or ''))
        obj.status = 'PENDING' if result == 'ON_HOLD' else result
        obj.inspection_hold = result == 'ON_HOLD'
        obj.result = reason
        obj.checked_at, obj.checked_by = utcnow(), current_user.id
        extra.update(test=obj.name, test_status=result, document=str(obj.document_id or ''))
        label = 'Quality test ' + result.lower()
        reason = f'{obj.name} · {previous} → {result}' + (' · ' + reason if reason else '')
    else:
        raise ValueError(tr('Invalid quality action.', 'إجراء جودة غير صالح.'))
    if action in ('investigate', 'qa_rework', 'estimate', 'test', 'add_check', 'hold'):
        _invalidate_approval(b, label)
    _record(b, label, before, reason, obj=obj, extra=extra)


def _invalidate_approval(b, label):
    from sqlalchemy import update
    db.session.execute(update(QualityApproval).where(QualityApproval.batch_id == b.id,
        QualityApproval.voided_at.is_(None), QualityApproval.parts.any(
            QualityApprovalPart.used_qty < QualityApprovalPart.approved_qty))
        .values(voided_at=utcnow(), void_reason=label))


def outstanding_approvals():
    """Live authorization balances. Opening stock has a single unassigned part."""
    return (select(QualityApprovalPart).join(QualityApproval)
        .where(QualityApproval.voided_at.is_(None),
               QualityApprovalPart.used_qty < QualityApprovalPart.approved_qty))


def _lock_qa_context(b):
    """The batch lock fences edits and check inserts, share-lock current test and storage state."""
    active = db.session.scalar(select(Item.id).select_from(Item)
        .join(Location, Location.id == b.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(Item.id == b.item_id, Item.is_active, Location.is_active, Warehouse.is_active)
        .with_for_update(read=True))
    if not active:
        raise ValueError(tr('Review the active product and storage location.', 'راجع المنتج النشط وموقع التخزين.'))
    if b.managed_quarantine and b.released_position_id:
        active = db.session.scalar(select(Location.id).join(Warehouse).join(InventoryReceiptLocation,
            InventoryReceiptLocation.location_id == Location.id)
            .where(InventoryReceiptLocation.id == b.released_position_id, Location.is_active, Warehouse.is_active)
            .with_for_update(read=True))
        if not active:
            raise ValueError(tr('Review the release position.', 'راجع موقع الإفراج.'))
    list(db.session.scalars(select(QualityCheck).where(QualityCheck.batch_id == b.id)
        .order_by(QualityCheck.id).with_for_update(read=True).execution_options(populate_existing=True)))
    if not inspections_passed(b):
        raise ValueError('Pass all three standard inspections and every extra check before release.')
    if b.expected_release_date and b.expected_release_date > today():
        raise ValueError('The quarantine period has not ended.')
    _clear(b)


def decide(b, data):
    """Record a precise QA authorization or spend it once in Pending Allocation."""
    from collections import defaultdict
    from . import materials
    from ..procurement.confirmation_rules import idempotency_key
    serialize()
    key = idempotency_key(data.get('request_key'))
    # Callers outside batch_action must pass the same live scope and revision checks.
    b = read_batch(b.id, 'release', edit=True, revision=data.get('revision'), request_key=key)
    step = data.get('step')
    if step not in ('approve', 'release', 'reject'):
        raise ValueError(tr('Choose QA Approved, Release to Inventory or Reject.',
                            'اختر تأكيد الإفراج أو الإفراج للمخزون أو الرفض.'))
    fields = {k: str(v) for k, v in data.items()
              if k.startswith(('release', 'reject')) or k in ('step', 'revision', 'remarks', 'verified')}
    digest = sha256(json.dumps([str(b.id), str(current_user.id), fields],
                    sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    for model in (QualityApproval, QualityDecision):
        prior = db.session.scalar(select(model).where(model.request_key == key))
        if prior:
            if prior.batch_id != b.id or prior.approver_id != current_user.id or prior.payload_sha256 != digest:
                raise ValueError('This Quality decision key belongs to another submission. Refresh the batch.')
            return prior
    if b.status != 'COMPLETED' or b.is_run or b.quarantine_qty <= 0:
        raise ValueError(tr('No units remain in quarantine.', 'لا توجد وحدات متبقية في الحجر.'))
    before = _state(b)
    reason = _text(data.get('remarks'))
    verified = data.get('verified') in ('1', True)
    parts = b.allocations if b.slot_id or b.production_order_id else []
    if not parts and (b.slot_id or b.production_order_id):
        raise ValueError('Review the missing production allocation.')
    works = _works([a.work_id for a in parts], role='release') if parts else {}
    if parts:
        list(db.session.scalars(select(BatchAllocation).where(BatchAllocation.batch_id == b.id)
            .order_by(BatchAllocation.id).with_for_update().execution_options(populate_existing=True)))
    locked = outstanding_approvals().where(QualityApproval.batch_id == b.id).order_by(
        QualityApproval.id, QualityApprovalPart.id).with_for_update().execution_options(populate_existing=True)
    available, by_part = defaultdict(int), defaultdict(list)
    for row in db.session.scalars(locked):
        available[row.allocation_id] += row.approved_qty - row.used_qty
        by_part[row.allocation_id].append(row)
    amounts, breakdown, plus_total, rejected = {}, {}, 0, 0
    for part in parts or [b]:
        aid = part.id if parts else None
        suffix = '_' + str(aid) if parts else ''
        balance = part.produced_qty - part.rejected_qty - part.released_qty
        approved = available[aid]
        if approved > balance:
            raise ValueError('Review the QA balance for this allocation.')
        limit = approved if step == 'release' else balance - approved
        plus = _whole(data.get('release' + suffix) or 0, 0 if step == 'reject' else limit)
        minus = _whole(data.get('reject' + suffix) or 0, 0 if step == 'release' else limit - plus)
        amounts[aid] = plus
        plus_total += plus
        rejected += minus
        breakdown[str(aid) if aid else ('direct' if b.direct_output else 'opening')] = [plus if step == 'release' else 0, minus]
    if not 0 < plus_total + rejected <= b.quarantine_qty or (step != 'reject' and not plus_total):
        raise ValueError(tr('Enter a quantity within the available balance.', 'أدخل كمية ضمن الرصيد المتاح.'))
    source, receipt = _position(b)
    if plus_total:
        _lock_qa_context(b)
        if not verified:
            raise ValueError(tr('Verify Quality checks and confirm the requested quantity.',
                                'تحقق من فحوصات الجودة وأكد الكمية المطلوبة.'))
        reserved = sum(available.values()) if step == 'approve' else 0
        if plus_total + reserved > getattr(source, '_flow_physical_quantity', 0):
            raise ValueError('The physical quarantine balance is insufficient.')
    evidence = [dict(check=str(c.id), status=c.status, document=str(c.document_id or ''), result=c.result)
                for c in b.checks]
    approval = None
    if step == 'approve':
        approval = QualityApproval(batch_id=b.id, request_key=key, payload_sha256=digest,
            approver_id=current_user.id, revision=b.revision, remarks=reason,
            evidence=dict(checks=evidence, verified=verified, batch=b.batch_number, receipt=str(receipt.id),
                          item=str(b.item_id), mfg=str(b.mfg_date), expiry=str(b.exp_date)),
            parts=[QualityApprovalPart(allocation_id=aid, approved_qty=qty)
                   for aid, qty in amounts.items() if qty])
        db.session.add(approval)
        _record(b, 'Quality release approved', before, reason, obj=approval,
                extra=dict(approved=plus_total, verified=True, quantities={str(k or 'opening'):v for k,v in amounts.items()}))
        if not rejected:
            return approval
        before = _state(b)
    released = plus_total if step == 'release' else 0
    if released:
        _move_released(b, released, data, reason)
    for part in parts:
        plus, minus = breakdown[str(part.id)]
        part.released_qty += plus
        part.rejected_qty += minus
        works[part.work_id].produced -= minus
    b.released_qty += released
    b.rejected_qty += rejected
    decision = QualityDecision(batch_id=b.id, request_key=key, payload_sha256=digest,
        released_qty=released, rejected_qty=rejected, remaining_qty=b.quarantine_qty, verified=verified,
        approver_id=current_user.id, remarks=reason, breakdown=breakdown, evidence=evidence)
    db.session.add(decision)
    db.session.flush()
    if released:
        for aid, qty in amounts.items():
            for row in by_part[aid]:
                if not qty:
                    break
                take = min(qty, row.approved_qty - row.used_qty)
                row.used_qty += take
                qty -= take
                db.session.add(QualityApprovalUse(part_id=row.id, decision_id=decision.id, qty=take))
            if qty:
                raise ValueError('The approved balance changed. Refresh this batch.')
    if rejected and works:
        materials.reconcile(list(works))
    if works:
        from .sales import sync_sales_quantities
        sync_sales_quantities(list(works))
    _record(b, 'Quality release' if released else 'Quality rejection', before, reason, obj=decision,
            extra={'release': released, 'reject': rejected, 'remaining': b.quarantine_qty,
                   'verified': verified, 'pending_allocation': released})
    return approval or decision


def stock_change(allocation_id, work_id, *, ready_delta=0, dispatch_delta=0, reason):
    return bulk_stock_change([(allocation_id, work_id, ready_delta, dispatch_delta, reason)])[0]


def bulk_stock_change(rows, *, position_selections=None):
    """Lock in stable order. A pick must be released, then staged, then dispatched."""
    from .common import serialize
    serialize()
    rows = list(rows)
    if not rows or len({r[0] for r in rows}) != len(rows):
        raise ValueError(tr('Enter one quantity per allocation.', 'أدخل كمية واحدة لكل تخصيص.'))
    require('shipping', edit=True)
    works = _works({r[1] for r in rows}, role='shipping')
    picks = {a.id: a for a in db.session.scalars(select(BatchAllocation)
             .where(BatchAllocation.id.in_([r[0] for r in rows]), BatchAllocation.work_id.in_(works))
             .order_by(BatchAllocation.id).with_for_update().execution_options(populate_existing=True))}
    lots = {b.id: b for b in db.session.scalars(select(Batch)
            .where(Batch.id.in_({a.batch_id for a in picks.values()}), visible_batches('shipping'))
            .options(selectinload(Batch.allocations), selectinload(Batch.checks),
                     joinedload(Batch.item).joinedload(Item.uom), joinedload(Batch.location).joinedload(Location.warehouse),
                     joinedload(Batch.released_position).joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))
            .order_by(Batch.id).with_for_update(of=Batch).execution_options(populate_existing=True))}
    positions = _positions(list(lots.values()))
    changes = []
    for aid, wid, ready_delta, dispatch_delta, reason in rows:
        w = works[wid]
        require('shipping', edit=True, line_id=w.line_id)
        if (not isinstance(ready_delta, int) or not isinstance(dispatch_delta, int) or
                not (ready_delta or dispatch_delta) or dispatch_delta < 0 or
                (dispatch_delta > 0 and ready_delta != -dispatch_delta)):
            raise ValueError(tr('Invalid stock movement.', 'حركة مخزون غير صالحة.'))
        a = picks.get(aid)
        if not a or a.work_id != w.id:
            abort(404)
        b = lots.get(a.batch_id)
        if not b or b.item_id != w.item_id or b.line_id != w.line_id:
            abort(403)
        if ready_delta > 0 or dispatch_delta > 0:
            _clear(b)
            if w.status in ('SETUP', 'CANCELLED', 'REJECTED'):
                raise ValueError(tr('Order is blocked.', 'الطلب محظور.'))
        new_ready = a.ready_qty + ready_delta
        new_sent = a.dispatched_qty + dispatch_delta
        if new_ready < 0 or new_ready + new_sent > min(a.released_qty, w.confirmed):
            raise ValueError(tr('Quantity exceeds released or staged stock.', 'الكمية تتجاوز المتاح أو المجهز.'))
        changes.append((b, a, new_ready, new_sent, dispatch_delta, _text(reason)))
    physical = {b.id: _physical_positions(b, positions) for b in lots.values()}
    prospective = {b.id: b.ready_qty for b in lots.values()}
    dispatched = {b.id: 0 for b in lots.values()}
    needs_physical = set()
    for b, a, ready, sent, delta, reason in changes:
        prospective[b.id] += ready - a.ready_qty
        dispatched[b.id] += delta
        if ready > a.ready_qty or delta:
            needs_physical.add(b.id)
    for b in lots.values():
        if b.id in needs_physical and prospective[b.id] + dispatched[b.id] > sum(int(getattr(p, '_flow_pickable_quantity', 0)) for p, _ in physical[b.id]):
            raise ValueError('Allocate released stock to physical warehouse locations before staging or dispatch.')
    for b, a, new_ready, new_sent, delta, reason in changes:
        before = dict(ready=a.ready_qty, dispatched=a.dispatched_qty)
        a.ready_qty, a.dispatched_qty = new_ready, new_sent
        if delta:
            remaining = delta
            exact = dict((position_selections or {}).get(a.id, ()))
            if position_selections is not None and sum(exact.values()) != delta:
                raise ValueError('Exact dispatch source quantities no longer reconcile with the selected batch.')
            for pos, receipt in physical[b.id]:
                if not remaining:
                    break
                old = int(pos.quantity)
                live = int(getattr(pos, '_flow_pickable_quantity', 0))
                taken = exact.get(pos.id, 0) if position_selections is not None else min(live, remaining)
                if taken > live or taken > remaining:
                    raise ValueError('A selected source position no longer has the required eligible stock.')
                if not taken:
                    continue
                pos.quantity = old - taken
                pos._flow_physical_quantity -= taken
                pos._flow_pickable_quantity = live - taken
                remaining -= taken
                _movement(b, receipt, 'FG_DISPATCH', old, int(pos.quantity), reason, location_id=pos.location_id)
            if remaining:
                raise ValueError('Insufficient physically allocated finished stock.')
        b.revision += 1
        audit('Finished goods dispatched' if delta else 'Finished goods allocation', a,
              before=before, after=dict(ready=new_ready, dispatched=new_sent, batch=b.batch_number),
              reason=reason, work_id=a.work_id, line_id=b.line_id)
    db.session.flush()
    return [row[1] for row in changes]


# Register the shop floor views with the existing Sierra Life blueprint.
from . import floor_routes  # noqa: E402,F401
