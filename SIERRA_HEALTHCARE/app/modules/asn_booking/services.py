from collections import defaultdict
from datetime import date,datetime
import re
from sqlalchemy import select,func
from sqlalchemy.orm import selectinload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize,begin_action
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import whole,required_text
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder,OperationsOrderLine,OperationsBooking,OperationsBatchAllocation,OperationsBatchAllocationLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate,can_access_operations_line
from SIERRA_HEALTHCARE.app.modules.operations import booking_services as canonical
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from .models import ASNBooking,STATUSES
from .access import require_action, line_visibility_predicate


def normalize_number(value):
    value=' '.join(str(value or '').split()).upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9 ._/-]{0,119}',value):raise ValueError('ASN Number must contain 1–120 letters, numbers, spaces, . _ / or -.')
    return value

def optional_date(value):
    if value in (None,''):return None
    if isinstance(value,datetime):return value.date()
    if isinstance(value,date):return value
    try:return date.fromisoformat(str(value))
    except ValueError:raise ValueError('Delivery Date must be YYYY-MM-DD or blank.') from None

def status_value(value):
    matches={s.casefold():s for s in STATUSES}
    result=matches.get(' '.join(str(value or '').split()).casefold())
    if result is None:raise ValueError('Choose Approved, Rejected, Not Delivered, Cancelled or Delivered.')
    return result

def visible_bookings(user,asn_id,*,fresh=False):
    stmt=select(OperationsBooking).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id).where(OperationsBooking.booking_header_id==asn_id)
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    stmt=stmt.options(selectinload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.item),selectinload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.order),selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.inventory_receipt),selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.location))
    return list(db.session.scalars(stmt.order_by(OperationsBooking.id).execution_options(populate_existing=fresh)))

def visible_header_statement(user):
    stmt=select(OperationsBooking.booking_header_id).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id)
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    return select(ASNBooking).where(ASNBooking.id.in_(stmt))

def get_header(user,asn_id,*,manage=False,lock=False):
    asn_id=whole(asn_id,'ASN identity')
    stmt=visible_header_statement(user).where(ASNBooking.id==asn_id)
    if lock:stmt=stmt.with_for_update(of=ASNBooking)
    row=db.session.scalar(stmt)
    if row is None:raise PermissionError('ASN Booking is unavailable in your authorized scope.')
    if manage:
        total=db.session.scalar(select(func.count()).select_from(OperationsBooking).where(OperationsBooking.booking_header_id==row.id))
        if len(visible_bookings(user,row.id))!=total:raise PermissionError('Changing an ASN header requires access to all its PO lines.')
    return row

def allocation_total(booking):return sum(int(a.allocated_qty) for a in booking.batch_allocations if a.status in ('ACTIVE','CONSUMED'))

def effective_status(asn,bookings):
    # Do not derive status or totals from hidden children for a restricted viewer.
    if bookings and all(b.status=='DELIVERED' and b.transfer_out_id and b.transfer_out and b.transfer_out.status=='Confirmed' for b in bookings):return 'Delivered'
    return asn.status if asn.status!='Delivered' else 'Not Delivered'

def payload(user,asn):
    rows=visible_bookings(user,asn.id);lines=[]
    for b in rows:
        line=b.operations_entry
        sources=[{'batch':l.inventory_receipt.batch,'mfg':l.inventory_receipt.mfg_date.isoformat(),'exp':l.inventory_receipt.exp_date.isoformat(),'location':l.location.display_name,'quantity':int(l.allocated_qty),'status':a.status} for a in b.batch_allocations for l in a.lines]
        lines.append({'id':str(b.id),'entry_id':str(line.id),'po_number':line.order.external_po_number,'line_number':line.line_number,'item':f'{line.item.item_name} - {line.item.item_code}','item_id':str(line.item_id),'area':line.area,'booked':int(b.booked_qty),'allocated':allocation_total(b),'remaining':max(0,int(b.booked_qty)-allocation_total(b)) if b.status=='AWAITING_DELIVERY' else 0,'status':b.status,'sources':sources,'delivery_date':b.delivery_date.isoformat() if b.delivery_date else None})
    return {'id':str(asn.id),'asn_number':asn.asn_number,'status':asn.status,'delivery_date':lines[0]['delivery_date'] if lines else None,'item_count':len({b.item_id for b in rows}),'line_count':len(lines),'booked':sum(x['booked'] for x in lines),'allocated':sum(x['allocated'] for x in lines),'po_references':sorted({x['po_number'] for x in lines}),'lines':lines,'created_at':asn.header.created_at.isoformat()}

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
    for index,row in enumerate(rows,2):
        if isinstance(row,dict) and type(row.get('_excel_row')) is int:index=row['_excel_row']
        try:
            if not isinstance(row,dict):raise ValueError('Invalid ASN row.')
            asn=normalize_number(row.get('asn_number'));state=status_value(row.get('status'));when=optional_date(row.get('delivery_date'))
            if state=='Delivered':raise ValueError('Delivered requires existing verified delivery evidence; create an Approved ASN and complete delivery through the authorized workflow.')
            line=resolve_line(user,row.get('po_number'),row.get('line_number'),action=action);qty=whole(row.get('quantity'),'Booked Quantity')
            key=(asn,line.id)
            if key in seen:raise ValueError('Duplicate ASN Number / PO Line entry detected.')
            seen.add(key)
            group=groups.setdefault(asn,{'asn_number':asn,'status':state,'delivery_date':when.isoformat() if when else None,'lines':[]})
            if (state,group['delivery_date'])!=(group['status'],when.isoformat() if when else None):raise ValueError('Repeated ASN rows must have the same status and Delivery Date.')
            group['lines'].append({'operations_entry_id':line.id,'booked_qty':qty,'remarks':asn,'delivery_date':group['delivery_date']})
            requested[line.id]+=qty
            resolved.append(line.id);results.append({'row':index,'_line_id':line.id,'ok':True,'message':'Ready','asn_number':asn,'po_number':line.order.external_po_number,'line_number':line.line_number,'item':line.item.item_name,'area':line.area,'quantity':qty})
        except (ValueError,canonical.BookingValidationError) as exc:results.append({'row':index,'ok':False,'message':str(exc)})
    if lock and resolved:
        list(db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.id.in_(resolved)).order_by(OperationsOrderLine.id).with_for_update()))
    snapshots=tracking_quantity_snapshots_by_line_ids(resolved)
    capacity_errors={i for i,q in requested.items() if q>int(snapshots[i].remaining_qty)}
    for asn,group in groups.items():
        exists=db.session.scalar(select(ASNBooking.id).where(ASNBooking.asn_number==asn))
        errors=[]
        if exists:errors.append('ASN Number already exists. Existing ASN records are never silently overwritten.')
        
        if errors:
            for result in results:
                if result.get('asn_number')==asn:result.update(ok=False,message=' '.join(errors))
    for result in results:
        line_id=result.pop('_line_id',None)
        if line_id in capacity_errors:
            remaining=max(0,int(snapshots[line_id].remaining_qty))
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
        if row.status in ('Rejected','Cancelled'):
            for booking in bookings:canonical._cancel_single_booking(booking_id=booking.id,reason=f'ASN created as {row.status}',actor_id=user.id)
        audit(user,row,'created',None,{'status':row.status,'date':group['delivery_date'],'lines':group['lines'],'imported':imported})
        ids.append(str(row.id))
    action.result={'ids':ids,'count':len(ids)};return action.result

def audit(user,asn,kind,before,after):
    add_audit_event(module='asn_booking',action='asn_'+kind,summary=f'ASN {asn.asn_number}: {kind}.',entity_type='asn_booking',entity_id=asn.id,reference=asn.asn_number,actor_id=user.id,metadata={'before':before,'after':after})

def change(user,asn_id,data,kind):
    state = status_value(data.get('status')) if kind != 'date' else None
    require_action(user,'date' if kind=='date' else ('cancel' if state in ('Cancelled','Rejected') else 'status'))
    action,replay=begin_action(user,'asn_'+kind,{**data,'asn_id':str(asn_id)})
    if replay:return action.result
    asn=get_header(user,asn_id,manage=True,lock=True)
    bookings=visible_bookings(user,asn.id)
    list(db.session.scalars(select(OperationsBooking).where(OperationsBooking.booking_header_id==asn.id).order_by(OperationsBooking.id).with_for_update()))
    reason=str(data.get('reason') or '').strip() or 'ASN header changed by authorized user through ASN Update'
    apply_header_change(user,asn,bookings,data,kind,reason,system_generated=not bool(str(data.get('reason') or '').strip()))
    action.result={'id':str(asn.id)};return action.result

def apply_header_change(user,asn,bookings,data,kind,reason,*,system_generated=False):
    if kind=='date':
        if any(b.status!='AWAITING_DELIVERY' for b in bookings):raise ValueError('Only an open ASN can change its Delivery Date.')
        before=[b.delivery_date.isoformat() if b.delivery_date else None for b in bookings];when=optional_date(data.get('delivery_date'))
        for b in bookings:b.delivery_date=when;b.updated_at=utcnow()
        after={'date':when.isoformat() if when else None,'reason':reason}
    else:
        state=status_value(data.get('status'));before=effective_status(asn,bookings)
        if state=='Delivered':
            authorize(user,'asn_deliver',True)
            if effective_status(asn,bookings)!='Delivered':raise ValueError('Complete every line through verified Transfer Out before marking Delivered.')
        elif asn.status in ('Rejected','Cancelled','Delivered'):raise ValueError('This terminal ASN cannot be changed by this action.')
        elif any(b.status=='DELIVERED' for b in bookings) and state!='Cancelled':raise ValueError('A partly delivered ASN can only cancel its remaining commitments; completed deliveries remain unchanged.')
        if state in ('Rejected','Cancelled'):
            for b in bookings:
                if b.status=='AWAITING_DELIVERY':canonical._cancel_single_booking(booking_id=b.id,reason=reason,actor_id=user.id)
        asn.status=state;after={'status':state,'reason':reason}
    if system_generated:
        after['system_description']=after.pop('reason')
    audit(user,asn,kind,before,after)

def allocate(user,asn_id,data):
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import source_rows,lock_fefo_sources
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.rules import normalize_draft,validate_fefo
    require_action(user,'allocate')
    action,replay=begin_action(user,'asn_allocate',{**data,'asn_id':str(asn_id)})
    if replay:return action.result
    asn=get_header(user,asn_id,lock=True)
    if asn.status not in ('Approved','Not Delivered'):raise ValueError('Only Approved or Not Delivered ASNs may be allocated.')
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
    asn=db.session.get(ASNBooking,booking.booking_header_id)
    if asn is None:return None
    if kind!='deliver':raise canonical.BookingValidationError('Manage this Booking through Operations → ASN Booking to preserve its shared header and commitments.')
    authorize(user,'operations_asn');authorize(user,'asn_deliver',True)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import exact_transfer_allowed
    if not exact_transfer_allowed(user):raise PermissionError('Explicit Transfer Out permission is required.')
    if booking.status=='DELIVERED' and booking.transfer_out and booking.transfer_out.status=='Confirmed':return asn
    if asn.status not in ('Approved','Not Delivered'):raise canonical.BookingValidationError('This ASN is not authorized for delivery.')
    if booking.status=='AWAITING_DELIVERY' and allocation_total(booking)!=int(booking.booked_qty):raise canonical.BookingValidationError('Fully allocate this ASN line before completing delivery.')
    return asn

def sync_delivery(asn,user):
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
    total=db.session.scalar(select(func.count()).select_from(OperationsBooking).where(OperationsBooking.booking_header_id==asn.id))
    completed=db.session.scalar(select(func.count()).select_from(OperationsBooking).join(TransferOut,TransferOut.id==OperationsBooking.transfer_out_id).where(OperationsBooking.booking_header_id==asn.id,OperationsBooking.status=='DELIVERED',TransferOut.status=='Confirmed'))
    if total and completed==total and asn.status!='Delivered':
        before=asn.status;asn.status='Delivered';audit(user,asn,'delivered',before,{'status':'Delivered','evidence':'Canonical confirmed Transfer Out for every Booking line'})
