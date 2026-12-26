"""Invoice existing delivery bookings without changing their physical stock.

The booking and approved Private / Cash offer lines remain the authoritative
source identities. Invoice creation delegates financial calculations and writes
to the same services used by the independent invoice workflow.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from math import ceil

from sqlalchemy import and_, case, cast, func, literal, or_, select, String, text, tuple_, union_all
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize, begin_action
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import BookingInvoiceAllocation
from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import booking_invoice_allocation_subquery
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import _request_access_predicate
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from . import manual
from .aggregates import effective_invoiced_qty_subquery
from .commitments import financial_invoiceability
from .models import Invoice, InvoiceLine
from .services import InvoiceValidationError, canonical_financial_snapshot, invoice_number_exists, save_invoice_groups


def _source(payload):
    if isinstance(payload, dict) and payload.get('line_bookings') not in (None, []):
        raise InvoiceValidationError('Choose a booking source or individual line bookings, not both.')
    raw=payload.get('booking_source') if isinstance(payload,dict) else None
    if raw is None and isinstance(payload,dict) and payload.get('booking_header_id'):
        raw={'kind':'booking','id':payload['booking_header_id']}
    if not isinstance(raw,dict) or raw.get('kind') not in ('booking','request'):
        raise InvoiceValidationError('Select an active delivery booking.')
    kind=raw['kind']; identity=manual._identity(raw.get('id'),'Booking')
    if payload.get('booking_header_id') is not None and (
            kind != 'booking' or manual._identity(payload['booking_header_id'], 'Booking') != identity):
        raise InvoiceValidationError('The selected booking references do not match.')
    order=raw.get('operations_order_id')
    order=manual._identity(order,'Sales PO') if order not in (None,'') else None
    if kind=='request' and order is not None:
        raise InvoiceValidationError('A Private / Cash booking does not have a Sales PO.')
    return {'kind':kind,'id':identity,'operations_order_id':order}


def _public_source(source):
    return {key:str(value) if value is not None and key!='kind' else value for key,value in source.items()}


def _source_lock(source):
    from .booking_locks import lock_booking_sources
    lock_booking_sources(((source['kind'],source['id']),))


def _used(*,booking_ids=None,offer_ids=None):
    q=booking_invoice_allocation_subquery('invoice_booking_used',booking_ids=booking_ids,offer_line_ids=offer_ids,pending=True)
    return {('booking' if bid is not None else 'offer',int(bid if bid is not None else oid)):int(qty)
        for bid,oid,qty in db.session.execute(select(q.c.booking_id,q.c.delivery_request_offer_line_id,
            func.sum(q.c.effective_qty)).group_by(q.c.booking_id,q.c.delivery_request_offer_line_id))}


def _booking_header(user,source,*,lock=False):
    initial=list(db.session.scalars(select(OperationsBooking).where(
        OperationsBooking.booking_header_id==source['id']).order_by(OperationsBooking.id)))
    if not initial:raise InvoiceValidationError('This booking has no available delivery lines.')
    if lock:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
        _source_lock(source)
        _lock_po_lines(b.operations_entry_id for b in initial)
    header_stmt=select(OperationsBookingHeader).where(OperationsBookingHeader.id==source['id'])
    if lock:header_stmt=header_stmt.with_for_update().execution_options(populate_existing=True)
    header=db.session.scalar(header_stmt)
    if header is None:raise InvoiceValidationError('The selected booking no longer exists.')
    asn_stmt=select(ASNBooking).where(ASNBooking.id==header.id)
    if lock:asn_stmt=asn_stmt.with_for_update().execution_options(populate_existing=True)
    asn=db.session.scalar(asn_stmt)
    if asn is not None and asn.status!='Approved':
        raise InvoiceValidationError(f'Only an Approved ASN is eligible for booking-based invoicing. Current ASN status: {asn.status}.')
    request=None
    if header.source_delivery_request_id:
        stmt=select(DeliveryRequest).where(DeliveryRequest.id==header.source_delivery_request_id,_request_access_predicate(user))
        if lock:stmt=stmt.with_for_update(of=DeliveryRequest).execution_options(populate_existing=True)
        request=db.session.scalar(stmt)
        if request is None:raise PermissionError('This booked Delivery Request is outside your authorized scope.')
        if request.status!='ACCEPTED':raise InvoiceValidationError('This Delivery Request is no longer active and awaiting delivery.')
        offer=db.session.scalar(select(DeliveryRequestOffer).where(DeliveryRequestOffer.delivery_request_id==request.id,
            DeliveryRequestOffer.workflow_cycle==request.workflow_cycle))
        if offer is not None and offer.status not in ('ACCEPTED','CONVERTED_TO_BOOKING'):
            raise InvoiceValidationError('The booking no longer has an accepted Warehouse response.')
    stmt=select(OperationsBooking).where(OperationsBooking.booking_header_id==header.id).order_by(OperationsBooking.id)
    if lock:stmt=stmt.with_for_update().execution_options(populate_existing=True)
    bookings=list(db.session.scalars(stmt))
    if lock and {b.id for b in bookings}!={b.id for b in initial}:
        raise InvoiceValidationError('The booking lines changed. Select the booking again.')
    pending=[b for b in bookings if b.status=='AWAITING_DELIVERY' and (request is None or b.source_workflow_cycle==request.workflow_cycle)]
    if not pending:raise InvoiceValidationError('This booking has no pending physical delivery quantity.')
    ids={b.operations_entry_id for b in pending}
    line_stmt=manual._line_statement(user).where(OperationsOrderLine.id.in_(ids)).options(*manual._options())
    sources={line.id:line for line in db.session.scalars(line_stmt)}
    orders={line.operations_order_id for line in sources.values()}
    if source['operations_order_id'] is None:
        if len(orders)!=1:raise InvoiceValidationError('Choose the applicable Sales PO shown in the booking selection table.')
        source['operations_order_id']=next(iter(orders))
    selected={identity:line for identity,line in sources.items() if line.operations_order_id==source['operations_order_id']}
    pending=[b for b in pending if b.operations_entry_id in selected]
    if not pending:raise InvoiceValidationError('This booking has no eligible lines for the selected Sales PO.')
    used=_used(booking_ids=[b.id for b in pending])
    tracking=tracking_quantity_snapshots_by_line_ids(selected)
    groups=defaultdict(list)
    for booking in pending:
        available=max(0,int(booking.booked_qty)-int(booking.delivered_coverage_qty or 0)-used.get(('booking',booking.id),0))
        if available:groups[booking.operations_entry_id].append((booking,available))
    rows=[];allocations={}
    for identity,pairs in groups.items():
        from .destination import validate_destination
        line=selected[identity]
        validate_destination(line)
        finance=canonical_financial_snapshot(line,1)
        maximum=max(0,min(sum(q for _,q in pairs),tracking[identity].quantity-tracking[identity].invoiced_qty))
        if maximum<=0:continue
        allocations[identity]=pairs
        rows.append({'operations_line_id':str(identity),'operations_order_id':str(line.operations_order_id),
            'item_id':str(line.item_id),'item_name':line.item.item_name,'item_code':line.item.item_code,
            'nupco_code':line.item.nupco_code,'line_number':line.line_number,'po_number':line.order.external_po_number,
            'invoice_qty':str(maximum),'max_qty':str(maximum),'invoiceable_qty':str(maximum),
            'booked_qty':str(sum(int(b.booked_qty) for b,_ in pairs)),'net_unit_price':str(finance['net_unit_price']),
            'vat_rate':str(finance['vat_rate']),'source_fingerprint':manual._fingerprint(line),'currency':'SAR',
            'booking_line_ids':[str(b.id) for b,_ in pairs],**manual._context(line)})
    if not rows:raise InvoiceValidationError('This booking has no uninvoiced financial quantity. Connect an existing eligible invoice if its quantities were invoiced independently.')
    rows.sort(key=lambda r:int(r['operations_line_id']))
    sample=selected[int(rows[0]['operations_line_id'])]
    def unique(values):return ', '.join(dict.fromkeys(str(v) for v in values if v)) or None
    customer=unique(r.get('facility_name') for r in rows)
    source_ref=request.request_ref if request else asn.asn_number if asn else header.booking_ref
    result={**_public_source(source),'booking_ref':header.booking_ref,'source_ref':source_ref,
        'asn_number':asn.asn_number if asn else None,'delivery_request_ref':request.request_ref if request else None,
        'delivery_request_id':str(request.id) if request else None,'po_number':sample.order.external_po_number,
        'customer_name':customer,'facility_name':customer,'city':None,'area':unique(r.get('area') for r in rows),
        'destination':(request.delivery_location if request else None) or unique(selected[int(r['operations_line_id'])].delivery_location for r in rows) or customer,
        'customer_reference':unique(selected[int(r['operations_line_id'])].hospital_internal_po for r in rows),
        'operation_type':rows[0]['operation_type'],'po_type':rows[0]['po_type'],'currency':'SAR',
        'delivery_date':min((b.delivery_date for b in pending if b.delivery_date),default=None),
        'item_count':len(rows),'booked_qty':str(sum(int(b.booked_qty) for b in pending)),
        'eligible_qty':str(sum(int(r['invoice_qty']) for r in rows)),'lines':rows}
    types={row['po_type'] for row in rows};operations={row['operation_type'] for row in rows}
    result['po_type']=next(iter(types)) if len(types)==1 else 'Multiple'
    result['operation_type']=next(iter(operations)) if len(types)==1 and len(operations)==1 else 'mixed'
    result['workflow_families']=sorted({row['workflow_family'] for row in rows})
    from .line_workflows import routing_family
    result['workflow_family']=routing_family(result)
    if result['delivery_date']:result['delivery_date']=result['delivery_date'].isoformat()
    return result,allocations


def _private_booking(user,source,*,lock=False):
    if scope_for_user(user).restricted:
        raise PermissionError('Direct Customers pricing requires permission to enter financial values.')
    if lock:_source_lock(source)
    stmt=select(DeliveryRequest).where(DeliveryRequest.id==source['id'],DeliveryRequest.request_type=='PRIVATE',_request_access_predicate(user))
    if lock:stmt=stmt.with_for_update(of=DeliveryRequest).execution_options(populate_existing=True)
    request=db.session.scalar(stmt)
    if request is None:raise PermissionError('The Private / Cash booking is unavailable or outside your authorized scope.')
    if request.status!='ACCEPTED':raise InvoiceValidationError('This Private / Cash booking is no longer active and awaiting delivery.')
    stmt=select(DeliveryRequestOffer).where(DeliveryRequestOffer.delivery_request_id==request.id,
        DeliveryRequestOffer.workflow_cycle==request.workflow_cycle)
    if lock:stmt=stmt.with_for_update().execution_options(populate_existing=True)
    offer=db.session.scalar(stmt)
    if offer is None or offer.status not in ('ACCEPTED','CONVERTED_TO_BOOKING') or not offer.requires_delivery_confirmation:
        raise InvoiceValidationError('This Private / Cash booking has no accepted pending physical delivery.')
    stmt=select(DeliveryRequestOfferLine).where(DeliveryRequestOfferLine.offer_id==offer.id,
        DeliveryRequestOfferLine.disposition=='STOCK_PROPOSED').order_by(DeliveryRequestOfferLine.id)
    if lock:stmt=stmt.with_for_update().execution_options(populate_existing=True)
    offers=list(db.session.scalars(stmt))
    request_lines={r.id:r for r in db.session.scalars(select(DeliveryRequestLine).where(DeliveryRequestLine.delivery_request_id==request.id))}
    items={r.id:r for r in db.session.scalars(manual._item_statement(user).where(Item.id.in_([r.item_id for r in request_lines.values()])))}
    if any(r.item_id not in items for r in request_lines.values()):raise PermissionError('Every booked item must be active and within your invoice permissions.')
    used=_used(offer_ids=[row.id for row in offers]); grouped=defaultdict(list)
    for row in offers:
        request_line=request_lines.get(row.delivery_request_line_id)
        if request_line is None:raise InvoiceValidationError('The approved stock response has invalid original item lineage.')
        quantity=max(0,int(row.original_qty_consumed)-int(row.delivered_coverage_qty or 0)-used.get(('offer',row.id),0))
        if quantity:grouped[request_line.item_id].append((row,quantity))
    rows=[]
    for identity,pairs in grouped.items():
        item=items[identity];qty=sum(q for _,q in pairs)
        rows.append({'operations_line_id':None,'operations_order_id':None,'item_id':str(identity),
            'item_name':item.item_name,'item_code':item.item_code,'nupco_code':item.nupco_code,'line_number':None,
            'invoice_qty':str(qty),'max_qty':str(qty),'booked_qty':str(sum(int(r.original_qty_consumed) for r,_ in pairs)),'net_unit_price':None,
            'vat_rate':None,'currency':'SAR','source_fingerprint':manual._item_fingerprint(item),
            'booking_line_ids':[str(r.id) for r,_ in pairs],'operation_type':'direct_customers','po_type':'Direct Customers'})
    if not rows:raise InvoiceValidationError('This Private / Cash booking is already fully invoiced.')
    rows.sort(key=lambda row:int(row['item_id']))
    customer=(request.hospital_name or '').strip() or None
    return {**_public_source(source),'booking_ref':request.request_ref,'source_ref':request.request_ref,
        'asn_number':None,'delivery_request_ref':request.request_ref,'delivery_request_id':str(request.id),
        'po_number':None,'customer_name':customer,'facility_name':customer,'city':None,'area':None,
        'destination':request.delivery_location or customer,'customer_reference':request.request_ref,
        'operation_type':'direct_customers','po_type':'Direct Customers','currency':'SAR',
        'delivery_date':offer.confirmed_delivery_from.isoformat() if offer.confirmed_delivery_from else None,
        'item_count':len(rows),'booked_qty':str(sum(int(r.original_qty_consumed) for r in offers)),
        'eligible_qty':str(sum(int(r['invoice_qty']) for r in rows)),'lines':rows},dict(grouped)


def _load(user,source,*,lock=False):
    authorize(user,'invoices',edit=True)
    return _booking_header(user,source,lock=lock) if source['kind']=='booking' else _private_booking(user,source,lock=lock)


def detail(user,kind,identity,*,operations_order_id=None,include_money=True):
    source=_source({'booking_source':{'kind':kind,'id':identity,'operations_order_id':operations_order_id}})
    result,_=_load(user,source)
    if not include_money:
        result['lines']=[{**row,'net_unit_price':None,'vat_rate':None} for row in result['lines']]
    return result


def search(user,query='',*,page=1,per_page=10):
    """Filter and paginate canonical source identities entirely in PostgreSQL."""
    authorize(user,'invoices',edit=True)
    page,per_page=manual._page(page,per_page);pattern=manual._search_pattern(query)
    source_ref=func.coalesce(ASNBooking.asn_number,DeliveryRequest.request_ref,OperationsBookingHeader.booking_ref)
    customer=func.coalesce(OperationsOrderLine.facility_name,OperationsOrderLine.hospital,DeliveryRequest.hospital_name,'')
    # Qualify source groups before aggregating financial history. Matching one
    # child retains all authorized children of that exact booking/PO group.
    # SQL source identities are passed directly to the shared invoice ledger;
    # neither complete bookings nor historic invoices are downloaded to Python.
    booking_candidates=(select(OperationsBooking.id.label('booking_id'),OperationsBooking.booking_header_id.label('header_id'),
        OperationsOrderLine.id.label('line_id'),OperationsOrderLine.operations_order_id.label('order_id'))
        .select_from(OperationsBooking).join(OperationsBookingHeader,OperationsBookingHeader.id==OperationsBooking.booking_header_id)
        .join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id)
        .join(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id).join(Item,Item.id==OperationsOrderLine.item_id)
        .outerjoin(ASNBooking,ASNBooking.id==OperationsBookingHeader.id)
        .outerjoin(DeliveryRequest,DeliveryRequest.id==OperationsBookingHeader.source_delivery_request_id)
        .where(OperationsBooking.status=='AWAITING_DELIVERY',
            or_(DeliveryRequest.id.is_(None),OperationsBooking.source_workflow_cycle==DeliveryRequest.workflow_cycle),
            OperationsOrderLine.id.in_(manual._line_statement(user).with_only_columns(OperationsOrderLine.id)),
            or_(ASNBooking.id.is_(None),ASNBooking.status=='Approved'),
            or_(DeliveryRequest.id.is_(None),and_(DeliveryRequest.status=='ACCEPTED',_request_access_predicate(user)))))
    if pattern:
        matching=(booking_candidates.where(or_(OperationsBookingHeader.booking_ref.ilike(pattern,escape='\\'),source_ref.ilike(pattern,escape='\\'),
            OperationsOrder.external_po_number.ilike(pattern,escape='\\'),customer.ilike(pattern,escape='\\'),
            Item.item_name.ilike(pattern,escape='\\'),Item.item_code.ilike(pattern,escape='\\'),(Item.nupco_code.ilike(pattern,escape='\\') | Item.nupco_shared_code.ilike(pattern,escape='\\')),
            OperationsOrderLine.line_number.ilike(pattern,escape='\\'),cast(OperationsBooking.delivery_date,String).ilike(pattern,escape='\\'),
            func.to_char(OperationsBooking.delivery_date,'DD-MM-YYYY').ilike(pattern,escape='\\')))
            .with_only_columns(OperationsBooking.booking_header_id.label('header_id'),OperationsOrderLine.operations_order_id.label('order_id'))
            .distinct().cte('invoice_matched_booking_groups'))
        booking_candidates=booking_candidates.where(tuple_(OperationsBooking.booking_header_id,OperationsOrderLine.operations_order_id)
            .in_(select(matching.c.header_id,matching.c.order_id)))
    booking_candidates=booking_candidates.cte('invoice_eligible_booking_sources')
    active_booking_ids=select(booking_candidates.c.booking_id)
    active_line_ids=select(booking_candidates.c.line_id).distinct()
    private_candidates=(select(DeliveryRequestOfferLine.id.label('offer_line_id'),DeliveryRequest.id.label('request_id'))
        .select_from(DeliveryRequest).join(DeliveryRequestOffer,and_(DeliveryRequestOffer.delivery_request_id==DeliveryRequest.id,
            DeliveryRequestOffer.workflow_cycle==DeliveryRequest.workflow_cycle))
        .join(DeliveryRequestOfferLine,DeliveryRequestOfferLine.offer_id==DeliveryRequestOffer.id)
        .join(DeliveryRequestLine,DeliveryRequestLine.id==DeliveryRequestOfferLine.delivery_request_line_id)
        .join(Item,Item.id==DeliveryRequestLine.item_id)
        .where(DeliveryRequest.request_type=='PRIVATE',DeliveryRequest.status=='ACCEPTED',
            DeliveryRequestOffer.status.in_(('ACCEPTED','CONVERTED_TO_BOOKING')),DeliveryRequestOffer.requires_delivery_confirmation.is_(True),
            DeliveryRequestOfferLine.disposition=='STOCK_PROPOSED',Item.is_active.is_(True),
            item_cost_visibility_predicate(user),_request_access_predicate(user),not scope_for_user(user).restricted))
    if pattern:
        matching=(private_candidates.where(or_(DeliveryRequest.request_ref.ilike(pattern,escape='\\'),DeliveryRequest.hospital_name.ilike(pattern,escape='\\'),
            DeliveryRequest.delivery_location.ilike(pattern,escape='\\'),Item.item_name.ilike(pattern,escape='\\'),Item.item_code.ilike(pattern,escape='\\'),
            (Item.nupco_code.ilike(pattern,escape='\\') | Item.nupco_shared_code.ilike(pattern,escape='\\')),cast(DeliveryRequestOffer.confirmed_delivery_from,String).ilike(pattern,escape='\\'),
            func.to_char(DeliveryRequestOffer.confirmed_delivery_from,'DD-MM-YYYY').ilike(pattern,escape='\\')))
            .with_only_columns(DeliveryRequest.id.label('request_id')).distinct().cte('invoice_matched_private_sources'))
        private_candidates=private_candidates.where(DeliveryRequest.id.in_(select(matching.c.request_id)))
    private_candidates=private_candidates.cte('invoice_eligible_private_sources')
    active_offer_ids=select(private_candidates.c.offer_line_id)
    allocations=booking_invoice_allocation_subquery('active_invoice_booking_links',
        booking_ids=active_booking_ids,offer_line_ids=active_offer_ids,pending=True)
    booked_used=select(allocations.c.booking_id,func.sum(allocations.c.effective_qty).label('qty')).where(
        allocations.c.booking_id.is_not(None)).group_by(allocations.c.booking_id).subquery('active_invoice_booking_used')
    financed=effective_invoiced_qty_subquery('active_invoice_booking_financed',line_ids=active_line_ids)
    available=func.greatest(0,OperationsBooking.booked_qty-OperationsBooking.delivered_coverage_qty-func.coalesce(booked_used.c.qty,0))
    financial=func.greatest(0,OperationsOrderLine.quantity-func.coalesce(financed.c.invoiced_qty,0))
    bookings=(select(literal('booking').label('kind'),OperationsBookingHeader.id.label('id'),
        OperationsOrderLine.operations_order_id.label('operations_order_id'),OperationsBookingHeader.booking_ref.label('booking_ref'),
        source_ref.label('source_ref'),OperationsOrder.external_po_number.label('po_number'),
        func.min(customer).label('customer_name'),func.min(OperationsBooking.delivery_date).label('delivery_date'),
        func.count(func.distinct(OperationsOrderLine.item_id)).label('item_count'),func.sum(OperationsBooking.booked_qty).label('booked_qty'),
        func.sum(func.least(available,financial)).label('eligible_qty'),func.min(OperationsBookingHeader.created_at).label('created_at'))
        .select_from(OperationsBooking).join(OperationsBookingHeader,OperationsBookingHeader.id==OperationsBooking.booking_header_id)
        .join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id)
        .join(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id).join(Item,Item.id==OperationsOrderLine.item_id)
        .outerjoin(ASNBooking,ASNBooking.id==OperationsBookingHeader.id)
        .outerjoin(DeliveryRequest,DeliveryRequest.id==OperationsBookingHeader.source_delivery_request_id)
        .outerjoin(booked_used,booked_used.c.booking_id==OperationsBooking.id)
        .outerjoin(financed,financed.c.operations_order_line_id==OperationsOrderLine.id)
        .where(OperationsBooking.id.in_(active_booking_ids)))
    bookings=bookings.group_by(OperationsBookingHeader.id,OperationsOrderLine.operations_order_id,OperationsBookingHeader.booking_ref,
        source_ref,OperationsOrder.external_po_number).having(func.sum(func.least(available,financial))>0)
    private_used=select(allocations.c.delivery_request_offer_line_id,func.sum(allocations.c.effective_qty).label('qty')).where(
        allocations.c.delivery_request_offer_line_id.is_not(None)).group_by(allocations.c.delivery_request_offer_line_id).subquery('active_invoice_offer_used')
    private_qty=func.greatest(0,DeliveryRequestOfferLine.original_qty_consumed-DeliveryRequestOfferLine.delivered_coverage_qty-func.coalesce(private_used.c.qty,0))
    private=(select(literal('request').label('kind'),DeliveryRequest.id.label('id'),literal(None).cast(OperationsOrder.id.type).label('operations_order_id'),
        DeliveryRequest.request_ref.label('booking_ref'),DeliveryRequest.request_ref.label('source_ref'),literal(None).cast(String).label('po_number'),
        func.coalesce(DeliveryRequest.hospital_name,DeliveryRequest.delivery_location,'').label('customer_name'),
        func.min(DeliveryRequestOffer.confirmed_delivery_from).label('delivery_date'),func.count(func.distinct(Item.id)).label('item_count'),
        func.sum(DeliveryRequestOfferLine.original_qty_consumed).label('booked_qty'),func.sum(private_qty).label('eligible_qty'),DeliveryRequest.created_at.label('created_at'))
        .select_from(DeliveryRequest).join(DeliveryRequestOffer,and_(DeliveryRequestOffer.delivery_request_id==DeliveryRequest.id,
            DeliveryRequestOffer.workflow_cycle==DeliveryRequest.workflow_cycle))
        .join(DeliveryRequestOfferLine,DeliveryRequestOfferLine.offer_id==DeliveryRequestOffer.id)
        .join(DeliveryRequestLine,DeliveryRequestLine.id==DeliveryRequestOfferLine.delivery_request_line_id)
        .join(Item,Item.id==DeliveryRequestLine.item_id)
        .outerjoin(private_used,private_used.c.delivery_request_offer_line_id==DeliveryRequestOfferLine.id)
        .where(DeliveryRequestOfferLine.id.in_(active_offer_ids)))
    private=private.group_by(DeliveryRequest.id,DeliveryRequest.request_ref,DeliveryRequest.hospital_name,DeliveryRequest.delivery_location,DeliveryRequest.created_at).having(func.sum(private_qty)>0)
    union=union_all(bookings,private).subquery('invoice_active_booking_choices')
    total=int(db.session.scalar(select(func.count()).select_from(union)) or 0)
    pages=max(1,ceil(total/per_page));page=min(page,pages)
    values=db.session.execute(select(union).order_by(union.c.created_at.desc(),union.c.kind,union.c.id,union.c.operations_order_id)
        .limit(per_page).offset((page-1)*per_page)).mappings()
    result=[]
    for row in values:
        data=dict(row);data.pop('created_at')
        data['delivery_date']=data['delivery_date'].isoformat() if data['delivery_date'] else None
        for key in ('id','operations_order_id','booked_qty','eligible_qty'):
            if data[key] is not None:data[key]=str(data[key])
        data['facility_name']=data['customer_name']
        data['key']=f'{data["kind"]}:{data["id"]}:{data["operations_order_id"] or "none"}'
        result.append(data)
    return {'results':result,'total':total,'page':page,'pages':pages,'per_page':per_page}


def _prepare(user,payload,*,lock=False):
    source=_source(payload);booking,allocations=_load(user,source,lock=lock)
    value=dict(payload);value.pop('booking_header_id',None)
    if source['kind']=='request':
        value.update({'operation_type':'direct_customers','operations_order_id':None})
        for key in ('customer_name','city','customer_reference'):
            if booking.get(key):
                if value.get(key) and ' '.join(str(value[key]).split()).casefold()!=' '.join(str(booking[key]).split()).casefold():
                    raise InvoiceValidationError(f'{key.replace("_"," ").title()} must match the selected booking.')
                value[key]=booking[key]
    else:
        # PO classification and customer details come from actual booked PO
        # lines. Submitted labels cannot reclassify a booking-based invoice.
        for key in ('operation_type','customer_name','city','customer_reference'):
            value.pop(key,None)
    number,norm,when,rows=manual._normalize(value)
    no_po=source['kind']=='request';key='item_id' if no_po else 'operations_line_id'
    maximum={int(row[key]):int(row['invoice_qty']) for row in booking['lines']}
    for row in rows:
        identity=row[key]
        if identity not in maximum:raise InvoiceValidationError('Invoice items must belong to the selected active booking and Sales PO.')
        if row['invoice_qty']>maximum[identity]:
            raise InvoiceValidationError(f'The selected booked item has only {maximum[identity]:,} eligible uninvoiced units.')
    with financial_invoiceability():
        review=manual._review_selection(user,number,when,rows,manual._direct_metadata(value),lock=lock)
    evidence={**review,'booking_source':_public_source(source),'booking':booking,
        'e_inv_number':manual.normalize_e_inv_number(value.get('e_inv_number')),
        'booking_ref':booking['booking_ref'],'source_ref':booking['source_ref'],
        'asn_number':booking['asn_number'],'delivery_request_ref':booking['delivery_request_ref'],
        'destination':booking['destination'],'booking_eligible_qty':booking['eligible_qty']}
    return source,booking,allocations,value,number,norm,when,rows,evidence


def _public_review(evidence,include_money):
    if include_money:return evidence
    money={'net_unit_price','vat_rate','net_amount','vat_amount','total_amount'}
    result={key:None if key in money else value for key,value in evidence.items()}
    result['lines']=[{key:None if key in money else value for key,value in row.items()} for row in evidence['lines']]
    result['booking']={**evidence['booking'],'lines':[
        {key:None if key in money else value for key,value in row.items()} for row in evidence['booking']['lines']]}
    return result


def preview(user,payload,*,include_money=True):
    prepared=_prepare(user,payload)
    if invoice_number_exists(prepared[4]):raise InvoiceValidationError('Invoice Number already exists.')
    evidence=prepared[-1]
    return {'review':_public_review(evidence,include_money),'review_token':manual.review_token(user,'booking-create',evidence)}


def create(user,payload):
    authorize(user,'invoices',edit=True)
    source=_source(payload)
    e_inv_number=manual.normalize_e_inv_number(payload.get('e_inv_number'))
    # The action receipt contains identities only; a replay neither creates new
    # financial quantities nor tries to re-invoice an already consumed booking.
    action=None
    if payload.get('request_key') is not None:
        try:
            canonical={key:value for key,value in payload.items() if key!='review_token'}
            canonical['e_inv_number']=e_inv_number
            action,replay=begin_action(user,'invoice_booking_create',canonical)
        except ValueError as exc:raise InvoiceValidationError(str(exc)) from None
        if replay:
            from .operations_services import _load_invoice
            _load_invoice(user,int(action.result['invoice_id']))
            return dict(action.result)
    number,norm=manual.normalize_invoice_number(payload.get('invoice_number'))
    key=int.from_bytes(sha256(('invoice-number:'+norm).encode()).digest()[:8],'big',signed=True)
    db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':key})
    source,booking,allocations,value,number,norm,when,rows,evidence=_prepare(user,payload,lock=True)
    manual.validate_review_token(user,'booking-create',evidence,payload.get('review_token'))
    if invoice_number_exists(number):raise InvoiceValidationError('Invoice Number already exists.')
    group={'invoice_number':number,'e_inv_number':e_inv_number,'invoice_date':when,'currency':'SAR','lines':rows}
    metadata=manual._direct_metadata(value)
    if metadata:group.update(metadata)
    with financial_invoiceability():
        invoice=save_invoice_groups(groups=[group],actor_user=user,bulk=False)[0]
    no_po=source['kind']=='request'
    invoice_lines=list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id==invoice.id).order_by(InvoiceLine.id)))
    associations=[]
    for line in invoice_lines:
        identity=line.item_id if no_po else line.operations_order_line_id
        remaining=int(line.effective_qty)
        for source_line,available in allocations.get(identity,()):
            qty=min(remaining,available)
            if qty<=0:continue
            association=BookingInvoiceAllocation(allocation_ref=next_serial_reference('BIA'),
                booking_id=None if no_po else source_line.id,
                delivery_request_offer_line_id=source_line.id if no_po else None,
                invoice_line_id=line.id,quantity=qty,created_by=user.id)
            db.session.add(association);associations.append(association);remaining-=qty
        if remaining:raise InvoiceValidationError('The booking coverage changed. No invoice or connection was saved.')
    db.session.flush()
    from .operations_services import record_history
    record_history(invoice,user,'BOOKING_INVOICE_CONNECTED',{},
        {'booking_source':_public_source(source),'booking_ref':booking['booking_ref'],'source_ref':booking['source_ref'],
         'customer_name':evidence.get('customer_name') or booking.get('customer_name'),'destination':booking['destination'],
         'connections':[{'connection_id':str(row.id),'connection_ref':row.allocation_ref,
            'booking_line_id':str(row.booking_id) if row.booking_id else None,
            'delivery_request_offer_line_id':str(row.delivery_request_offer_line_id) if row.delivery_request_offer_line_id else None,
            'invoice_line_id':str(row.invoice_line_id),'quantity':str(row.quantity)} for row in associations]})
    if not no_po:
        from .asn_links import apply_pending
        apply_pending(user)
    result={'invoice_id':str(invoice.id),'invoice_number':invoice.invoice_number,
        'e_inv_number':invoice.e_inv_number,
        'booking_source':_public_source(source),'booking_ref':booking['booking_ref']}
    if action is not None:action.result=result
    return result
