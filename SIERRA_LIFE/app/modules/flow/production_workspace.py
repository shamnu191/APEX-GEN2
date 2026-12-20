"""Live adapters for the approved Aurora Production and Quarantine screens.

These views expose only the already-authorized Life records.  All writes use the
existing production/quality services, their row locks, revisions and audit trail.
"""
from collections import defaultdict
from datetime import timezone
from decimal import Decimal
from uuid import uuid4

from flask import abort, jsonify, render_template, request, url_for
from apex_runtime.workflow import safe_output
from sqlalchemy import and_, case, func, or_, select, cast, String
from sqlalchemy.orm import joinedload, selectinload

from ...core.models import AuditEvent, User
from ...core.identity_presentation import actor_label
from ...extensions import db
from ...independent.models import LifeCustomer, LifeCustomerOrder
from ..inventory.models import InventoryReceipt, InventoryReceiptLocation, STOCK_ISSUE_ACTIVE
from ..items.models import Item
from ..locations.models import Location
from ..warehouses.models import Warehouse
from . import bp, materials, production as ops
from .common import can, files, page, require, scope, tr, work_scope
from .master_models import ProductionLine
from .material_models import RawLot
from .models import Child, Work
from .production_models import Batch, BatchAllocation, ProductionEvent, QualityCheck, QualityDecision
from .production_order_models import ProductionBooking as SalesBooking, ProductionOrder
from .direct_models import DirectBooking, DirectOrder, DirectOutput, DirectUsage
from .qa_models import QualityApproval, QualityApprovalPart


def _id(value):
    return str(value) if value is not None else None


def _time(value):
    if not value:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _date(value):
    return value.isoformat() if value else None


def _decimal(value):
    return format(value or Decimal(0), 'f')


def _number(value):
    # JSON numbers are exact for normal quantities. IDs always remain strings.
    n = int(value or 0)
    return n if abs(n) <= 9007199254740991 else str(n)


def _pagination(p):
    return dict(page=p.page, size=p.per_page, total=p.total, pages=p.pages)


def _batch_options():
    parts = selectinload(Batch.allocations).joinedload(BatchAllocation.work)
    return [joinedload(Batch.direct_output),joinedload(Batch.item).joinedload(Item.uom), joinedload(Batch.line),
            joinedload(Batch.location).joinedload(Location.warehouse),
            joinedload(Batch.released_position).joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
            joinedload(Batch.inventory_position).joinedload(InventoryReceiptLocation.receipt)
                .joinedload(InventoryReceipt.stock_removal),
            joinedload(Batch.inventory_position).joinedload(InventoryReceiptLocation.receipt)
                .selectinload(InventoryReceipt.allocations).joinedload(InventoryReceiptLocation.location)
                .joinedload(Location.warehouse),
            parts.joinedload(Work.child), parts.joinedload(Work.po_line), selectinload(Batch.checks)]


def _blockers(b):
    blockers = []
    if b.held:
        blockers.append(tr('Clear the Quality hold before release.', 'ارفع حجز الجودة قبل الإفراج.'))
    if not b.exp_date or b.exp_date <= ops.today():
        blockers.append(tr('This batch has expired.', 'انتهت صلاحية هذه الدفعة.'))
    if not b.item.is_active:
        blockers.append(tr('This product is inactive.', 'هذا المنتج غير نشط.'))
    if b.expected_release_date and b.expected_release_date > ops.today():
        blockers.append('The quarantine period has not ended.')
    if not ops.inspections_passed(b):
        blockers.append(tr('Complete and pass all Quality checks.', 'أكمل جميع فحوصات الجودة بنجاح.'))
    if not b.location or not b.location.is_active or not b.location.warehouse or not b.location.warehouse.is_active:
        blockers.append(tr('Review the inactive storage location.', 'راجع موقع التخزين غير النشط.'))
    receipt = b.inventory_position.receipt if b.inventory_position else None
    if not receipt or receipt.stock_removal or (receipt.stock_issue_status != STOCK_ISSUE_ACTIVE or
                       not receipt.stock_issue_is_control or receipt.sfda_status != 'CLEARED'):
        blockers.append(tr('Factory receipt is blocked.', 'إيصال المصنع محظور.'))
    if b.released_position and b.managed_quarantine and (
            not b.released_position.location.is_active or not b.released_position.location.warehouse.is_active):
        blockers.append(tr('Review the inactive release position.', 'راجع موقع الإفراج غير النشط.'))
    # Released stock awaits a separate, explicit Warehouse placement.
    return blockers


def _qa_totals():
    return ops.outstanding_approvals().with_only_columns(
        QualityApproval.batch_id.label('batch'),
        func.sum(QualityApprovalPart.approved_qty - QualityApprovalPart.used_qty).label('qty')
        ).group_by(QualityApproval.batch_id)


def qa_balances(rows):
    ids = [b.id for b in rows if b.quarantine_qty > 0]
    return {key: int(qty) for key, qty in db.session.execute(_qa_totals().where(
        QualityApproval.batch_id.in_(ids)))} if ids else {}


def _batch_page(rows):
    totals = qa_balances(rows)
    return [_batch_data(b, approved=int(totals.get(b.id, 0))) for b in rows]


def _batch_data(b, full=False, approved=0):
    from .floor_routes import _status
    by_part = defaultdict(int)
    if full:
        recent = select(QualityApproval.id).where(QualityApproval.batch_id == b.id).order_by(
            QualityApproval.id.desc()).limit(50)
        outstanding = QualityApproval.voided_at.is_(None) & QualityApproval.parts.any(
            QualityApprovalPart.used_qty < QualityApprovalPart.approved_qty)
        approvals = list(db.session.scalars(select(QualityApproval).where(
            QualityApproval.batch_id == b.id, or_(outstanding, QualityApproval.id.in_(recent)))
            .options(joinedload(QualityApproval.approver), selectinload(QualityApproval.parts))
            .order_by(QualityApproval.id.desc()).execution_options(populate_existing=True)))
        for row in approvals:
            if row.voided_at is None:
                for part in row.parts:
                    by_part[part.allocation_id] += part.approved_qty - part.used_qty
        approved = sum(by_part.values())
    works = [a.work for a in b.allocations]
    children = list(dict.fromkeys(w.item_line_reference for w in works))
    released_location = b.released_position.location if b.released_position else None
    pending_qty = (int(b.released_position.quantity or 0) if released_location and
                   released_location.location_kind == 'UNALLOCATED' else 0)
    physical = ([p.location.display_name for p in b.inventory_position.receipt.allocations
                 if p.id != b.inventory_position_id and p.quantity > 0 and
                 p.location.location_kind in ('PHYSICAL', 'AISLE')]
                if b.managed_quarantine and b.inventory_position else [])
    release_label = ' · '.join(dict.fromkeys(physical))
    if pending_qty:
        release_label = ('Pending Allocation · ' + release_label) if release_label else 'Pending Allocation'
    if not release_label and released_location and released_location.location_kind != 'UNALLOCATED':
        release_label = released_location.display_name
    from flask_login import current_user
    from ...core.security import module_permissions
    pending_url = (url_for('inventory.pending_allocation', source='FACTORY', q='FGR-' + str(b.id))
                   if pending_qty and module_permissions(current_user, 'pending_allocation').view else None)
    loc = b.location
    blockers = _blockers(b)
    result = dict(id=str(b.id), batch=b.batch_number, item=b.item.item_name,
                  itemCode=b.item.item_code, unit=b.item.uom_display, line=b.line.name,
                  lineId=str(b.line_id), productionId=_id(b.production_order_id),
                  productionRef='PRD-' + str(b.production_order_id) if b.production_order_id else '',
                  productionUrl=url_for('flow.production_order', order_id=b.production_order_id) if b.production_order_id and can('production', line_id=b.line_id) else None,
                  qualityUrl=url_for('flow.quality', batch_id=b.id),
                  child=' · '.join(children), customerRef='', slotId=_id(b.slot_id),
                  qty=_number(b.produced_qty), loss=_number(b.loss_qty),
                  pendingQA=_number(b.quarantine_qty - approved), approvedQty=_number(approved),
                  quarantine=_number(b.quarantine_qty), released=_number(b.released_qty), rejected=_number(b.rejected_qty),
                  mfg=_date(b.mfg_date), exp=_date(b.exp_date),
                  location='Quarantine' if b.managed_quarantine else (loc.display_name if loc else ''),
                  locationId=_id(b.location_id), locationRef=loc.location_ref if loc else '',
                  releasedLocation=release_label,
                  releasedLocationId=_id(released_location.id) if released_location else None,
                  releasedLocationRef=released_location.location_ref if released_location else '',
                  managedQuarantine=bool(b.managed_quarantine),
                  needsLocation=False, requestKey=uuid4().hex,
                  pendingAllocationQty=_number(pending_qty), pendingAllocationUrl=pending_url,
                  revision=b.revision, status=_status(b, approved if not blockers else 0)[0],
                  holdingDays=b.holding_days, today=ops.today().isoformat(),
                  actionUrl=url_for('flow.batch_action'),
                  allocationMode='parts' if b.slot_id or b.production_order_id else 'opening',
                  permissions=dict(inspect=can('quality', edit=True, line_id=b.line_id),
                                   release=can('release', edit=True, line_id=b.line_id),
                                   production=can('production', line_id=b.line_id)),
                  blockers=blockers,
                  qa=dict(since=_time(b.quarantine_at), held=bool(b.held), estimate=_date(b.expected_release_date)))
    if b.direct_output:
        key = 'D'+str(b.direct_output.order_id)
        result.update(direct=True,productionId=key, productionRef='PRD-'+key,child=b.item.item_code,
                      customerRef='Direct Production', allocationMode='direct',
                      productionUrl=url_for('flow.production',order_id=key) if can('production',line_id=b.line_id) else None)
    if not full:
        return result
    customer = db.session.execute(select(LifeCustomer.name, LifeCustomerOrder.customer_order_reference)
        .join_from(LifeCustomerOrder, LifeCustomer, LifeCustomer.id == LifeCustomerOrder.customer_id)
        .where(LifeCustomerOrder.purchase_order_id.in_({w.po_id for w in works}))).all() if works else []
    result['customerRef'] = 'Direct Production' if b.direct_output else ' · '.join(dict.fromkeys(x[1] for x in customer if x[1]))
    result['customer'] = ' · '.join(dict.fromkeys(x[0] for x in customer if x[0]))
    result['allocations'] = [dict(id=str(a.id), reference=a.work.item_line_reference,
        line=str(getattr(a.work.po_line, 'line_number', '') or ''), produced=_number(a.produced_qty),
        released=_number(a.released_qty), rejected=_number(a.rejected_qty),
        approvedQty=_number(by_part[a.id]),
        pendingQA=_number(a.produced_qty - a.released_qty - a.rejected_qty - by_part[a.id]),
        quarantine=_number(a.produced_qty - a.released_qty - a.rejected_qty)) for a in b.allocations]
    result['qa']['approvals'] = [dict(id=str(row.id), revision=row.revision,
        actor=actor_label(row.approver), time=_time(row.created_at), remarks=row.remarks,
        voided=_time(row.voided_at), voidReason=row.void_reason, parts=[dict(
            allocation=str(p.allocation_id or 'opening'), qty=_number(p.approved_qty), used=_number(p.used_qty),
            available=_number(0 if row.voided_at else p.approved_qty - p.used_qty)) for p in row.parts])
        for row in approvals]
    docs = {d.id: d for d in files('batch', b.id)}
    result['qa']['documents'] = [dict(id=str(d.id), name=d.filename,
        url=url_for('flow.download', doc_id=d.id)) for d in docs.values()]
    actors = {u.id: actor_label(u) for u in db.session.scalars(select(User).where(
        User.id.in_({c.checked_by for c in b.checks if c.checked_by})))}
    result['qa']['checks'] = [dict(id=str(c.id), name=c.name, status=ops.inspection_state(c), required=False,
        evidence=getattr(docs.get(c.document_id), 'filename', '') or '',
        documentId=_id(c.document_id), remarks=c.result or '', time=_time(c.checked_at), actor=actors.get(c.checked_by, '')) for c in b.checks]
    if b.quarantine_qty:
        result['qa']['checks'].extend(dict(id='standard-' + str(ops.STANDARD.index(name)), name=name,
            status='PENDING', remarks='', time=None) for name in ops.standards(b))
    result['qa']['checks'].sort(key=lambda c: ops.STANDARD.index(c['name']) if c['name'] in ops.STANDARD else 3)
    decisions = list(db.session.scalars(select(QualityDecision).where(QualityDecision.batch_id == b.id)
        .options(joinedload(QualityDecision.approver)).order_by(QualityDecision.id.desc()).limit(50)))
    result['qa']['decisions'] = [dict(id=str(d.id), release=_number(d.released_qty), reject=_number(d.rejected_qty),
        remaining=_number(d.remaining_qty), actor=actor_label(d.approver),
        time=_time(d.created_at), remarks=d.remarks, verified=d.verified, breakdown=safe_output(d.breakdown)) for d in decisions]
    events = list(db.session.scalars(select(ProductionEvent).where(ProductionEvent.batch_id == b.id)
        .options(joinedload(ProductionEvent.actor)).order_by(ProductionEvent.id.desc()).limit(50)))
    result['qa']['events'] = [dict(id=str(e.id), title=e.action, time=_time(e.created_at), detail=e.remarks,
        actor=actor_label(e.actor)) for e in events]
    result['qa']['historyLimit'] = 50
    return result


def _order_data(o, full=False):
    editable = can('production', edit=True, line_id=o.line_id)
    direct = isinstance(o, DirectOrder)
    source = o if direct else o.work
    key = o.key if direct else str(o.id)
    result = dict(id=key, reference='PRD-' + key, item=source.item.item_name,
        itemCode=source.item.item_code, child=("BOM "+str(o.bom.version)) if direct else o.work.item_line_reference,
        customer='', customerRef='Direct Production' if direct else '', line=o.line.name, lineId=str(o.line_id),
        due=None if direct else _date(o.schedule.due_date), unit=source.item.uom_display,
        qty=_number(o.qty), produced=_number(o.produced_qty), loss=_number(o.loss_qty),
        remaining=_number(o.remaining), status=o.status, started=_time(o.started_at),
        completed=_time(o.completed_at), created=_time(o.created_at), revision=o.revision,
        direct=direct, actionUrl=url_for('flow.direct_action' if direct else 'flow.production_order', order_id=o.id), remarks=o.remarks or '',
        salesUrl=None if direct else url_for('operations.order_tracking',work_id=o.work_id), cancelQty=_number(o.remaining),
        permissions=dict(start=editable and o.status == 'PENDING', finish=editable and o.status == 'RUNNING',
            cancel=editable and o.status in ('PENDING','RUNNING'), correct=editable and o.status == 'RUNNING',
            extraIssue=editable and o.status == 'RUNNING', quality=can(ops.QA, line_id=o.line_id)))
    if not full:
        return result
    customer = None if direct else db.session.execute(select(LifeCustomer.name, LifeCustomerOrder.customer_order_reference)
        .join_from(LifeCustomerOrder, LifeCustomer, LifeCustomer.id == LifeCustomerOrder.customer_id)
        .where(LifeCustomerOrder.purchase_order_id == o.work.po_id)).first()
    if customer:
        result.update(customer=customer[0], customerRef=customer[1] or '')
    result['requestKey'] = uuid4().hex
    result['today'] = ops.today().isoformat()
    ProductionBooking = DirectBooking if direct else SalesBooking
    from .production_orders import _usage
    uses = materials._used(o.run_batch_id, lock=False, usage_model=_usage(o)) if o.run_batch_id else []
    from .usage_units import options
    units, _ = options([u for u, *_ in uses])
    bookings = list(db.session.scalars(select(ProductionBooking).where(ProductionBooking.order_id == o.id)
        .options(joinedload(ProductionBooking.material).joinedload(Item.uom),
                 joinedload(ProductionBooking.lot).joinedload(RawLot.allocation).joinedload(InventoryReceiptLocation.receipt))
        .order_by(ProductionBooking.id)))
    booked = {(r.material_id, r.lot_id): r for r in bookings}
    material_rows = []
    for u, lot, pos, rec, loc, wh in uses:
        r = booked.pop((u.material_id, u.lot_id), None)
        material_rows.append(dict(id=str(u.id), usageId=str(u.id), materialId=str(u.material_id),
            name=u.material.item_name, batch=rec.batch, uom=u.material.uom_display, unitId=str(u.material.uom_id),
            lotId=str(lot.id),positionId=str(pos.id),location=loc.display_name,
            units=[dict(id=x['id'], label=x['unit'], factor=x['factor']) for x in units.get(u.material_id, [])],
            booked=_decimal(r.qty if r else Decimal(0)), issued=_decimal(u.issued), consumed=_decimal(u.consumed),
            returned=_decimal(u.returned), loss=_decimal(u.loss),
            remaining=_decimal(u.issued - u.consumed - u.returned - u.loss)))
    for r in booked.values():
        material_rows.append(dict(id='booking-' + str(r.id), usageId=None, materialId=str(r.material_id),
            name=r.material.item_name, batch=r.lot.allocation.receipt.batch, uom=r.material.uom_display,
            unitId=str(r.material.uom_id), units=[], booked=_decimal(r.qty), issued='0', consumed='0', returned='0', loss='0', remaining='0'))
    result['materials'] = material_rows
    totals = {}
    for row in material_rows:
        entry = totals.setdefault(row['materialId'], dict(id=row['materialId'],name=row['name'],
            uom=row['uom'],unitId=row['unitId'],units=row['units'],booked=Decimal(0),issued=Decimal(0),
            consumed=Decimal(0),returned=Decimal(0),loss=Decimal(0),remaining=Decimal(0),sources=[],
            extraUrl=url_for('flow.direct_extra_stock' if direct else 'flow.production_extra_stock',order_id=o.id,material_id=row['materialId'])))
        for key in ('booked','issued','consumed','returned','loss','remaining'):
            entry[key]+=Decimal(row[key])
        if row.get('usageId'):entry['sources'].append(row)
        if row.get('units'):entry['units']=row['units']
    result['materialTotals'] = [{**entry, **{key:_decimal(entry[key]) for key in
        ('booked','issued','consumed','returned','loss','remaining')}} for entry in totals.values()]

    linked = Batch.direct_output.has(DirectOutput.order_id == o.id) if direct else Batch.production_order_id == o.id
    base = select(Batch).where(linked, ~Batch.is_run)
    bpager = db.paginate(base.options(*_batch_options()).order_by(Batch.id.desc()),
        page=max(1, request.args.get('batch_page', 1, type=int)),
        per_page=max(1, min(100, request.args.get('batch_size', 10, type=int))), error_out=False)
    result['batches'] = _batch_page(bpager.items)
    result['batchPagination'] = _pagination(bpager)
    totals = db.session.execute(select(func.coalesce(func.sum(Batch.produced_qty), 0),
        func.coalesce(func.sum(Batch.produced_qty - Batch.released_qty - Batch.rejected_qty), 0),
        func.coalesce(func.sum(Batch.released_qty), 0), func.coalesce(func.sum(Batch.rejected_qty), 0))
        .where(linked, ~Batch.is_run)).one()
    result['qualityTotals'] = {k: _number(v) for k, v in zip(('produced', 'quarantine', 'released', 'rejected'), totals)}
    result['qualityBatchId'] = _id(db.session.scalar(select(Batch.id).where(linked,
        ~Batch.is_run, Batch.produced_qty > 0).order_by(
            (Batch.produced_qty > Batch.released_qty + Batch.rejected_qty).desc(), Batch.id.desc()).limit(1)))
    related_batches = select(Batch.id).where(linked)
    related_usages = [u.id for u, *_ in uses]
    audit_events = list(db.session.scalars(select(AuditEvent).where(AuditEvent.module == 'FactoryFlow', or_(
        and_(AuditEvent.entity_type == o.__tablename__, AuditEvent.entity_id == o.id),
        and_(AuditEvent.entity_type == 'flow_batch', AuditEvent.entity_id.in_(related_batches)),
        and_(AuditEvent.entity_type == _usage(o).__tablename__, AuditEvent.entity_id.in_(related_usages))))
        .options(joinedload(AuditEvent.actor)).order_by(AuditEvent.id.desc()).limit(50)))
    events = [dict(id='audit-' + str(e.id), title=e.action, time=_time(e.created_at),
        detail=(e.event_metadata or {}).get('reason') or e.summary, actor=actor_label(e.actor)) for e in audit_events]
    batch_events = list(db.session.scalars(select(ProductionEvent).where(ProductionEvent.batch_id.in_(related_batches))
        .options(joinedload(ProductionEvent.actor)).order_by(ProductionEvent.id.desc()).limit(50)))
    seen = {(e['title'], e['time']) for e in events}
    for e in batch_events:
        if (e.action, _time(e.created_at)) not in seen:
            events.append(dict(id='batch-' + str(e.id), title=e.action, time=_time(e.created_at), detail=e.remarks,
                               actor=actor_label(e.actor)))
    result['history'] = sorted(events, key=lambda x: x['time'] or '', reverse=True)[:50]
    return result


def production_data(selected=None):
    require('production')
    from .studio import _get, _hydrate, _queue_rows
    state = request.args.get('state', '')
    if state not in ('PENDING', 'RUNNING', 'COMPLETED', 'CANCELLED'):
        state = ''
    term = request.args.get('q', '').strip()[:120]
    sort = 'oldest' if request.args.get('sort') == 'oldest' else 'newest'
    c = _queue_rows(term, line_search=True)
    line = request.args.get('line_id', type=int)
    q = select(c.key)
    if line:
        q = q.where(c.line_id == line)
    grouped = dict(db.session.execute(q.with_only_columns(c.status,func.count()).group_by(c.status)).all())
    counts = {k.lower(): int(grouped.get(k, 0)) for k in ('PENDING', 'RUNNING', 'COMPLETED', 'CANCELLED')}
    if state:
        q = q.where(c.status == state)
    rows = page(q.order_by(c.created_at if sort == 'oldest' else c.created_at.desc(), c.id, c.key))
    rows.items = _hydrate(rows.items)
    selected_id = selected or request.args.get('selected')
    o = _get(selected_id) if selected_id else (rows.items[0] if rows.items else None)
    lines = db.session.scalars(select(ProductionLine).where(scope(ProductionLine.id)).order_by(ProductionLine.name))
    return dict(rows=[_order_data(r) for r in rows.items], selected=_order_data(o, True) if o else None,
        pagination=_pagination(rows), counts=counts, lines=[dict(id=str(l.id), name=l.name) for l in lines],
        filters=dict(q=term, state=state, sort=sort, line_id=_id(line)), today=ops.today().isoformat())


def _quality_criteria(approved):
    waiting = Batch.produced_qty > Batch.released_qty + Batch.rejected_qty
    active_storage = Batch.location.has(and_(Location.is_active, Location.warehouse.has(Warehouse.is_active)))
    active_destination = or_(~Batch.managed_quarantine, Batch.released_position_id.is_(None),
        Batch.released_position.has(InventoryReceiptLocation.location.has(
            and_(Location.is_active, Location.warehouse.has(Warehouse.is_active)))))
    controlled = Batch.inventory_position.has(InventoryReceiptLocation.receipt.has(and_(
        InventoryReceipt.stock_issue_status == STOCK_ISSUE_ACTIVE, InventoryReceipt.stock_issue_is_control,
        InventoryReceipt.sfda_status == 'CLEARED', ~InventoryReceipt.stock_removal.has())))
    return dict(QUARANTINE=waiting, HELD=Batch.held,
        PENDING_QA=Batch.produced_qty - Batch.released_qty - Batch.rejected_qty > approved,
        REVIEW=waiting & (approved > 0) & controlled & ~Batch.held & ~Batch.checks.any(QualityCheck.status != 'PASSED') &
            (Batch.exp_date > ops.today()) & Item.is_active & active_storage & active_destination,
        RELEASED=Batch.released_qty > 0, REJECTED=Batch.rejected_qty > 0,
        PENDING=Batch.checks.any(QualityCheck.status == 'PENDING'), FAILED=Batch.checks.any(QualityCheck.status == 'FAILED'),
        OPENING=Batch.slot_id.is_(None) & Batch.production_order_id.is_(None) & ~Batch.direct_output.has())


def _quality_counts(ids, criteria, totals_by_batch, approved):
    """One filtered aggregate pass and one UOM lookup for all cards."""
    from ..items.models import MeasurementUnit
    groups = (('quarantine', 'QUARANTINE'), ('pendingQA', 'PENDING_QA'), ('ready', 'REVIEW'),
              ('held', 'HELD'), ('released', 'RELEASED'), ('rejected', 'REJECTED'))
    dispatched = select(func.coalesce(func.sum(BatchAllocation.dispatched_qty), 0)).where(
        BatchAllocation.batch_id == Batch.id).correlate(Batch).scalar_subquery()
    columns = []
    for _, code in groups:
        quantity = (Batch.released_qty if code == 'RELEASED' else
                    Batch.rejected_qty if code == 'REJECTED' else
                    approved if code == 'REVIEW' else
                    Batch.produced_qty - Batch.released_qty - Batch.rejected_qty - approved if code == 'PENDING_QA' else
                    Batch.produced_qty - Batch.rejected_qty - dispatched if code == 'HELD' else
                    Batch.produced_qty - Batch.released_qty - Batch.rejected_qty)
        columns.extend((func.count(Batch.id).filter(criteria[code]),
                        func.coalesce(func.sum(quantity).filter(criteria[code]), 0)))
    totals = db.session.execute(select(Item.uom_id, *columns).select_from(Batch).join(Item, Item.id == Batch.item_id)
        .outerjoin(totals_by_batch, totals_by_batch.c.batch == Batch.id)
        .where(Batch.id.in_(ids)).group_by(Item.uom_id)).all()
    ids = {row[0] for row in totals if row[0]}
    units = {u.id: u for u in db.session.scalars(select(MeasurementUnit).where(MeasurementUnit.id.in_(ids)))} if ids else {}
    counts = {}
    for index, (name, _) in enumerate(groups):
        number, quantity = 1 + index * 2, 2 + index * 2
        counts[name] = dict(batches=sum(int(row[number]) for row in totals), quantities=[
            dict(unit=getattr(units.get(row[0]), 'display', None) or 'units', qty=_number(row[quantity]))
            for row in totals if row[number]])
    return counts


def quality_data(selected=None):
    require(ops.QA)
    term = request.args.get('q', '').strip()[:120]
    line = request.args.get('line_id', type=int)
    state = request.args.get('state', 'QUARANTINE').upper()
    totals_by_batch = _qa_totals().subquery()
    approved = func.coalesce(totals_by_batch.c.qty, 0)
    criteria = _quality_criteria(approved)
    if state not in criteria and state not in ('', 'ALL'):
        state = 'QUARANTINE'
    sort = 'oldest' if request.args.get('sort') == 'oldest' else 'newest'
    q = select(Batch).join(Item).where(ops.visible_batches('quality'), ~Batch.is_run, Batch.status == 'COMPLETED', Batch.produced_qty > 0)
    if line:
        q = q.where(Batch.line_id == line)
    work = request.args.get('work_id', type=int)
    if work:
        q = q.where(Batch.allocations.any(BatchAllocation.work_id == work))
    if term:
        parts = select(BatchAllocation.batch_id).join(Work, Work.id == BatchAllocation.work_id).join(Child, Child.id == Work.child_id)
        related = parts.where(Work.item_line_reference.icontains(term, autoescape=True))
        terms = [Item.item_name.icontains(term, autoescape=True), Item.item_code.icontains(term, autoescape=True),
                 Batch.batch_number.icontains(term, autoescape=True), Batch.id.in_(related),
                 Batch.direct_output.has(('PRD-D'+cast(DirectOutput.order_id,String)+' Direct Production').icontains(term,autoescape=True))]
        key = term.upper().removeprefix('PRD-')
        if key.isdecimal() and len(key) <= 19 and int(key) < 2 ** 63:
            terms.append(Batch.production_order_id == int(key))
        q = q.where(or_(*terms))
    # Counts/quantities respect the same authorization and committed filters,
    # while category cards remain useful when one category is selected.
    ids = q.with_only_columns(Batch.id)
    counts = _quality_counts(ids, criteria, totals_by_batch, approved)
    if state in ('PENDING_QA', 'REVIEW'):
        q = q.outerjoin(totals_by_batch, totals_by_batch.c.batch == Batch.id)
    if state in criteria:
        q = q.where(criteria[state])
    rows = page(q.options(*_batch_options()).order_by(Batch.id.asc() if sort == 'oldest' else Batch.id.desc()))
    selected_id = selected or request.args.get('selected') or request.args.get('batch_id')
    # A bookmarked batch still goes through the same row and grant check.
    # A stale selection cannot populate the preview of an empty search.
    b = ops.read_batch(selected_id, ops.QA) if selected_id else (rows.items[0] if rows.items else None)
    if selected_id and (term or line or work or 'state' in request.args):
        if not rows.items:
            b = None
        elif all(row.id != b.id for row in rows.items):
            if db.session.scalar(q.with_only_columns(Batch.id).where(Batch.id == b.id)) is None:
                b = rows.items[0]
    if b and (b.is_run or b.status != 'COMPLETED' or not b.produced_qty):
        abort(404)
    lines = db.session.scalars(select(ProductionLine).where(ProductionLine.id.in_(
        select(Batch.line_id).where(ops.visible_batches('quality'), ~Batch.is_run))).order_by(ProductionLine.name))
    return dict(rows=_batch_page(rows.items), selected=_batch_data(b, True) if b else None,
        pagination=_pagination(rows), counts=counts, lines=[dict(id=str(l.id), name=l.name) for l in lines],
        filters=dict(q=term, line_id=_id(line), state=state, sort=sort), today=ops.today().isoformat())


def workspace(mode, selected=None):
    from .studio import studio
    return studio(mode, selected)


@bp.get('/production/ui-data')
def production_ui_data():
    response = jsonify(production_data())
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get('/quality/ui-data')
def quality_ui_data():
    response = jsonify(quality_data())
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get('/quality/locations')
def quality_locations():
    from ...core.security import module_permissions
    from flask_login import current_user
    if not module_permissions(current_user, 'pending_allocation').edit:
        abort(403)
    term = request.args.get('q', '').strip()[:90]
    q = ops.release_locations_statement()
    warehouse_id = ops._whole(request.args.get('warehouse_id'), minimum=1)
    q = q.where(Location.warehouse_id == warehouse_id)
    if term:
        q = q.where(or_(*[c.icontains(term, autoescape=True) for c in
            (Warehouse.warehouse_code, Warehouse.warehouse_name, Location.location_ref, Location.rack, Location.level, Location.aisle_name)]))
    rows = page(q.order_by(Location.id))
    response = jsonify(results=[dict(id=str(r.id), ref=r.location_ref, name=r.display_name,
                                    warehouse_id=str(r.warehouse_id)) for r in rows.items],
                       pagination=_pagination(rows))
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get('/quality/warehouses')
def quality_warehouses():
    from ...core.security import module_permissions
    from flask_login import current_user
    if not module_permissions(current_user, 'pending_allocation').edit:
        abort(403)
    term = request.args.get('q', '').strip()[:90]
    eligible = ops.release_locations_statement().with_only_columns(Location.warehouse_id)
    q = select(Warehouse).where(Warehouse.id.in_(eligible))
    if term:
        q = q.where(or_(Warehouse.warehouse_code.icontains(term, autoescape=True),
                        Warehouse.warehouse_name.icontains(term, autoescape=True)))
    rows = page(q.order_by(Warehouse.warehouse_code, Warehouse.id))
    response = jsonify(results=[dict(id=str(r.id), name=r.warehouse_name, code=r.warehouse_code)
                                for r in rows.items], pagination=_pagination(rows))
    response.headers['Cache-Control'] = 'private, no-store'
    return response
