"""Healthcare ASN status authority; caller owns the single database transaction.

Reservations and PO commitments retain their canonical Booking identities. A
signed, actor-bound preview confirms exact effects, never creates a new ledger.
"""
from sqlalchemy import select
from itsdangerous import URLSafeTimedSerializer, BadSignature
from flask import current_app
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow, to_business_tz
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking as B, OperationsBookingHeader as H, OperationsBatchAllocation as A, OperationsOrderLine as L
from SIERRA_HEALTHCARE.app.modules.operations import booking_services as canonical
from .models import ASNBooking, UNSUCCESSFUL, RELEASED_STATES, CLOSED_MESSAGE
from .access import require_action

ALLOCATABLE=('Approved',)
_EXCEL_CLOSURE=object()  # internal only, never taken from a request
_RECONCILE_CAPABILITY=object()  # internal maintenance capability; never request data
NO_REASON='No reason recorded. This ASN was closed before mandatory reason capture was introduced.'
REASON_ERROR='Please enter a reason before confirming this status change.'
STALE_MESSAGE='This ASN changed after confirmation was opened. Review the refreshed quantities and confirm again.'


def schedule_state(status):
    return 'Returned' if status=='Returned' else 'Completed' if status=='Delivered' else 'Inactive' if status in RELEASED_STATES else 'Active'


def evidence(booking):
    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
    return booking.status=='DELIVERED' and lifecycle._verified_delivery(lifecycle._owner(booking),lifecycle.booking_lines([booking]))


def locked_bookings(asn_id):
    db.session.scalar(select(H).where(H.id==asn_id).with_for_update().execution_options(populate_existing=True))
    rows=list(db.session.scalars(select(B).where(B.booking_header_id==asn_id).order_by(B.id)
        .with_for_update().execution_options(populate_existing=True)))
    for b in rows:db.session.expire(b,['batch_allocations','transfer_out'])
    return rows


def reason_value(value, *, capability=None):
    if capability is _EXCEL_CLOSURE and (value is None or isinstance(value,str) and not value.strip()):
        return ''
    if not isinstance(value,str) or not value.strip():raise ValueError(REASON_ERROR)
    text=value.strip()
    if len(text)>2000:raise ValueError('The status change reason must contain at most 2,000 characters.')
    return text


def impact(asn,bookings,state,*,repair=False,overdue=False):
    """Exact source and PO identities; issued or contradictory rows never release."""
    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import remaining_allocation, booking_outstanding, booking_delivered
    from collections import defaultdict
    if state not in RELEASED_STATES:raise ValueError('Choose a permanent closure status.')
    if not bookings:raise ValueError('ASN has no canonical Booking line. Reconcile its history before closing.')
    ids={b.id for b in bookings}
    external=db.session.scalar(select(B.id).where(B.fulfillment_owner_booking_id.in_(ids),B.id.not_in(ids)).limit(1))
    if external or any(b.fulfillment_owner_booking_id and b.fulfillment_owner_booking_id not in ids for b in bookings):
        raise ValueError('Shared stock ownership extends outside this ASN. Reconcile its canonical lineage first.')
    lines=[];issued=[];partial=[]
    for b in bookings:
        physical_lines=lifecycle.booking_lines([b])
        has_issue=bool(physical_lines or b.transfer_out_id or b.status in ('DELIVERED','RETURNED') or any(a.status=='CONSUMED' for a in b.batch_allocations))
        owner=lifecycle._owner(b)
        recorded=defaultdict(int);actual=defaultdict(int)
        for allocation in owner.batch_allocations:
            for source in allocation.lines:
                if int(source.issued_qty or 0):recorded[int(source.inventory_allocation_id)]+=int(source.issued_qty)
        for source in physical_lines:actual[int(source.inventory_receipt_location_id)]+=int(source.quantity)
        partial_delivery=(b.status in ('AWAITING_DELIVERY','CANCELLED') and bool(recorded)
            and recorded==actual and not lifecycle.booking_returned(b)
            and sum(actual.values())<=int(owner.physical_delivery_qty))
        if partial_delivery:
            partial.append(b.id)
        elif has_issue:
            if (repair and not overdue) or (state!='Cancelled' and not overdue) or not evidence(b):
                raise ValueError('Issued stock cannot be released by an ASN status change. Use the authorized Transfer Return workflow; contradictory history requires review.')
            issued.append(b.id)
        elif b.status not in ('AWAITING_DELIVERY','CANCELLED'):
            raise ValueError('Booking commitment state requires review before closing this ASN.')
        allocations=[]
        for a in b.batch_allocations:
            if a.status!='ACTIVE' or (has_issue and not partial_delivery):continue
            if sum(int(s.allocated_qty) for s in a.lines)!=int(a.allocated_qty):
                raise ValueError('Allocation quantity does not match its physical sources. Reconcile before closing.')
            sources=[]
            for s in a.lines:
                pending=remaining_allocation(s)
                if pending<=0:continue
                source=s.inventory_allocation
                if source is None or source.receipt_id!=s.inventory_receipt_id or source.location_id!=s.location_id or (b.fulfillment_mode=="REPLACEMENT" and s.inventory_receipt.item_id!=a.item_id):
                    raise ValueError('Allocation source lineage requires review before closing.')
                sources.append({'source_id':str(s.inventory_allocation_id),'receipt_id':str(s.inventory_receipt_id),
                    'location_id':str(s.location_id),'quantity':pending,'issued_qty':int(s.issued_qty or 0)})
            allocations.append({'booking_id':str(b.id),'allocation_id':str(a.id),'reference':a.allocation_ref,
                'quantity':sum(s['quantity'] for s in sources),'original_quantity':int(a.allocated_qty),'sources':sources})
        lines.append({'booking_id':str(b.id),'po_line_id':str(b.operations_entry_id),'po_number':b.operations_entry.order.external_po_number,
            'line_number':b.operations_entry.line_number,'asn_qty':int(b.booked_qty),
            'physical_qty':sum(a['quantity'] for a in allocations),
            'commitment_qty':booking_outstanding(b) if (not has_issue or partial_delivery) and b.status=='AWAITING_DELIVERY' else 0,
            'delivered_coverage_qty':booking_delivered(b), 'completed_physical_qty':sum(actual.values()), 'allocations':allocations})
    if issued and len(issued)==len(bookings):raise ValueError('This ASN has already been issued. Use the authorized Transfer Return workflow.')
    return {'asn_qty':sum(r['asn_qty'] for r in lines),'physical_qty':sum(r['physical_qty'] for r in lines),
        'commitment_qty':sum(r['commitment_qty'] for r in lines),'lines':lines,'issued_booking_ids':issued,
        'partial_booking_ids':partial}


def _signer():return URLSafeTimedSerializer(current_app.secret_key,salt='asn-closure-0233')


def preview_closure(user,asn_id,data):
    from .services import get_header,status_value
    from .editor import snapshot
    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
    state=status_value(data.get('status'))
    require_action(user,'cancel' if state in ('Cancelled','Rejected') else 'status')
    asn=get_header(user,asn_id,manage=True,lock=True);lifecycle.guard_asn(asn)
    bookings=locked_bookings(asn.id)
    values=impact(asn,bookings,state)
    token=_signer().dumps({'actor':str(user.id),'asn':str(asn.id),'status':state,'snapshot':snapshot(asn,bookings),'impact':values})
    # Preview has no writes. Locks are released by request teardown.
    return {'status':state,'impact':{**values,**{k:str(values[k]) for k in ('asn_qty','physical_qty','commitment_qty')}},'confirmation_token':token}


def _confirmation(user,asn,bookings,state,data,values,*,capability=None):
    from .editor import snapshot
    reason=reason_value(data.get('reason'),capability=capability)
    if data.get('confirmed') is not True:raise ValueError('Explicit confirmation is required before permanently closing this ASN.')
    try:saved=_signer().loads(data.get('confirmation_token',''),max_age=1800)
    except BadSignature:raise ValueError('Open the closure confirmation and review the current quantities before confirming.') from None
    if saved.get('actor')!=str(user.id) or saved.get('asn')!=str(asn.id) or saved.get('status')!=state:
        raise ValueError('The closure confirmation does not match this user, ASN or status.')
    if saved.get('snapshot')!=snapshot(asn,bookings) or saved.get('impact')!=values:raise ValueError(STALE_MESSAGE)
    return reason


def transition(asn,bookings,state,*,actor,description,system_generated=False,repair=False,confirmation=None,_overdue=False,_excel=None):
    """All interactive status writes validate permission, reason and confirmation.

    Repair may only finish the existing terminal state. It cannot reopen a record
    or invent a historical reason. Delivered is an internal evidence-only action.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
    from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
    lock_booking_sources((('booking', int(asn.id)),))
    # Reload under the same ASN -> header -> bookings -> PO lock order as delivery.
    asn=db.session.scalar(select(ASNBooking).where(ASNBooking.id==asn.id).with_for_update().execution_options(populate_existing=True))
    bookings=locked_bookings(asn.id);previous=asn.status
    previous_delivery_date=bookings[0].delivery_date.isoformat() if bookings and bookings[0].delivery_date else None
    if repair:
        if state!=previous and not (state=='Delivered' and previous not in RELEASED_STATES):raise ValueError(CLOSED_MESSAGE)
    else:lifecycle.guard_asn(asn)
    if state=='Review' and not (_overdue or repair):raise ValueError('Review is assigned only by overdue processing.')
    actor_id=actor.id if actor is not None else None
    if state not in RELEASED_STATES:
        if state=='Delivered':
            if not system_generated or not bookings or not all(evidence(b) for b in bookings):raise ValueError('Delivered is set only by confirmed Warehouse Transfer Out.')
        elif state not in ('New','Approved'):raise ValueError('Unsupported ASN status.')
        else:
            require_action(actor,'status')
            if previous not in ('New','Approved') or any(b.status!='AWAITING_DELIVERY' or b.transfer_out_id for b in bookings):raise ValueError('Only an open, unissued ASN can change this status.')
            if state=='New' and any(a.status=='ACTIVE' for b in bookings for a in b.batch_allocations):raise ValueError('An allocated ASN must remain Approved until stock is removed or the ASN is closed.')
        old_dates=[b.delivery_date.isoformat() if b.delivery_date else None for b in bookings]
        changed=previous!=state
        if state=='Approved':
            when=approval_date(state,(confirmation or {}).get('delivery_date',bookings[0].delivery_date))
            if any(b.delivery_date!=when for b in bookings):require_action(actor,'date')
            for b in bookings:
                if b.delivery_date!=when:changed=True
                b.delivery_date=when
        if state=='Delivered':
            for b in bookings:
                for a in b.batch_allocations:
                    if a.status=='ACTIVE':a.status='CONSUMED';changed=True
        if not changed:return False
        asn.status=state
        after={'status':state,'schedule_status':schedule_state(state),'system_description':description,'repair':repair,'delivery_date':bookings[0].delivery_date.isoformat() if bookings and bookings[0].delivery_date else None,'previous_delivery_dates':old_dates}
    else:
        if not repair and not _overdue:require_action(actor,'cancel' if state in ('Cancelled','Rejected') else 'status')
        list(db.session.scalars(select(L).where(L.id.in_({b.operations_entry_id for b in bookings})).order_by(L.id).with_for_update().execution_options(populate_existing=True)))
        list(db.session.scalars(select(A).where(A.operations_booking_id.in_([b.id for b in bookings]),A.status=='ACTIVE').order_by(A.id).with_for_update().execution_options(populate_existing=True)))
        values=impact(asn,bookings,state,repair=repair,overdue=_overdue)
        reason=description if repair or _overdue else _confirmation(actor,asn,bookings,state,confirmation or {},values,capability=_excel)
        if _excel is _EXCEL_CLOSURE and confirmation.get('delivery_date') != previous_delivery_date:
            require_action(actor,'date')
            when=approval_date(previous,confirmation['delivery_date'])
            for booking in bookings:
                booking.delivery_date=when
            db.session.flush()
        by_id={str(b.id):b for b in bookings}
        closed=[];consumed=[]
        for row in values['lines']:
            b=by_id[row['booking_id']]
            if b.id in values['issued_booking_ids']:
                for a in b.batch_allocations:
                    if a.status=='ACTIVE':a.status='CONSUMED';consumed.append(str(a.id))
            elif b.id in values['partial_booking_ids'] and b.status=='AWAITING_DELIVERY':
                from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import cancel_outstanding_booking
                cancel_outstanding_booking(actor,b,reason,action_kind='asn_outstanding_booking_closed',_closure_capability=_excel)
                closed.append(str(b.id))
            elif row['commitment_qty']:
                canonical._cancel_single_booking(booking_id=b.id,reason=reason,actor_id=actor_id,
                    _closure_capability=_RECONCILE_CAPABILITY if repair or _overdue else _excel)
                closed.append(str(b.id))
            elif row['physical_qty']:canonical.release_active_booking_allocation(booking=b,reason=reason,actor_id=actor_id)
        if previous==state and not (closed or consumed or values['physical_qty']):return False
        asn.status=state
        after={'status':state,'schedule_status':'Inactive','released_physical_qty':values['physical_qty'],
            'released_commitment_qty':values['commitment_qty'],'release_lines':values['lines'],
            'released_allocations':[a for row in values['lines'] for a in row['allocations']],
            'closed_po_commitments':closed,'consumed_allocations':consumed,'repair':repair,
            ('system_description' if repair or _overdue else 'reason'):reason, 'system_generated':bool(_overdue),
            'delivery_date':bookings[0].delivery_date.isoformat() if bookings and bookings[0].delivery_date else None}
    if _excel is _EXCEL_CLOSURE:
        after['excel_import']=True
    if previous=='New' and state=='Approved' and asn.batch_instructions and _excel is not _EXCEL_CLOSURE:
        from .batch_upload import reserve
        db.session.flush()
        reserve(actor,asn,bookings)
    for b in bookings:b.updated_at=utcnow()
    add_audit_event(module='asn_booking',action='asn_reconciled' if repair else 'asn_status',
        summary=f'ASN {asn.asn_number}: {previous} → {state}.',entity_type='asn_booking',entity_id=asn.id,
        reference=asn.asn_number,actor_id=actor_id,
        metadata={'before':{'status':previous,'schedule_status':schedule_state(previous),'delivery_date':previous_delivery_date},'after':after})
    db.session.flush()
    return values if state in RELEASED_STATES else True


def success_message(state,values):
    physical=int(values['physical_qty']);commitment=int(values['commitment_qty'])
    return (f'ASN marked as {state}. '+(f'{physical:,} allocated stock units released. ' if physical else 'No physical stock was allocated. ')
        +f'{commitment:,} Sales PO commitment units released. This record is now read-only.')


def closure_information(asn,bookings):
    """Read existing status audit; scope every quantity to authorized child IDs."""
    if asn.status=='Review':return None
    if asn.status not in UNSUCCESSFUL+('Returned',):return None
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent,User
    from .remarks import current_cycle
    events=list(db.session.scalars(select(AuditEvent).where(AuditEvent.entity_type=='asn_booking',AuditEvent.entity_id==asn.id,
        current_cycle() if asn.status in UNSUCCESSFUL else True,
        AuditEvent.action.in_(('asn_status','asn_reconciled','asn_created'))).order_by(AuditEvent.id)))
    ids={str(b.id):b for b in bookings};groups={str(a.id):b.id for b in bookings for a in b.batch_allocations}
    state=asn.status
    if state=='Returned':
        prior=next((e for e in reversed(events) if (e.event_metadata or {}).get('after',{}).get('status') in UNSUCCESSFUL),None)
        if prior is None:return None
        state=prior.event_metadata['after']['status']
    relevant=[e for e in events if (e.event_metadata or {}).get('after',{}).get('status')==state]
    original=next((e for e in reversed(relevant) if e.action=='asn_status' and (e.event_metadata or {}).get('before',{}).get('status')!=state),None)
    if original is None:original=next((e for e in relevant if e.action!='asn_reconciled'),None)
    if original: relevant=[e for e in relevant if e.id>=original.id]
    after=(original.event_metadata or {}).get('after',{}) if original else {}
    before=(original.event_metadata or {}).get('before') or {} if original else {}
    actor=db.session.get(User,original.actor_id) if original and original.actor_id else None
    when=to_business_tz(original.created_at) if original else None
    physical=0;commitment=0;known=False
    for event in relevant:
        meta=(event.event_metadata or {}).get('after',{})
        if 'release_lines' in meta:
            known=True
            for row in meta['release_lines']:
                if str(row['booking_id']) in ids:physical+=int(row['physical_qty']);commitment+=int(row['commitment_qty'])
        elif 'released_allocations' in meta:
            known=True
            physical+=sum(int(a['quantity']) for a in meta['released_allocations'] if str(a['allocation_id']) in groups)
            commitment+=sum(int(ids[str(i)].booked_qty) for i in meta.get('closed_po_commitments',[]) if str(i) in ids)
    release_complete=all(b.status!='AWAITING_DELIVERY' and all(a.status!='ACTIVE' for a in b.batch_allocations) for b in bookings)
    return {'previous_status':before.get('status') or '—','final_status':state,'closed_by':actor.username if actor else ('System' if after.get('system_generated') else '—'),
        'closed_date':when.strftime('%d %b %Y') if when else '—','closed_time':when.strftime('%I:%M %p %Z') if when else '—',
        'physical_qty':physical if known else None,'commitment_qty':commitment if known else None,
        'reason':after.get('reason') or ('—' if after.get('excel_import') else NO_REASON),'reason_title':{'Cancelled':'Cancellation Reason','Not Delivered':'Non-Delivery Reason','Rejected':'Rejection Reason'}[state],
        'release_complete':release_complete}


def reconcile_batch(*,limit=100,after_id=0):
    """Bounded maintenance, called after the existing database identity guard.

    Never changes the historical terminal status or fabricates its original
    reason. Contradictory physical evidence requires review, with no stock write.
    """
    ids=list(db.session.scalars(select(ASNBooking.id).where(ASNBooking.id>after_id).order_by(ASNBooking.id).limit(limit)))
    result={'checked':len(ids),'corrected':0,'needs_review':[],'next_id':ids[-1] if ids else 0}
    for identity in ids:
        try:
            with db.session.begin_nested():
                from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
                lock_booking_sources((('booking', int(identity)),))
                asn=db.session.scalar(select(ASNBooking).where(ASNBooking.id==identity).with_for_update().execution_options(populate_existing=True))
                bookings=locked_bookings(asn.id)
                from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
                if asn.status=='Returned':continue
                if asn.status in RELEASED_STATES:state=asn.status
                elif any(lifecycle.booking_returned(b) for b in bookings):continue
                elif bookings and all(evidence(b) for b in bookings):state='Delivered'
                elif asn.status=='Delivered':raise ValueError('Delivered ASN lacks complete confirmed physical evidence.')
                else:continue
                if transition(asn,bookings,state,actor=None,description='Canonical outstanding ASN reservation and PO commitment reconciliation',system_generated=True,repair=True):result['corrected']+=1
        except (ValueError,canonical.BookingValidationError):result['needs_review'].append(str(identity))
    return result


def approval_date(status,value,*,now=None):
    """Same date policy for creation, upload, approval and rescheduling."""
    from apex_runtime.business_dates import planned
    return planned(value, future=status=='Approved', optional=status!='Approved', now=now)
