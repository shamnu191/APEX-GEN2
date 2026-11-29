from collections import Counter, defaultdict
from datetime import date,datetime
import re
from sqlalchemy import select,func
from sqlalchemy.orm import selectinload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize,begin_action
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow, to_business_tz
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import whole,required_text
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder,OperationsOrderLine,OperationsBooking,OperationsBatchAllocation,OperationsBatchAllocationLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate,can_access_operations_line
from SIERRA_HEALTHCARE.app.modules.operations import booking_services as canonical
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from .models import ASNBooking,STATUSES,MANUAL_STATUSES,INITIAL_STATUSES,UNSUCCESSFUL,RELEASED_STATES,CLOSED_MESSAGE
from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle as stock_lifecycle, RETURNED_MESSAGE
from .access import require_action, line_visibility_predicate


def normalize_number(value):
    value=' '.join(str(value or '').split()).upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9 ._/-]{0,119}',value):raise ValueError('ASN Number must contain 1–120 letters, numbers, spaces, . _ / or -.')
    return value

def optional_date(value):
    from apex_runtime.business_dates import planned
    return planned(value)

def status_value(value, *, allow_returned=False):
    if str(value or "").strip().casefold()=="returned" and not allow_returned:
        raise ValueError("Returned is set only by a confirmed Warehouse Transfer Return.")
    matches={s.casefold():s for s in (STATUSES if allow_returned else MANUAL_STATUSES)}
    result=matches.get(' '.join(str(value or '').split()).casefold())
    if result is None:raise ValueError('Choose New, Approved, Cancelled, Not Delivered or Rejected. Delivered is set only by confirmed Transfer Out.')
    return result

def visible_bookings(user,asn_id,*,fresh=False):
    stmt=select(OperationsBooking).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id).where(OperationsBooking.booking_header_id.in_(asn_id) if isinstance(asn_id,(list,tuple)) else OperationsBooking.booking_header_id==asn_id)
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    stmt=stmt.options(selectinload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.item),selectinload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.order),selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.inventory_receipt),selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.location))
    return list(db.session.scalars(stmt.order_by(OperationsBooking.id).execution_options(populate_existing=fresh)))

def visible_header_statement(user):
    stmt=select(OperationsBooking.booking_header_id).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id)
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    return select(ASNBooking).where(ASNBooking.id.in_(stmt)).options(selectinload(ASNBooking.header))

def get_header(user,asn_id,*,manage=False,lock=False):
    asn_id=whole(asn_id,'ASN identity')
    stmt=visible_header_statement(user).where(ASNBooking.id==asn_id)
    if lock:stmt=stmt.with_for_update(of=ASNBooking).execution_options(populate_existing=True)
    row=db.session.scalar(stmt)
    if row is None:raise PermissionError('ASN Booking is unavailable in your authorized scope.')
    if manage:
        total=db.session.scalar(select(func.count()).select_from(OperationsBooking).where(OperationsBooking.booking_header_id==row.id))
        if len(visible_bookings(user,row.id))!=total:raise PermissionError('Changing an ASN header requires access to all its PO lines.')
    return row

def allocation_totals(bookings):
    from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import booking_positions_statement
    ids=[b.id for b in bookings]
    if not ids:return {}
    positions=booking_positions_statement().where(OperationsBooking.id.in_(ids)).subquery()
    return dict(db.session.execute(select(positions.c.booking_id,func.sum(positions.c.quantity)).group_by(positions.c.booking_id)).all())

def allocation_total(booking):return int(allocation_totals([booking]).get(booking.id,0))

def issued_total(booking):return sum(int(line.allocated_qty) for a in booking.batch_allocations if a.status=='CONSUMED' for line in a.lines)

def effective_status(asn,bookings):
    # Do not derive status or totals from hidden children for a restricted viewer.
    if asn.status in RELEASED_STATES:return asn.status
    if asn.status=="Returned" or any(stock_lifecycle.booking_returned(b) for b in bookings):return "Returned"
    if bookings and all(b.status=='DELIVERED' and b.transfer_out_id and b.transfer_out and b.transfer_out.status=='Confirmed' for b in bookings):return 'Delivered'
    return asn.status if asn.status!='Delivered' else 'Not Delivered'

def payload(user,asn,*,rows=None,totals=None):
    from .lifecycle import closure_information
    rows=visible_bookings(user,asn.id) if rows is None else rows
    totals=allocation_totals(rows) if totals is None else totals
    lines=[]
    for b in rows:
        line=b.operations_entry;allocated=int(totals.get(b.id,0))
        sources=[{'batch':l.inventory_receipt.batch,'mfg':l.inventory_receipt.mfg_date.isoformat(),'exp':l.inventory_receipt.exp_date.isoformat(),'location':l.location.display_name,'quantity':int(l.allocated_qty),'status':a.status} for a in b.batch_allocations for l in a.lines]
        lines.append({'id':str(b.id),'entry_id':str(line.id),'po_number':line.order.external_po_number,'line_number':line.line_number,'item':f'{line.item.item_name} - {line.item.item_code}','item_id':str(line.item_id),'area':line.area,'item_name':line.item.item_name,'item_code':line.item.item_code,'nupco':line.item.nupco_code,'schedule_date':line.schedule_date.isoformat() if line.schedule_date else None,'facility_name':line.facility_name,'facility_type':getattr(line.facility_type,'name',None),'booking_ref':b.booking_ref,'asn_qty':int(b.booked_qty),'booked':allocated,'allocated':allocated,'issued':issued_total(b),'unallocated':max(0,int(b.booked_qty)-allocated-issued_total(b)),'remaining':max(0,int(b.booked_qty)-allocated) if b.status=='AWAITING_DELIVERY' else 0,'status':b.status,'sources':sources,'delivery_date':b.delivery_date.isoformat() if b.delivery_date else None})
    card={k:(lines[0].get(k) or '—') for k in ('schedule_date','po_number','line_number','item_name','item_code','nupco','area','facility_name','facility_type','booking_ref')} if lines else {}
    card.update(created_date=to_business_tz(asn.header.created_at).date().isoformat(),created_by=asn.header.creator.username if asn.header.creator else '—',allocation_status='Closed' if asn.status in RELEASED_STATES+('Returned',) else 'Delivered' if effective_status(asn,rows)=='Delivered' else 'Fully Allocated' if lines and all(x['unallocated']==0 for x in lines) else 'Allocation Required')
    return {'card_metadata':card,'id':str(asn.id),'asn_number':asn.asn_number,'status':effective_status(asn,rows),'readonly':effective_status(asn,rows) in RELEASED_STATES+('Returned',),'closed':asn.status in RELEASED_STATES,'closure_information':closure_information(asn,rows),'original_remarks':asn.header.remarks,'return_information':stock_lifecycle.history(rows,user=user),'delivery_date':lines[0]['delivery_date'] if lines else None,'item_count':len({b.item_id for b in rows}),'line_count':len(lines),'asn_qty':sum(x['asn_qty'] for x in lines),'unallocated':sum(x['unallocated'] for x in lines),'issued':sum(x['issued'] for x in lines),'booked':sum(x['booked'] for x in lines),'allocated':sum(x['allocated'] for x in lines),'po_references':sorted({x['po_number'] for x in lines}),'lines':lines,'created_at':asn.header.created_at.isoformat()}

def payloads(user,headers):
    headers=list(headers)
    rows=visible_bookings(user,[h.id for h in headers]) if headers else []
    totals=allocation_totals(rows);grouped=defaultdict(list)
    for row in rows:grouped[row.booking_header_id].append(row)
    return [payload(user,h,rows=grouped[h.id],totals=totals) for h in headers]


def validate_asn_line(line):
    # Area and Type are resolved metadata, never additional ASN entry requirements.
    return canonical.validate_booking_line(line, require_descriptive_fields=False)


def resolve_line(user,po,line_number,*,action='create'):
    require_action(user, action)
    po=str(po or '').strip();number=str(line_number or '').strip()
    if not po or not number:raise ValueError('PO Number and Line Number are mandatory.')
    # Preserve leading zeros. Join only canonical headers/lines, never Booking or
    # Inventory one-to-many tables; uniqueness is checked by the actual BIGINT ID.
    orders=list(db.session.scalars(select(OperationsOrder.id).where(func.btrim(OperationsOrder.external_po_number)==po).distinct().limit(2)))
    if not orders:raise ValueError(f'PO Number {po} was not found.')
    if len(orders)>1:raise ValueError(f'PO Number {po} matches multiple canonical Sales PO records. Resolve the duplicate PO identity first.')
    rows=list(db.session.scalars(select(OperationsOrderLine).where(
        OperationsOrderLine.operations_order_id==orders[0],func.btrim(OperationsOrderLine.line_number)==number).distinct().limit(2)))
    if not rows:raise ValueError(f'Line {number} was not found under PO {po}.')
    if len(rows)>1:raise ValueError(f'Line {number} under PO {po} matches multiple canonical PO Line IDs. Resolve the duplicate line identity first.')
    return validate_asn_line(rows[0])

def validate_rows(user,rows,*,lock=False,action='create'):
    require_action(user, action)
    if not isinstance(rows,list) or not 1<=len(rows)<=5000:raise ValueError('Provide between 1 and 5,000 ASN lines.')
    groups={};seen=set();requested=defaultdict(int);results=[];resolved=[]
    # An ASN identifies one PO line/item. Multiple physical batches belong to
    # that line's allocation, never extra ASN creation rows.
    references=Counter()
    for row in rows:
        if isinstance(row,dict):
            try:references[normalize_number(row.get('asn_number'))]+=1
            except ValueError:pass
    for index,row in enumerate(rows,2):
        if isinstance(row,dict) and type(row.get('_excel_row')) is int:index=row['_excel_row']
        try:
            if not isinstance(row,dict):raise ValueError('Invalid ASN row.')
            asn=normalize_number(row.get('asn_number'))
            if references[asn]!=1:raise ValueError('Each ASN must contain exactly one PO line and one item. Use a different ASN Number for each line.')
            try:state=status_value(row.get('status'))
            except ValueError:raise ValueError('Initial ASN status must be New or Approved.') from None
            from .lifecycle import approval_date
            when=approval_date(state,row.get('delivery_date'))
            if state not in INITIAL_STATUSES:raise ValueError('Initial ASN status must be New or Approved.')
            if state=='Approved':require_action(user,'status')
            line=resolve_line(user,row.get('po_number'),row.get('line_number'),action=action);qty=whole(row.get('quantity'),'Booked Quantity')
            key=(asn,line.id)
            if key in seen:raise ValueError('Duplicate ASN Number / PO Line entry detected.')
            seen.add(key)
            group=groups.setdefault(asn,{'asn_number':asn,'status':state,'delivery_date':when.isoformat() if when else None,'lines':[]})
            if (state,group['delivery_date'])!=(group['status'],when.isoformat() if when else None):raise ValueError('Repeated ASN rows must have the same status and Delivery Date.')
            group['lines'].append({'operations_entry_id':line.id,'booked_qty':qty,'remarks':asn,'delivery_date':group['delivery_date']})
            requested[line.id]+=qty
            resolved.append(line.id);results.append({'row':index,'_line_id':line.id,'ok':True,'message':'Ready','asn_number':asn,'po_number':line.order.external_po_number,'line_number':line.line_number,'item':line.item.item_name,'area':line.area,'quantity':qty})
        except (ValueError,PermissionError,canonical.BookingValidationError) as exc:results.append({'row':index,'asn_number':str(row.get('asn_number') or '') if isinstance(row,dict) else '', 'ok':False,'message':str(exc)})
    if lock and resolved:
        list(db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.id.in_(resolved)).order_by(OperationsOrderLine.id).with_for_update()))
    snapshots=tracking_quantity_snapshots_by_line_ids(resolved)
    capacity_errors={i for i,q in requested.items() if q>int(snapshots[i].bookable_qty)}
    for asn,group in groups.items():
        exists=db.session.scalar(select(ASNBooking.id).where(ASNBooking.asn_number==asn))
        errors=[]
        if exists:
            existing=db.session.get(ASNBooking,exists)
            try:stock_lifecycle.guard_asn(existing)
            except ValueError as error:errors.append(str(error))
            else:errors.append('ASN Number already exists. Existing ASN records are never silently overwritten.')
        
        if errors:
            for result in results:
                if result.get('asn_number')==asn:result.update(ok=False,message=' '.join(errors))
    for result in results:
        line_id=result.pop('_line_id',None)
        if line_id in capacity_errors:
            remaining=max(0,int(snapshots[line_id].bookable_qty))
            message=('This PO line has no remaining quantity available to book.' if remaining==0 else
                     f'Booked Quantity exceeds the remaining bookable quantity ({remaining:,}). Combined requested quantity: {requested[line_id]:,}.')
            result.update(ok=False,message=message)
    return groups,results

def create_asns(user,payload,*,imported=False):
    require_action(user,'upload' if imported else 'create')
    action,replay=begin_action(user,'asn_import' if imported else 'asn_create',payload)
    if replay:return action.result
    rows=payload.get('rows')
    refs=sorted({normalize_number(r.get('asn_number')) for r in rows or [] if isinstance(r,dict)})
    for ref in refs:db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:'+ref,0))))
    groups,results=validate_rows(user,rows,lock=True,action='upload' if imported else 'create')
    if any(not r['ok'] for r in results):raise ValueError('; '.join(f"Row {r['row']}: {r['message']}" for r in results if not r['ok']))
    ids=[]
    for group in groups.values():
        first=db.session.get(OperationsOrderLine,group['lines'][0]['operations_entry_id'])
        bookings=canonical.create_bookings_bulk(po_number=first.order.external_po_number,remarks='ASN '+group['asn_number'],lines=group['lines'],actor_id=user.id,allow_mixed_po=True,asn_action='upload' if imported else 'create')
        row=ASNBooking(id=bookings[0].booking_header_id,asn_number=group['asn_number'],status=group['status'])
        db.session.add(row);db.session.flush()
        audit(user,row,'created',None,{'status':row.status,'date':group['delivery_date'],'lines':group['lines'],'imported':imported})
        ids.append(str(row.id))
    action.result={'ids':ids,'count':len(ids)};return action.result

def audit(user,asn,kind,before,after):
    add_audit_event(module='asn_booking',action='asn_'+kind,summary=f'ASN {asn.asn_number}: {kind}.',entity_type='asn_booking',entity_id=asn.id,reference=asn.asn_number,actor_id=user.id,metadata={'before':before,'after':after})

def change(user,asn_id,data,kind):
    raw_state=' '.join(str(data.get('status') or '').split()).casefold()
    require_action(user,'date' if kind=='date' else ('cancel' if raw_state in ('cancelled','rejected') else 'status'))
    action,replay=begin_action(user,'asn_'+kind,{**data,'asn_id':str(asn_id)})
    asn=get_header(user,asn_id,manage=True,lock=True)
    if replay and action.result.get('terminal_status')==asn.status:return action.result
    stock_lifecycle.guard_asn(asn)
    if replay:return action.result
    state=status_value(data.get('status')) if kind!='date' else None
    from .lifecycle import locked_bookings
    bookings=locked_bookings(asn.id)
    reason=str(data.get('reason') or '').strip() or 'ASN header changed by authorized user through ASN Update'
    impact=apply_header_change(user,asn,bookings,data,kind,reason,system_generated=not bool(str(data.get('reason') or '').strip()))
    from .lifecycle import success_message
    action.result={'id':str(asn.id)}
    if state in UNSUCCESSFUL:action.result.update(terminal_status=state,message=success_message(state,impact))
    return action.result

def apply_header_change(user,asn,bookings,data,kind,reason,*,system_generated=False):
    stock_lifecycle.guard_asn(asn)
    if kind=='date':
        if any(b.status!='AWAITING_DELIVERY' for b in bookings):raise ValueError('Only an open ASN can change its Delivery Date.')
        from .lifecycle import approval_date
        before=[b.delivery_date.isoformat() if b.delivery_date else None for b in bookings];when=approval_date(status_value(data['status']) if 'status' in data else asn.status,data.get('delivery_date'))
        for b in bookings:b.delivery_date=when;b.updated_at=utcnow()
        after={'date':when.isoformat() if when else None,'reason':reason}
    else:
        from .lifecycle import transition
        state=status_value(data.get('status'))
        return transition(asn,bookings,state,actor=user,description=reason,system_generated=system_generated,confirmation=data)
    if system_generated:
        after['system_description']=after.pop('reason')
    audit(user,asn,kind,before,after)

def allocate(user,asn_id,data):
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import source_rows,lock_fefo_sources
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.rules import normalize_draft,validate_fefo
    require_action(user,'allocate')
    action,replay=begin_action(user,'asn_allocate',{**data,'asn_id':str(asn_id)})
    asn=get_header(user,asn_id,lock=True)
    stock_lifecycle.guard_asn(asn)
    if replay:return action.result
    if asn.status!='Approved':raise ValueError('Approve the ASN before selecting new stock. Previously released allocations are not restored.')
    booking_id=whole(data.get('booking_id'),'Booking line')
    booking=next((b for b in visible_bookings(user,asn.id) if b.id==booking_id),None)
    if booking is None:raise PermissionError('Booking line is outside your authorized scope.')
    db.session.execute(select(OperationsBooking.id).where(OperationsBooking.id==booking_id).with_for_update())
    validate_asn_line(booking.operations_entry)
    raw=data.get('lines')
    if not isinstance(raw,list) or not 1 <= len(raw) <= 500 or any(not isinstance(r,dict) for r in raw):raise ValueError('Select between 1 and 500 valid stock source entries.')
    qty=sum(whole(r.get('quantity'),'Allocation Quantity') for r in raw)
    remaining=int(booking.booked_qty)-allocation_total(booking)
    if qty<=0 or qty>remaining:raise ValueError('Allocation must be positive and cannot exceed Remaining to Allocate.')
    targets,entries=normalize_draft([{'item_id':booking.item_id,'required_qty':qty}],raw)
    wid=whole(data.get('warehouse_id'),'Warehouse')
    lock_fefo_sources(wid,tuple(targets),tuple(entries))
    validate_fefo({booking.item_id:source_rows(wid,[booking.item_id])},targets,entries,complete=True)
    allocation=canonical.allocate_booking_stock(booking_id=booking.id,lines=[{'allocation_id':r['allocation_id'],'quantity':r['quantity']} for r in raw],actor_id=user.id,allow_partial=True)
    audit(user,asn,'allocated',None,{'booking_id':booking.id,'allocation_id':allocation.id,'quantity':qty})
    action.result={'id':str(asn.id),'allocation_id':str(allocation.id),'quantity':qty};return action.result

def guard_booking_action(booking,user,kind):
    stock_lifecycle.guard_booking(booking)
    asn=db.session.get(ASNBooking,booking.booking_header_id)
    if asn is None:return None
    if kind!='deliver':raise canonical.BookingValidationError('Manage this Booking through Operations → ASN Booking to preserve its shared header and commitments.')
    authorize(user,'operations_asn');authorize(user,'asn_deliver',True)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import exact_transfer_allowed
    if not exact_transfer_allowed(user):raise PermissionError('Explicit Transfer Out permission is required.')
    if booking.status=='DELIVERED' and booking.transfer_out and booking.transfer_out.status=='Confirmed':return asn
    if asn.status!='Approved':raise canonical.BookingValidationError('Only an Approved ASN is authorized for delivery.')
    if booking.status=='AWAITING_DELIVERY' and allocation_total(booking)!=int(booking.booked_qty):raise canonical.BookingValidationError('Fully allocate this ASN line before completing delivery.')
    return asn

def sync_delivery(asn,user):
    from .lifecycle import evidence,locked_bookings,transition
    bookings=locked_bookings(asn.id)
    if asn.status=='Returned' or any(stock_lifecycle.booking_returned(b) for b in bookings):return
    if bookings and all(evidence(b) for b in bookings):
        transition(asn,bookings,'Delivered',actor=user,
            description='Every ASN line completed through confirmed canonical Transfer Out',system_generated=True)
