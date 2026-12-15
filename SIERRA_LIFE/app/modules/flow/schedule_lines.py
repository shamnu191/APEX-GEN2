"""Consume Healthcare's signed actual PO-line amendment in one Life transaction.

Schedule IDs, production-order IDs and all stock/financial histories are retained.
New Work and Operations Sales lines are extensions of the original parent PO.
Only explicitly schedule-attributed production relationships may move; aggregate
shipping/receipt/cancellation history is kept intact and marked for review.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import select, func, exists, update, literal, union_all
from sqlalchemy.dialects.postgresql import JSONB, insert

from ...core.timezone import utcnow
from ...extensions import db
from ...independent import integration
from ...independent.models import IntercompanyMapping, LifeReceiptAcknowledgement
from ..procurement.models import PurchaseOrder, PurchaseOrderLine, SupplierResponseLine, SupplierResponse
from .models import Work, Schedule, Change
from .common import audit


PENDING = 'Schedule line synchronization pending'
REVIEW = 'Schedule line reconciliation required'


class ScheduleAmendment(db.Model):
    __tablename__ = 'flow_schedule_amendment'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    po_id = db.Column(db.BigInteger, db.ForeignKey('purchase_orders.id'), nullable=False)
    source_work_id = db.Column(db.BigInteger, db.ForeignKey('flow_work.id'), nullable=False)
    source_line_id = db.Column(db.BigInteger, db.ForeignKey('purchase_order_lines.id'), nullable=False)
    source_instance = db.Column(db.String(36), nullable=False)
    customer_amendment_id = db.Column(db.BigInteger, nullable=False)
    customer_source_line_id = db.Column(db.BigInteger, nullable=False)
    document_version = db.Column(db.BigInteger, nullable=False)
    digest = db.Column(db.String(64), nullable=False)
    payload_digest = db.Column(db.String(64), nullable=False)
    source_snapshot = db.Column(JSONB, nullable=False)
    plan = db.Column(JSONB, nullable=False)
    status = db.Column(db.String(24), nullable=False)
    reason = db.Column(db.Text)
    event_id = db.Column(db.String(36), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        db.UniqueConstraint('source_instance','customer_amendment_id',name='uq_flow_customer_schedule_amendment'),
        db.CheckConstraint("status IN ('SYNCED','REVIEW_REQUIRED')",name='ck_flow_schedule_amendment_state'),
        db.Index('ix_flow_schedule_amendment_po','po_id','id'),
        db.Index('ix_flow_schedule_amendment_work','source_work_id','id'),
    )


class ScheduleLine(db.Model):
    __tablename__ = 'flow_schedule_line'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    amendment_id = db.Column(db.BigInteger, db.ForeignKey('flow_schedule_amendment.id'), nullable=False)
    source_work_id = db.Column(db.BigInteger, db.ForeignKey('flow_work.id'), nullable=False)
    work_id = db.Column(db.BigInteger, db.ForeignKey('flow_work.id'), nullable=False)
    po_line_id = db.Column(db.BigInteger, db.ForeignKey('purchase_order_lines.id'), nullable=False)
    sales_line_id = db.Column(db.BigInteger, db.ForeignKey('operations_order_lines.id'))
    schedule_id = db.Column(db.BigInteger, db.ForeignKey('flow_schedule.id'))
    customer_line_id = db.Column(db.BigInteger, nullable=False)
    customer_mapping_id = db.Column(db.BigInteger, nullable=False)
    quantity = db.Column(db.BigInteger, nullable=False)
    due_date = db.Column(db.Date)
    role = db.Column(db.String(12), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        db.UniqueConstraint('amendment_id','schedule_id',name='uq_flow_schedule_actual_line'),
        db.UniqueConstraint('amendment_id','work_id',name='uq_flow_schedule_amendment_work'),
        db.CheckConstraint("quantity>0 AND ((role='SCHEDULE' AND schedule_id IS NOT NULL AND due_date IS NOT NULL) OR (role='REMAINDER' AND schedule_id IS NULL AND due_date IS NULL))",name='ck_flow_schedule_line_role'),
        db.Index('ix_flow_schedule_actual_work','work_id','id'),
        db.Index('ix_flow_schedule_identity','schedule_id','id'),
        db.Index('ix_flow_schedule_line_amendment','amendment_id','id'),
    )


class ScheduleReconciliation(db.Model):
    __tablename__ = 'flow_schedule_reconciliation'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    work_id = db.Column(db.BigInteger, db.ForeignKey('flow_work.id'), nullable=False, unique=True)
    state = db.Column(db.String(20), nullable=False, default='QUEUED')
    reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    published_at = db.Column(db.DateTime(timezone=True))
    __table_args__ = (
        db.CheckConstraint("state IN ('QUEUED','SENT','SYNCED','REVIEW_REQUIRED')",name='ck_flow_schedule_reconciliation'),
        db.Index('ix_flow_schedule_reconciliation_queue','state','id'),
    )


def review_many(work_ids):
    """Bounded set-based eligibility evidence, without reading the peer DB."""
    from .production_models import BatchAllocation, Batch
    from .production_order_models import ProductionOrder
    from .planning_models import Slot, SlotPart
    from .material_models import MaterialUsage
    from .shipping_models import Load, LoadLine
    from .delivery import FactoryDeliveryRequest
    from ..procurement.models import PurchaseOrderCancellationAction, PurchaseOrderCancellationRequest
    ids=tuple(sorted(set(work_ids)))
    result={wid:dict(state='READY',reason='') for wid in ids}
    if not ids:
        return result
    parts=[]
    def reason_query(query,reason):
        parts.append(query.add_columns(literal(reason).label('reason')))
    reason_query(select(BatchAllocation.work_id).where(BatchAllocation.work_id.in_(ids),
        BatchAllocation.schedule_id.is_(None)), 'Earlier production output has no exact schedule identity.')
    reason_query(select(SlotPart.work_id).where(SlotPart.work_id.in_(ids),
        ~exists(select(ProductionOrder.id).where(ProductionOrder.slot_id==SlotPart.slot_id))),
        'Earlier production planning has no exact schedule identity.')
    reason_query(select(MaterialUsage.work_id).where(MaterialUsage.work_id.in_(ids),
        ~exists(select(Batch.id).join(ProductionOrder,ProductionOrder.id==Batch.production_order_id).where(
            Batch.id==MaterialUsage.batch_id,ProductionOrder.work_id==MaterialUsage.work_id))),
        'Earlier material usage has no exact production-order schedule identity.')
    for model in (Load,LoadLine,FactoryDeliveryRequest):
        reason_query(select(model.work_id).where(model.work_id.in_(ids)),
            'Existing delivery or shipment references require exact audited reconciliation.')
    reason_query(select(Work.id).join(LifeReceiptAcknowledgement,
        LifeReceiptAcknowledgement.purchase_order_line_id==Work.po_line_id).where(Work.id.in_(ids)),
        'An existing receipt acknowledgement must retain its original line identity.')
    for model in (PurchaseOrderCancellationAction,PurchaseOrderCancellationRequest):
        reason_query(select(Work.id).join(model,model.purchase_order_line_id==Work.po_line_id).where(Work.id.in_(ids)),
            'Existing cancellation history requires audited reconciliation.')
    # A historical invoice, sales booking, transfer or opening balance cannot
    # be moved using a schedule date. Such references stay on their exact Sales
    # row until reviewed. Assignment transfer history remains on the original.
    for table in db.metadata.tables.values():
        if table.name.startswith('flow_') or table.name=='operations_sales_transfers':
            continue
        for column in table.c:
            if any(fk.target_fullname=='operations_order_lines.id' for fk in column.foreign_keys):
                reason_query(select(Work.id).join(table,column==Work.sales_line_id).where(Work.id.in_(ids)),
                    'Existing Sales financial, booking or transfer references require audited reconciliation.')
    reason_query(select(Work.id).where(Work.id.in_(ids),Work.produced != select(
        func.coalesce(func.sum(BatchAllocation.produced_qty),0)).join(Batch,Batch.id==BatchAllocation.batch_id).where(
            BatchAllocation.work_id==Work.id,~Batch.is_run,Batch.status=='COMPLETED').correlate(Work).scalar_subquery()),
        'The produced quantity does not reconcile to exact schedule allocations.')
    for wid,reason in db.session.execute(union_all(*parts)):
        result[wid]=dict(state='REVIEW_REQUIRED',reason=reason)
    return result


def projection(works, schedules, *, approved_changes=None):
    """Approval evidence and synchronization state for the allowlisted stream."""
    ids=[w.id for w in works]
    changes=approved_changes
    if changes is None:
        changes={}
        for c in db.session.scalars(select(Change).where(Change.work_id.in_(ids),Change.status=='APPROVED').order_by(Change.id)):
            changes[c.work_id]=c
    mapped={r.work_id:r for r in db.session.scalars(select(ScheduleLine).where(ScheduleLine.work_id.in_(ids)).order_by(ScheduleLine.id))}
    # Recheck only actual multi-date candidates; normal single-date reads keep
    # their original small query footprint.
    candidates=[w.id for w in works if len([s for s in schedules[w.id] if s['status']=='APPROVED'])>1 or
                len([s for s in schedules[w.id] if s['status']=='PENDING'])>1]
    safety=review_many(candidates)
    if candidates:
        from .production_order_models import ProductionOrder
        from .production_models import BatchAllocation
        targets={wid:{str(s.get('effective_id') or s['id']) for s in schedules[wid]
            if s['status']==('PENDING' if any(r['status']=='PENDING' for r in schedules[wid]) else 'APPROVED')}
            for wid in candidates}
        references=union_all(select(ProductionOrder.work_id,ProductionOrder.schedule_id).where(
            ProductionOrder.work_id.in_(candidates)),select(BatchAllocation.work_id,BatchAllocation.schedule_id).where(
            BatchAllocation.work_id.in_(candidates)))
        for wid,sid in db.session.execute(references):
            if str(sid) not in targets[wid]:
                safety[wid]=dict(state='REVIEW_REQUIRED',reason='Existing production history references a schedule outside the proposed split.')
    result={}
    for w in works:
        c=changes.get(w.id)
        row=dict(work_id=str(w.id),schedule_sync='REVIEW_REQUIRED' if w.error==REVIEW else
            'PENDING' if w.error==PENDING else 'SYNCED' if w.id in mapped else '',
            split_review=safety.get(w.id,dict(state='READY',reason='')),
            approval=dict(id=str(c.id),kind=c.kind,decided_by=c.decided_by or '') if c else None)
        if w.id in mapped:
            row['source_work_id']=str(mapped[w.id].source_work_id)
        result[w.id]=row
    return result


def acknowledgements(po_id):
    return [dict(id=str(r.customer_amendment_id),digest=r.digest,status=r.status,reason=r.reason or '')
        for r in db.session.scalars(select(ScheduleAmendment).where(ScheduleAmendment.po_id==po_id).order_by(ScheduleAmendment.id))]


def pending(w):
    approved=list(db.session.scalars(select(Schedule.id).where(Schedule.work_id==w.id,Schedule.status=='APPROVED')))
    if len(approved)>1:
        w.error=PENDING


def _source_snapshot(w, source):
    def values(obj):
        return {c.name:str(getattr(obj,c.name)) if isinstance(getattr(obj,c.name),(int,date,datetime,Decimal))
                and not isinstance(getattr(obj,c.name),bool) else getattr(obj,c.name) for c in obj.__table__.columns}
    from ..operations.models import OperationsOrderLine
    sale=db.session.get(OperationsOrderLine,w.sales_line_id) if w.sales_line_id else None
    return dict(work=values(w),line=values(w.po_line),source=values(source),sales=values(sale) if sale else None)


def apply(po, plan, peer, event_id):
    """Validate the complete authoritative mapping before changing local rows."""
    from .bridge import SourceLine
    from .production_models import Batch, BatchAllocation
    from .production_order_models import ProductionOrder
    from .planning_models import Slot, SlotPart
    from .material_models import MaterialUsage
    from . import materials, bridge
    fingerprint=sha256(integration.canonical(plan)).hexdigest()
    prior=db.session.scalar(select(ScheduleAmendment).where(ScheduleAmendment.source_instance==peer,
        ScheduleAmendment.customer_amendment_id==int(plan['id'])).with_for_update())
    if prior:
        if prior.payload_digest!=fingerprint:
            raise ValueError('A signed schedule amendment was reused with different content.')
        return prior
    source=db.session.scalar(select(SourceLine).where(SourceLine.po_id==po.id,
        SourceLine.source_instance==peer,SourceLine.source_line_id==int(plan['source_line_id'])).with_for_update())
    w=db.session.scalar(select(Work).where(Work.po_id==po.id,Work.id==int(plan['source_work_id'])).with_for_update())
    if not source or not w or w.po_line_id!=source.po_line_id or int(plan['document_version'])!=po.issued_version:
        raise ValueError('The authoritative schedule amendment belongs to another order revision or line.')
    if po.document_version!=po.issued_version:
        raise ValueError('Apply the current issued customer revision before the schedule amendment.')
    if plan.get('status') not in ('APPLIED','REVIEW_REQUIRED'):
        raise ValueError('Unrecognized schedule amendment state.')
    snapshot=_source_snapshot(w,source)
    reason=plan.get('reason') or ''
    row=ScheduleAmendment(po_id=po.id,source_work_id=w.id,source_line_id=w.po_line_id,
        source_instance=peer,customer_amendment_id=int(plan['id']),customer_source_line_id=source.source_line_id,
        document_version=po.issued_version,digest=plan['digest'],payload_digest=fingerprint,
        source_snapshot=snapshot,plan=deepcopy(plan),status='REVIEW_REQUIRED',reason=reason,event_id=event_id)
    if plan['status']=='REVIEW_REQUIRED':
        w.error=REVIEW;db.session.add(row);db.session.flush()
        db.session.execute(update(ScheduleReconciliation).where(ScheduleReconciliation.work_id==w.id)
            .values(state='REVIEW_REQUIRED',reason=reason))
        audit('Schedule line review required',row,after={'reason':reason,'customer_amendment_id':plan['id']},work_id=w.id,line_id=w.line_id)
        return row
    mappings=plan.get('lines') or []
    schedule_entries=[m for m in mappings if m.get('role')=='SCHEDULE']
    remainder=[m for m in mappings if m.get('role')=='REMAINDER']
    if not 1<=len(schedule_entries)<=120 or len(remainder)>1 or len(mappings)!=len(schedule_entries)+len(remainder):
        raise ValueError('Invalid number or type of authoritative PO lines.')
    if len({m['line_id'] for m in mappings})!=len(mappings) or len({m['number'] for m in mappings})!=len(mappings):
        raise ValueError('Authoritative PO line identities and references must be unique.')
    if schedule_entries[0]['line_id']!=str(source.source_line_id):
        raise ValueError('The retained original schedule line identity changed.')
    approved=list(db.session.scalars(select(Schedule).where(Schedule.work_id==w.id,Schedule.status=='APPROVED').order_by(Schedule.due_date,Schedule.id).with_for_update()))
    actual={str(s.id):s for s in approved}
    if {m['schedule_id'] for m in schedule_entries}!=set(actual):
        raise ValueError('The approved Life schedule identities changed before synchronization.')
    for m in schedule_entries:
        s=actual[m['schedule_id']]
        if int(m['quantity'])!=s.qty or m['date']!=str(s.due_date):
            raise ValueError('The authoritative schedule quantity or date differs from the approved response.')
    total=sum(int(m['quantity']) for m in schedule_entries)
    original=int(plan['source_quantity'])
    if total!=w.confirmed or total!=int(plan['approved_qty']) or sum(int(m['quantity']) for m in remainder)!=max(0,original-total):
        raise ValueError('The authoritative approved and unconfirmed quantities do not reconcile.')
    if len(schedule_entries)>1:
        check=review_many([w.id])[w.id]
        if check['state']!='READY':
            # Keep this accepted HC amendment pending for explicit review. Its
            # exact payload remains saved; no half-split local records exist.
            row.reason=check['reason'];w.error=REVIEW;db.session.add(row);db.session.flush()
            db.session.execute(update(ScheduleReconciliation).where(ScheduleReconciliation.work_id==w.id)
                .values(state='REVIEW_REQUIRED',reason=row.reason))
            audit('Accepted schedule mapping requires review',row,after={'reason':row.reason},work_id=w.id,line_id=w.line_id)
            return row
    target_ids={int(m['line_id']) for m in mappings}
    existing={r.external_id:r.local_id for r in db.session.scalars(select(IntercompanyMapping).where(
        IntercompanyMapping.origin_instance==peer,IntercompanyMapping.table_name=='purchase_order_lines',
        IntercompanyMapping.external_id.in_(target_ids)))}
    if any(remote!=source.source_line_id for remote in existing):
        raise ValueError('A new authoritative line already has a local relationship. Reconcile the pending event.')
    # Validate all production attribution while the global FactoryFlow lock and
    # parent lock are held, before reducing the original Work quantity.
    orders=list(db.session.scalars(select(ProductionOrder).where(ProductionOrder.work_id==w.id).with_for_update()))
    allocations=list(db.session.scalars(select(BatchAllocation).where(BatchAllocation.work_id==w.id).with_for_update()))
    if any(str(o.schedule_id) not in actual for o in orders) or any(str(a.schedule_id) not in actual for a in allocations):
        raise ValueError('Historical production references a replaced or unattributed schedule. Review required.')
    produced=defaultdict(int)
    batch_ids={a.batch_id for a in allocations}
    completed={b.id for b in db.session.scalars(select(Batch).where(Batch.id.in_(batch_ids),Batch.status=='COMPLETED',~Batch.is_run))}
    for a in allocations:
        if a.batch_id in completed:produced[str(a.schedule_id)]+=a.produced_qty
    if any(produced[m['schedule_id']]>int(m['quantity']) for m in schedule_entries):
        raise ValueError('Existing production exceeds an approved schedule quantity.')
    db.session.add(row);db.session.flush()
    source_line=w.po_line
    clone_fields={c.name:getattr(source_line,c.name) for c in source_line.__table__.columns
        if c.name not in ('id','line_number','ordered_qty','created_at','updated_at')}
    work_fields={name:getattr(w,name) for name in ('po_id','item_id','line_id','child_id','bom_id','pack_rate_id','pieces_per_unit','priority','item_root_line_id','item_sequence','item_line_reference')}
    from ..factory.department_models import FactoryLineDepartment
    department=db.session.scalar(select(FactoryLineDepartment).where(
        FactoryLineDepartment.purchase_order_line_id==source_line.id))
    links=[]; work_by_schedule={}; changed=[w.id]
    # Both original quantities change in the same SQL UPDATE so constraints
    # never see a reduced confirmation with the old aggregate produced value.
    for i,m in enumerate(mappings):
        scheduled=m['role']=='SCHEDULE'
        quantity=int(m['quantity']);sid=m['schedule_id'] if scheduled else None
        line=source_line if i==0 else PurchaseOrderLine(**clone_fields,line_number=m['number'],ordered_qty=quantity)
        line.ordered_qty=quantity;line.line_number=m['number'];line.updated_at=utcnow()
        if i:
            db.session.add(line);db.session.flush()
            new_source=SourceLine(po_id=po.id,po_line_id=line.id,item_id=source.item_id,source_instance=peer,
                source_item_id=source.source_item_id,source_line_id=int(m['line_id']),item_code=source.item_code,
                item_name=source.item_name,uom=source.uom,verified=source.verified,conflict=source.conflict,verified_at=source.verified_at)
            db.session.add(new_source)
            if department:
                db.session.add(FactoryLineDepartment(purchase_order_line_id=line.id,
                    department_code=department.department_code,version=department.version,
                    created_by=department.created_by))
            db.session.add(IntercompanyMapping(origin_instance=peer,table_name='purchase_order_lines',
                external_id=int(m['line_id']),local_id=line.id))
            current=Work(**work_fields,po_line_id=line.id,requested_qty=quantity,ordered=quantity,
                confirmed=quantity if scheduled else 0,produced=produced[sid] if scheduled else 0,
                can_produce=0,status='CONFIRMED' if scheduled else 'PENDING',material_status='SETUP',
                due_date=date.fromisoformat(m['date']) if scheduled else None)
            db.session.add(current);db.session.flush();changed.append(current.id)
        else:
            current=w
            current.requested_qty=quantity;current.ordered=quantity;current.confirmed=quantity
            current.produced=produced[sid];current.can_produce=0;current.due_date=date.fromisoformat(m['date'])
            current.status='CONFIRMED'
            if current.error in (PENDING,REVIEW):current.error=None
        if scheduled:
            work_by_schedule[sid]=current.id
            actual[sid].work_id=current.id
        link=ScheduleLine(amendment_id=row.id,source_work_id=w.id,work_id=current.id,po_line_id=line.id,
            schedule_id=int(sid) if scheduled else None,customer_line_id=int(m['line_id']),
            customer_mapping_id=int(m['mapping_id']),quantity=quantity,
            due_date=date.fromisoformat(m['date']) if scheduled else None,role=m['role'])
        db.session.add(link);links.append(link)
    db.session.flush()
    # No historical ID is changed. Foreign-key associations move only according
    # to the immutable Schedule ID already recorded by production.
    for order in orders:
        target=work_by_schedule[str(order.schedule_id)]
        if order.work_id==target:
            continue
        old_work=order.work_id;order.work_id=target
        if order.slot_id:
            db.session.execute(update(Slot).where(Slot.id==order.slot_id,Slot.work_id==old_work).values(work_id=target))
            db.session.execute(update(SlotPart).where(SlotPart.slot_id==order.slot_id,SlotPart.work_id==old_work).values(work_id=target))
        db.session.execute(update(MaterialUsage).where(MaterialUsage.work_id==old_work,
            MaterialUsage.batch_id.in_(select(Batch.id).where(Batch.production_order_id==order.id))).values(work_id=target))
    for allocation in allocations:
        allocation.work_id=work_by_schedule[str(allocation.schedule_id)]
    # Keep the original response-event history; update its canonical current
    # per-line caches through the same accepted-response service after the split.
    response=db.session.scalar(select(SupplierResponse).where(SupplierResponse.purchase_order_id==po.id))
    if response:
        source_response=db.session.scalar(select(SupplierResponseLine).where(SupplierResponseLine.supplier_response_id==response.id,
            SupplierResponseLine.purchase_order_line_id==source_line.id).with_for_update())
        if source_response:
            source_response.ordered_qty=w.ordered;source_response.approved_qty=w.confirmed;source_response.eta=w.due_date
    row.status='SYNCED';row.reason=None
    db.session.flush()
    from .sales import ensure_sales
    bridge.sync_confirmation(po.id)
    ensure_sales(po.id)
    sales=dict(db.session.execute(select(Work.id,Work.sales_line_id).where(Work.id.in_(changed))).all())
    for link in links:link.sales_line_id=sales[link.work_id]
    queued=db.session.scalar(select(ScheduleReconciliation).where(ScheduleReconciliation.work_id==w.id).with_for_update())
    if queued:queued.state='SYNCED'
    materials.reconcile(changed)
    audit('Authoritative schedule lines synchronized',row,before=snapshot,
        after={'mapping':plan,'work_ids':[str(i) for i in changed],
               'production_order_ids':[str(o.id) for o in orders],'allocation_ids':[str(a.id) for a in allocations]},
        work_id=w.id,line_id=w.line_id)
    bridge.publish(po.id)
    return row


def publish_existing(limit=20):
    """Only outstanding migration rows can require the FactoryFlow writer lock.

    Probe before locking, then claim under the normal writer lock order. A
    competing writer defers this short batch instead of blocking a thread.
    Queue state and each affected PO's signed projection commit atomically.
    """
    from . import bridge
    queued = ScheduleReconciliation.state == 'QUEUED'
    if not db.session.scalar(select(ScheduleReconciliation.id).where(queued)
                             .order_by(ScheduleReconciliation.id).limit(1)):
        db.session.rollback()
        return 0
    if not db.session.scalar(select(func.pg_try_advisory_xact_lock(309110))):
        db.session.rollback()
        return 0
    rows = list(db.session.scalars(select(ScheduleReconciliation).where(queued)
        .order_by(ScheduleReconciliation.id).limit(max(1,min(limit,20))).with_for_update(skip_locked=True)))
    if not rows:
        db.session.rollback()
        return 0
    ids = [r.work_id for r in rows]
    works = {w.id:w for w in db.session.scalars(select(Work).where(Work.id.in_(ids))
             .order_by(Work.id).with_for_update())}
    mapped = set(db.session.scalars(select(ScheduleLine.work_id).where(ScheduleLine.work_id.in_(ids))))
    reviewed = set(db.session.scalars(select(ScheduleAmendment.source_work_id).where(
        ScheduleAmendment.source_work_id.in_(ids), ScheduleAmendment.status == 'REVIEW_REQUIRED')))
    orders = defaultdict(list)
    for row in rows:
        w = works[row.work_id]
        if w.error == REVIEW or w.id in reviewed:
            row.state = 'REVIEW_REQUIRED'
            row.reason = row.reason or REVIEW
        elif w.id in mapped:
            row.state = 'SYNCED'
        else:
            orders[w.po_id].append(row)
    from ..procurement.confirmation_rules import ConfirmationConflictError
    for po_id, group in sorted(orders.items()):
        try:
            # Isolate an incomplete historical mapping. Never label a row SENT
            # without a signed projection or an identical existing revision.
            with db.session.begin_nested():
                for row in group:
                    pending(works[row.work_id])
                db.session.flush()
                if not bridge._emit(db.session(), po_id):
                    raise ConfirmationConflictError('Missing original customer order or line mapping.')
                db.session.info.get('flow_publish', set()).discard(po_id)
                for row in group:
                    row.state = 'SENT'
                    row.published_at = utcnow()
        except ConfirmationConflictError as exc:
            for row in group:
                row.state = 'REVIEW_REQUIRED'
                row.reason = str(exc)
    db.session.commit()
    return len(rows)
