"""Healthcare Procurement projection. Never queries the Sierra Life database."""
from collections import defaultdict
from datetime import date
from hashlib import sha256
from io import BytesIO

from flask import abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import JSONB, insert

from apex_runtime.flow_exchange import actions, queue
from ...core.audit import add_audit_event
from ...core.security import module_permissions
from ...core.timezone import business_today, utcnow
from ...extensions import db
from ...independent import integration
from ..delivery_requests.access import can_access_order_request, order_request_owner_ids
from ..factory.proposals import can_decide_factory_proposal
from ..notifications.services import emit_event
from .models import PurchaseOrder, PurchaseOrderLine
from . import factory_schedule_lines


class ApprovedAmendment(db.Model):
    __tablename__='customer_factory_amendment'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    po_id=db.Column(db.BigInteger,db.ForeignKey('purchase_orders.id'),nullable=False)
    line_id=db.Column(db.BigInteger,db.ForeignKey('purchase_order_lines.id'),nullable=False)
    proposal_key=db.Column(db.String(80),nullable=False)
    document_version=db.Column(db.BigInteger,nullable=False)
    previous_qty=db.Column(db.BigInteger,nullable=False)
    approved_qty=db.Column(db.BigInteger,nullable=False)
    actor_id=db.Column(db.BigInteger,db.ForeignKey('users.id'),nullable=False)
    digest=db.Column(db.String(64),nullable=False)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    __table_args__=(db.UniqueConstraint('po_id','proposal_key'),)


class Progress(db.Model):
    __tablename__ = 'customer_factory_progress'
    __table_args__ = (db.Index('ix_customer_factory_status', 'complete','pending','next_date','po_id'),)
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    po_id = db.Column(db.BigInteger, db.ForeignKey('purchase_orders.id'), nullable=False, unique=True)
    issued_version = db.Column(db.BigInteger, nullable=False)
    snapshot = db.Column(JSONB)
    queued = db.Column(JSONB,nullable=False,default=dict,server_default=db.text("'{}'::jsonb"))
    pending = db.Column(db.Boolean, nullable=False, server_default=db.false())
    shortage = db.Column(db.Boolean, nullable=False, server_default=db.false())
    complete = db.Column(db.Boolean, nullable=False, server_default=db.false())
    next_date = db.Column(db.Date)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())


def install_progress_sources():
    """All HC procurement detail/list windows share a versioned profile."""
    from apex_runtime.business_cache import registry
    workspace = registry()['workspaces']['healthcare']
    for key in ('procurement.my_orders','procurement.my_order_preview','procurement.my_order_details',
                'procurement.pending_orders','procurement.open_orders','procurement.po_details'):
        policy = workspace['policies'].get(key)
        if policy and Progress.__tablename__ not in policy['sources']:
            policy['sources'].append(Progress.__tablename__)


def _line_references(ids=None):
    """Signed Life references are display values, never transaction keys."""
    from sqlalchemy import column, true
    from sqlalchemy.dialects.postgresql import JSONB
    line=func.jsonb_array_elements(Progress.snapshot['lines']).table_valued(
        column('value', JSONB)).lateral('signed_life_line')
    value=line.c.value
    stmt=(select(PurchaseOrderLine.id.label('line_id'),value['item_line_reference'].astext.label('reference'))
          .select_from(PurchaseOrderLine)
          .join(Progress,Progress.po_id==PurchaseOrderLine.purchase_order_id)
          .join(line,true())
          .where(value['line_id'].astext==db.cast(PurchaseOrderLine.id,db.String),
                 value['item_id'].astext==db.cast(PurchaseOrderLine.item_id,db.String),
                 value['item_line_reference'].astext.is_not(None)))
    if ids is not None:
        stmt=stmt.where(PurchaseOrderLine.id.in_(ids))
    return stmt


def life_line_references(po_line_ids):
    ids=tuple(set(po_line_ids))
    return dict(db.session.execute(_line_references(ids)).all()) if ids else {}


def life_line_search(term):
    rows=_line_references().subquery()
    return select(rows.c.line_id).where(rows.c.reference.icontains(str(term).strip()[:160],autoescape=True))


def register(conn, po_id, version):
    conn.execute(insert(Progress.__table__).values(po_id=po_id, issued_version=version)
                 .on_conflict_do_nothing(index_elements=['po_id']))


def managed_many(po_ids):
    ids = tuple(po_ids)
    return bool(ids and db.session.scalar(select(Progress.id).where(Progress.po_id.in_(ids)).limit(1)))


def managed(po_id):
    return managed_many([po_id])


def incoming(po_id, version, body, peer, event_id):
    po = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update())
    if not po or not po.issued_version or version > po.issued_version:
        raise ValueError('Manufacturing progress requires a corresponding issued customer PO.')
    if body.get('kind')=='delivery_status':
        from .factory_delivery import receive_status
        receive_status(po,body,peer,event_id)
        return
    if version < po.issued_version:
        return  # A later PO version has already been issued. Its own snapshot follows.
    lines = dict(db.session.execute(select(PurchaseOrderLine.id, PurchaseOrderLine.item_id)
        .where(PurchaseOrderLine.purchase_order_id == po_id,
               PurchaseOrderLine.added_version <= version)).all())
    projected = {int(row['line_id']):int(row['item_id']) for row in body['lines']}
    if (not projected or len(projected) != len(body['lines']) or
            any(lines.get(key) != value for key, value in projected.items())):
        raise ValueError('Unrelated customer lines cannot appear in this progress report.')
    register(db.session.connection(), po_id, version)
    progress = db.session.scalar(select(Progress).where(Progress.po_id==po_id).with_for_update())
    previous_body=progress.snapshot or {}
    factory_schedule_lines.receive_approved(po,body,peer,event_id,previous_body)
    from .factory_delivery import reconcile
    reconcile(po_id,body)
    previous = actions(progress.snapshot)
    offered = actions(body)
    queued = {k:v for k,v in progress.queued.items() if k in offered and offered[k]['digest']==v['digest']}
    progress.queued = queued
    progress.pending = bool(offered.keys() - queued.keys())
    progress.complete = bool(body.get('complete') and projected.keys() == lines.keys())
    progress.shortage = any(row['material'] not in ('READY','ISSUED','FULFILLED') or row['discrepancy']
        for row in body['lines'] if row['status'] not in ('CANCELLED','REJECTED','COMPLETED'))
    dates = []
    for row in body['lines']:
        if row['status'] in ('CANCELLED','REJECTED','COMPLETED'):
            continue
        schedules = sorted((s['date'], int(s['qty'])) for s in row['schedules'] if s['status']=='APPROVED')
        remaining = int(row['received'])
        for day, qty in schedules:
            remaining -= qty
            if remaining < 0:
                dates.append(date.fromisoformat(day))
                break
    progress.next_date = min(dates,default=None)
    identical = progress.snapshot == body
    progress.snapshot = body
    progress.issued_version = version
    progress.updated_at = utcnow()
    if not identical:
        previous_released={r['line_id']:int(r['released']) for r in previous_body.get('lines',[]) if 'released' in r}
        previous_available={r['line_id']:int(r.get('available_delivery',0)) for r in previous_body.get('lines',[])}
        release_notified=False
        for row in body['lines']:
            newly=max(0,int(row['released'])-previous_released.get(row['line_id'],int(row['released']) if row['line_id'] in previous_available else 0))
            placed=max(0,int(row.get('available_delivery',0))-previous_available.get(row['line_id'],0))
            if newly or placed:
                release_notified=True
                emit_event(event_code='FACTORY_PROGRESS_UPDATED',user_ids=(po.requester_id,),
                    title='Factory goods available for dispatch' if placed else 'Factory quality release recorded',
                    message=(f"{po.po_ref} · {row['name']} · {placed} {row.get('unit','PCS')} newly available for dispatch." if placed else
                        f"{po.po_ref} · {row['name']} · {newly} {row.get('unit','PCS')} newly released; warehouse placement is pending."),
                    source_type='PURCHASE_ORDER',source_id=po_id,target_action='PROCUREMENT_MY_ORDER',
                    event_key='release:'+event_id+':'+row['line_id'],reference=po.po_ref,permission_key='procurement_my_orders')
        review = any(k not in previous or previous[k]['digest']!=v['digest'] for k,v in offered.items())
        title = ('Factory proposal needs your decision' if review else
                 'Factory fulfillment complete' if progress.complete else 'Factory progress updated')
        if not release_notified or review:
            emit_event(event_code='FACTORY_QUANTITY_APPROVAL_REQUIRED' if review else 'FACTORY_PROGRESS_UPDATED',
                user_ids=(po.requester_id,), title=title, message=f'{po.po_ref} · {title}.',
                source_type='PURCHASE_ORDER', source_id=po_id, target_action='PROCUREMENT_MY_ORDER',
                event_key='flow:' + event_id, reference=po.po_ref, permission_key='procurement_my_orders')
        add_audit_event(module='procurement',action='factory_progress_received',entity_type='purchase_order',
            entity_id=po_id, reference=po.po_ref, summary=f'{po.po_ref} · {title}.', metadata={
                'event_id':event_id, 'source_instance':peer, 'issued_version':version,
                'actions':list(offered), 'previous_actions':list(previous), 'complete':progress.complete})


def decision(po_id):
    if not 0 < po_id < 2**63:
        abort(404)
    po = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id==po_id).with_for_update())
    if not po or not can_decide_factory_proposal(current_user,po) or not can_access_order_request(current_user,po):
        abort(403)
    progress = db.session.scalar(select(Progress).where(Progress.po_id == po_id).with_for_update())
    key = request.form.get('proposal','')
    decision_code = request.form.get('decision','')
    reason = request.form.get('reason','').strip()
    proposals = actions(progress.snapshot) if progress else {}
    if (key not in proposals or key in progress.queued or progress.issued_version != po.issued_version
            or po.document_version != po.issued_version or po.status == 'CANCELLED'
            or request.form.get('digest') != proposals[key]['digest']):
        abort(409,description='The order or proposal changed. Reopen the PO to review its current terms.')
    if (decision_code not in ('APPROVE','REJECT') or len(reason)>500 or
            (not reason and decision_code=='REJECT')):
        if request.accept_mimetypes.best == 'application/json':
            return jsonify(ok=False), 422
        flash('Supply a reason when rejecting. Remarks may contain up to 500 characters.', 'warning')
    else:
        payload = dict(actor=str(current_user.id), key=key, digest=proposals[key]['digest'],
                       approved=decision_code=='APPROVE', reason=reason)
        session = db.session()
        proposal=proposals[key]
        if decision_code=='APPROVE' and proposal['type']=='change':
            term=proposal['rows'][0]
            qty=int(term['offer']['qty'])
            line=db.session.scalar(select(PurchaseOrderLine).where(PurchaseOrderLine.id==int(term['line']),PurchaseOrderLine.purchase_order_id==po.id).with_for_update())
            if line is None or not 0<=qty<=9223372036854775807:abort(409)
            proposed_schedules=[s for s in term['schedules'] if s['status']=='PENDING']
            projected=next(r for r in progress.snapshot['lines'] if r['line_id']==term['line'])
            if proposed_schedules and (len(proposed_schedules)>1 or db.session.scalar(select(
                    factory_schedule_lines.ScheduleLine.id).where(factory_schedule_lines.ScheduleLine.line_id==line.id).limit(1))):
                peer=db.session.scalar(select(integration.IntercompanyPeer.instance_id).where(
                    integration.IntercompanyPeer.workspace=='life'))
                payload['schedule_amendment']=factory_schedule_lines.apply(po,projected,
                    schedules=proposed_schedules,key=key,actor_id=current_user.id,mode='CUSTOMER',peer=peer)
            elif qty>line.ordered_qty:
                # The requester explicitly accepts the excess on the existing
                # canonical line. The same signed decision transfers this local
                # amendment to Life; no remote session is written here.
                previous=int(line.ordered_qty)
                session.info['integration_suppress']=True
                line.ordered_qty=qty
                amendment=ApprovedAmendment(po_id=po.id,line_id=line.id,proposal_key=key,
                    document_version=po.issued_version,previous_qty=previous,approved_qty=qty,
                    actor_id=current_user.id,digest=proposal['digest'])
                db.session.add(amendment);db.session.flush()
                payload['amended_quantity']=dict(line=str(line.id),previous=str(previous),quantity=str(qty),amendment=str(amendment.id))
                add_audit_event(module='procurement',action='factory_excess_accepted',entity_type='purchase_order_line',entity_id=line.id,reference=po.po_ref,actor_id=current_user.id,summary='Requested excess accepted on the existing PO line.',metadata=payload['amended_quantity'])
        instance = integration.database_identity(session.connection(), 'healthcare')
        event = queue(integration, session, customer_instance=instance, customer_po=po.id,
                      version=po.issued_version, body=payload)
        progress.queued = {**progress.queued, key:payload}
        progress.pending = bool(proposals.keys() - progress.queued.keys())
        progress.updated_at = utcnow()
        add_audit_event(module='procurement', action='factory_customer_decision', entity_type='purchase_order',
            entity_id=po.id, reference=po.po_ref, actor_id=current_user.id,
            summary=f'{po.po_ref} · {decision_code.title()} manufacturing proposal.', metadata={
                'proposal':proposals[key], 'decision':decision_code,'reason':reason,'event_id':event})
        session.commit()
        if request.accept_mimetypes.best == 'application/json':
            return jsonify(ok=True, html=panel(po, request.form.get('mode', 'full')))
        flash('Decision recorded. The factory will confirm the change through the signed order update.', 'success')
    return redirect(url_for('procurement.my_order_details',po_id=po_id,_anchor=f'factory-full-{po_id}'))


_CYCLE = (('waiting','Ordered'), ('under_production','Under Production'),
          ('quarantine','Under Quarantine'), ('released','Produced'))
_STAGES = _CYCLE + (('confirmed','Confirmed'), ('dispatched','Dispatched'), ('received','Received'))


def _production(rows, *, current, cancelled=False, pending=False, queued=False, incomplete=False):
    """Same signed quantities for the list and preview. Gross includes scrap
    and unreleased output. Only physical release counts as produced here."""
    if cancelled or not current:
        return [], ['Cancelled' if cancelled else 'Awaiting Acknowledgment']
    balances = []
    states = set()
    for row in rows:
        states.add(row['status'])
        if row['status'] in ('CANCELLED','REJECTED'):
            continue
        total = int(row.get('effective_ordered') or row['ordered'])
        if not total:
            continue
        # Older reports with no execution evidence keep an unknown balance.
        stages = [int(row[key]) if row.get(key) is not None else None
                  for key in ('under_production','quarantine','released')]
        waiting = None if None in stages else max(0,total-sum(stages))
        balances.append(dict(row, total=total, waiting=waiting))
    if any(int(r.get('under_production') or 0) for r in balances):
        state = 'Under Production'
    elif any(int(r.get('quarantine') or 0) for r in balances):
        state = 'Under Quarantine'
    elif balances and not incomplete and all(int(r.get('released') or 0)>=r['total'] for r in balances):
        state = 'Produced'
    elif any(int(r.get('released') or 0) for r in balances):
        state = 'Partially Produced'
    elif not balances and states and states <= {'CANCELLED','REJECTED'}:
        state = 'Cancelled' if 'CANCELLED' in states else 'Rejected'
    else:
        state = 'Ordered'
    parts = [state]
    if pending:
        parts.append('Action Required')
    elif queued or incomplete:
        parts.append('Awaiting Acknowledgment')
    for code in ('DISCREPANCY','QUALITY_HOLD','SHIPMENT_APPROVAL','CANCELLED','REJECTED'):
        if code in states and code.title().replace('_',' ') not in parts:
            parts.append(code.title().replace('_',' '))
    return balances, parts


def _expected_count():
    return (select(func.count(PurchaseOrderLine.id))
            .where(PurchaseOrderLine.purchase_order_id==PurchaseOrder.id,
                   PurchaseOrderLine.added_version<=PurchaseOrder.issued_version)
            .correlate(PurchaseOrder).scalar_subquery())


def card_states(ids):
    """Project only the line fields needed by this page, excluding histories."""
    from sqlalchemy import column, true
    from itertools import groupby
    ids=tuple(ids)
    if not ids:
        return {}
    line=func.jsonb_array_elements(Progress.snapshot['lines']).table_valued(
        column('value',JSONB)).lateral('cycle_line')
    keys=('status','ordered','effective_ordered','under_production','quarantine','released','unit','uom')
    fresh=(PurchaseOrder.document_version==PurchaseOrder.issued_version) & (
        PurchaseOrder.issued_version==Progress.issued_version)
    page=(select(Progress.po_id,Progress.pending, (Progress.queued!={}).label('queued'),
                 PurchaseOrder.status.label('po_status'),fresh.label('current_revision'),
                 _expected_count().label('expected'),
                 *(line.c.value[key].astext.label(key) for key in keys))
          .select_from(Progress).join(PurchaseOrder,PurchaseOrder.id==Progress.po_id)
          .outerjoin(line,true()).where(Progress.po_id.in_(ids)).order_by(Progress.po_id))
    states={}
    for pid, group in groupby(db.session.execute(page).mappings(), key=lambda r:r['po_id']):
        rows=list(group)
        info=rows[0]
        signed=[r for r in rows if r['status']]
        balances,parts=_production(signed,current=info['current_revision'],cancelled=info['po_status']=='CANCELLED',
            pending=info['pending'],queued=info['queued'],incomplete=bool(signed and len(signed)!=info['expected']))
        totals=_quantities(balances)
        started=' · '.join(f"{v['under_production']:,} {unit}" if v['under_production'] is not None else '—'
                         for unit,v in totals.items()) or '—'
        states[pid]=dict(status=parts[0].replace(' ','_').upper(), label=' · '.join(parts), started=started)
    return states

def _quantities(lines):
    # Never add unlike units or report missing legacy observations as zero.
    totals = {}
    for row in lines:
        unit = row.get('unit') or row.get('uom') or '—'
        if unit not in totals:
            totals[unit] = {key: 0 for key, _ in _STAGES}
        group = totals[unit]
        for key, _ in _STAGES:
            if row.get(key) is None:
                group[key] = None
            elif group[key] is not None:
                group[key] += int(row[key])
    return totals


def _date_difference(requested, offered):
    if not requested or not offered:
        return None
    try:
        return (date.fromisoformat(offered) - date.fromisoformat(requested)).days
    except (TypeError, ValueError):
        return None


def receipt_projection(po_ids):
    """Canonical physical confirmations, once per receipt, scoped to the authorized POs.

    No signed copy, inventory position, movement or placement participates.
    Retain the existing legacy line resolution and validate every explicit
    dispatch link against its parent, line and product.
    """
    from ..shipments.models import WarehouseReceipt as Receipt
    from ..factory.dispatch_models import FactoryDispatchLineBatch as Lot
    from .models import PurchaseOrderDispatch as Dispatch, PurchaseOrderDispatchLine as Part
    from .receiving_balance import receipt_lineage_statement
    lineage = receipt_lineage_statement(po_ids=po_ids, trace=True).subquery()
    r = lineage.c
    source_lots = select(Lot.id).where(Lot.dispatch_line_id == r.dispatch_line_id)
    matching_lot = source_lots.where(Lot.batch_number == Receipt.batch,
                                     Lot.mfg_date == Receipt.mfg_date, Lot.exp_date == Receipt.exp_date)
    records = db.session.execute(
        select(r.po_id, r.line_id, r.receipt_id, r.received, r.good, r.damage,
               Receipt.missing_qty, Receipt.batch, Receipt.mfg_date, Receipt.exp_date,
               Dispatch.dispatch_ref, r.dispatch_line_id)
        .select_from(lineage)
        .join(Receipt, Receipt.id == r.receipt_id)
        .join(PurchaseOrderLine, db.and_(PurchaseOrderLine.id == r.line_id,
              PurchaseOrderLine.purchase_order_id == r.po_id))
        .outerjoin(Part, Part.id == r.dispatch_line_id)
        .outerjoin(Dispatch, Dispatch.id == func.coalesce(r.dispatch_id, Part.dispatch_id))
        .where(db.or_(~source_lots.exists(), matching_lot.exists()),
               db.or_(r.dispatch_line_id.is_(None),
                      db.and_(Part.purchase_order_id == r.po_id, Part.purchase_order_line_id == r.line_id,
                              Part.item_id == PurchaseOrderLine.item_id, Part.dispatch_id == Dispatch.id)),
               db.or_(db.and_(r.dispatch_id.is_(None), r.dispatch_line_id.is_(None)),
                      db.and_(db.or_(r.dispatch_line_id.is_not(None), Dispatch.purchase_order_id == r.po_id),
                              Dispatch.is_active.is_(True))))
        .order_by(r.po_id, r.line_id, r.receipt_id))
    by_order = defaultdict(list)
    for row in records:
        by_order[row.po_id].append(row)
    return by_order


def panel_revision(progress, receipts):
    # Include corrections and reversals, even while an acknowledgement is in transit.
    stamp = sha256()
    for row in receipts:
        stamp.update(repr(tuple(row)).encode('utf-8'))
    return progress.updated_at.isoformat() + '-' + stamp.hexdigest()


def confirmed_rows(rows, receipts):
    """Overlay local quantities without mutating the authenticated snapshot."""
    totals = defaultdict(int)
    batches = defaultdict(int)
    loads = defaultdict(lambda: dict(received=0, good=0, damage=0, missing=0))
    for r in receipts:
        line = str(r.line_id)
        totals[line] += int(r.received)
        batches[line,r.batch,str(r.mfg_date),str(r.exp_date)] += int(r.received)
        load = loads[line,r.dispatch_ref]
        load['received'] += int(r.received)
        load['good'] += int(r.good)
        load['damage'] += int(r.damage)
        load['missing'] += int(r.missing_qty)
    result = []
    for row in rows:
        line = str(row['line_id'])
        lots = [dict(b, received_known=True,
                     received=str(batches[line,b.get('number'),str(b.get('mfg')),str(b.get('exp'))]))
                for b in row.get('batches', [])]
        shipments = [dict(load, **{k:str(v) for k,v in loads[line,load['ref']].items()})
                     for load in row.get('loads', [])]
        schedules = row.get('schedules', [])
        if len(schedules) == 1:
            schedules = [dict(schedules[0], received=str(totals[line]), received_known=True)]
        result.append(dict(row, received=str(totals[line]), batches=lots,
                           schedules=schedules, loads=shipments))
    return result


def panel(po, mode='preview', *, progress=None, receipts=None):
    """Called only after the existing PO details authorization."""
    if progress is None:
        progress = db.session.scalar(select(Progress).where(Progress.po_id == po.id))
    if not progress:
        return ''
    fresh = po.document_version == po.issued_version == progress.issued_version and po.status!='CANCELLED'
    own = can_decide_factory_proposal(current_user,po) and module_permissions(current_user,'procurement_my_orders').view
    projected=(progress.snapshot or {}).get('lines', [])
    if receipts is None:
        receipts = receipt_projection([po.id])[po.id]
    displayed = factory_schedule_lines.display_rows(po.id,projected)
    lines = {r['line_id']: r for r in confirmed_rows(displayed,receipts)}
    # A pending first offer appears once, in the comparison. A later revision
    # does not hide a line's existing commitments or shipment evidence.
    tracked = [r for r in lines.values() if not r.get('offer') or int(r['confirmed']) or r.get('loads')
               or r.get('batches') or r.get('delivery_requests')]
    expected = db.session.scalar(select(_expected_count()).select_from(PurchaseOrder).where(PurchaseOrder.id==po.id)) if fresh and projected else 0
    balances, parts = _production(projected, current=fresh, cancelled=po.status=='CANCELLED',
        pending=progress.pending,queued=progress.queued, incomplete=bool(projected and len(projected)!=expected))
    # During a schedule split, the signed production cycle can still have
    # one original line while the local ledger already has separate lines.
    # Group only descendants not yet represented in the signed cycle.
    cycle_ids = {row['line_id'] for row in balances}
    received = defaultdict(int)
    for key,row in lines.items():
        target = key if key in cycle_ids else row.get('source_line_id')
        received[target] += int(row['received'])
    for row in balances:
        row['received'] = str(received[row['line_id']])
    stage=parts[0].upper().replace(' ','_')
    from .factory_delivery import context
    return render_template('procurement/_factory_progress.html', po=po,
        mode='full' if mode=='full' else 'preview', progress=progress, snapshot=progress.snapshot,
        customer_stage=stage, proposals=actions(progress.snapshot), lines=lines, tracked=tracked, stages=_CYCLE,
        cycle_rows=balances, card_parts=parts, fulfillment=_STAGES[4:],
        panel_revision=panel_revision(progress,receipts),
        totals=_quantities(balances), date_difference=_date_difference, own=own, fresh=fresh,
        **context(po, lines, False), **labels(current_user))


def _scope(user):
    if user.is_admin:
        return db.true()
    return PurchaseOrder.requester_id.in_(order_request_owner_ids(user))


def filter_orders(stmt, state):
    if not state:
        return stmt
    from flask import abort
    today = business_today()
    filters = {'pending': Progress.pending, 'active': ~Progress.complete, 'completed': Progress.complete,
        'risk': Progress.shortage | (Progress.next_date < today), 'upcoming': Progress.next_date >= today}
    if state not in filters:
        abort(400, description='Choose a valid Factory progress filter.')
    return stmt.where(PurchaseOrder.id.in_(select(Progress.po_id).where(filters[state])))


def export(user):
    """Authorized streaming workbook. No untrusted cell can become a formula."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    stmt = select(PurchaseOrder.id, PurchaseOrder.po_ref, PurchaseOrder.planned_etd, Progress.snapshot).join(Progress).where(
        _scope(user), Progress.snapshot.is_not(None))
    from .queries import accessible_requester_orders_statement
    from apex_runtime.report_filters import ordered
    from ...core.queue_sort import preference, priority_prefix
    visible = accessible_requester_orders_statement(user, request.args.get('q', '').strip(),
        status=request.args.get('status', ''), cancellation=request.args.get('cancellation', ''), summary_only=True)
    visible = filter_orders(visible, request.args.get('state', ''))
    stmt = ordered(stmt.where(PurchaseOrder.id.in_(visible.with_only_columns(PurchaseOrder.id).order_by(None))),
        PurchaseOrder, preference, 'procurement.my_orders', priority=priority_prefix(visible))
    book = Workbook(write_only=True)
    sheet = book.create_sheet('Factory progress')
    sheet.append(['Healthcare PO','Requested ETD','Sierra Life PO','Life item reference','Routing group','Line','PO line','Item code',
        'Item','Status','Material readiness','Ordered','Confirmed','Unconfirmed','Gross output','Quarantine',
        'Released','Ready','Dispatched','Received','Outstanding','Schedules','Proposal','Loads','Discrepancy'])
    for window in db.session.execute(stmt.execution_options(yield_per=100)).partitions(100):
        display_context=factory_schedule_lines.display_context([r[0] for r in window])
        posted = receipt_projection([r[0] for r in window])
        for po_id,reference,requested,snapshot in window:
            displayed = factory_schedule_lines.display_rows(po_id,snapshot['lines'],context=display_context)
            for line in confirmed_rows(displayed,posted[po_id]):
                cells = [reference, requested, snapshot['parent'], line.get('item_line_reference','')]
                cells.extend(line[key] for key in ('child','line','number','code','name','status','material'))
                for name in ('ordered','confirmed','unconfirmed','produced','quarantine','released','ready','dispatched','received','outstanding'):
                    qty = line[name]
                    cells.append(qty if len(qty)>15 else int(qty))
                cells.extend([' | '.join(f"{s['date']} × {s['qty']} ({s['status']})" for s in line['schedules']),
                    (line['offer'] or {}).get('kind',''),
                    ' | '.join(f"{l['ref']} · {l['qty']} · {l['status']} · ETA {l['eta']}" for l in line.get('loads',[])),
                    'Yes' if line['discrepancy'] else 'No'])
                result = []
                for value in cells:
                    cell = WriteOnlyCell(sheet, value=value)
                    if isinstance(value,str):
                        cell.data_type='s'
                    result.append(cell)
                sheet.append(result)
    buffer = BytesIO()
    book.save(buffer)
    buffer.seek(0)
    response = send_file(buffer,download_name='Sierra_Life_PO_progress.xlsx',as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response.headers['Cache-Control'] = 'private, no-store'
    return response


# Only customer-shared factory data is localized here. Names and references
# remain verbatim in both directions, and no signed message depends on a label.
_AR = {
    'Order total':'إجمالي الطلب','Order Total':'إجمالي الطلب','Under Quarantine':'قيد الحجر','Gross output':'إجمالي الإنتاج','Partially Produced':'منتج جزئياً',
    'Factory PO':'أمر المصنع','Action Required':'إجراء مطلوب','Order Sent':'تم إرسال الطلب',
    'Mixed Progress':'تقدم مختلط','Awaiting Acknowledgment':'بانتظار التأكيد',
    'Staged':'مجهز للشحن','Available to request':'متاح للطلب',
    'Item':'الصنف','Progress':'التقدم','Status':'الحالة','Reference':'المرجع',
    'In production':'قيد الإنتاج','To add':'المتبقي للإنتاج',
    'No date change':'نفس التاريخ','days':'أيام','day':'يوم','Available':'المتاح',
    'Order details and history':'تفاصيل الطلب والسجل','Approve':'الموافقة',
    'Delivery':'التسليم','MFG':'التصنيع','EXP':'الانتهاء',
    'Under Review':'قيد المراجعة','Change':'التغيير',
    'Sierra Life':'سييرا لايف','Order sent':'تم إرسال الطلب','My orders':'طلباتي',
    'Review':'للمراجعة','At risk':'معرّضة للتأخير','Upcoming':'قادمة','Open':'مفتوحة',
    'Excel progress report':'تقرير التقدم بصيغة إكسل','Awaiting schedule':'بانتظار الجدول',
    'Action required':'إجراء مطلوب','In progress':'قيد التنفيذ','Completed':'مكتمل',
    'Ordered':'المطلوب','Confirmed':'المؤكد','Unconfirmed':'غير المؤكد','Produced':'المنتج',
    'Quarantine':'الحجر','Released':'المفرج عنه','Ready to dispatch':'جاهز للشحن',
    'Dispatched':'المشحون','Received':'المستلم','Outstanding':'المتبقي','Setup required':'الإعداد مطلوب',
    'Requested':'المطلوب','Offered':'المقترح','Difference':'الفرق',
    'Materials':'المواد','Proposed':'مقترح','Review factory proposals':'مراجعة مقترحات المصنع',
    'Review schedule or quantity':'مراجعة الجدول أو الكمية','Review settlement':'مراجعة التسوية',
    'Review partial shipment':'مراجعة الشحنة الجزئية','Accepted':'المقبول','Damaged':'التالف',
    'Missing':'المفقود','Disputed':'المتنازع عليه','Rejected':'المرفوض','Awaiting decision':'بانتظار القرار',
    'Proposed resolution':'الحل المقترح','Decision recorded. Awaiting factory acknowledgment.':'سُجّل القرار. بانتظار تأكيد المصنع.',
    'Remarks (required to reject)':'الملاحظات (مطلوبة للرفض)',
    'Decide on all terms shown for this proposal':'اتخاذ قرار بشأن جميع تفاصيل المقترح',
    'Approve proposal':'الموافقة على المقترح','Reject and return for review':'الرفض والإعادة للمراجعة',
    'Only the original authorized requester can decide on the current order.':'يمكن لمقدم الطلب المخوّل فقط البت في الطلب الحالي.',
    'Waiting for the factory to acknowledge the order.':'بانتظار تأكيد المصنع لاستلام الطلب.',
    'Last acknowledged factory revision':'آخر نسخة أكدها المصنع',
    'Decisions are unavailable on this revision.':'لا يمكن اتخاذ قرار على هذه النسخة.',
    'Ready':'جاهز','Pending':'قيد الانتظار','Issued':'تم الصرف','Shortage':'نقص','Fulfilled':'مستوفى',
    'Partial':'جزئي','Incoming':'قيد التوريد','Supplier Setup':'إعداد المورد','Customer Setup':'إعداد العميل',
    'Setup':'الإعداد','Bom Invalid':'إعداد المنتج غير مكتمل','Cancelled':'ملغى','Quality Hold':'إيقاف الجودة',
    'Quality Released':'أفرجت الجودة','Ready To Dispatch':'جاهز للشحن','In Transit':'قيد النقل',
    'Partially Received':'مستلم جزئياً','Partially Dispatched':'شُحن جزئياً','Discrepancy':'اختلاف في التسليم',
    'Partial Receipt':'استلام جزئي','Settlement Pending':'بانتظار التسوية','Resolved':'تمت التسوية',
    'Confirm':'التأكيد','Revise':'التعديل','Cancel':'الإلغاء','Approved':'موافق عليه','Reject':'الرفض',
    'Delivery requests':'طلبات التسليم','Previous':'السابق','Next':'التالي','Page size':'حجم الصفحة',
    'Search warehouses':'بحث المستودعات','Search':'بحث','Remaining to production':'المتبقي للإنتاج','Schedule':'الجدول','Batches':'الدفعات','Batch':'الدفعة','Remaining':'المتبقي',
    'Request Delivery':'طلب التسليم','Quantity':'الكمية','Warehouse':'المستودع','Desired date':'التاريخ المطلوب','Remarks':'ملاحظات','Queued':'بانتظار المزامنة','Pending Production':'بانتظار الإنتاج','Under Production':'قيد الإنتاج','Released / Ready to Dispatch':'مفرج وجاهز للإرسال',
    'PCS':'قطعة','ETA':'الوصول المتوقع','Delivered':'تاريخ التسليم','Shipment Approval':'بانتظار اعتماد الشحنة',
}


def labels(user):
    from flask import g
    from ..home.ui_preferences import read_preferences
    if not hasattr(g,'factory_arabic'):
        g.factory_arabic = read_preferences(user).get('customer_factory_language') == 'ar'
    return dict(factory_rtl=g.factory_arabic,
                ft=lambda label:_AR.get(label,label) if g.factory_arabic else label)
