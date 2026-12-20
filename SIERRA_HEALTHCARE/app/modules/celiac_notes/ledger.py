"""Celiac note balances. The sales invoice and stock ledger remain independent."""
from collections import defaultdict
from datetime import date
import hashlib
import json
import re
from uuid import UUID

from sqlalchemy import select, func, or_, text
from ...core.audit import add_audit_event
from ...core.models import User
from ...core.timezone import business_today, utcnow
from ...extensions import db
from ..delivery_requests.models import (DeliveryRequest as Request, DeliveryRequestLine as RequestLine,
    DELIVERY_REQUEST_TERMINAL_STATUSES, DELIVERY_REQUEST_ACCEPTED)
from ..delivery_requests.celiac_selection import hospital_for
from ..invoices.models import Invoice
from ..transfer_out.models import TransferOut
from .models import Note, Attached, Contribution, Event, Quantity
from . import source


def positive(raw):
    if not re.fullmatch(r'[0-9]{1,19}',str(raw)) or not 0<int(raw)<2**63:
        raise ValueError('Choose a valid record and use positive whole quantities.')
    return int(raw)


def identity(raw):
    try:
        return str(UUID(str(raw)))
    except ValueError:
        raise ValueError('Reopen this form to submit a new entry.') from None


def digest(values):
    return hashlib.sha256(json.dumps(values,sort_keys=True,default=str).encode()).hexdigest()


def audit(user,n,action,**details):
    add_audit_event(module='celiac_notes',action=action,actor_id=user.id,
        entity_type='celiac_note',entity_id=n.id,reference=n.reference,
        summary=f'{n.reference} · {action.replace("_"," ")}',metadata=details)


def visible(user,query=''):
    allowed=source.eligible_ids(user)
    hidden=select(Attached.id).where(Attached.note_id==Note.id,
        or_(Attached.active,Note.status=='CANCELLED'),Attached.invoice_id.not_in(allowed)).correlate(Note).exists()
    stmt=select(Note).where(~hidden)
    if query.strip():
        matches=lambda col: col.icontains(query.strip()[:200],autoescape=True)
        stmt=stmt.where(or_(*(matches(c) for c in (Note.reference,Note.internal_po,Note.po_number,Note.area,Note.hospital)),
            select(Attached.id).where(Attached.note_id==Note.id,Attached.active,
                matches(Attached.invoice_number)).correlate(Note).exists()))
    return stmt


def get(user,nid,*,lock=False):
    stmt=visible(user).where(Note.id==positive(nid))
    n=db.session.scalar(stmt)
    if not n:
        raise ValueError('This note is unavailable or outside your invoice scope.')
    if lock:
        # Lock PO, invoice and note in the order used by booking confirmation.
        ids=attachments(n)
        source._lock_documents([a.invoice_id for a in ids])
        n=db.session.scalar(stmt.with_for_update(of=Note).execution_options(populate_existing=True))
        if not n or n.status!='ACTIVE' or [a.id for a in ids]!=[a.id for a in attachments(n)]:
            raise ValueError('This note changed. Open its latest details before continuing.')
    return n


def attachments(n):
    return list(db.session.scalars(select(Attached).where(Attached.note_id==n.id,
        Attached.active==(n.status=='ACTIVE')).order_by(Attached.id)))


def same_group(n,doc):
    if (n.order_id,n.internal_po)!=(doc['order_id'],doc['internal_po']):
        raise ValueError(f"Invoice {doc['number']} has another Sales PO or Internal PO Number. Select {n.po_number} - {n.internal_po}.")


def save(user,form):
    token=identity(form.get('token'))
    ids=[positive(i) for i in form.getlist('invoice_id')]
    if not ids or len(set(ids))!=len(ids):
        raise ValueError('Select one or more invoices once each.')
    hospital_id=positive(form.get('hospital_id'))
    fingerprint=digest([hospital_id,sorted(ids)])
    db.session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,345))'),
                       dict(key='note:'+str(user.id)+token))
    old=db.session.scalar(select(Note).where(Note.created_by==user.id,Note.token==token))
    if old:
        if old.digest!=fingerprint:
            raise ValueError('This submission already saved a different selection.')
        return get(user,old.id)
    hospital=hospital_for(user,hospital_id,lock=True)
    event_rows=[]
    docs=source.load(user,hospital.area_id,ids,lock=True,event_rows=event_rows)
    source.check_unbooked(ids)
    first=docs[0]
    internal=first['internal_po']
    db.session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,345))'),dict(key='number:'+internal))
    seq=db.session.scalar(select(func.max(Note.seq)).where(Note.internal_po==internal)) or 0
    n=Note(hospital_id=hospital.id,hospital=hospital.name,area_id=hospital.area_id,area=hospital.area.name,
        order_id=first['order_id'],po_number=first['po_number'],internal_po=internal,seq=seq+1,
        reference=f'{internal}-{seq+1}',token=token,digest=fingerprint,created_by=user.id)
    conflicts=source.attached(ids)
    units={}
    for doc in docs:
        same_group(n,doc)
        if doc['id'] in conflicts:
            raise ValueError(f"Invoice {doc['number']} is already on a Celiac Delivery Note.")
        for line in doc['lines']:
            if units.setdefault(line['item_id'],line['uom'])!=line['uom']:
                raise ValueError(f"Incompatible units for {line['name']}.")
    db.session.add(n)
    db.session.flush()
    for doc in docs:
        a=Attached(note_id=n.id,invoice_id=doc['id'],invoice_number=doc['number'])
        db.session.add(a)
        db.session.flush()
        for line in doc['lines']:
            db.session.add(Contribution(attachment_id=a.id,invoice_line_id=line['id'],po_line_id=line['po_line_id'],
                item_id=line['item_id'],uom=line['uom'],qty=line['qty']))
    # Import only event identities. Net units remain live after releases and returns.
    seen=set()
    for entry in event_rows:
        if entry['transfer_id'] in seen:
            continue
        seen.add(entry['transfer_id'])
        db.session.add(Event(note_id=n.id,seq=len(seen),delivered_on=entry['date'],actor_id=entry['actor_id'],
            reference=entry['reference'],transfer_id=entry['transfer_id']))
    db.session.flush()
    snapshot(n,user)
    audit(user,n,'created',invoice_ids=ids,internal_po=internal)
    return n


def pending(n,exclude=None):
    from ..delivery_requests.request_quantities import prior_delivered_quantities
    from ..delivery_requests.models import DeliveryRequestOffer as Offer, DeliveryRequestOfferLine as Part
    overdue=select(Offer.id).where(Offer.delivery_request_id==Request.id,
        Offer.workflow_cycle==Request.workflow_cycle, Offer.status=='AWAITING_RESPONSE',
        Offer.expires_at<=func.current_timestamp()).correlate(Request).exists()
    stmt=(select(Request,RequestLine).join(RequestLine,RequestLine.delivery_request_id==Request.id)
          .where(Request.celiac_note_id==n.id,func.coalesce(Request.celiac_calculation_snapshot['mode'].astext,'QUANTITY')!='VALUE',~overdue,Request.status.notin_(tuple(DELIVERY_REQUEST_TERMINAL_STATUSES|{DELIVERY_REQUEST_ACCEPTED})),
                 RequestLine.status.notin_(tuple(DELIVERY_REQUEST_TERMINAL_STATUSES|{DELIVERY_REQUEST_ACCEPTED}))))
    if exclude:
        stmt=stmt.where(Request.id!=exclude)
    counts=defaultdict(int)
    remaining={}
    previous={}
    plans={}
    assigned={}
    for r,line in db.session.execute(stmt):
        if r.workflow_cycle==1:
            if r.id not in plans:
                cfg=r.celiac_calculation_snapshot or {}
                plans[r.id]={int(p['line']):p['slices'] for p in cfg.get('assignments',[])
                             if cfg.get('mode')=='QUANTITY'}
            if line.operations_entry_id in plans[r.id]:
                assigned[line.id]=(line.operations_entry_id,plans[r.id][line.operations_entry_id])
        if r.workflow_cycle>1 and r.id not in previous:
            previous[r.id]=prior_delivered_quantities(r)
        demand=max(0,line.requested_qty-previous.get(r.id,{}).get(line.id,0))
        remaining[line.id]=demand
        counts[line.operations_entry_id]+=demand
    # Protect an awaiting proposal's exact invoice slices before distributing
    # the other requests' unassigned PO-line demand. Never count both.
    exact=defaultdict(int)
    applied=defaultdict(int)
    if remaining:
        from ..customer_delivery.models import BookingInvoiceAllocation as Link
        proposals=(select(RequestLine.id, RequestLine.operations_entry_id, Link.invoice_line_id, Link.quantity)
            .select_from(RequestLine)
            .join(Request, Request.id==RequestLine.delivery_request_id)
            .join(Part, Part.delivery_request_line_id==RequestLine.id)
            .join(Offer, Offer.id==Part.offer_id)
            .join(Link, Link.delivery_request_offer_line_id==Part.id)
            .where(RequestLine.id.in_(remaining), Offer.workflow_cycle==Request.workflow_cycle,
                   Offer.status=='AWAITING_RESPONSE', Link.revoked_correction_id.is_(None))
            .order_by(Link.id))
        for rid,pid,lid,qty in db.session.execute(proposals):
            used=min(qty,remaining[rid])
            exact[lid]+=used
            applied[rid,lid]+=used
            remaining[rid]-=used
            counts[pid]-=used
    # An assignment may use a later invoice for the same PO line when
    # earlier contributions are already committed by value. Keep that identity.
    for rid,(pid,slices) in assigned.items():
        for part in slices:
            lid=int(part['invoice_line'])
            used=min(remaining[rid],max(0,part['qty']-applied[rid,lid]))
            if used:
                exact[lid]+=used
                remaining[rid]-=used
                counts[pid]-=used
    return counts,exact


def snapshot(n,user,exclude=None):
    links=attachments(n)
    event_rows=[]
    docs=source.load(user,n.area_id,[a.invoice_id for a in links],event_rows=event_rows)
    saved={c.invoice_line_id:c for c in db.session.scalars(select(Contribution).where(
        Contribution.attachment_id.in_([a.id for a in links])).order_by(Contribution.id))}
    lines={}
    for doc in docs:
        same_group(n,doc)
        for v in doc['lines']:
            c=saved.get(v['id'])
            if not c or (c.po_line_id,c.item_id,c.uom)!=(v['po_line_id'],v['item_id'],v['uom']):
                raise ValueError(f"Invoice {doc['number']} changed. Review its original items and quantities.")
            lines[v['id']]=dict(v,cid=c.id,manual=0,number=doc['number'])
    if lines.keys()!=saved.keys():
        raise ValueError('Invoice membership changed. Review this note before posting.')
    events=list(db.session.scalars(select(Event).where(Event.note_id==n.id).order_by(Event.seq)))
    actors=dict(db.session.execute(select(User.id,User.username).where(User.id.in_(
        {i for e in events for i in (e.actor_id,e.voided_by) if i}))).all())
    manual=defaultdict(list)
    by_id={v['cid']:v for v in lines.values()}
    for q in db.session.scalars(select(Quantity).where(Quantity.event_id.in_([e.id for e in events]))):
        if q.note_line_id in by_id:
            manual[q.event_id].append((by_id[q.note_line_id],q.qty))
    net=defaultdict(list)
    for entry in event_rows:
        net[entry['transfer_id']].append((lines[entry['invoice_line_id']],entry['qty']))
    from .values import project,slice_value
    covered=defaultdict(int)
    columns={}
    for e in events:
        group=e.event_group or e.id
        col=columns.setdefault(group,dict(event=e,refs=[],actor=actors.get(e.actor_id,'—'),
            corrected_by=actors.get(e.voided_by),qty=defaultdict(int),value=defaultdict(int)))
        col['refs'].append(e.reference)
        for v,qty in (net[e.transfer_id] if e.transfer_id else manual[e.id]):
            col['qty'][v['item_id']]+=qty
            before=covered[v['id']]
            col['value'][v['item_id']]+=slice_value(v,before+qty)-slice_value(v,before)
            if not e.voided_at:
                covered[v['id']]+=qty
            if not e.transfer_id and not e.voided_at:
                v['manual']+=qty
    requests,exact=pending(n,exclude)
    items={}
    for v in lines.values():
        row=items.setdefault(v['item_id'],dict(id=v['item_id'],name=v['name'],code=v['code'],uom=v['uom'],
            qty=0,booked=0,remaining=0,available=0,pending=0))
        if row['uom']!=v['uom']:
            raise ValueError(f"Units differ for {v['name']}. Check invoice units before combining quantities.")
        pid=v['po_line_id']
        v['remaining']=v['qty']-v['manual']-v['delivered']
        free=v['remaining']-v['booked']
        if free<0:
            raise ValueError(f"Review {v['name']}. Delivery and booking quantities exceed the invoice.")
        reserved=exact.pop(v['id'],0)
        if reserved>free:
            raise ValueError(f"Review the pending invoice allocation for {v['name']}.")
        unassigned=min(requests[pid],free-reserved)
        v['pending']=reserved+unassigned
        requests[pid]-=unassigned
        v['available']=free-v['pending']
        for key in ('qty','remaining','available','booked','pending'):
            row[key]+=v[key]
    if any(requests.values()) or any(exact.values()):
        raise ValueError('A linked request exceeds the current invoice balance. Review its commitments.')
    return project(n,docs,lines,columns,exclude)


def quantities(form):
    values={}
    for k in form:
        if k.startswith('qty_'):
            if len(form.getlist(k))!=1 or k!='qty_'+str(positive(k[4:])):
                raise ValueError('Select each item only once.')
            if form[k].strip():
                values[positive(k[4:])]=positive(form[k].strip())
    if not values:
        raise ValueError('Enter a positive quantity for at least one item.')
    return values


def split(view,values):
    remaining=dict(values)
    result=[]
    for line in view['lines']:
        item=line['item_id']
        take=min(remaining.get(item,0),line['available'])
        if take:
            remaining[item]-=take
            result.append((line,take))
    for row in view['rows']:
        if remaining.pop(row['id'],0):
            raise ValueError(f"{row['name']} has {row['available']:,} {row['uom']} available. Review the quantity.")
    if remaining:
        raise ValueError('This item is outside the selected note.')
    return result


def record(user,n,form):
    token=identity(form.get('token'))
    day=date.fromisoformat(form.get('delivered_on',''))
    if day>business_today():
        raise ValueError('Use the actual delivery date, no later than today.')
    reference=form.get('reference','').strip()
    if len(reference)>150:
        raise ValueError('The original delivery reference must be 150 characters or fewer.')
    values=quantities(form)
    fingerprint=digest([day,reference,values])
    existing=db.session.scalar(select(Event).where(Event.note_id==n.id,Event.token==token))
    if existing:
        if existing.digest!=fingerprint:
            raise ValueError('This form has already recorded a different delivery.')
        return
    if db.session.scalar(select(TransferOut.id).where(func.lower(TransferOut.transfer_ref)==reference.lower())) or db.session.scalar(
        select(Event.id).where(Event.note_id==n.id,Event.voided_at.is_(None),func.lower(Event.reference)==reference.lower())):
        raise ValueError('This reference already exists. Use the confirmed delivery or correct its original manual entry.')
    view=snapshot(n,user)
    for col in view['columns']:
        event=col['event']
        if (not reference and event.transfer_id and event.delivered_on==day
                and {k:v for k,v in col['qty'].items() if v}==values):
            raise ValueError('A confirmed transfer matches these quantities and date. For a separate delivery, enter its distinct original reference.')
    portions=split(view,values)
    seq=db.session.scalar(select(func.max(Event.seq)).where(Event.note_id==n.id)) or 0
    reference=reference or f'MNL-{n.id}-{seq+1}'
    event=Event(note_id=n.id,seq=seq+1,delivered_on=day,reference=reference,
        token=token,digest=fingerprint,actor_id=user.id)
    db.session.add(event)
    db.session.flush()
    for v,q in portions:
        db.session.add(Quantity(event_id=event.id,note_line_id=v['cid'],qty=q))
    audit(user,n,'delivery_recorded',event_id=event.id,reference=reference,quantities=values,date=str(day))


def correct(user,n,form):
    reason=form.get('reason','').strip()
    if not reason or len(reason)>1000:
        raise ValueError('Enter a reason for this correction.')
    if form.get('event_id'):
        event=db.session.scalar(select(Event).where(Event.note_id==n.id,Event.id==positive(form['event_id']),
            Event.transfer_id.is_(None)).with_for_update())
        if not event:
            raise ValueError('Only manual history can be reversed here.')
        if not event.voided_at:
            event.voided_at,event.void_reason,event.voided_by=utcnow(),reason,user.id
            audit(user,n,'manual_delivery_reversed',event_id=event.id,reason=reason)
        return
    if db.session.scalar(select(Request.id).where(Request.celiac_note_id==n.id).limit(1)) or db.session.scalar(
            select(Event.id).where(Event.note_id==n.id,Event.voided_at.is_(None)).limit(1)):
        raise ValueError('This note has delivery or request history. Keep the original references.')
    if any(row["booked"] for row in snapshot(n,user)["rows"]):
        raise ValueError("Cancel the outstanding bookings before cancelling this note.")
    for a in attachments(n):
        if not a.active:
            continue
        a.active=False
    n.status='CANCELLED'
    audit(user,n,'note_cancelled',reason=reason)


def version(n):
    return digest([a.invoice_id for a in attachments(n)])


def amend(user,form):
    n=get(user,form.get('note_id'),lock=True)
    ids=[positive(i) for i in form.getlist('invoice_id')]
    old=attachments(n)
    prev=[a.invoice_id for a in old]
    if sorted(prev)==sorted(ids):
        return n
    if version(n)!=form.get('version'):
        raise ValueError('Another user changed the invoices. Review the new list first.')
    if db.session.scalar(select(Request.id).where(Request.celiac_note_id==n.id).limit(1)) or db.session.scalar(
            select(Event.id).where(Event.note_id==n.id).limit(1)):
        raise ValueError('The invoice list is fixed once request or delivery history exists.')
    docs=source.load(user,n.area_id,ids,lock=True)
    source.check_unbooked(ids)
    conflicts=source.attached(ids)
    for doc in docs:
        same_group(n,doc)
        if conflicts.get(doc['id'],n.id)!=n.id or any(l['booked'] or l['delivered'] for l in doc['lines']):
            raise ValueError(f"Invoice {doc['number']} is already committed. Review its history.")
    if any(l['booked'] for d in snapshot(n,user)['docs'] for l in d['lines']):
        raise ValueError('An attached invoice is already booked.')
    past={a.invoice_id:a for a in db.session.scalars(select(Attached).where(Attached.note_id==n.id))}
    for a in old:
        a.active=a.invoice_id in ids
    for doc in docs:
        if doc['id'] in past:
            past[doc['id']].active=True
            continue
        a=Attached(note_id=n.id,invoice_id=doc['id'],invoice_number=doc['number'])
        db.session.add(a)
        db.session.flush()
        for v in doc['lines']:
            db.session.add(Contribution(attachment_id=a.id,invoice_line_id=v['id'],po_line_id=v['po_line_id'],
                item_id=v['item_id'],uom=v['uom'],qty=v['qty']))
    db.session.flush()
    snapshot(n,user)
    audit(user,n,'invoices_updated',before=prev,after=ids)
    return n
