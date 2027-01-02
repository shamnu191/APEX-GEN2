"""One verified change per ASN. Preview plans carry no write authority."""
from collections import Counter, defaultdict
from hashlib import sha256
import json

from sqlalchemy import select, func, tuple_
from apex_runtime.business_dates import parse
from ...extensions import db
from ..customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
from ..customer_delivery.services import _lock_po_lines
from ..invoices.booking_locks import lock_booking_sources
from ..operations.models import OperationsBooking as Booking, OperationsBookingHeader as Header
from . import batch_upload as lots, lifecycle, services as svc
from .access import require_action
from .editor import snapshot, sources
from .models import ASNBooking, INITIAL_STATUSES, UNSUCCESSFUL


def text(value):
    return '' if value is None else str(value).strip()


def common(rows, key, title, normalize=text):
    values = {normalize(row[key]) for row in rows if text(row.get(key))}
    if len(values)>1:
        raise ValueError(f'Conflicting {title} values on the same ASN.')
    return next(iter(values), None)


def _load(user, names, pairs, lock):
    """Order locks consistently with invoice, allocation and closure workflows."""
    query = select(ASNBooking).where(ASNBooking.asn_number.in_(names)).order_by(ASNBooking.id)
    headers = {a.asn_number:a for a in db.session.scalars(query)}
    ids = [a.id for a in headers.values()]
    if lock:
        lock_booking_sources(('booking', identity) for identity in ids)
    # Resolve creation fields only for references absent from the ASN register.
    new_pairs = {pair for name,pair in pairs.items() if name not in headers and all(pair)}
    if lock:
        lines = list(db.session.scalars(select(Booking.operations_entry_id).where(Booking.booking_header_id.in_(ids))))
        if new_pairs:
            order, line = svc.OperationsOrder, svc.OperationsOrderLine
            lines.extend(db.session.scalars(select(line.id).join(order,order.id==line.operations_order_id)
                .where(tuple_(func.btrim(order.external_po_number),func.btrim(line.line_number)).in_(sorted(new_pairs)))))
        _lock_po_lines(lines)
        locked = {a.asn_number:a for a in db.session.scalars(query.with_for_update(of=ASNBooking)
            .execution_options(populate_existing=True))}
        if {k:v.id for k,v in locked.items()}!={k:v.id for k,v in headers.items()}:
            raise ValueError(lifecycle.STALE_MESSAGE)
        headers = locked
        if ids:
            for model, field in ((Header,Header.id),(Booking,Booking.booking_header_id)):
                list(db.session.scalars(select(model.id).where(field.in_(ids)).order_by(model.id).with_for_update()))
    by_header = defaultdict(list)
    if ids:
        for booking in svc.visible_bookings(user, ids, fresh=lock):
            by_header[booking.booking_header_id].append(booking)
    counts = dict(db.session.execute(select(Booking.booking_header_id,func.count(Booking.id))
        .where(Booking.booking_header_id.in_(ids)).group_by(Booking.booking_header_id)).all()) if ids else {}
    resolved = svc.resolve_lines(user, new_pairs, action='upload') if new_pairs else {}
    return headers, by_header, counts, resolved


def _changes(user, group, header, booking, rows, lock):
    previous = header.status
    state = group['status']
    new_date = group['delivery_date']
    old_date = group['_old_date']
    status_change = previous != state
    date_change = old_date != new_date
    proforma_change = group['proforma_number'] != header.proforma_number
    closing = status_change and state in UNSUCCESSFUL
    approving = status_change and state == 'Approved'
    physical = sources(booking)
    active = [s for s in physical if s['status'] in ('ACTIVE','CONSUMED')]
    group['_allocated'] = sum(s['quantity'] for s in active if s['status']=='ACTIVE')
    legacy = json.loads(header.batch_instructions or '[]')
    supplied = any(lots.label(raw) for raw in rows)
    allocate = supplied and not active and not legacy and not closing and previous in INITIAL_STATUSES
    if supplied and not allocate:
        saved = Counter()
        if legacy and (not active or previous=='New'):
            for p in legacy:
                saved[tuple(p['lot'])]+=p['qty']
        else:
            for s in active or (physical if previous not in INITIAL_STATUSES else []):
                saved[(int(s['item_id']),s['batch'],s['mfg'] or '',s['exp'] or '')]+=s['original_quantity']
        lots.compare_split(rows,saved,allow_extra=bool(active and not legacy and not closing
            and previous in INITIAL_STATUSES and group['_allocated']<booking.physical_delivery_qty))
        allocate=any(row.get('_append_lot') for row in rows)
    pending = []
    if legacy and previous=='New' and (supplied or approving) and state in INITIAL_STATUSES:
        pending = lots.outstanding(legacy,[booking],sources)
    if not any((date_change, status_change, proforma_change, allocate, pending)):
        return 'unchanged'
    if previous not in INITIAL_STATUSES:
        raise ValueError('This ASN is read-only. Use the authorized Re-Open workflow where available.')
    svc.stock_lifecycle.guard_asn(header)
    if date_change:
        require_action(user,'date')
        lifecycle.approval_date(previous if closing else state,new_date)
        if booking.status!='AWAITING_DELIVERY':
            raise ValueError('Only an open booking can be rescheduled.')
    if status_change:
        require_action(user,'cancel' if state in ('Cancelled','Rejected') else 'status')
        if not closing and (booking.status!='AWAITING_DELIVERY' or booking.transfer_out_id):
            raise ValueError('Only an open, unissued ASN can change this status.')
        if state=='New' and active:
            raise ValueError('An allocated Approved ASN cannot return to New.')
    if approving:
        if not group['_explicit_date']:
            raise ValueError('Enter a future Delivery Date in column F to approve a New ASN.')
        lifecycle.approval_date(state,new_date)
    if not closing and (date_change or approving) and new_date:
        if any(s['exp'] and s['exp']<new_date and s['status']=='ACTIVE' for s in active):
            raise ValueError('A reserved batch expires before the proposed delivery date.')
    if proforma_change and not svc.can_update_proforma(header,[booking]):
        raise ValueError('The Proforma Number cannot be changed on an issued or closed ASN.')
    if closing:
        impact = lifecycle.impact(header,[booking],state)
        if not lock:
            rows[0]['_closure_token']=lifecycle._signer().dumps(dict(actor=str(user.id),asn=str(header.id),
                status=state,snapshot=snapshot(header,[booking]),impact=impact))
        group['_impact']=impact
        group['_closure_token']=rows[0].get('_closure_token')
    if allocate or pending:
        require_action(user,'allocate')
        if booking.status!='AWAITING_DELIVERY' or booking.transfer_out_id or booking.delivered_coverage_qty:
            raise ValueError('Stock can only be added to an unissued, open booking.')
        svc.validate_asn_line(booking.operations_entry)
        if state=='New' and previous!='New':
            raise ValueError('Use the existing Approved status to allocate this booking.')
        if pending:
            group['_pending']=pending
        elif not active:
            group['_select']=True
    return 'update'


def _prepare(user, name, rows, pair, header, children, count, resolved, lock):
    booking = None
    if header is not None:
        if len(children)!=count or not children:
            raise PermissionError('No unique authorized booking matches this ASN Number.')
        if count!=1:
            raise ValueError('This historical ASN contains multiple bookings. Use its individual editor.')
        booking = children[0]
        line = booking.operations_entry
        if (pair[0] and pair[0]!=text(line.order.external_po_number)) or (pair[1] and pair[1]!=text(line.line_number)):
            raise ValueError('PO Number or Line Number differs from the saved ASN.')
    else:
        if not all(pair) or not all(text(r.get('quantity')) for r in rows) or not any(text(r.get('status')) for r in rows):
            raise ValueError('No matching ASN. A new booking requires PO Number, Line Number, Booked Quantity and ASN Status.')
        line = resolved[pair]
        if isinstance(line,str):
            raise ValueError(line)
        scope = svc.line_visibility_predicate(user)
        if scope is not None and not svc.can_access_operations_line(user,line):
            raise PermissionError('This PO line is not available for ASN creation.')
    if not line.item:
        raise ValueError('The PO line has no linked item.')
    supplied = 0
    metadata_only = booking and not any(lots.label(r) or text(r.get('quantity')) for r in rows)
    for raw in rows:
        raw.pop('_append_lot',None)
        if not lots.label(raw) and (text(raw.get('mfg')) or text(raw.get('exp'))):
            raise ValueError(f"Row {raw['_excel_row']} needs a Batch Number for MFG or EXP.")
        if text(raw.get('quantity')):
            try:
                raw['_qty'] = svc.whole(raw['quantity'],'Booked Quantity')
            except ValueError as exc:
                raise ValueError(f"Row {raw['_excel_row']} · {exc}") from None
        else:
            raw['_qty'] = None
        if raw['_qty'] is None and not metadata_only and (len(rows)>1 or lots.label(raw)):
            raise ValueError('Specify a positive whole Booked Quantity for each batch row.')
        supplied += raw['_qty'] or 0
    if not metadata_only and len(rows)>1 and sum(not lots.label(r) for r in rows)>1:
        raise ValueError('Repeated rows must represent batch splits on one PO line.')
    if booking and supplied and supplied!=booking.booked_qty:
        raise ValueError(f'The supplied total {supplied} differs from the saved Booked Quantity {booking.booked_qty}.')
    qty = int(booking.booked_qty) if booking else supplied
    state = common(rows,'status','ASN Status',svc.status_value) or header.status
    when = common(rows,'delivery_date','Delivery Date',lambda v:parse(v,'Delivery Date',True).isoformat())
    old_date = str(booking.delivery_date) if booking and booking.delivery_date else None
    proforma = common(rows,'proforma_number','Proforma Number',svc.normalize_proforma)
    reason = common(rows,'reason','Status Change Reason') or ''
    if len(reason)>2000:
        raise ValueError('Status Change Reason cannot exceed 2,000 characters.')
    group = dict(asn_number=name, status=state, delivery_date=when or old_date,
        proforma_number=proforma or (header.proforma_number if header else None),
        _reason=reason, _old_date=old_date, _explicit_date=bool(when), _allocated=0,
        _old_status=header.status if header else None, _first=rows[0],
        _line=line, _qty=qty, _existing_id=header.id if header else None,
        _booking=booking, _header=header)
    group['lines']=[dict(operations_entry_id=line.id,booked_qty=qty,remarks=name,delivery_date=group['delivery_date'])]
    if header:
        group['_action']=_changes(user,group,header,booking,rows,lock)
    else:
        if state not in INITIAL_STATUSES:
            raise ValueError('A new ASN must start as New or Approved.')
        if state=='Approved':
            require_action(user,'status')
        lifecycle.approval_date(state,when)
        group.update(_action='create',_select=True)
    return group


def _check_preview(group, capacity, lock):
    line, header = group['_line'],group['_header']
    state = dict(line=line.id, parent=line.operations_order_id, item=line.item_id, code=line.item.item_code,
                 po=line.order.external_po_number, number=line.line_number, active=line.is_active,
                 cancelled=line.is_cancelled, closed=line.order.is_closed, order_status=line.order.po_status,
                 action=group['_action'], available=group.get('_available'), capacity=capacity,
                 plan=group.get('_plan'), legacy=header.batch_instructions if header else None,
                 before=snapshot(header,[group['_booking']]) if header else None)
    digest = sha256(json.dumps(state,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    first = group['_first']
    if lock and first.get('_review')!=digest:
        raise ValueError('Booking, PO or eligible stock changed after preview. Review this workbook again.')
    first['_review']=digest


def validate(user, rows, *, lock):
    grouped, errors, results = defaultdict(list), defaultdict(list), []
    by_name, pairs, groups = defaultdict(list), {}, {}
    for index, raw in enumerate(rows,2):
        raw.setdefault('_excel_row',index)
        r = dict(row=raw['_excel_row'],ok=True,asn_number=text(raw.get('asn_number')),batch=lots.label(raw))
        results.append(r)
        try:
            name = svc.normalize_number(raw.get('asn_number'))
            r['asn_number']=name
            grouped[name].append(raw)
            by_name[name].append(r)
        except ValueError as exc:
            r.update(ok=False,action='error',message=str(exc))
    for name, chunk in grouped.items():
        try:
            pairs[name]=(common(chunk,'po_number','PO Number'), common(chunk,'line_number','Line Number'))
        except ValueError as exc:
            errors[name].append(str(exc))
    headers,children,counts,resolved=_load(user,list(pairs),pairs,lock)
    pending, lines, requested = [], {}, Counter()
    for name, pair in pairs.items():
        raw_rows = grouped[name]
        try:
            header=headers.get(name)
            identity=header.id if header else None
            group=_prepare(user,name,raw_rows,pair,header,children[identity],counts.get(identity),resolved,lock)
            groups[name]=group
            line=group['_line']
            lines[line.id]=line
            if not header:
                requested[line.id]+=group['_qty']
            for raw, r in zip(raw_rows,by_name[name]):
                r.update(_line_id=line.id,po_number=line.order.external_po_number,line_number=line.line_number,
                         item=line.item.item_name,area=line.area,quantity=raw['_qty'] or group['_qty'],
                         proforma_number=group['proforma_number'],previous_proforma_number=header.proforma_number if header else None,
                         status=group['status'],previous_status=group['_old_status'],delivery_date=group['delivery_date'],
                         previous_date=group['_old_date'],action=group['_action'],mfg=raw.get('mfg'),exp=raw.get('exp'))
                if r['batch'] and (group.get('_select') or raw.get('_append_lot')):
                    pending.append((raw,r,line.id))
            for part in group.get('_pending',[]):
                item,batch,mfg,exp=part['lot']
                if part['line']!=line.id or item!=line.item_id:
                    raise ValueError('The legacy batch selection is no longer linked to this PO line.')
                pending.append((dict(mfg=mfg,exp=exp),dict(by_name[name][0],batch=batch,quantity=part['qty']),line.id))
        except (ValueError,PermissionError,svc.canonical.BookingValidationError) as exc:
            errors[name].append(str(exc))
    try:
        lots.validate(user,groups,pending,lines,errors,lock)
    except PermissionError as exc:
        for _, r, _ in pending:
            errors[r['asn_number']].append(str(exc))
    snapshots=svc.tracking_quantity_snapshots_by_line_ids(requested) if requested else {}
    notes=additional_note_delivery_commitments_by_line_ids(requested) if requested else {}
    for name, group in groups.items():
        line_id=group['_line'].id
        impact=group.get('_impact',{})
        old=group['_allocated']
        added=sum(p['qty'] for p in group.get('_plan',[]))
        released=impact.get('physical_qty',0)
        if added and group['_booking'] and old+added>int(group['_booking'].physical_delivery_qty):
            errors[name].append('The selected batches exceed the outstanding physical quantity.')
        capacity=None
        if not group['_existing_id']:
            capacity=max(0,int(snapshots[line_id].bookable_qty if line_id in snapshots else 0)-notes.get(line_id,0))
            if requested[line_id]>capacity:
                errors[name].append(f'PO line has {capacity:,} available to book. Combined requested quantity is {requested[line_id]:,}.')
        if not errors[name]:
            try:
                _check_preview(group,capacity,lock)
            except ValueError as exc:
                errors[name].append(str(exc))
        for r in by_name[name]:
            r.update(previous_allocated=old,allocated=old+added-released,release_stock=released,
                release_po=impact.get('commitment_qty',0),reason=group['_reason'] if impact else '',
                message='No changes' if group['_action']=='unchanged' else 'Ready')
    for r in results:
        r.pop('_line_id',None)
        if errors.get(r['asn_number']):
            r.update(ok=False,action='error',message=' '.join(dict.fromkeys(errors[r['asn_number']])))
    return groups,results


def summary(results):
    counts = dict(create=0, update=0, unchanged=0, error=0)
    seen=set()
    for r in results:
        key=r.get('asn_number') or r['row']
        if key not in seen:
            counts[r['action']]+=1
            seen.add(key)
    return counts


def apply_update(user, group):
    """All effects participate in create_asns' single transaction and retry key."""
    header, booking = group['_header'], group['_booking']
    state = group['status']
    data = dict(delivery_date=group['delivery_date'], status=state, confirmed=True,
                confirmation_token=group.get('_closure_token'), reason=group['_reason'])
    if state!=group['_old_status']:
        lifecycle.transition(header,[booking],state,actor=user,description='Excel status update',
            confirmation=data,_excel=lifecycle._EXCEL_CLOSURE)
    if state not in UNSUCCESSFUL and group['delivery_date']!=group['_old_date'] and not (
            state!=group['_old_status'] and state=='Approved'):
        svc.apply_header_change(user,header,[booking],data,'date','Excel date update',system_generated=True)
    if header.proforma_number!=group['proforma_number']:
        previous=header.proforma_number
        header.proforma_number=group['proforma_number']
        svc.audit(user,header,'proforma_updated',{'proforma_number':previous},
            {'proforma_number':header.proforma_number,'imported':True,
             'preserved_po_line_ids':[str(booking.operations_entry_id)]})
    if group.get('_plan'):
        db.session.flush()
        lots.reserve(user,header,[booking],plan=group['_plan'],locked_sources=group.get('_locked_sources'))
        svc.audit(user,header,'excel_allocation',{'pending_batches':header.batch_instructions},
                  {'booking_id':str(booking.id),'batches':group['_plan']})
        header.batch_instructions=None
    db.session.flush()

