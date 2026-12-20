"""Server-side production, QA and finished-goods work queues."""
from uuid import uuid4
from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from ...core.timezone import utcnow
from ...extensions import db
from ..items.models import Item
from ..locations.models import Location
from ..warehouses.models import Warehouse
from . import bp, production as ops
from .common import can, files, page, require, scope, tr, work_scope
from .master_models import ProductionLine
from .material_models import MaterialUsage, RawLot, Requirement
from .models import Work, Child
from .planning_models import Slot, SlotPart
from .production_models import (Batch, BatchAllocation, QualityDecision, QualityCheck,
                                ProductionEvent, CheckDefinition)
from ..inventory.models import InventoryReceiptLocation


def _format_time(instant):
    if not instant:
        return '—'
    return '\u2066' + instant.astimezone(ops.zone()).strftime(tr('%d %b %Y · %H:%M', '%Y-%m-%d · %H:%M')) + '\u2069'


def _event_label(value):
    return tr(value, {
        'Production started': 'بدء الإنتاج', 'Production paused': 'إيقاف مؤقت', 'Production resumed': 'استئناف الإنتاج',
        'Production update': 'تحديث الإنتاج', 'Production incident': 'بلاغ مشكلة إنتاج', 'Production delayed': 'تأخير الإنتاج',
        'Rework': 'إعادة العمل', 'Batch entered quarantine': 'دخول الدفعة إلى الحجر', 'Production loss': 'فاقد الإنتاج',
        'Consumption corrected': 'تصحيح الاستهلاك', 'Opening stock entered quarantine': 'دخول الرصيد الافتتاحي إلى الحجر',
        'Opening stock assigned': 'تخصيص الرصيد الافتتاحي', 'Quality hold': 'حجز الجودة',
        'Quality hold cleared': 'رفع حجز الجودة', 'Quality investigation': 'تحقيق الجودة',
        'Quality rework': 'إعادة العمل للجودة', 'Quality estimate updated': 'تحديث تقدير الإفراج',
        'Quality test pending': 'فحص معلق', 'Quality test failed': 'فشل الفحص',
        'Quality release approved': 'تأكيد الإفراج', 'Quality test passed': 'نجاح الفحص', 'Quality release': 'إفراج الجودة',
        'Quality rejection': 'رفض الجودة', 'Additional material issued': 'صرف مواد إضافية',
    }.get(value, value))


def _qty(value):
    s = str(value) if isinstance(value, int) else format(value, 'f')
    return s.rstrip('0').rstrip('.') if '.' in s else s


@bp.get('/production')
def production():
    if not request.args.get('legacy') and not request.args.get('batch_id') and not request.args.get('slot_id'):
        from .production_orders import order_queue
        return order_queue()
    return _queue('production', ops.FLOOR, tr('Production', 'الإنتاج'))


@bp.get('/quality')
def quality():
    if request.args.get('state') != 'CHECKS' or request.args.get('batch_id'):
        from .production_workspace import workspace
        return workspace('quality')
    return _queue('quality', ops.QA, tr('Quarantine & Quality', 'الحجر والجودة'))


@bp.get('/finished')
def finished():
    from .finished_workspace import workspace
    return workspace()


def _status(b, approved=0):
    if b.status == 'RUNNING':
        return tr('Under production', 'قيد الإنتاج'), 'ff-warn'
    if b.status == 'PAUSED':
        return tr('Paused', 'متوقف'), 'ff-error'
    if b.held:
        return tr('Quality hold', 'حجز الجودة'), 'ff-error'
    if not b.produced_qty:
        return tr('No output', 'لا يوجد إنتاج'), 'ff-warn'
    if b.exp_date <= ops.today():
        return tr('Expired', 'منتهي الصلاحية'), 'ff-error'
    if b.quarantine_qty:
        if approved:
            return tr('QA Approved', 'اعتماد الجودة'), 'ff-ok'
        return tr('Pending QA Approval', 'بانتظار موافقة الجودة'), 'ff-warn'
    if not b.released_qty:
        return tr('Rejected', 'مرفوض'), 'ff-error'
    if b.dispatched_qty == b.released_qty:
        return tr('Dispatched', 'تم الإرسال'), 'ff-ok'
    return tr('Quality released', 'مفرج عنه'), 'ff-ok'


def _eligible_lot(b):
    if not b.location:
        return False
    try:
        ops._clear(b)
    except ValueError:
        return False
    return True


def _queue(mode, role, title):
    require(role)
    args = request.args
    batch_id = args.get('batch_id', type=int)
    from .production_workspace import qa_balances
    approved = {}
    common = dict(mode=mode, title=title, eligible_lot=_eligible_lot, fmt=_format_time, event_label=_event_label,
                  approved=approved, status=lambda b: _status(b, approved.get(b.id, 0)), today=ops.today(),
                  qty=_qty, endpoint='flow.' + mode, quality_request_key=uuid4().hex)
    if batch_id:
        b = ops.read_batch(batch_id, role)
        if b.is_run:
            if not b.production_order_id:
                from .direct_models import DirectOrder
                oid = db.session.scalar(select(DirectOrder.id).where(DirectOrder.run_batch_id == b.id))
                if not oid: abort(404)
                return redirect(url_for('flow.production', order_id='D'+str(oid)))
            return redirect(url_for('flow.production_order', order_id=b.production_order_id))
        if mode != 'production' and (b.status != 'COMPLETED' or not b.produced_qty):
            abort(404)
        history = page(select(ProductionEvent).where(ProductionEvent.batch_id == b.id)
                       .options(joinedload(ProductionEvent.actor)).order_by(ProductionEvent.id.desc()))
        usage, decisions, docs, needs = [], [], [], []
        if (mode == 'production' or (mode == 'finished' and can('materials'))) and b.slot_id:
            usage = list(db.session.scalars(select(MaterialUsage).where(MaterialUsage.batch_id == b.id)
                .options(joinedload(MaterialUsage.material).joinedload(Item.uom),
                         joinedload(MaterialUsage.lot).joinedload(RawLot.allocation)
                         .joinedload(InventoryReceiptLocation.receipt)).order_by(MaterialUsage.id)))
        if mode == 'quality':
            decisions = list(db.session.scalars(select(QualityDecision).where(QualityDecision.batch_id == b.id)
                             .options(joinedload(QualityDecision.approver)).order_by(QualityDecision.id.desc()).limit(20)))
            docs = files('batch', b.id)
        if mode == 'finished' and not b.slot_id and not b.production_order_id and not b.direct_output and can('materials', edit=True):
            q = select(Work).where(work_scope(), Work.item_id == b.item_id, Work.line_id == b.line_id,
                                   Work.status == 'CONFIRMED', Work.confirmed > Work.produced)
            if b.allocations:
                q = q.where(Work.po_id == b.allocations[0].work.po_id)
            ref = args.get('order', '').strip()[:100]
            if ref:
                q = q.join(Child).where(Work.item_line_reference.ilike('%' + ref + '%'))
            needs = list(db.session.scalars(q.options(joinedload(Work.child), joinedload(Work.po_line))
                                   .order_by(Work.due_date.asc().nullslast(), Work.id).limit(25)))
        from .usage_units import options
        measures, previous = options(usage)
        approved.update(qa_balances([b]))
        return render_template('flow/batch.html', usage_units=measures, previous_input=previous, b=b, history=history, docs=docs,
                               usage=usage, decisions=decisions, needs=needs, **common)

    lines = list(db.session.scalars(select(ProductionLine).where((ProductionLine.active & ops.quality_line_scope(ProductionLine.id)) if mode=='quality' else scope(ProductionLine.id))
                                   .order_by(ProductionLine.name)))
    line = args.get('line_id', type=int)
    q = args.get('q', '').strip()[:120]
    term = '%' + q + '%'
    work = args.get('work_id', type=int)
    slot_id = args.get('slot_id', type=int)
    default = 'UPCOMING' if slot_id else {'quality': 'QUARANTINE', 'finished': 'RELEASED'}.get(mode, '')
    state = args.get('state', default)
    states = {'': tr('All batches', 'كل الدفعات')}
    if mode == 'production':
        states.update(UPCOMING=tr('Upcoming production', 'الإنتاج القادم'), RUNNING=tr('Running', 'قيد الإنتاج'),
                      PAUSED=tr('Paused', 'متوقف'), COMPLETED=tr('Completed', 'مكتمل'))
    else:
        states.update(QUARANTINE=tr('Quarantine', 'الحجر'), HELD=tr('On hold', 'محجوز'),
                      PENDING=tr('Tests pending', 'فحوصات معلقة'), FAILED=tr('Failed tests', 'فحوصات راسبة'),
                      PENDING_QA=tr('Pending QA Approval','بانتظار موافقة الجودة'), REVIEW=tr('QA Approved', 'اعتماد الجودة'),
                      RELEASED=tr('Released', 'مفرج عنه'), OPENING=tr('Opening stock', 'الرصيد الافتتاحي'))
    if mode == 'quality':
        states['CHECKS'] = tr('Product checks', 'فحوصات المنتج')
    if default in states:
        states = {default: states[default], **states}
    if state not in states:
        state = default
    batches, tasks, reserved, slot_ready, slot_orders = {}, {}, {}, {}, {}
    if state == 'UPCOMING' and mode == 'production':
        stmt = (select(Slot).join(Work, Work.id == Slot.work_id).join(Item, Item.id == Work.item_id)
                .join(Child, Child.id == Work.child_id).where(work_scope(), Slot.status == 'CONFIRMED'))
        if q:
            stmt = stmt.where(or_(Item.item_code.ilike(term), Item.item_name.ilike(term), Work.item_line_reference.ilike(term)))
        if work:
            stmt = stmt.where(Slot.id.in_(select(SlotPart.slot_id).where(SlotPart.work_id == work)))
        if slot_id:
            stmt = stmt.where(Slot.id == slot_id)
        if line:
            stmt = stmt.where(Slot.line_id == line)
        rows = page(stmt.order_by(Slot.start_at, Slot.id))
        if rows.items:
            for part, w in db.session.execute(select(SlotPart, Work).join(Work, Work.id == SlotPart.work_id)
                    .where(SlotPart.slot_id.in_([s.id for s in rows.items]), work_scope())
                    .options(joinedload(Work.child), joinedload(Work.po_line), joinedload(Work.line),
                             joinedload(Work.item).joinedload(Item.uom)).order_by(SlotPart.id)):
                tasks.setdefault(part.slot_id, []).append((part, w))
            ids = {w.id for parts in tasks.values() for _, w in parts}
            if ids:
                from .material_refresh import ensure_current
                from .planning_materials import slot_materials
                ensure_current(work_ids=ids, commit=True)
                slot_ready, previews, slot_orders = slot_materials([s.id for s in rows.items])
                if slot_id:
                    reserved = previews
    elif state == 'CHECKS' and mode == 'quality':
        from .master_models import FactoryItem
        stmt = (select(CheckDefinition).join(Item).join(FactoryItem, FactoryItem.item_id == Item.id)
                .where(True if mode=='quality' else scope(FactoryItem.line_id)))
        if line:
            stmt = stmt.where(FactoryItem.line_id == line)
        if q:
            stmt = stmt.where(or_(Item.item_code.ilike(term), Item.item_name.ilike(term), CheckDefinition.name.ilike(term)))
        rows = page(stmt.order_by(CheckDefinition.id.desc()))
        batches = {r.id: r for r in db.session.scalars(select(Item).where(Item.id.in_([c.item_id for c in rows.items])))}
    else:
        stmt = select(Batch).join(Item).where(ops.visible_batches(role), ~Batch.is_run)
        if mode != 'production':
            stmt = stmt.where(Batch.status == 'COMPLETED', Batch.produced_qty > 0)
        if line:
            stmt = stmt.where(Batch.line_id == line)
        if work:
            stmt = stmt.where(Batch.allocations.any(BatchAllocation.work_id == work))
        if q:
            related = (select(BatchAllocation.batch_id).join(Work, Work.id == BatchAllocation.work_id)
                       .join(Child, Child.id == Work.child_id).where(Work.item_line_reference.ilike(term)))
            stmt = stmt.where(or_(Item.item_code.ilike(term), Item.item_name.ilike(term),
                                  Batch.batch_number.ilike(term), Batch.id.in_(related)))
        waiting = Batch.produced_qty > Batch.released_qty + Batch.rejected_qty
        from .production_workspace import _qa_totals
        approved_sum = _qa_totals().where(ops.QualityApproval.batch_id==Batch.id).correlate(Batch).subquery()
        approved_qty = func.coalesce(select(approved_sum.c.qty).scalar_subquery(),0)
        criteria = dict(PENDING_QA=Batch.produced_qty > Batch.released_qty + Batch.rejected_qty + approved_qty,
                        RUNNING=Batch.status == 'RUNNING', PAUSED=Batch.status == 'PAUSED',
                        COMPLETED=Batch.status == 'COMPLETED', HELD=Batch.held, QUARANTINE=waiting,
                        REVIEW=waiting & ops.outstanding_approvals().where(ops.QualityApproval.batch_id == Batch.id).exists() & ~Batch.held & ~Batch.checks.any(QualityCheck.status != 'PASSED')
                        & (Batch.exp_date > ops.today()),
                        RELEASED=Batch.released_qty > 0, OPENING=Batch.slot_id.is_(None) & Batch.production_order_id.is_(None) & ~Batch.direct_output.has(),
                        FAILED=Batch.checks.any(QualityCheck.status == 'FAILED'),
                        PENDING=Batch.checks.any(QualityCheck.status == 'PENDING'))
        if state in criteria:
            stmt = stmt.where(criteria[state])
        stmt = stmt.options(joinedload(Batch.item).joinedload(Item.uom), joinedload(Batch.line),
            joinedload(Batch.location).joinedload(Location.warehouse),
            joinedload(Batch.released_position).joinedload(InventoryReceiptLocation.location),
            selectinload(Batch.allocations).joinedload(BatchAllocation.work).joinedload(Work.child),
            selectinload(Batch.checks))
        if mode == 'production':
            stmt = stmt.order_by((Batch.status == 'COMPLETED').asc())
        elif mode == 'quality':
            stmt = stmt.order_by(waiting.desc())
        rows = page(stmt.order_by(Batch.id.asc() if args.get('sort') == 'oldest' else Batch.id.desc()))
        approved.update(qa_balances(rows.items))
    return render_template('flow/batches.html', rows=rows, tasks=tasks, products=batches,
                           now=utcnow(), reserved=reserved, slot_ready=slot_ready, slot_orders=slot_orders,
                           line=line, lines=lines, q=q, states=states, state=state, **common)


@bp.get('/production/locations')
def batch_locations():
    require(('production', 'materials'), edit=True)
    term = '%' + request.args.get('q', '').strip()[:90] + '%'
    rows = db.session.scalars(select(Location).join(Warehouse).where(ops.destination_warehouse_clause(), Location.is_active,
        or_(Location.location_kind == 'PHYSICAL', (Location.location_kind == 'AISLE') & Location.allocation_eligible),
        or_(Warehouse.warehouse_code.ilike(term), Location.location_ref.ilike(term), Location.rack.ilike(term),
            Location.level.ilike(term), Location.aisle_name.ilike(term)))
        .options(joinedload(Location.warehouse)).order_by(Location.id).limit(30))
    return jsonify([dict(ref=r.location_ref, name=r.display_name) for r in rows])


@bp.post('/production/action')
def batch_action():
    from . import materials
    data = request.get_json() if request.is_json else request.form
    if not hasattr(data, 'get'):
        abort(400)
    action = data.get('action')
    mode = 'production'
    if action == 'start':
        b = ops.start(data)
    elif action == 'opening':
        require('materials', edit=True)
        b, mode = ops.opening(data), 'finished'
    elif action == 'definition':
        ops.definition(data)
        b, mode = None, 'quality'
    else:
        if action == 'decide':
            role, mode = 'release', 'quality'
        elif action in ('correct', 'assign'):
            role, mode = 'materials', 'finished'
        elif action in ('finish', 'pause', 'resume', 'update', 'delay', 'incident', 'rework', 'extra'):
            role = 'production'
        else:
            role, mode = 'quality', 'quality'
        b = ops.read_batch(data.get('batch_id'), role, edit=True, revision=data.get('revision'), request_key=data.get('request_key'))
        if b.is_run:
            raise ValueError('Use the production order controls for this run.')
        if action == 'extra':
            if b.status != 'RUNNING':
                raise ValueError(tr('Production must be running.', 'يجب أن يكون الإنتاج قيد التشغيل.'))
            reason = ops._text(data.get('remarks'))
            materials.extra_issue(b.id, ops._whole(data.get('usage_id')), data.get('qty'), reason)
            ops._record(b, 'Additional material issued', ops._state(b), reason)
        elif action == 'decide':
            ops.decide(b, data)
        elif action == 'finish':
            ops.finish(b, data)
        elif action == 'correct':
            ops.correct(b, data)
        elif action == 'assign':
            ops.assign_opening(b, data)
        elif role == 'production':
            ops.event(b, data)
        else:
            ops.inspect(b, data)
    target = url_for('flow.' + mode, batch_id=b.id) if b else url_for('flow.quality', state='CHECKS')
    result = {'batch_id': str(b.id), 'revision': b.revision} if b else {}
    db.session.commit()
    if request.is_json or request.accept_mimetypes.best == 'application/json':
        return jsonify(ok=True, url=target, **result)
    flash(tr('Changes recorded.', 'تم تسجيل التغييرات.'), 'success')
    return redirect(target, 303)
