from collections import defaultdict
from datetime import date,datetime
from hmac import compare_digest
import re
import unicodedata
from sqlalchemy import select,func,tuple_
from sqlalchemy.orm import selectinload,joinedload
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

def normalize_proforma(value):
    """A reference remains text; no guessed format, case or numeric identity."""
    if value is None or (isinstance(value,str) and not value.strip()):return None
    if isinstance(value,bool) or not isinstance(value,(str,int)):
        raise ValueError('Proforma Number must be a text reference.')
    value=unicodedata.normalize('NFC',str(value).strip())
    if len(value)>200:raise ValueError('Proforma Number must contain at most 200 characters.')
    if any(unicodedata.category(c) in ('Cc','Cs') for c in value):
        raise ValueError('Proforma Number cannot contain control characters.')
    return value

def can_update_proforma(asn,bookings):
    """Metadata corrections never rewrite issued history or stock ownership."""
    return (asn.status in INITIAL_STATUSES and bool(bookings)
        and all(b.status=='AWAITING_DELIVERY' and not b.transfer_out_id
                and not any(a.status=='CONSUMED' for a in b.batch_allocations) for b in bookings)
        and not stock_lifecycle.booking_lines(bookings))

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

def visible_bookings(user,asn_id,*,fresh=False,booking_ids=None):
    stmt=select(OperationsBooking).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id).where(OperationsBooking.booking_header_id.in_(asn_id) if isinstance(asn_id,(list,tuple)) else OperationsBooking.booking_header_id==asn_id)
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    if booking_ids is not None:stmt=stmt.where(OperationsBooking.id.in_(booking_ids))
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    stmt=stmt.options(
        selectinload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.item),
        selectinload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.order),
        selectinload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.facility_type),
        selectinload(OperationsBooking.fulfillment_members).joinedload(OperationsBooking.operations_entry),
        selectinload(OperationsBooking.fulfillment_owner_booking).joinedload(OperationsBooking.operations_entry),
        selectinload(OperationsBooking.fulfillment_owner_booking).selectinload(OperationsBooking.fulfillment_members).joinedload(OperationsBooking.operations_entry),
        selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.inventory_receipt),
        selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.location).joinedload(Location.warehouse))
    return list(db.session.scalars(stmt.order_by(OperationsBooking.id).execution_options(populate_existing=fresh)))

def exact_po_terms(po_number='', po_line=''):
    # These business identifiers are text. Both predicates bind to a single
    # visible booking and its canonical order line, including multi-PO ASNs.
    number, line = (str(value or '').strip() for value in (po_number, po_line))
    terms = []
    if number:
        terms.append(OperationsOrder.external_po_number == number)
    if line:
        terms.append(OperationsOrderLine.line_number == line)
    return terms


def _selections(values, field):
    # MultiDict.get() alone loses every value after the first. Keep old
    # single-value links and internal callers working without any delimiters.
    if not isinstance(values, (tuple, list)):
        values = (values,)
    cleaned = (str(value).strip() for value in values if value is not None)
    return tuple(dict.fromkeys(whole(value, 'Item') if field == 'item_id' else value
                               for value in cleaned if value))


def line_filters(args):
    result = {key: str(args.get(key) or '').strip() for key in
              ('po_number', 'po_line', 'delivery_from', 'delivery_to')}
    for key in ('facility_name', 'item_id'):
        values = args.getlist(key) if hasattr(args, 'getlist') else args.get(key)
        result[key] = _selections(values, key)
    return result


def line_terms(po_number='', po_line='', facility_name=(), item_id=(), delivery_from='', delivery_to=''):
    from SIERRA_HEALTHCARE.app.modules.operations.date_ranges import date_window
    terms = exact_po_terms(po_number, po_line)
    facilities = _selections(facility_name, 'facility_name')
    items = _selections(item_id, 'item_id')
    if facilities:
        terms.append(func.btrim(OperationsOrderLine.facility_name).in_(facilities))
    if items:
        terms.append(OperationsBooking.item_id.in_(items))
    start, end = date_window(dict(delivery_from=delivery_from, delivery_to=delivery_to), 'delivery', 'Delivery Date')
    if start:
        terms.append(OperationsBooking.delivery_date >= start)
    if end:
        terms.append(OperationsBooking.delivery_date <= end)
    return terms


def visible_header_statement(user, **filters):
    stmt=select(OperationsBooking.booking_header_id).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id)
    terms = line_terms(**filters)
    if terms:
        stmt = stmt.join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id).where(*terms)
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    return select(ASNBooking).where(ASNBooking.id.in_(stmt)).options(selectinload(ASNBooking.header))

def get_header(user,asn_id,*,manage=False,lock=False):
    asn_id=whole(asn_id,'ASN identity')
    stmt=visible_header_statement(user).where(ASNBooking.id==asn_id)
    row=db.session.scalar(stmt)
    if row is None:raise PermissionError('ASN Booking is unavailable in your authorized scope.')
    if lock:
        # Match invoice/customer delivery lock order: PO, original lines, then
        # the ASN and its booked stock. A status change must not invert it.
        from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
        lock_booking_sources((('booking', asn_id),))
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
        _lock_po_lines(db.session.scalars(select(OperationsBooking.operations_entry_id)
            .where(OperationsBooking.booking_header_id==asn_id)))
        row=db.session.scalar(stmt.with_for_update(of=ASNBooking).execution_options(populate_existing=True))
        if row is None:raise PermissionError('ASN Booking is unavailable in your authorized scope.')
    if manage:
        total=db.session.scalar(select(func.count()).select_from(OperationsBooking).where(OperationsBooking.booking_header_id==row.id))
        if len(visible_bookings(user,row.id))!=total:raise PermissionError('Changing an ASN header requires access to all its PO lines.')
    return row

def allocation_totals(bookings):
    from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import booking_positions_statement
    ids=[b.id for b in bookings]
    if not ids:return {}
    positions=booking_positions_statement(booking_ids=ids).subquery()
    return dict(db.session.execute(select(positions.c.booking_id,func.sum(positions.c.quantity)).group_by(positions.c.booking_id)).all())

def allocation_total(booking):return int(allocation_totals([booking]).get(booking.id,0))

def issued_total(booking):
    return sum(int(line.issued_qty or 0) or (int(line.allocated_qty) if a.status=='CONSUMED' else 0)
               for a in booking.batch_allocations for line in a.lines)

def effective_status(asn,bookings=None,*,statuses=None):
    from .status import statuses_by_ids
    # The shared parent status uses all authoritative children; quantities and
    # line details below remain restricted to this viewer's authorized scope.
    states=statuses_by_ids([asn.id]) if statuses is None else statuses
    return states.get(asn.id,asn.status)

def payload(user,asn,*,rows=None,totals=None,invoice_summaries=None,statuses=None,authorships=None,schedule_export=False):
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import remaining_allocation, booking_physical_outstanding
    from .lifecycle import closure_information
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries,reference_summary
    from .authorship import asn_authorship_by_ids
    rows=visible_bookings(user,asn.id) if rows is None else rows
    totals=allocation_totals(rows) if totals is None else totals
    invoice_summaries=invoice_reference_summaries(user,booking_ids=[row.id for row in rows]) if invoice_summaries is None else invoice_summaries
    invoice_summary=invoice_summaries['headers'].get(asn.id,reference_summary([]))
    lines=[]
    for b in rows:
        line=b.operations_entry;allocated=int(totals.get(b.id,0))
        sources=[{'allocation_line_id':str(l.id),'inventory_allocation_id':str(l.inventory_allocation_id),
            'batch':l.inventory_receipt.batch,'mfg':l.inventory_receipt.mfg_date.isoformat(),'exp':l.inventory_receipt.exp_date.isoformat(),
            'location':l.location.display_name,'quantity':remaining_allocation(l) if a.status=='ACTIVE' else int(l.allocated_qty),
            'original_quantity':int(l.allocated_qty),'issued_quantity':int(l.issued_qty or 0),'status':a.status}
            for a in b.batch_allocations for l in a.lines if (remaining_allocation(l) if a.status=='ACTIVE' else int(l.allocated_qty)) > 0]
        lines.append({'id':str(b.id),'entry_id':str(line.id),'po_number':line.order.external_po_number,'line_number':line.line_number,'item':f'{line.item.item_name} - {line.item.item_code}','item_id':str(line.item_id),'area':line.area,'item_name':line.item.item_name,'item_code':line.item.item_code,'nupco':line.item.nupco_code,'schedule_date':line.schedule_date.isoformat() if line.schedule_date else None,'facility_name':line.facility_name,'facility_type':getattr(line.facility_type,'name',None),'booking_ref':b.booking_ref,'asn_qty':int(b.booked_qty),'physical_required_qty':int(b.physical_delivery_qty),'booked':allocated,'allocated':allocated,'issued':issued_total(b),'unallocated':max(0,int(b.physical_delivery_qty)-allocated-issued_total(b)),'remaining':max(0,int(b.physical_delivery_qty)-allocated) if b.status=='AWAITING_DELIVERY' else 0,'status':b.status,'sources':sources,'delivery_date':b.delivery_date.isoformat() if b.delivery_date else None})
        lines[-1].update(invoice_summaries['bookings'].get(b.id,reference_summary([])))
        outstanding=booking_physical_outstanding(b)
        lines[-1].update(physical_pending_qty=outstanding,
            unallocated=max(0,outstanding-allocated),
            remaining=max(0,outstanding-allocated) if b.status=='AWAITING_DELIVERY' else 0)
    # A schedule workbook uses the same visible PO lines, live allocation
    # and invoice calculations. It needs no interactive history or audit cards.
    amounts={'delivery_date':lines[0]['delivery_date'] if lines else None,'item_count':len({b.item_id for b in rows}),'line_count':len(lines),'asn_qty':sum(x['asn_qty'] for x in lines),'unallocated':sum(x['unallocated'] for x in lines),'issued':sum(x['issued'] for x in lines),'booked':sum(x['booked'] for x in lines),'allocated':sum(x['allocated'] for x in lines),'po_references':sorted({x['po_number'] for x in lines}),'lines':lines}
    if schedule_export:
        return {**invoice_summary,'id':str(asn.id),'asn_number':asn.asn_number,**amounts}
    authorship=(asn_authorship_by_ids([asn.id]) if authorships is None else authorships)[asn.id]
    state=effective_status(asn,rows,statuses=statuses)
    card={k:(lines[0].get(k) or '—') for k in ('schedule_date','po_number','line_number','item_name','item_code','nupco','area','facility_name','facility_type','booking_ref')} if lines else {}
    card.update(proforma_number=asn.proforma_number or '—',invoice_number=invoice_summary['invoice_number'],created_date=to_business_tz(asn.header.created_at).date().isoformat(),created_by=authorship['created_by'],creation_method=authorship['creation_method'],uploaded_by=authorship['uploaded_by'] or '—',allocation_status='Closed' if state in RELEASED_STATES+('Returned',) else 'Delivered' if state=='Delivered' else 'Fully Allocated' if lines and all(x['unallocated']==0 for x in lines) else 'Allocation Required')
    return {**invoice_summary,'authorship':authorship,'created_by':authorship['created_by'],'creation_method':authorship['creation_method'],'uploaded_by':authorship['uploaded_by'],'card_metadata':card,'id':str(asn.id),'asn_number':asn.asn_number,'proforma_number':asn.proforma_number,'status':state,'readonly':state in RELEASED_STATES+('Returned',),'closed':asn.status in RELEASED_STATES,'closure_information':closure_information(asn,rows),'original_remarks':asn.header.remarks,'return_information':stock_lifecycle.history(rows,user=user),**amounts,'created_at':authorship['created_at']}

def payloads(user,headers,*,schedule_export=False,booking_ids=None):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries
    headers=list(headers)
    rows=visible_bookings(user,[h.id for h in headers],booking_ids=booking_ids) if headers else []
    totals=allocation_totals(rows);grouped=defaultdict(list)
    invoice_summaries=invoice_reference_summaries(user,booking_ids=[row.id for row in rows])
    from .status import statuses_by_ids
    from .authorship import asn_authorship_by_ids
    statuses=None if schedule_export else statuses_by_ids([h.id for h in headers])
    authorships=None if schedule_export else asn_authorship_by_ids([h.id for h in headers])
    for row in rows:grouped[row.booking_header_id].append(row)
    return [payload(user,h,rows=grouped[h.id],totals=totals,invoice_summaries=invoice_summaries,statuses=statuses,authorships=authorships,schedule_export=schedule_export) for h in headers]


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

def resolve_lines(user, pairs, *, action='create'):
    """Resolve workbook identities in batches, preserving duplicate/error rules."""
    require_action(user, action)
    pairs = sorted({(str(po or '').strip(), str(number or '').strip()) for po, number in pairs})
    orders_by_number = defaultdict(list)
    # Match the existing open-PO validation lock: closing/inactivating a header
    # cannot race the current validation/commit transaction. Stable order avoids
    # acquiring the same parent locks once per workbook row.
    orders = list(db.session.scalars(select(OperationsOrder)
        .where(func.btrim(OperationsOrder.external_po_number).in_(sorted({po for po, number in pairs if po and number})))
        .order_by(OperationsOrder.id).with_for_update(read=True).execution_options(populate_existing=True)))
    for order in orders:
        orders_by_number[str(order.external_po_number).strip()].append(order)
    identities = [(orders_by_number[po][0].id, number) for po, number in pairs
        if po and number and len(orders_by_number[po]) == 1]
    matches = defaultdict(list)
    # PostgreSQL parameters and working memory stay bounded for a 5,000-row file.
    for offset in range(0, len(identities), 1000):
        statement = (select(OperationsOrderLine).where(tuple_(OperationsOrderLine.operations_order_id,
            func.btrim(OperationsOrderLine.line_number)).in_(identities[offset:offset+1000]))
            .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item))
            .execution_options(populate_existing=True))
        for line in db.session.scalars(statement):
            matches[(line.operations_order_id, str(line.line_number).strip())].append(line)
    from SIERRA_HEALTHCARE.app.modules.operations.closure import INACTIVE_MESSAGE, CLOSED_MESSAGE
    result = {}
    for po, number in pairs:
        try:
            if not po or not number:
                raise ValueError('PO Number and Line Number are mandatory.')
            candidates = orders_by_number[po]
            if not candidates:
                raise ValueError(f'PO Number {po} was not found.')
            if len(candidates) > 1:
                raise ValueError(f'PO Number {po} matches multiple canonical Sales PO records. Resolve the duplicate PO identity first.')
            order = candidates[0]
            lines = matches[(order.id, number)]
            if not lines:
                raise ValueError(f'Line {number} was not found under PO {po}.')
            if len(lines) > 1:
                raise ValueError(f'Line {number} under PO {po} matches multiple canonical PO Line IDs. Resolve the duplicate line identity first.')
            line = lines[0]
            if not line.is_active:
                raise canonical.BookingValidationError('The selected Operations line is no longer available.')
            if line.is_cancelled:
                raise canonical.BookingValidationError('This PO line is cancelled. Reactivate an eligible line in Edit PO before requesting delivery or booking.')
            if order.po_status != 'Active':
                raise canonical.BookingValidationError(INACTIVE_MESSAGE)
            if order.is_closed:
                raise canonical.BookingValidationError(CLOSED_MESSAGE)
            result[(po, number)] = canonical.validate_booking_line(line, require_open=False, require_descriptive_fields=False)
        except (ValueError, canonical.BookingValidationError) as exc:
            result[(po, number)] = str(exc)
    return result


def validate_rows(user,rows,*,lock=False,action='create'):
    require_action(user, action)
    if not isinstance(rows,list) or not 1<=len(rows)<=5000:raise ValueError('Provide between 1 and 5,000 ASN lines.')
    groups={};seen=set();results=[];resolved=[];references=set();group_errors=defaultdict(list)
    resolved_pairs=resolve_lines(user, [(row.get('po_number'),row.get('line_number'))
        for row in rows if isinstance(row,dict)], action=action)
    # The immutable ASN parent may contain several canonical PO lines. All
    # header fields must agree across those rows; no first-row-wins behavior.
    for row in rows:
        if isinstance(row,dict):
            try:references.add(normalize_number(row.get('asn_number')))
            except ValueError:pass
    existing_stmt=select(ASNBooking).where(ASNBooking.asn_number.in_(sorted(references))).order_by(ASNBooking.id)
    if lock:existing_stmt=existing_stmt.with_for_update(of=ASNBooking)
    existing_by_number={entry.asn_number:entry for entry in db.session.scalars(existing_stmt.execution_options(populate_existing=True))}
    by_key={}
    for index,row in enumerate(rows,2):
        if isinstance(row,dict) and type(row.get('_excel_row')) is int:index=row['_excel_row']
        asn=None
        try:
            if not isinstance(row,dict):raise ValueError('Invalid ASN row.')
            asn=normalize_number(row.get('asn_number'))
            proforma=normalize_proforma(row.get('proforma_number'))
            try:state=status_value(row.get('status'))
            except ValueError:raise ValueError('Initial ASN status must be New or Approved.') from None
            if state not in INITIAL_STATUSES:raise ValueError('Initial ASN status must be New or Approved.')
            if state=='Approved':require_action(user,'status')
            if action=='upload' and asn in existing_by_number:
                # An unchanged recorded date is not rescheduled by a metadata
                # correction. Preserve same-day/historical date facts exactly.
                from apex_runtime.business_dates import parse
                when=parse(row.get('delivery_date'),'Delivery Date',True)
            else:
                from .lifecycle import approval_date
                when=approval_date(state,row.get('delivery_date'))
            line=resolved_pairs[(str(row.get('po_number') or '').strip(),str(row.get('line_number') or '').strip())]
            if isinstance(line,str):raise ValueError(line)
            qty=whole(row.get('quantity'),'Booked Quantity')
            key=(asn,line.id)
            if key in seen and (action!='upload' or not (row.get('batch') or by_key[key].get('_batch'))):raise ValueError('Duplicate ASN Number / PO Line entry detected.')
            group=groups.setdefault(asn,{'asn_number':asn,'proforma_number':proforma,'status':state,'delivery_date':when.isoformat() if when else None,'lines':[],'_rows':[],'_action':'create'})
            if proforma and group['proforma_number'] and proforma!=group['proforma_number']:
                message=f'Conflicting Proforma Numbers for ASN {asn}. Nonblank values for the same ASN must agree.'
                group_errors[asn].append(message);raise ValueError(message)
            if proforma:group['proforma_number']=proforma
            if (state,when.isoformat() if when else None)!=(group['status'],group['delivery_date']):
                message='Repeated ASN rows must have the same status and Delivery Date.'
                group_errors[asn].append(message);raise ValueError(message)
            if key not in seen:
                seen.add(key)
                by_key[key]=dict(operations_entry_id=line.id,booked_qty=0,remarks=asn,delivery_date=group['delivery_date'])
                group['lines'].append(by_key[key])
            by_key[key]['booked_qty']+=qty
            if action=='upload':
                if row.get('batch'):by_key[key]['_batch']=True
                row.update(_po_line=line.id,_qty=qty)
            group['_rows'].append(row)
            resolved.append(line.id);results.append({'row':index,'_line_id':line.id,'ok':True,'message':'Ready','action':'create','asn_number':asn,'proforma_number':proforma,'po_number':line.order.external_po_number,'line_number':line.line_number,'item':line.item.item_name,'area':line.area,'quantity':qty})
        except (ValueError,PermissionError,canonical.BookingValidationError) as exc:
            results.append({'row':index,'asn_number':asn or (str(row.get('asn_number') or '') if isinstance(row,dict) else ''),
                'proforma_number':str(row.get('proforma_number') or '') if isinstance(row,dict) else '', 'ok':False,'message':str(exc)})

    for child in by_key.values():child.pop('_batch',None)
    from . import batch_upload
    # Existing uploads can replay their exact canonical child set, or explicitly
    # correct only the Proforma reference. Quantities, dates and statuses never
    # change through this path, and existing commitments are not booked again.
    from .editor import snapshot
    for asn,group in sorted(groups.items(),key=lambda pair:(existing_by_number[pair[0]].id if pair[0] in existing_by_number else 0,pair[0])):
        existing=existing_by_number.get(asn)
        if existing is None:
            if action=='upload' and not lock:
                for raw in group['_rows']:raw.update(_expected_asn_id=None,_expected_asn_snapshot=None)
            continue
        try:
            if action!='upload':raise ValueError('ASN Number already exists. Use its authorized Update action or Excel preview; no duplicate booking was created.')
            existing=get_header(user,existing.id,manage=True,lock=lock)
            if lock:
                from .lifecycle import locked_bookings
                locked_bookings(existing.id)
            bookings=visible_bookings(user,existing.id,fresh=lock)
            batch_upload.check_existing(existing, group["_rows"], bookings)
            actual=sorted((b.operations_entry_id,int(b.booked_qty),b.delivery_date.isoformat() if b.delivery_date else None) for b in bookings)
            wanted=sorted((line['operations_entry_id'],line['booked_qty'],line['delivery_date']) for line in group['lines'])
            if actual!=wanted or existing.status!=group['status']:
                raise ValueError('This ASN already exists with different PO lines, booked quantities, status or Delivery Date. Preserve its saved records and use the authorized ASN Update workflow.')
            # Empty cells and old workbooks preserve a recorded header reference.
            group['proforma_number']=group['proforma_number'] or existing.proforma_number
            changed=existing.proforma_number!=group['proforma_number']
            if changed and not can_update_proforma(existing,bookings):
                raise ValueError('This ASN is closed or has issued stock. Its Proforma Number cannot be overwritten by an upload.')
            current=snapshot(existing,bookings)
            if changed and lock:
                if any(str(raw.get('_expected_asn_id'))!=str(existing.id)
                       or not isinstance(raw.get('_expected_asn_snapshot'),str)
                       or not compare_digest(raw['_expected_asn_snapshot'],current) for raw in group['_rows']):
                    raise ValueError('This ASN changed after the upload preview. Upload and review its current Proforma Number and bookings again.')
            if not lock:
                for raw in group['_rows']:raw.update(_expected_asn_id=str(existing.id),_expected_asn_snapshot=current)
            group.update(_existing_id=existing.id,_action='update_proforma' if changed else 'unchanged',_previous_proforma_number=existing.proforma_number)
            for result in results:
                if result.get('asn_number')==asn and result['ok']:
                    result.update(action=group['_action'],asn_id=str(existing.id),previous_proforma_number=existing.proforma_number,
                        message=(f"Update Proforma Number: {existing.proforma_number or 'Not recorded'} → {group['proforma_number']}. Existing booking quantities are unchanged." if changed else 'Already recorded — unchanged; no duplicate booking.'))
        except (ValueError,PermissionError,canonical.BookingValidationError) as exc:
            group_errors[asn].append(str(exc))

    if lock and resolved:
        list(db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.id.in_(sorted(set(resolved)))).order_by(OperationsOrderLine.id).with_for_update()))
    if action=='upload':
        batch_upload.validate(user,groups,results,[(r,resolved_pairs.get((str(r.get('po_number') or '').strip(),
            str(r.get('line_number') or '').strip()))) if isinstance(r,dict) else ({},None) for r in rows],group_errors,lock)
    requested=defaultdict(int)
    for group in groups.values():
        if group.get('_existing_id') is None:
            for line in group['lines']:requested[line['operations_entry_id']]+=line['booked_qty']
    snapshots=tracking_quantity_snapshots_by_line_ids(requested)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
    note_commitments=additional_note_delivery_commitments_by_line_ids(requested)
    capacity_errors={i for i,q in requested.items() if q>int(snapshots[i].bookable_qty if i in snapshots else 0)-note_commitments.get(i,0)}
    for result in results:
        line_id=result.pop('_line_id',None)
        effective_group=groups.get(result.get('asn_number'))
        if effective_group is not None and result.get('ok'):result['proforma_number']=effective_group['proforma_number']
        errors=group_errors.get(result.get('asn_number'))
        if errors:
            messages=([result['message']] if not result['ok'] else [])+errors
            result.update(ok=False,message=' '.join(dict.fromkeys(messages)))
        elif line_id in capacity_errors and result.get('action')=='create':
            remaining=max(0,int(snapshots[line_id].bookable_qty if line_id in snapshots else 0)-note_commitments.get(line_id,0))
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
    ids=[];created=updated=unchanged=0
    for group in groups.values():
        if group.get('_existing_id') is not None:
            row=db.session.get(ASNBooking,group['_existing_id'])
            if group['_action']=='update_proforma':
                before={'proforma_number':row.proforma_number}
                row.proforma_number=group['proforma_number']
                audit(user,row,'proforma_updated',before,{'proforma_number':row.proforma_number,'imported':True,
                    'preserved_po_line_ids':[str(line['operations_entry_id']) for line in group['lines']]})
                updated+=1
            else:unchanged+=1
            ids.append(str(row.id));continue
        first=db.session.get(OperationsOrderLine,group['lines'][0]['operations_entry_id'])
        bookings=canonical.create_bookings_bulk(po_number=first.order.external_po_number,remarks='ASN '+group['asn_number'],lines=group['lines'],actor_id=user.id,allow_mixed_po=True,asn_action='upload' if imported else 'create')
        row=ASNBooking(id=bookings[0].booking_header_id,asn_number=group['asn_number'],proforma_number=group['proforma_number'],status=group['status'])
        if group.get('_plan'):
            import json
            row.batch_instructions=json.dumps(group['_plan'])
        db.session.add(row);db.session.flush()
        if group.get('_plan'):
            from .batch_upload import reserve
            reserve(user,row,bookings)
        audit(user,row,'created',None,{'status':row.status,'proforma_number':row.proforma_number,'date':group['delivery_date'],'lines':group['lines'],'imported':imported,
            'batch_instructions':group.get('_plan',[]),'creation_method':'EXCEL_UPLOAD' if imported else 'MANUAL_ENTRY',
            'created_by_user_id':str(user.id),'created_by_name':user.username,
            'uploaded_by_user_id':str(user.id) if imported else None,
            'uploaded_by_name':user.username if imported else None})
        ids.append(str(row.id));created+=1
    action.result={'ids':ids,'count':len(ids),'created_count':created,'updated_count':updated,'unchanged_count':unchanged};return action.result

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
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import booking_physical_outstanding
    remaining=booking_physical_outstanding(booking)-allocation_total(booking)
    if qty<=0 or qty>remaining:raise ValueError('Allocation must be positive and cannot exceed Remaining to Allocate.')
    targets,entries=normalize_draft([{'item_id':booking.item_id,'required_qty':qty}],raw)
    wid=whole(data.get('warehouse_id'),'Warehouse')
    lock_fefo_sources(wid,tuple(targets),tuple(entries))
    validate_fefo({booking.item_id:source_rows(wid,[booking.item_id])},targets,entries,complete=True)
    allocation=canonical.allocate_booking_stock(booking_id=booking.id,lines=[{'allocation_id':r['allocation_id'],'quantity':r['quantity']} for r in raw],actor_id=user.id,allow_partial=True)
    audit(user,asn,'allocated',None,{'booking_id':booking.id,'allocation_id':allocation.id,'quantity':qty})
    action.result={'id':str(asn.id),'allocation_id':str(allocation.id),'quantity':qty};return action.result

def guard_booking_action(booking,user,kind,*,preparing=False,prepared_delivery=None):
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import booking_physical_outstanding
    stock_lifecycle.guard_booking(booking)
    asn=db.session.get(ASNBooking,booking.booking_header_id)
    if asn is None:return None
    if kind!='deliver':raise canonical.BookingValidationError('Manage this Booking through Operations → ASN Booking to preserve its shared header and commitments.')
    authorize(user,'operations_asn');authorize(user,'asn_deliver',True)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import exact_transfer_allowed
    if not exact_transfer_allowed(user):raise PermissionError('Explicit Transfer Out permission is required.')
    if booking.status=='DELIVERED' and booking.transfer_out and booking.transfer_out.status=='Confirmed':return asn
    if asn.status!='Approved':raise canonical.BookingValidationError('Only an Approved ASN is authorized for delivery.')
    prepared=False
    if prepared_delivery is not None:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import ValidatedCustomerDelivery
        prepared=(isinstance(prepared_delivery,ValidatedCustomerDelivery)
            and prepared_delivery.actor_id==user.id and not prepared_delivery.used
            and bool(prepared_delivery.groups)
            and all(group.get('booking_id')==booking.id for group in prepared_delivery.groups)
            and 0 < sum(int(quantity) for quantity in prepared_delivery.stock.values()) <= booking_physical_outstanding(booking))
    if booking.status=='AWAITING_DELIVERY' and not preparing and not prepared and allocation_total(booking)!=booking_physical_outstanding(booking):
        raise canonical.BookingValidationError('Fully allocate this ASN line before completing delivery.')
    return asn

def sync_delivery(asn,user):
    from .lifecycle import evidence,locked_bookings,transition
    bookings=locked_bookings(asn.id)
    if asn.status=='Returned' or any(stock_lifecycle.booking_returned(b) for b in bookings):return
    if bookings and all(evidence(b) for b in bookings):
        transition(asn,bookings,'Delivered',actor=user,
            description='Every ASN line completed through confirmed canonical Transfer Out',system_generated=True)
