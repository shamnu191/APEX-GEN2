"""Production planner. The ProductionLine row serializes time and capacity decisions.

No scheduling action changes a customer's commitments. A new or amended
slot that cannot meet the approved schedules remains a proposal.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

from flask import abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func, or_, select, exists
from sqlalchemy.orm import joinedload

from ...core.timezone import utcnow
from ...extensions import db
from ..items.models import Item
from . import bp
from .common import audit, can, page, require, scope, tr, work_for, work_scope
from .master_models import ProductionLine
from .models import Work, Child, Schedule
from .planning_models import LineBlock, LineLimits, Shift, Slot, SlotPart


DAY = timedelta(days=1)
ACTIVE = ('CONFIRMED', 'RUNNING')
BOOKED = (*ACTIVE, 'DONE')
READ = ('planner', 'production', 'reports')
BLOCKS = ('HOLIDAY', 'MAINTENANCE', 'COMMITMENT', 'UNAVAILABLE', 'CHANGEOVER')


def _tz():
    return ZoneInfo(current_app.config.get('APP_TIMEZONE') or 'Asia/Riyadh')


def _number(raw, maximum=9223372036854775807, minimum=1):
    value = str(raw or '').strip()
    if not value.isdecimal() or len(value) > 19 or not minimum <= int(value) <= maximum:
        raise ValueError(tr('Enter a valid whole number.', 'أدخل عدداً صحيحاً صالحاً.'))
    return int(value)


def _date(raw):
    try:
        value = date.fromisoformat(str(raw))
        if 1900 <= value.year <= 9900:
            return value
    except ValueError:
        pass
    raise ValueError(tr('Select a valid date.', 'حدد تاريخاً صحيحاً.'))


def _stamp(day):
    return datetime.combine(day, time.min, tzinfo=_tz())


def _times(data):
    def parse(key):
        try:
            value = datetime.strptime(str(data.get(key)), '%Y-%m-%dT%H:%M')
            moment = value.replace(tzinfo=_tz()).astimezone(timezone.utc)
            if 1900 <= value.year <= 9900 and moment.astimezone(_tz()).replace(tzinfo=None) == value:
                return moment
        except (ValueError, OverflowError):
            pass
        raise ValueError(tr('Enter a valid local date and time.', 'أدخل تاريخاً ووقتاً محليين صالحين.'))
    start, end = parse('start'), parse('end')
    if end <= start:
        raise ValueError(tr('Finish must follow start.', 'يجب أن تكون النهاية بعد البداية.'))
    return start, end


def _line(line_id, edit=True):
    if edit:
        require('planner', edit=True, line_id=line_id)
    q = select(ProductionLine).where(ProductionLine.id == line_id, scope(ProductionLine.id))
    line = db.session.scalar(q.with_for_update().execution_options(populate_existing=True))
    if not line:
        abort(404)
    if not line.active:
        raise ValueError(tr('Production line inactive.', 'خط الإنتاج غير نشط.'))
    return line


def slot_parts(slot):
    return dict(db.session.execute(select(SlotPart.work_id, SlotPart.qty)
                                    .where(SlotPart.slot_id == slot.id)).all())


def slot_boms(slot):
    return dict(db.session.execute(select(SlotPart.work_id, SlotPart.bom_id)
                                    .where(SlotPart.slot_id == slot.id)).all())


def _allocated(ids, excluding=None):
    from .production_order_models import ProductionOrder
    q = select(SlotPart.work_id, func.sum(SlotPart.qty)).join(Slot).where(
        Slot.status.in_(ACTIVE), SlotPart.work_id.in_(ids),
        ~exists(select(ProductionOrder.id).where(ProductionOrder.slot_id==Slot.id, ProductionOrder.status!='CANCELLED')))
    if excluding:
        q = q.where(Slot.id != excluding)
    return {key:int(qty) for key, qty in db.session.execute(q.group_by(SlotPart.work_id))}


def committed_qty(work_id):
    from .production_orders import active_work_qty
    return _allocated([work_id]).get(work_id, 0) + int(active_work_qty([work_id]).get(work_id, 0))


def _shifts(shifts, start, end):
    day = start.astimezone(_tz()).date() - DAY
    while day <= end.astimezone(_tz()).date():
        for shift in shifts:
            if day.weekday() == shift.weekday:
                left = _stamp(day) + timedelta(minutes=shift.minute)
                right = left + timedelta(minutes=shift.duration)
                if left < end and right > start:
                    yield left, right, shift
        day += DAY


class Window:
    """Batch load calendar facts for a bounded interval. Unshared capacity is anonymous."""
    def __init__(self, lines, start, end):
        self.limits, self.shifts, self.blocks, self.busy = {}, defaultdict(list), defaultdict(list), defaultdict(list)
        ids = list(lines)
        if not ids:
            return
        for r in db.session.scalars(select(LineLimits).where(LineLimits.line_id.in_(ids))):
            self.limits[r.line_id] = r
        for r in db.session.scalars(select(Shift).where(Shift.line_id.in_(ids), Shift.active).order_by(Shift.weekday, Shift.minute)):
            self.shifts[r.line_id].append(r)
        for r in db.session.scalars(select(LineBlock).where(
            LineBlock.line_id.in_(ids), LineBlock.active, LineBlock.start_at < end + DAY, LineBlock.end_at > start - DAY
        ).order_by(LineBlock.start_at)):
            self.blocks[r.line_id].append(r)
        for r in db.session.scalars(select(Slot).where(
            Slot.line_id.in_(ids), Slot.status.in_(BOOKED), Slot.start_at < end + DAY * 2,
            or_(Slot.end_at > start - DAY * 2, Slot.finished_at > start - DAY * 2, Slot.status == 'RUNNING')
        ).order_by(Slot.start_at)):
            self.busy[r.line_id].append(r)

    def obstacles(self, line, ignore=None):
        limit = self.limits.get(line)
        gap = timedelta(minutes=limit.changeover if limit else 0)
        for b in self.blocks[line]:
            yield b.start_at, b.end_at, b.kind
        for s in self.busy[line]:
            if s.id != ignore:
                actual = utcnow() if s.status == 'RUNNING' else (s.finished_at or s.end_at)
                yield s.start_at - gap, max(s.end_at, actual) + gap, 'CONFLICT'

    def conflict(self, line, start, end, qty, ignore=None):
        limits = self.limits.get(line)
        if limits and ((limits.min_qty and qty < limits.min_qty) or (limits.max_qty and qty > limits.max_qty)):
            return 'BATCH_LIMIT'
        if not self.shifts[line]:
            return 'NO_SHIFTS'
        bounds = next(((a,b) for a,b,_ in _shifts(self.shifts[line], start, end) if a <= start and end <= b), None)
        if not bounds:
            return 'OUTSIDE'
        for a,b,kind in self.obstacles(line, ignore):
            if a < end and start < b:
                return kind
        if limits and limits.capacity:
            a,b = bounds
            used = sum(s.qty for s in self.busy[line] if s.id != ignore and s.start_at < b and a < s.end_at)
            if used + qty > limits.capacity:
                return 'CAPACITY'
        return None

    def suggest(self, line, start, end, qty, ignore):
        duration = end - start
        stop = start + DAY * 31
        obstacles = sorted(self.obstacles(line, ignore))
        for left,right,_ in _shifts(self.shifts[line], start, stop):
            candidate = max(left.astimezone(timezone.utc), start)
            for a,b,_ in obstacles:
                if a >= candidate + duration:
                    break
                candidate = max(candidate, b)
            if candidate + duration <= min(right, stop) and not self.conflict(line, candidate, candidate + duration, qty, ignore):
                yield candidate, candidate + duration


def _labels():
    return {
        'CONFLICT': tr('Slot or changeover conflict', 'تعارض الحجز أو التجهيز'),
        'NO_SHIFTS': tr('Set working shifts first', 'حدد الورديات أولاً'),
        'BATCH_LIMIT': tr('Outside batch limits', 'خارج حدود الدفعة'),
        'OUTSIDE': tr('Outside one working shift', 'خارج الوردية المحددة'),
        'CAPACITY': tr('Shift capacity exceeded', 'تجاوز سعة الوردية'),
        'UNAVAILABLE': tr('Unavailable', 'غير متاح'),
        'CHANGEOVER': tr('Changeover', 'تجهيز الخط'),
        'COMMITMENT': tr('Other commitment', 'التزام آخر'),
        'HOLIDAY': tr('Holiday', 'إجازة'),
        'MAINTENANCE': tr('Maintenance', 'صيانة'),
        'PROPOSED': tr('Proposed', 'مقترح'),
        'CONFIRMED': tr('Confirmed', 'مؤكد'),
        'RUNNING': tr('Under production', 'قيد الإنتاج'),
        'DONE': tr('Completed', 'مكتمل'),
        'CANCELLED': tr('Cancelled', 'ملغى'),
        'LATE': tr('Delayed', 'متأخر'),
        'APPROVAL': tr('Request a customer schedule revision first', 'اطلب تعديل موعد العميل أولاً'),
        'SUPPLY': tr('Needs materials', 'مواد مطلوبة'),
        'READY': tr('Materials ready', 'المواد جاهزة'),
        'HOLD': tr('Quality hold', 'إيقاف الجودة'),
        'QUARANTINE': tr('Quarantine', 'الحجر'),
    }


def _snapshot(row):
    return {c.name:(str(v) if v is not None else None) for c in row.__table__.columns
            for v in [getattr(row,c.name)]}


def _record(slot, before, parts, reason):
    db.session.flush()
    for work_id in parts:
        audit('Production slot ' + slot.status.lower(), slot, before, {**_snapshot(slot),
              'allocations':{str(k):v for k,v in parts.items()}}, reason, work_id=work_id, line_id=slot.line_id)


def _validate_allocations(line, parts, slot_id, end, enforce=True, *, bom_ids=None, production_order=None):
    """Apply production against approved quantities from earliest deadline first."""
    works = list(db.session.scalars(select(Work).where(Work.id.in_(parts), work_scope())
                 .order_by(Work.id).with_for_update().execution_options(populate_existing=True)))
    if len(works) != len(parts):
        abort(404)
    versions=bom_ids if bom_ids is not None else {w.id:w.bom_id for w in works}
    if len({(w.po_id, w.item_id, versions.get(w.id)) for w in works}) != 1 or any(
        w.line_id != line or w.status in ('CANCELLED','REJECTED','SETUP') or not versions.get(w.id) or w.error for w in works
    ):
        raise ValueError(tr('Select eligible items from the same order, line, product and BOM.', 'اختر نفس الطلب والخط والمنتج والتركيبة.'))
    dates = defaultdict(list)
    for r in db.session.scalars(select(Schedule).where(Schedule.work_id.in_(parts), Schedule.status == 'APPROVED')
                                .order_by(Schedule.due_date, Schedule.id)):
        dates[r.work_id].append(r)
    from .production_order_models import ProductionOrder
    from .production_orders import active_work_qty
    modern = active_work_qty(parts)
    if production_order is not None:
        modern[production_order.work_id] = max(0, int(modern.get(production_order.work_id, 0)) - production_order.remaining)
    bookings = defaultdict(list)
    for work_id, due_at, qty in db.session.execute(select(SlotPart.work_id, Slot.end_at, SlotPart.qty)
            .join(Slot).where(SlotPart.work_id.in_(parts), Slot.status.in_(ACTIVE), Slot.id != slot_id,
                ~exists(select(ProductionOrder.id).where(ProductionOrder.slot_id == Slot.id)))):
        bookings[work_id].append((due_at, qty))
    for w in works:
        plan = sorted(bookings[w.id] + [(end, parts[w.id])])
        if sum(q for _,q in plan) + w.produced + int(modern.get(w.id, 0)) > w.confirmed:
            raise ValueError(tr('Quantity exceeds uncommitted work. Review earlier production commitments or explicitly select the Pending Production order for this timing slot.',
                                'الكمية تتجاوز المتبقي غير المحجوز. راجع التزامات الإنتاج أو حدد أمر الإنتاج المعلق لهذا الموعد.'))
        if not enforce:
            continue
        if production_order is not None:
            if production_order.schedule.status != 'APPROVED' or end.astimezone(_tz()).date() > production_order.schedule.due_date:
                raise ValueError(_labels()['APPROVAL'])
            continue
        produced = w.produced
        for finish,units in plan:
            # Compare the first piece assigned to this slot against the next commitment.
            remaining = produced
            next_due = None
            for s in dates[w.id]:
                if remaining < s.qty:
                    next_due = s.due_date
                    break
                remaining -= s.qty
            if not next_due or finish.astimezone(_tz()).date() > next_due:
                raise ValueError(_labels()['APPROVAL'])
            produced += units
    return {w.id:w for w in works}


def _get_slot(slot_id, lock=False):
    q = select(Slot).join(Work, Work.id == Slot.work_id).where(Slot.id == slot_id, work_scope())
    if lock:
        q = q.with_for_update(of=Slot).execution_options(populate_existing=True)
    slot = db.session.scalar(q)
    if not slot:
        abort(404)
    return slot


def _linked_order(slot_id, *, lock=False):
    from .production_order_models import ProductionOrder
    statement = select(ProductionOrder).where(ProductionOrder.slot_id == slot_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return db.session.scalar(statement)


def _timing_order(data, slot, parts, before):
    """Only an explicitly selected permanent order can share a timing slot.

    No quantity/name inference or recipe replacement is permitted. An existing
    confirmed slot must already carry the order's original BOM snapshot.
    """
    from .production_order_models import ProductionOrder
    linked = _linked_order(slot.id, lock=True) if slot.id else None
    supplied = str(data.get('production_order_id') or '').strip()
    if linked and supplied and _number(supplied) != linked.id:
        raise ValueError('This slot already belongs to a production order. Cancel its timing slot before selecting another order.')
    if not linked and not supplied:
        return None
    order = linked or db.session.scalar(select(ProductionOrder).join(Work, Work.id == ProductionOrder.work_id)
        .where(ProductionOrder.id == _number(supplied), work_scope()).with_for_update(of=ProductionOrder))
    if not order:
        abort(404)
    require('production', edit=True, line_id=order.line_id)
    if order.status != 'PENDING' or order.line_id != slot.line_id or parts != {order.work_id: order.qty}:
        raise ValueError('Select a Pending Production order for this exact work, production line and quantity.')
    if order.slot_id is not None and order.slot_id != slot.id:
        raise ValueError('The production order already has a timing slot. Review that saved slot first.')
    if slot.id is not None:
        from .production_models import Batch
        if db.session.scalar(select(Batch.id).where(Batch.slot_id == slot.id).limit(1)):
            raise ValueError('This slot already has production history. Review its original batch; no production order was linked.')
    if before and before['status'] == 'CONFIRMED' and slot_boms(slot) != {order.work_id: order.bom_id}:
        raise ValueError('The confirmed slot has a different original BOM. Its recipe and production bookings were not changed.')
    return order


def start_slot(slot_id, work_id, qty, *, production_order=None):
    slot = _get_slot(slot_id)
    require('production', edit=True, line_id=slot.line_id)
    _line(slot.line_id, edit=False)
    slot = _get_slot(slot_id, lock=True)
    now = utcnow()
    if slot.status != 'CONFIRMED' or slot.work_id != int(work_id) or slot.qty != int(qty):
        raise ValueError(tr('Confirm a slot for the planned batch quantity first.', 'أكد موعد الكمية المخطط لها أولاً.'))
    if now < slot.start_at or now >= slot.end_at:
        raise ValueError(tr('Outside the confirmed slot. Ask the planner to revise it.', 'خارج الموعد المؤكد. اطلب تعديله.'))
    if db.session.scalar(select(Slot.id).where(Slot.line_id == slot.line_id, Slot.status == 'RUNNING').limit(1)):
        raise ValueError(tr('Another batch is running on this line.', 'توجد دفعة أخرى على هذا الخط.'))
    parts = slot_parts(slot)
    linked = _linked_order(slot.id)
    if linked is not None and (production_order is None or linked.id != production_order.id):
        raise ValueError('This timing slot belongs to Pending Production. Start its saved production order.')
    if production_order is not None and (parts != {production_order.work_id: production_order.qty} or
            slot_boms(slot) != {production_order.work_id: production_order.bom_id} or
            production_order.line_id != slot.line_id):
        raise ValueError('Review the production order and the original BOM of the selected timing slot.')
    _validate_allocations(slot.line_id, parts, slot.id, slot.end_at,bom_ids=slot_boms(slot),production_order=production_order)
    problem = Window([slot.line_id], slot.start_at, slot.end_at).conflict(
        slot.line_id, slot.start_at, slot.end_at, slot.qty, slot.id)
    if problem:
        raise ValueError(_labels()[problem])
    before = _snapshot(slot)
    slot.started_at, slot.status, slot.version = now, 'RUNNING', slot.version + 1
    _record(slot, before, parts, None)
    return slot


def finish_slot(slot_id):
    slot = _get_slot(slot_id, lock=True)
    require('production', edit=True, line_id=slot.line_id)
    if slot.status != 'RUNNING':
        raise ValueError(tr('The slot is not in production.', 'لا يتم الإنتاج حالياً في هذا الموعد.'))
    before = _snapshot(slot)
    slot.finished_at, slot.status, slot.version = utcnow(), 'DONE', slot.version + 1
    _record(slot, before, slot_parts(slot), None)


def _ok(line_id, start=None, out=None):
    db.session.commit()
    if request.is_json:
        return jsonify(ok=True, result=out)
    flash(tr('Production plan updated.', 'تم تحديث خطة الإنتاج.'), 'success')
    return redirect(url_for('flow.production_schedule_history', line_id=line_id, day=start.astimezone(_tz()).date() if start else None,
                            view=request.args.get('view','week'), _anchor=None if start else 'cal-setup'))


def _data():
    if not request.is_json:
        return request.form
    obj = request.get_json()
    if not isinstance(obj, dict):
        abort(400)
    return obj


def _reason(data, mandatory=True):
    value = str(data.get('reason') or '').strip()
    if mandatory and not value:
        raise ValueError(tr('Enter a reason for the change.', 'أدخل سبب التغيير.'))
    return value[:500]


def _unchanged(row, data):
    if str(row.version if row else 0) != str(data.get('version')):
        raise ValueError(tr('This record changed. Refresh and review it again.', 'تغير السجل. حدّث الصفحة وراجعه.'))


def _new_shifts(data, line_id):
    def minute(raw):
        try:
            t = datetime.strptime(str(raw), '%H:%M')
        except ValueError:
            raise ValueError(tr('Enter shift hours.', 'حدد ساعات الوردية.')) from None
        return 60*t.hour + t.minute
    begin, finish = minute(data.get('from')), minute(data.get('until'))
    duration = (finish - begin) % 1440 or 1440
    days = data.get('days') if request.is_json else data.getlist('days')
    label = str(data.get('label') or '').strip()[:100]
    if not isinstance(days,list) or not days or not label or len(days) > 7:
        raise ValueError(tr('Enter the shift name and working days.', 'حدد اسم الوردية وأيام العمل.'))
    existing = db.session.scalars(select(Shift).where(Shift.line_id == line_id, Shift.active))
    periods = [(s.weekday*1440 + s.minute,s.duration) for s in existing]
    for day in sorted({_number(str(n),6,0) for n in days}):
        offset = day*1440 + begin
        if any(offset < a+p+b and a+p < offset+duration for a,b in periods for p in (-10080,0,10080)):
            raise ValueError(tr('A shift overlaps existing working hours.', 'تتداخل الوردية مع ساعات العمل.'))
        yield Shift(line_id=line_id, weekday=day, minute=begin, duration=duration, label=label)


@bp.post('/planning/calendar/<int:line_id>')
def planning_calendar(line_id):
    _line(line_id)
    data = _data()
    reason, action = _reason(data), data.get('action')
    if action == 'limits':
        limits = db.session.scalar(select(LineLimits).where(LineLimits.line_id == line_id))
        _unchanged(limits, data)
        before = _snapshot(limits) if limits else None
        if not limits:
            limits = LineLimits(line_id=line_id)
            db.session.add(limits)
        else:
            limits.version += 1
        limits.changeover = _number(str(data.get('changeover')), 1440, 0)
        for key in ('min_qty','max_qty','capacity'):
            setattr(limits, key, _number(data[key]) if data.get(key) not in (None,'') else None)
        if limits.min_qty and limits.min_qty > min(x for x in (
                limits.max_qty, limits.capacity, 9223372036854775807) if x):
            raise ValueError(tr('Review minimum and maximum quantities.', 'راجع الحد الأدنى والأقصى.'))
        db.session.flush()
        audit('Line limits changed', limits, before, _snapshot(limits), reason, line_id=line_id)
    elif action in ('remove-shift','remove-block'):
        model = Shift if action == 'remove-shift' else LineBlock
        row = db.session.scalar(select(model).where(model.line_id == line_id, model.id == _number(data.get('id')), model.active))
        if not row:
            abort(404)
        before = _snapshot(row)
        row.active = False
        audit('Calendar period removed', row, before, _snapshot(row), reason, line_id=line_id)
    elif action in ('block','shift'):
        if action == 'block':
            a,b = _times(data)
            kind = data.get('kind')
            if kind not in BLOCKS:
                abort(400)
            rows = [LineBlock(line_id=line_id, kind=kind, start_at=a, end_at=b)]
        else:
            rows = list(_new_shifts(data, line_id))
        db.session.add_all(rows)
        db.session.flush()
        for row in rows:
            audit('Calendar period added', row, None, _snapshot(row), reason, line_id=line_id)
    else:
        abort(400)
    # Existing bookings are retained. Conflicts appear on the board and block a start.
    return _ok(line_id, start=a if action == 'block' else None, out={'line_id':str(line_id)})


def _new_parts(data, work_id):
    parts = {work_id:_number(data.get('qty'))}
    others = data.get('additional', {}) if request.is_json else {
        k[5:]:v for k,v in data.items() if k.startswith('also_') and v
    }
    if not isinstance(others,dict):
        abort(400)
    for key,value in others.items():
        other = _number(key)
        if other in parts:
            abort(400)
        parts[other] = _number(value)
    _number(sum(parts.values()))
    return parts


@bp.post('/planning/slots')
def planning_save():
    require('planner', edit=True)
    data = _data()
    action = data.get('action')
    if action not in ('propose','confirm','cancel','revise'):
        abort(400)
    before = None
    if data.get('slot_id'):
        slot_id = _number(data['slot_id'])
        _line(_get_slot(slot_id).line_id)
        slot = _get_slot(slot_id, lock=True)
        _unchanged(slot, data)
        if slot.status not in ('PROPOSED','CONFIRMED') or action == 'propose' and slot.status == 'CONFIRMED':
            raise ValueError(tr('This slot cannot be changed.', 'لا يمكن تعديل هذا الموعد.'))
        before = _snapshot(slot)
        parts = slot_parts(slot)
        reason = _reason(data, action in ('cancel','revise') or slot.status == 'CONFIRMED')
        slot.version += 1
    else:
        if action != 'propose':
            abort(400)
        work_id = _number(data.get('work_id'))
        work = work_for(work_id)
        _line(work.line_id)
        parts = _new_parts(data, work_id)
        slot = Slot(work_id=work_id, line_id=work.line_id, qty=sum(parts.values()), created_by=current_user.id)
        reason = _reason(data, False)
    timing_order = _timing_order(data, slot, parts, before)
    if action == 'cancel':
        slot.status = 'CANCELLED'
        if timing_order is not None:
            timing_order.slot_id = None
            audit('Production timing slot unlinked', timing_order, {'slot_id': str(slot.id)},
                  {'slot_id': None}, reason, work_id=timing_order.work_id, line_id=timing_order.line_id)
    else:
        start, end = _times(data)
        if end <= utcnow() or end - start > DAY + timedelta(hours=1):
            raise ValueError(tr('Select a current or future window within one shift.', 'حدد فترة حالية أو قادمة ضمن وردية واحدة.'))
        if before and (slot.start_at, slot.end_at) != (start,end):
            reason = _reason(data)
        confirm = action == 'confirm' or slot.status == 'CONFIRMED'
        if confirm:
            conflict = Window([slot.line_id], start, end).conflict(slot.line_id, start, end, slot.qty, slot.id)
            if conflict:
                raise ValueError(_labels()[conflict])
        from .materials import refresh_uncommitted_boms
        if timing_order is None and (not before or before['status']!='CONFIRMED'):
            refresh_uncommitted_boms(work_ids=parts)
        versions=({timing_order.work_id: timing_order.bom_id} if timing_order is not None else
                  slot_boms(slot) if before and before['status']=='CONFIRMED' else None)
        works=_validate_allocations(slot.line_id, parts, slot.id, end, confirm,bom_ids=versions,production_order=timing_order)
        slot.start_at, slot.end_at = start, end
        slot.status = 'CONFIRMED' if confirm else 'PROPOSED'
        if confirm:
            slot.confirmed_at, slot.confirmed_by = utcnow(), current_user.id
        if not before:
            db.session.add(slot)
            db.session.flush()
            db.session.add_all([SlotPart(slot_id=slot.id, work_id=k, qty=v,
                                        bom_id=(timing_order.bom_id if timing_order is not None else
                                                works[k].bom_id if confirm else None)) for k,v in parts.items()])
        elif confirm and before['status']!='CONFIRMED':
            for part in db.session.scalars(select(SlotPart).where(SlotPart.slot_id==slot.id).with_for_update()):
                part.bom_id=timing_order.bom_id if timing_order is not None else works[part.work_id].bom_id
        if timing_order is not None and timing_order.slot_id != slot.id:
            timing_order.slot_id = slot.id
            audit('Production timing slot linked', timing_order, {'slot_id': None},
                  {'slot_id': str(slot.id), 'bom_id': str(timing_order.bom_id)}, reason,
                  work_id=timing_order.work_id, line_id=timing_order.line_id)
    _record(slot, before, parts, reason)
    from .materials import reconcile
    reconcile(parts)
    return _ok(slot.line_id, slot.start_at, _snapshot(slot))


def _input(t):
    return t.astimezone(_tz()).strftime('%Y-%m-%dT%H:%M') if t else ''


@bp.get('/planning/suggestions')
def planning_suggestions():
    from itertools import islice
    data = request.args
    require('planner')
    work = work_for(_number(data.get('work_id')))
    require('planner', line_id=work.line_id)
    slot = _get_slot(_number(data['slot_id'])) if data.get('slot_id') else None
    if slot and slot.work_id != work.id:
        abort(404)
    start,end = _times(data)
    qty = slot.qty if slot else sum(_new_parts(data, work.id).values())
    if end <= utcnow() or end - start > DAY + timedelta(hours=1):
        raise ValueError(tr('Choose an upcoming shift.', 'اختر وردية قادمة.'))
    window = Window([work.line_id], start, start+DAY*32)
    problem = window.conflict(work.line_id, start, end, qty, slot.id if slot else None)
    options = window.suggest(work.line_id, start, end, qty, slot.id if slot else None)
    return jsonify(reason=_labels().get(problem), proposals=[
        {'start':_input(a), 'end':_input(b)} for a,b in islice(options, 3)
    ])


def _period(view, day):
    if view == 'month':
        first = day.replace(day=1)
        end = (first + 31*DAY).replace(day=1)
        prev = (first - DAY).replace(day=1)
        ticks = [str(n+1) for n in range((end-first).days)]
    elif view == 'day':
        first,prev,end = day, day-DAY, day+DAY
        ticks = [f'{n:02}:00' for n in range(0,24,3)]
    else:
        first = day - (day.weekday()+1)%7 * DAY
        prev,end = first - DAY*7, first + DAY*7
        ticks = [(first + n*DAY).strftime('%d/%m') for n in range(7)]
    return _stamp(first), _stamp(end), prev, ticks


def _fmt(value):
    return _input(value).replace('T',' ') or '—'


def _bars(window, lines, start, end, rows, visible):
    # Show exact widths, with concurrent proposals in separate lanes.
    span = (end-start).total_seconds()
    booked = {slot.id for slot,_,_,_ in rows}
    labels = _labels()
    result = {}
    for line in lines:
        def pct(t):
            return min(100,max(0,round((t.astimezone(_tz())-start).total_seconds()/span * 100, 5)))
        def bar(a,b):
            return dict(offset=pct(a), width=pct(b)-pct(a))
        shifts = [dict(**bar(a,b), label=shift.label) for a,b,shift in _shifts(window.shifts[line.id], start, end)]
        periods = [(b.start_at,b.end_at,b.kind,labels[b.kind],None,False) for b in window.blocks[line.id]
                   if b.start_at < end and b.end_at > start]
        periods += [(s.start_at,s.end_at,'COMMITMENT',labels['COMMITMENT'],None,False) for s in window.busy[line.id]
                    if s.start_at < end and s.end_at > start and s.id not in booked]
        periods += [(s.start_at,s.end_at,s.status,w.child.reference,s.id,bool(flags))
                    for s,w,_,flags in rows if s.line_id == line.id and s.status != 'CANCELLED' and s.id in visible]
        lanes, bars = [], []
        for a,b,kind,label,slot_id,alert in sorted(periods, key=lambda x:x[0]):
            lane = next((i for i,until in enumerate(lanes) if until <= a), len(lanes))
            if lane == len(lanes):
                lanes.append(b)
            else:
                lanes[lane] = b
            bars.append(dict(**bar(a,b), kind=kind, name=label, slot=slot_id, top=lane*34+6, alert=alert,
                             title=f'{label} · {labels[kind]} · {_fmt(a)} – {_fmt(b)}'))
        result[line.id] = dict(shifts=shifts, height=max(56,12+34*len(lanes)), bars=bars)
    return result


def _details(work_ids):
    from .material_models import Requirement
    arrivals, schedules = {}, defaultdict(list)
    if work_ids:
        for key,latest,missing in db.session.execute(select(Requirement.work_id, func.max(Requirement.arrival),
                func.count().filter(Requirement.arrival.is_(None))).where(Requirement.work_id.in_(work_ids),
                Requirement.shortage > 0).group_by(Requirement.work_id)):
            arrivals[key] = tr('Unconfirmed','غير مؤكد') if missing else latest
        for row in db.session.scalars(select(Schedule).where(Schedule.work_id.in_(work_ids),
                    Schedule.status == 'APPROVED').order_by(Schedule.due_date)):
            schedules[row.work_id].append(row)
    return arrivals, schedules


def _parts_for(slots):
    details = defaultdict(list)
    if slots:
        for part, work in db.session.execute(select(SlotPart, Work).join(
              Work, SlotPart.work_id == Work.id).where(SlotPart.slot_id.in_(slots), work_scope())
              .options(joinedload(Work.po_line)).order_by(SlotPart.id)):
            details[part.slot_id].append((work, part.qty))
    return details


def _free_minutes(window, line, start, end):
    # Merge occupied time by advancing through sorted intervals. The result
    # includes gaps too short for a batch and never promises a delivery date.
    periods = sorted(window.obstacles(line))
    total, free = 0, 0
    for left, right, _ in _shifts(window.shifts[line], start, end):
        cursor, stop = max(left,start), min(right,end)
        total += (stop-cursor).total_seconds()
        for a,b,_ in periods:
            if b <= cursor:
                continue
            if a >= stop:
                break
            if cursor < a:
                free += (a-cursor).total_seconds()
            cursor = max(cursor,b)
        free += max(0,(stop-cursor).total_seconds())
    return int(free//60), int(total//60)


def _export(rows, arrivals, schedules, lines, window, start, end, parts, slot_ready):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    def append(sheet, row):
        cells = []
        for value in row:
            cell = WriteOnlyCell(sheet,value)
            if isinstance(value,str):
                cell.data_type = 's'
            cells.append(cell)
        sheet.append(cells)

    book = Workbook(write_only=True)
    ws = book.create_sheet('Production schedule')
    ws.freeze_panes = 'D2'
    append(ws,['Slot ID','Line','Order','Product','Planned units','Status','Planned start','Planned finish',
               'Actual start','Actual finish','Primary item schedules','Material status','Material ETA','Batch',
               'Quarantine','Estimated release','Issues','Time zone'])
    names = {r.id:r.name for r in lines}
    labels = _labels()
    for s,w,b,flags in rows:
        material_state = ('READY' if parts[s.id] and all(slot_ready.get((s.id,work.id),0) >= qty for work,qty in parts[s.id])
                          else 'SHORTAGE') if s.status in ('PROPOSED','CONFIRMED') else w.material_status
        append(ws,[str(s.id), names[s.line_id], w.child.reference, w.item.item_name, s.qty, s.status,
                   _fmt(s.start_at),_fmt(s.end_at),_fmt(s.started_at),_fmt(s.finished_at),
                   ', '.join(f'{x.due_date} × {x.qty}' for x in schedules[w.id]), material_state,
                   arrivals.get(w.id),b.batch_number if b else None, b.quarantine_qty if b else None,
                   b.expected_release_date if b else None, ' / '.join(labels[k] for k in flags), str(_tz())])
    alloc = book.create_sheet('Order allocations')
    append(alloc,['Slot ID','Child order','PO line','Allocation','Can produce','Customer dates','Material ETA'])
    for s,w,_,_ in rows:
        for work,qty in parts[s.id]:
            append(alloc,[str(s.id), w.child.reference, work.po_line.line_number, qty, slot_ready.get((s.id,work.id),0),
                          ', '.join(f'{x.due_date} × {x.qty}' for x in schedules[work.id]), arrivals.get(work.id)])
    cal = book.create_sheet('Line availability')
    append(cal,['Line','Type','Start','Finish','Units per shift','Changeover (min)','Time zone'])
    for r in lines:
        limits = window.limits.get(r.id)
        for a,b,shift in _shifts(window.shifts[r.id], start, end):
            append(cal,[r.name,shift.label,_fmt(a),_fmt(b),limits.capacity if limits else None,
                        limits.changeover if limits else None,str(_tz())])
        for block in window.blocks[r.id]:
            if block.start_at < end and start < block.end_at:
                append(cal,[r.name,block.kind,_fmt(block.start_at),_fmt(block.end_at),None,None,str(_tz())])
    buffer = BytesIO()
    book.save(buffer)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=f'Production-{start.date()}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def _work_options():
    return (joinedload(Work.child), joinedload(Work.item).joinedload(Item.uom), joinedload(Work.po_line))


def _search(query, term):
    if not term:
        return query
    from ...independent.models import LifeCustomerOrder
    return query.where(or_(Work.item.has(or_(Item.item_name.icontains(term, autoescape=True),
                                             Item.item_code.icontains(term, autoescape=True))),
                           Work.child.has(Child.reference.icontains(term, autoescape=True)),
                           Work.po_id.in_(select(LifeCustomerOrder.purchase_order_id).where(
                               LifeCustomerOrder.customer_order_reference.icontains(term, autoescape=True)))))


@bp.get('/planning')
def planning():
    """Old bookmarks lead to the existing operational screen; no planning step."""
    require(READ)
    if can('production'):
        return redirect(url_for('flow.production'), 302)
    return redirect(url_for('operations.order_tracking'), 302)


@bp.get('/production/schedule-history')
def production_schedule_history():
    """Maintain prior slots and line calendars without a standalone submodule."""
    from .production_models import Batch
    require(READ)
    args, now = request.args, utcnow()
    states = ('PROPOSED','CONFIRMED','RUNNING','DONE','CANCELLED','LATE','CONFLICT','SUPPLY','QUARANTINE')
    if args.get('export') == '1':
        from apex_runtime.report_filters import validate
        validate(ids=('line_id', 'work_id', 'slot_id', 'production_order_id'), dates=('day',),
                 choices={'view': ('day','week','month'), 'status': states, 'sort': ('asc','desc'),
                          'action_required': ()}, fields=('agenda','agenda_size','size','export'))
    today = now.astimezone(_tz()).date()
    day = _date(args['day']) if args.get('day') else today
    view = args.get('view') if args.get('view') in ('day','week','month') else 'week'
    start, end, prev, ticks = _period(view,day)
    line_id = _number(args['line_id']) if args.get('line_id') else None
    chosen = work_for(_number(args['work_id'])) if args.get('work_id') else None
    focus = _get_slot(_number(args['slot_id'])) if args.get('slot_id') else None
    if focus:
        chosen = work_for(focus.work_id)
    timing_order = _linked_order(focus.id) if focus else None
    if not focus and args.get('production_order_id'):
        from .production_orders import _order
        timing_order = _order(_number(args['production_order_id']))
        require('production', edit=True, line_id=timing_order.line_id)
        require('planner', edit=True, line_id=timing_order.line_id)
        if timing_order.status != 'PENDING' or timing_order.slot_id is not None:
            raise ValueError('Select a Pending Production order without an existing timing slot.')
        if chosen is not None and chosen.id != timing_order.work_id:
            raise ValueError('The production order belongs to a different work item.')
        chosen = work_for(timing_order.work_id)
    if chosen:
        if not chosen.line_id or not chosen.child_id:
            raise ValueError(tr('Assign a production line and approve the BOM first.', 'حدد خط الإنتاج واعتمد التركيبة أولاً.'))
        line_id = chosen.line_id
    choices = list(db.session.scalars(select(ProductionLine).where(scope(ProductionLine.id))
                                      .order_by(ProductionLine.active.desc(), ProductionLine.name)))
    lines = [l for l in choices if l.id == line_id or (l.active and not line_id)]
    if line_id and not lines:
        abort(404)
    ids = [l.id for l in lines]
    window = Window(ids,start,end)
    status, term = args.get('status',''), args.get('q','').strip()[:100]
    stmt = select(Slot,Work,Batch).join(Work, Slot.work_id == Work.id).outerjoin(Batch, Batch.slot_id == Slot.id).where(
        work_scope(), Slot.line_id.in_(ids), Slot.start_at < end, Slot.end_at > start)
    if status != 'CANCELLED':
        stmt = stmt.where(Slot.status != 'CANCELLED')
    stmt = _search(stmt, term).options(*_work_options())
    desc = args.get('sort') == 'desc'
    stmt = stmt.order_by(Slot.start_at.desc() if desc else Slot.start_at, Slot.id)
    raw = db.session.execute(stmt.limit(1001)).all()
    truncated = len(raw) > 1000
    if truncated and args.get('export'):
        raise ValueError(tr('Narrow the date range or select a line before exporting.', 'قلص الفترة أو اختر خطاً للتصدير.'))
    raw = raw[:1000]
    parts = _parts_for([s.id for s,w,b in raw])
    from .material_refresh import ensure_current
    from .planning_materials import slot_materials
    visible_work_ids = {work.id for values in parts.values() for work, _ in values}
    if visible_work_ids:
        ensure_current(work_ids=visible_work_ids, commit=True)
    slot_ready, _, slot_orders = slot_materials([s.id for s, _, _ in raw])
    rows, visible = [], []
    for s,w,b in raw:
        flags = []
        if s.status in ('PROPOSED','CONFIRMED'):
            conflict = window.conflict(s.line_id,s.start_at,s.end_at,s.qty,s.id)
            if conflict:
                flags.append(conflict)
            if any(pieces > slot_ready.get((s.id,part.id),0) for part,pieces in parts[s.id]):
                flags.append('SUPPLY')
        if s.status != 'CANCELLED' and ((s.finished_at or now) > s.end_at or
                (s.status == 'CONFIRMED' and now > s.start_at)):
            flags.append('LATE')
        if b and b.quarantine_qty:
            flags.append('HOLD' if b.held else 'QUARANTINE')
        rows.append((s,w,b,flags))
        if status not in states or s.status == status or status in flags or (
            status == 'CONFLICT' and set(flags) - {'LATE','SUPPLY','HOLD','QUARANTINE'}
        ) or (status == 'QUARANTINE' and 'HOLD' in flags):
            visible.append(s.id)
    visible = set(visible)
    filtered = [row for row in rows if row[0].id in visible]
    count = len(filtered)
    size = max(1,min(args.get('agenda_size',10,type=int),100))
    pages = max(1,(count+size-1)//size)
    number = min(pages,max(1,args.get('agenda',1,type=int)))
    by_slot = {s.id:i//size+1 for i,(s,_,_,_) in enumerate(filtered)}
    if args.get('export') != '1':
        filtered = filtered[(number-1)*size:number*size]
    work_ids = {w.id for row in filtered for w,_ in parts[row[0].id]}
    if args.get('export') == '1':
        arrivals,schedules = _details(work_ids)
        return _export(filtered,arrivals,schedules,lines,window,start,end,parts,slot_ready)
    # Keep the calendar grounded in all commitments even when filters hide the work.
    board = _bars(window, lines, start, end, rows, visible)
    queue = select(Work).where(work_scope(),Work.line_id.in_(ids), Work.confirmed > Work.produced,
                       Work.status.notin_(('SETUP','CANCELLED','REJECTED'))).options(*_work_options())
    queue = _search(queue,term).order_by(Work.priority.desc(),Work.due_date, Work.id)
    pending = page(queue)
    alternatives = []
    if chosen:
        work_ids.add(chosen.id)
        if not focus and can('planner', edit=True,line_id=line_id):
            alternatives = list(db.session.scalars(select(Work).where(work_scope(),
                 Work.id != chosen.id, Work.line_id == chosen.line_id, Work.bom_id == chosen.bom_id,
                 Work.item_id == chosen.item_id, Work.po_id == chosen.po_id, Work.confirmed > Work.produced,
                 Work.status.notin_(('SETUP','CANCELLED','REJECTED'))).options(*_work_options()).order_by(Work.id).limit(100)))
    work_ids.update(w.id for w in pending.items + alternatives)
    allocated = _allocated(work_ids)
    from .production_orders import active_work_qty
    for wid, qty in active_work_qty(work_ids).items():
        allocated[wid] = int(allocated.get(wid, 0)) + int(qty)
    arrivals,schedules = _details(work_ids)
    def link(**values):
        opts = {k:args.get(k) for k in ('view','day','line_id','q','status','sort','size','agenda_size')}
        if values.get('export'):
            # Focused orders and slots may select a line absent from the URL.
            opts.update(view=view, day=day, line_id=line_id)
        opts.update(values)
        return url_for('flow.production_schedule_history', **opts)
    weekdays = (('Monday','الاثنين'),('Tuesday','الثلاثاء'),('Wednesday','الأربعاء'),
                ('Thursday','الخميس'), ('Friday','الجمعة'), ('Saturday','السبت'), ('Sunday','الأحد'))
    return render_template('flow/planning.html', title=tr('Production Schedule History','سجل مواعيد الإنتاج'),
            agenda_count=count, agenda_size=size, agenda_page=number, agenda_pages=pages,
            by_slot=by_slot, details=parts,
            free_minutes={r.id:_free_minutes(window,r.id,start,end) for r in lines}, day=day, today=today, view=view, first=start.date(),
            last=end.date()-DAY, prev=prev, next_date=end.date(), ticks=ticks, zone=str(_tz()),
            choices=choices, lines=lines, line_names={r.id:r.name for r in lines}, zone_object=_tz(), line_id=line_id, labels=_labels(), states=states, status=status, term=term,
            pending=pending, allocations=allocated, schedules=schedules, arrivals=arrivals, rows=filtered, board=board,
            desc=desc, truncated=truncated, window=window, chosen=chosen, focus=focus, fmt=_fmt, iso=_input,
            parts=slot_parts(focus) if focus else {}, alternatives=alternatives if timing_order is None else [], link=link,
            timing_order=timing_order, slot_ready=slot_ready, slot_orders=slot_orders,
            weekdays=[tr(*pair) for pair in weekdays], blocks=BLOCKS,
            edit=can('planner',edit=True,line_id=line_id))
