"""Healthcare-owned amendments of the existing Procurement PO ledger.

The signed FactoryFlow stream supplies proposals and exact schedule identities.
Only this local service allocates Healthcare PO lines.  The immutable amendment
and mapping rows preserve the request and the accepted response separately from
the current supplier-response projection.  No Sierra Life session is opened.
"""
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import func, select, text, union_all, literal
from sqlalchemy.dialects.postgresql import JSONB

from ...core.audit import add_audit_event
from ...core.references import next_serial_reference
from ...core.timezone import utcnow
from ...extensions import db
from ...independent import integration
from .models import (PurchaseOrder, PurchaseOrderLine, SupplierResponse,
                     SupplierResponseLine, PurchaseOrderShortfall)


class ScheduleAmendment(db.Model):
    __tablename__ = 'customer_factory_schedule_amendment'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    po_id = db.Column(db.BigInteger, db.ForeignKey('purchase_orders.id'), nullable=False)
    source_line_id = db.Column(db.BigInteger, db.ForeignKey('purchase_order_lines.id'), nullable=False)
    source_instance = db.Column(db.String(36), nullable=False)
    source_work_id = db.Column(db.BigInteger, nullable=False)
    proposal_key = db.Column(db.String(80), nullable=False)
    document_version = db.Column(db.BigInteger, nullable=False)
    digest = db.Column(db.String(64), nullable=False)
    source_snapshot = db.Column(JSONB, nullable=False)
    response_snapshot = db.Column(JSONB, nullable=False)
    approved_qty = db.Column(db.BigInteger, nullable=False)
    status = db.Column(db.String(24), nullable=False)
    reason = db.Column(db.Text)
    actor_id = db.Column(db.BigInteger, db.ForeignKey('users.id'))
    approval_mode = db.Column(db.String(16), nullable=False)
    event_id = db.Column(db.String(36))
    acknowledged_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        db.UniqueConstraint('po_id', 'source_line_id', 'proposal_key', name='uq_customer_schedule_proposal'),
        db.CheckConstraint("status IN ('APPLIED','SYNCED','REVIEW_REQUIRED') AND approved_qty>0", name='ck_customer_schedule_state'),
        db.Index('ix_customer_schedule_po_state', 'po_id', 'status', 'id'),
        db.Index('ix_customer_schedule_source', 'source_line_id', 'id'),
    )


class ScheduleLine(db.Model):
    __tablename__ = 'customer_factory_schedule_line'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    amendment_id = db.Column(db.BigInteger, db.ForeignKey('customer_factory_schedule_amendment.id'), nullable=False)
    source_line_id = db.Column(db.BigInteger, db.ForeignKey('purchase_order_lines.id'), nullable=False)
    line_id = db.Column(db.BigInteger, db.ForeignKey('purchase_order_lines.id'), nullable=False)
    source_instance = db.Column(db.String(36), nullable=False)
    schedule_id = db.Column(db.BigInteger)
    quantity = db.Column(db.BigInteger, nullable=False)
    due_date = db.Column(db.Date)
    line_number = db.Column(db.String(32), nullable=False)
    role = db.Column(db.String(12), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        db.UniqueConstraint('amendment_id', 'schedule_id', name='uq_customer_schedule_identity'),
        db.UniqueConstraint('amendment_id', 'line_id', name='uq_customer_schedule_amendment_line'),
        db.CheckConstraint("quantity>0 AND ((role='SCHEDULE' AND schedule_id IS NOT NULL AND due_date IS NOT NULL) OR (role='REMAINDER' AND schedule_id IS NULL AND due_date IS NULL))", name='ck_customer_schedule_line'),
        db.Index('ix_customer_schedule_actual', 'line_id', 'id'),
        db.Index('ix_customer_schedule_origin', 'source_instance', 'schedule_id', 'id'),
        db.Index('ix_customer_schedule_amendment', 'amendment_id', 'id'),
    )


def _value(value):
    if isinstance(value, (datetime, date, Decimal)):
        return str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return value


def _snapshot(po, line):
    result = {c.name: _value(getattr(line, c.name)) for c in line.__table__.columns}
    result.update(po_number=po.po_ref, document_version=str(po.document_version),
                  issued_version=str(po.issued_version), requested_date=str(po.order_planned_etd or ''),
                  item_code=line.item.item_code, item_name=line.item.item_name,
                  unit={'H87':'PCS','XPK':'PACK','XBX':'BOX','XCT':'CARTON'}.get(line.item.factory_order_uom,line.item.factory_order_uom),
                  factory_order_uom=line.item.factory_order_uom)
    return result


def _terms(row, schedules):
    return dict(work_id=str(row.get('work_id') or ''), source_line_id=str(row['line_id']),
                approved_qty=str(sum(int(s['qty']) for s in schedules)),
                schedules=[dict(id=str(s.get('effective_id') or s['id']), qty=str(s['qty']), date=s['date'])
                           for s in sorted(schedules, key=lambda s: (s['date'], int(s['id'])))])


def _blocked(line_id):
    """Never infer attribution from an aggregate receipt, batch name or date.

    Canonical response/history rows are intentionally excluded.  Everything
    with a physical, financial, cancellation or delivery commitment remains on
    its existing line until an authorized reconciliation establishes its IDs.
    This is one bounded EXISTS/UNION query, not a query per table or record.
    """
    names = ('purchase_order_dispatches', 'purchase_order_dispatch_lines',
             'purchase_order_cancellation_requests', 'purchase_order_cancellation_actions',
             'purchase_order_ready_events', 'ready_to_ship_lines', 'customer_factory_delivery_request',
             'invoice_lines', 'shipment_lines', 'warehouse_receipt_lines')
    parts = []
    for name in names:
        table = db.metadata.tables.get(name)
        if table is None:
            continue
        column = table.c.get('purchase_order_line_id')
        if column is None:
            column = table.c.get('po_line_id')
        if column is None and name=='customer_factory_delivery_request':
            column=table.c.line_id
        if column is not None:
            parts.append(select(literal(name).label('source')).where(
                select(table.c.id).where(column == line_id).exists()))
    if parts:
        found = db.session.scalars(union_all(*parts)).all()
        if found:
            return 'Existing dispatch, receipt, cancellation, financial or delivery references require exact reconciliation.'
    reordered = db.session.scalar(select(PurchaseOrderShortfall.id).where(
        PurchaseOrderShortfall.purchase_order_line_id == line_id,
        PurchaseOrderShortfall.status == 'REORDERED').limit(1))
    if reordered:
        return 'The existing shortfall has already been reordered.'
    return None


def payload(amendment, mappings=None):
    if mappings is None:
        mappings = list(db.session.scalars(select(ScheduleLine).where(
            ScheduleLine.amendment_id == amendment.id).order_by(ScheduleLine.id)))
    return dict(id=str(amendment.id), source_line_id=str(amendment.source_line_id),
        source_work_id=str(amendment.source_work_id), proposal_key=amendment.proposal_key,
        document_version=str(amendment.document_version), digest=amendment.digest,
        source_quantity=str(amendment.source_snapshot['ordered_qty']),
        approved_qty=str(amendment.approved_qty),
        status='APPLIED' if amendment.status in ('APPLIED','SYNCED') else amendment.status,
        reason=amendment.reason or '', lines=[dict(mapping_id=str(m.id), line_id=str(m.line_id),
            schedule_id=str(m.schedule_id) if m.schedule_id else None, number=m.line_number,
            quantity=str(m.quantity), date=str(m.due_date) if m.due_date else None, role=m.role)
            for m in mappings])


def apply(po, row, *, schedules, key, actor_id, mode, peer, event_id=None):
    """Apply accepted terms once while holding the canonical PO row lock."""
    source_id = int(row['line_id'])
    terms = _terms(row, schedules)
    digest = sha256(integration.canonical(terms)).hexdigest()
    old = db.session.scalar(select(ScheduleAmendment).where(ScheduleAmendment.po_id == po.id,
        ScheduleAmendment.source_line_id == source_id, ScheduleAmendment.proposal_key == key).with_for_update())
    if old:
        if old.digest != digest:
            raise ValueError('The accepted schedule identity was reused with changed terms.')
        return payload(old)
    line = db.session.scalar(select(PurchaseOrderLine).where(PurchaseOrderLine.id == source_id,
        PurchaseOrderLine.purchase_order_id == po.id, PurchaseOrderLine.added_version <= po.issued_version).with_for_update())
    if not line or po.issued_version != po.document_version or line.procurement_route != 'LOCAL_FACTORY':
        raise ValueError('Review the current issued Factory PO line before applying schedules.')
    total = int(terms['approved_qty'])
    if not schedules or not 0 < total <= 9223372036854775807 or not terms['work_id']:
        raise ValueError('Exact signed work and schedule identities are required.')
    ids = [int(s['id']) for s in terms['schedules']]
    if len(ids) != len(set(ids)) or any(not 0 < sid <= 9223372036854775807 for sid in ids):
        raise ValueError('Each approved schedule requires its own permanent identity.')
    for s in terms['schedules']:
        if int(s['qty']) <= 0:
            raise ValueError('Approved schedule quantities must be positive.')
        date.fromisoformat(s['date'])
    # Do not split an already mapped schedule a second time when a legacy
    # projection arrives after the acknowledgement through a different stream.
    prior = list(db.session.scalars(select(ScheduleLine).where(
        ScheduleLine.source_instance == peer, ScheduleLine.schedule_id.in_(ids))))
    if prior:
        by_id={int(s['id']):s for s in terms['schedules']}
        # An unchanged original schedule may be retained by a later amendment.
        # Append a new versioned association, retaining every earlier mapping.
        if any(m.line_id!=source_id or m.schedule_id!=ids[0] or
               m.quantity!=int(by_id[m.schedule_id]['qty']) or str(m.due_date)!=by_id[m.schedule_id]['date'] for m in prior):
            raise ValueError('Schedule identities already belong to different approved PO lines.')
    safety = row.get('split_review') or {}
    problem = (safety.get('reason') if safety.get('state') == 'REVIEW_REQUIRED' else None)
    if not safety or safety.get('state') not in ('READY','REVIEW_REQUIRED'):
        problem = 'The signed order has not supplied exact production attribution. Await the updated Life reconciliation.'
    problem = problem or (_blocked(source_id) if len(schedules) > 1 else None)
    amendment = ScheduleAmendment(po_id=po.id, source_line_id=source_id,
        source_instance=peer, source_work_id=int(terms['work_id']), proposal_key=key,
        document_version=po.issued_version, digest=digest, source_snapshot=_snapshot(po,line),
        response_snapshot=deepcopy(row), approved_qty=total, actor_id=actor_id,
        approval_mode=mode, status='REVIEW_REQUIRED' if problem else 'APPLIED',
        reason=problem, event_id=event_id)
    db.session.add(amendment); db.session.flush()
    if problem:
        add_audit_event(module='procurement', action='factory_schedule_review_required',
            entity_type=amendment.__tablename__, entity_id=amendment.id, reference=po.po_ref,
            actor_id=actor_id, summary=problem, metadata={'source_line_id':str(source_id),'proposal':key})
        return payload(amendment, [])
    # The existing allocator is the only numbering authority. Synchronize a
    # historical/manual high-water mark once under the same parent lock; never
    # recycle or renumber occupied references.
    highest = db.session.scalar(select(func.max(db.cast(PurchaseOrderLine.line_number, db.BigInteger))).where(
        PurchaseOrderLine.purchase_order_id == po.id,
        PurchaseOrderLine.line_number.op('~')(r'^[0-9]{1,18}$'))) or 0
    po.line_sequence = max(int(po.line_sequence), ((int(highest)+9)//10)*10)
    source_qty = int(line.ordered_qty)
    mappings = []
    db.session.info['integration_suppress'] = True
    db.session.flush()
    for i, s in enumerate(terms['schedules']):
        current = line if i == 0 else PurchaseOrderLine(**{
            c.name: getattr(line, c.name) for c in line.__table__.columns
            if c.name not in ('id','line_number','ordered_qty','created_at','updated_at')})
        current.ordered_qty = int(s['qty'])
        current.updated_at = utcnow()
        if i:
            db.session.add(current)
        db.session.flush()
        mapping = ScheduleLine(amendment_id=amendment.id, source_line_id=source_id,
            line_id=current.id, source_instance=peer, schedule_id=int(s['id']),
            quantity=int(s['qty']), due_date=date.fromisoformat(s['date']),
            line_number=current.line_number, role='SCHEDULE')
        db.session.add(mapping); mappings.append(mapping)
    remainder = max(0, source_qty-total)
    if remainder:
        current = PurchaseOrderLine(**{c.name:getattr(line,c.name) for c in line.__table__.columns
            if c.name not in ('id','line_number','ordered_qty','created_at','updated_at')}, ordered_qty=remainder)
        db.session.add(current); db.session.flush()
        mapping = ScheduleLine(amendment_id=amendment.id, source_line_id=source_id,
            line_id=current.id, source_instance=peer, schedule_id=None, quantity=remainder,
            line_number=current.line_number, role='REMAINDER')
        db.session.add(mapping); mappings.append(mapping)
    db.session.flush()
    normalize_responses(po, mappings=mappings, actor_id=actor_id)
    add_audit_event(module='procurement', action='factory_schedule_lines_approved',
        entity_type=amendment.__tablename__, entity_id=amendment.id, reference=po.po_ref,
        actor_id=actor_id, summary='Approved schedules amended the existing Procurement PO lines.',
        metadata={'source':amendment.source_snapshot, 'mapping':payload(amendment,mappings),
                  'response':amendment.response_snapshot, 'approval_mode':mode})
    return payload(amendment, mappings)


def normalize_responses(po, *, mappings=None, actor_id=None, delivered_amendments=()):
    """One canonical current supplier ledger, including signed replay ordering.

    Immutable confirmation-event rows are never changed.  An older aggregate
    supplier message can populate missing history, but cannot restore an old
    total over an accepted schedule line.
    """
    if mappings is None:
        applied={str(a['id']):a.get('digest') for a in delivered_amendments if a.get('status')=='SYNCED'}
        # Latest mapping for an actual line wins after a later accepted revision.
        ranked = select(ScheduleLine.id, func.row_number().over(partition_by=ScheduleLine.line_id,
            order_by=ScheduleLine.id.desc()).label('n')).join(ScheduleAmendment).where(
            ScheduleAmendment.po_id == po.id, ScheduleAmendment.status.in_(('APPLIED','SYNCED','REVIEW_REQUIRED')),
            ScheduleAmendment.document_version == po.issued_version).subquery()
        mappings = list(db.session.scalars(select(ScheduleLine).join(ranked,ranked.c.id==ScheduleLine.id).where(ranked.c.n==1)))
        if applied:
            acknowledged={aid for aid,digest in db.session.execute(select(ScheduleAmendment.id,ScheduleAmendment.digest).where(
                ScheduleAmendment.po_id==po.id,ScheduleAmendment.id.in_([int(i) for i in applied])))
                if applied[str(aid)]==digest}
            mappings=[m for m in mappings if m.amendment_id not in acknowledged]
    if not mappings:
        return
    actor = actor_id or po.requester_id or po.created_by
    response = db.session.scalar(select(SupplierResponse).where(SupplierResponse.purchase_order_id==po.id).with_for_update())
    if response is None:
        response = SupplierResponse(response_ref=next_serial_reference('SPR',pad=6),
            purchase_order_id=po.id, ordered_qty=1, approved_qty=0, status='SHORTFALL',
            supplier_reference='Factory '+po.po_ref, recorded_by=actor, updated_by=actor,
            recorded_at=utcnow(), updated_at=utcnow())
        db.session.add(response); db.session.flush()
    actual = {r.id:r for r in db.session.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id==po.id))}
    rows = {r.purchase_order_line_id:r for r in db.session.scalars(select(SupplierResponseLine).where(
        SupplierResponseLine.supplier_response_id==response.id).with_for_update())}
    shortfalls = {r.purchase_order_line_id:r for r in db.session.scalars(select(PurchaseOrderShortfall).where(
        PurchaseOrderShortfall.purchase_order_id==po.id).with_for_update())}
    for m in mappings:
        line = actual[m.line_id]
        current = rows.get(m.line_id)
        approved = m.quantity if m.role=='SCHEDULE' else 0
        if current is None:
            current = SupplierResponseLine(supplier_response_id=response.id,purchase_order_line_id=m.line_id,
                ordered_qty=line.ordered_qty,approved_qty=approved,response_recorded=True)
            db.session.add(current); rows[m.line_id]=current
        current.ordered_qty=line.ordered_qty; current.approved_qty=approved
        current.response_recorded=True; current.eta=m.due_date; current.updated_at=utcnow()
        db.session.flush()
        sf = shortfalls.get(m.line_id)
        if m.role=='REMAINDER':
            if sf is None:
                sf = PurchaseOrderShortfall(shortfall_ref=next_serial_reference('SFL',pad=6),
                    purchase_order_id=po.id,purchase_order_line_id=m.line_id,supplier_response_line_id=current.id,
                    supplier_name_snapshot=po.supplier_name_snapshot,supplier_email_snapshot=po.supplier_email_snapshot,
                    item_id=line.item_id,ordered_qty=m.quantity,confirmed_qty=0,shortfall_qty=m.quantity,status='OPEN')
                db.session.add(sf)
        elif sf and sf.status!='REORDERED':
            sf.ordered_qty=line.ordered_qty; sf.confirmed_qty=approved; sf.shortfall_qty=0; sf.status='CLOSED'
    from .confirmation_rules import confirmation_summary
    summary = confirmation_summary([dict(ordered=l.ordered_qty,confirmed=rows[l.id].approved_qty if l.id in rows else 0,
        responded=bool(l.id in rows and rows[l.id].response_recorded)) for l in actual.values()])
    response.ordered_qty=sum(l.ordered_qty for l in actual.values())
    response.approved_qty=sum(r.approved_qty for r in rows.values())
    response.status=summary['status']; response.updated_at=utcnow()
    db.session.flush()
    from .services import refresh_po_status
    refresh_po_status(po)


def canonical_response(conn, name, fields):
    """Reuse only exact approved canonical keys when a signed ledger arrives."""
    if name not in ('supplier_responses','supplier_response_lines'):
        return None
    table = db.metadata.tables[name]
    if name=='supplier_responses':
        po_id = fields['purchase_order_id']
        predicate = table.c.purchase_order_id==po_id
    else:
        source = SupplierResponse.__table__
        po_id = conn.scalar(select(source.c.purchase_order_id).where(source.c.id==fields['supplier_response_id']))
        predicate = db.and_(table.c.supplier_response_id==fields['supplier_response_id'],
                           table.c.purchase_order_line_id==fields['purchase_order_line_id'])
    managed = conn.scalar(select(ScheduleAmendment.id).where(ScheduleAmendment.po_id==po_id,
        ScheduleAmendment.status.in_(('APPLIED','SYNCED','REVIEW_REQUIRED'))).limit(1))
    return conn.execute(select(table).where(predicate).with_for_update()).mappings().one_or_none() if managed else None


def receive_approved(po, body, peer, event_id, previous):
    """Exact-match autoapproval and safely proven pre-upgrade schedules."""
    from apex_runtime.flow_exchange import queue
    prior = {r['line_id']:r for r in previous.get('lines',[])}
    for row in body['lines']:
        schedules = [s for s in row['schedules'] if s['status']=='APPROVED']
        if row.get('offer') or len(schedules)<2 or row.get('schedule_sync')=='SYNCED':
            continue
        if sum(int(s['qty']) for s in schedules)!=int(row['confirmed']):
            raise ValueError('The signed schedule total does not match its approved commitment.')
        approved = row.get('approval') or {}
        key = 'change-'+str(approved.get('id') or '')
        if not approved.get('id'):
            # New code republishes the original Change identity during backfill.
            continue
        exact = (approved.get('kind')=='CONFIRM' and int(row['confirmed'])==int(row['ordered'])
            and (not po.order_planned_etd or all(s['date']==str(po.order_planned_etd) for s in schedules)))
        prior_row = prior.get(row['line_id'],{})
        historical = (not prior_row.get('offer') and prior_row.get('confirmed')==row['confirmed'] and
            sorted((s['id'],s['qty'],s['date']) for s in prior_row.get('schedules',[]) if s['status']=='APPROVED')==
            sorted((s['id'],s['qty'],s['date']) for s in schedules))
        saved = db.session.scalar(select(ScheduleAmendment).where(ScheduleAmendment.po_id==po.id,
            ScheduleAmendment.source_line_id==int(row['line_id']),ScheduleAmendment.proposal_key==key))
        if saved:
            continue
        candidate=deepcopy(row)
        if not exact and not historical:
            candidate['split_review']={'state':'REVIEW_REQUIRED','reason':'The accepted historical customer decision needs reconciliation before schedules can amend this PO.'}
        result=apply(po,candidate,schedules=schedules,key=key,actor_id=po.requester_id,
            mode='EXACT' if exact else 'HISTORICAL',peer=peer,event_id=event_id)
        instance=integration.database_identity(db.session.connection(),'healthcare')
        queue(integration,db.session(),customer_instance=instance,customer_po=po.id,
            version=po.issued_version,body={'kind':'schedule_lines','schedule_amendment':result})
    for ack in body.get('schedule_amendments',[]):
        if ack.get('status') not in ('SYNCED','REVIEW_REQUIRED'):
            continue
        amended=db.session.scalar(select(ScheduleAmendment).where(ScheduleAmendment.id==int(ack['id']),
            ScheduleAmendment.po_id==po.id,ScheduleAmendment.source_instance==peer).with_for_update())
        if amended and ack.get('digest')==amended.digest and amended.status=='APPLIED':
            if ack['status']=='SYNCED':
                amended.status='SYNCED'; amended.acknowledged_at=utcnow()
            else:
                amended.status='REVIEW_REQUIRED';amended.reason=ack.get('reason') or 'Life needs exact historical reconciliation before this mapping can be applied.'


def display_context(po_ids):
    latest=select(ScheduleAmendment.id,func.row_number().over(partition_by=ScheduleAmendment.source_line_id,
        order_by=ScheduleAmendment.id.desc()).label('n')).where(ScheduleAmendment.po_id.in_(po_ids)).subquery()
    amendments=list(db.session.scalars(select(ScheduleAmendment).join(latest,latest.c.id==ScheduleAmendment.id)
        .where(latest.c.n==1).order_by(ScheduleAmendment.id)))
    grouped={};by_amendment={}
    for a in amendments:grouped.setdefault(a.po_id,[]).append(a)
    if amendments:
        for m in db.session.scalars(select(ScheduleLine).where(ScheduleLine.amendment_id.in_([a.id for a in amendments])).order_by(ScheduleLine.id)):
            by_amendment.setdefault(m.amendment_id,[]).append(m)
    return grouped,by_amendment


def display_rows(po_id, original, *, context=None):
    """Render actual rows immediately, before the Life acknowledgement arrives."""
    grouped,by_amendment=display_context([po_id]) if context is None else context
    amendments=grouped.get(po_id,[])
    if not amendments:
        return original
    result={r['line_id']:deepcopy(r) for r in original}
    for amendment in amendments:
        source=result.get(str(amendment.source_line_id))
        if not source:
            continue
        mappings=by_amendment.get(amendment.id,[])
        if amendment.status=='REVIEW_REQUIRED' and not mappings:
            source['schedule_sync']='REVIEW_REQUIRED'; source['schedule_review_reason']=amendment.reason
            continue
        # An acknowledged split is already projected by its actual identities.
        if all(str(m.line_id) in result for m in mappings) and source.get('schedule_sync')=='SYNCED':
            continue
        proposed=amendment.response_snapshot
        schedule_by_id={str(s.get('effective_id') or s['id']):s for s in proposed.get('schedules',[])}
        for m in mappings:
            actual=deepcopy(source)
            actual.update(line_id=str(m.line_id),number=m.line_number,ordered=str(m.quantity),
                confirmed=str(m.quantity if m.role=='SCHEDULE' else 0),unconfirmed=str(m.quantity if m.role=='REMAINDER' else 0),
                offer=None,schedule_sync=amendment.status,source_line_id=str(m.source_line_id),
                schedule_review_reason=amendment.reason or '',
                status='AWAITING_ACKNOWLEDGMENT' if m.role=='SCHEDULE' else 'SHORTFALL')
            schedule=deepcopy(schedule_by_id.get(str(m.schedule_id)))
            actual['schedules']=[dict(schedule,status='APPROVED')] if schedule else []
            for field in ('produced','quarantine','released','ready','dispatched','received','pending_production','under_production'):
                actual[field]=str((schedule or {}).get(field,0))
            actual['unbooked']=str(max(0,m.quantity-int((schedule or {}).get('booked',0)))) if m.role=='SCHEDULE' else '0'
            actual['outstanding']=str(max(0,(m.quantity if m.role=='SCHEDULE' else 0)-int(actual['received'])))
            actual['loads']=[];actual['delivery_requests']=[];actual['batches']=[]
            actual['available_delivery']='0';actual['released_stock']='0'
            result[str(m.line_id)]=actual
    return list(result.values())
