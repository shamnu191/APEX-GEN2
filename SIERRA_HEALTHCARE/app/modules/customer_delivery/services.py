"""Atomic source authorization, stock delivery and later invoice reconciliation.

The stock ledger remains Transfer Out. Preparation and reviews never write rows.
Every public mutation revalidates scope, source quantities and current physical
availability in the transaction that records its exact source links.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json

from sqlalchemy import and_,func,or_,select
from apex_runtime.stock_units import label as stock_label
from sqlalchemy.orm import joinedload,selectinload
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import business_today,utcnow
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize,begin_action
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice,InvoiceLine
from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice,integer
from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt,InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking,OperationsBookingHeader,OperationsOrder,OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line,operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut,TransferOutLine,TransferOutReturn,TransferOutReplacementOriginalLine
from .models import (BookingInvoiceAllocation,DeliveryArrangement,DeliveryShipment,DeliveryCoverage,DeliveryPhysical,
    DeliveryReconciliation,DeliveryReconciliationPhysical,DeliveryReconciliationCoverage,DeliveryCoverageAdjustment,
    DeliveryReconciliationCommitment)
from .queries import (invoice_coverage_by_line_ids,note_line_coverage,booking_invoiced_subquery,
    physical_quantities_subquery,note_physical_rows,unbilled_note_commitments_by_line_ids)

MAX_ROWS=500

class CustomerDeliveryError(InvoiceValidationError):
    pass


def _text(value,label,limit=4000,required=False):
    if value is not None and not isinstance(value,str):raise CustomerDeliveryError(f'{label} must be text.')
    value=(value or '').strip()
    if required and not value:raise CustomerDeliveryError(f'{label} is required.')
    if len(value)>limit:raise CustomerDeliveryError(f'{label} is too long.')
    return value


def _rows(value,label,required=True):
    if not isinstance(value,list) or len(value)>MAX_ROWS or (required and not value) or any(not isinstance(r,dict) for r in value):
        raise CustomerDeliveryError(f'{label} must contain actual selected rows.')
    return value


def _norm(value):return ' '.join(str(value or '').split()).casefold()


def _first_text(*values):
    return next((value.strip() for value in values if isinstance(value,str) and value.strip()),'')


def _source_delivery_details(kind,document,line):
    """Read actual source information without requiring a customer-master ID.

    An invoice's saved customer takes precedence over mutable PO descriptions.
    A recorded destination can identify a single otherwise unnamed source, but
    it must never pool unrelated customers merely sharing a warehouse address.
    """
    ops=line.operations_line if line.operations_order_line_id else None
    if kind=='DELIVERY_NOTE':
        customer=_first_text(document.customer_name)
        recorded_destination=_first_text(document.destination)
    else:
        customer=_first_text(getattr(document,'customer_name',None),line.hospital_store_snapshot,
            getattr(ops,'facility_name',None),getattr(ops,'hospital',None))
        recorded_destination=_first_text(getattr(document,'destination',None),getattr(ops,'delivery_location',None))
    city=_first_text(getattr(document,'city',None))
    area=_first_text(getattr(document,'area',None),getattr(getattr(ops,'sales_area',None),'name',None),getattr(ops,'area',None))
    facility_type=getattr(ops,'facility_type',None)
    return {'customer_name':customer,'customer_key':_norm(customer) if customer else f'document:{kind}:{document.id}',
        'destination':recorded_destination or customer,'destination_explicit':bool(recorded_destination),
        'facility_name':_first_text(getattr(document,'facility_name',None),getattr(ops,'facility_name',None)),
        'delivery_mode':_first_text(getattr(ops,'delivery_mode',None)),
        'facility_type':_first_text(getattr(document,'facility_type_name',None),getattr(facility_type,'name',None)),
        'facility_type_id':getattr(ops,'facility_type_id',None),
        'customer_id':getattr(document,'customer_id',None),'facility_id':getattr(document,'facility_id',None),
        'city':city,'area':area,
        'customer_reference':_first_text(getattr(document,'customer_reference',None),getattr(ops,'hospital_internal_po',None))}


def _validate_source_destination(kind,document,details):
    if not _norm(details['destination']):
        number=document.invoice_number if kind=='INVOICE' else document.note_ref
        label='Invoice' if kind=='INVOICE' else 'Delivery Note'
        raise CustomerDeliveryError(f'{label} {number} has no recorded customer / facility name or delivery destination. Update that source document before preparing its delivery.')


def _shared_destination(source_rows):
    """Use the actual shared destination; customer labels are only fallbacks."""
    explicit={_norm(row['destination']):row['destination'] for row in source_rows if row.get('destination_explicit')}
    if len(explicit)>1:raise CustomerDeliveryError('Select source documents for the same recorded delivery destination.')
    cities={_norm(row.get('city')) for row in source_rows if _norm(row.get('city'))}
    if len(cities)>1:raise CustomerDeliveryError('Select source documents for the same recorded city.')
    return next(iter(explicit.values())) if explicit else next((row['destination'] for row in source_rows if row['destination']),'')


def _lock_po_lines(line_ids):
    ids=sorted({int(i) for i in line_ids if i is not None})
    po_ids=sorted(set(db.session.scalars(select(OperationsOrderLine.operations_order_id).where(OperationsOrderLine.id.in_(ids))))) if ids else []
    if po_ids:list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.id.in_(po_ids)).order_by(OperationsOrder.id).with_for_update()))
    if ids:list(db.session.scalars(select(OperationsOrderLine.id).where(OperationsOrderLine.id.in_(ids)).order_by(OperationsOrderLine.id).with_for_update()))


def _booking_header(user,booking_header_id,lock=False):
    identity=integer(booking_header_id,'Booking Header ID')
    lines=list(db.session.scalars(select(OperationsBooking).where(OperationsBooking.booking_header_id==identity).order_by(OperationsBooking.id)))
    if not lines:raise CustomerDeliveryError('This Booking Header has no deliverable lines.')
    if lock:_lock_po_lines(b.operations_entry_id for b in lines)
    stmt=select(OperationsBookingHeader).where(OperationsBookingHeader.id==identity)
    if lock:stmt=stmt.with_for_update().execution_options(populate_existing=True)
    header=db.session.scalar(stmt)
    if header is None:raise CustomerDeliveryError('Booking Header not found.')
    if lock:lines=list(db.session.scalars(select(OperationsBooking).where(OperationsBooking.booking_header_id==identity).order_by(OperationsBooking.id).with_for_update().execution_options(populate_existing=True)))
    item_ids={int(booking.item_id) for booking in lines}
    from ..operations.booking_services import require_source_access
    require_source_access(user,[b.id for b in lines])
    visible=set(db.session.scalars(select(Item.id).where(Item.id.in_(item_ids),item_cost_visibility_predicate(user))))
    if visible!=item_ids:raise PermissionError('Access to every booked original and physical item is required.')
    for booking in lines:
        if not can_access_operations_line(user,booking.operations_entry):raise PermissionError('Access to every booked PO line is required.')
        # A canonical header may group booked lines from several POs. Each
        # booked line owns its exact PO-line identity; the header's first PO is
        # descriptive and cannot replace that independently established source.
        source=booking.source_delivery_request_line
        if source and (header.source_delivery_request_id and source.delivery_request_id!=header.source_delivery_request_id
                or source.operations_entry_id and source.operations_entry_id!=booking.operations_entry_id):
            raise CustomerDeliveryError('The booked delivery request line no longer has consistent PO lineage.')
    return header,lines


def booking_invoice_credits(user,booking_header_id,line_ids=None,lock=False):
    """Explicit invoice-source credit for this exact still-active obligation."""
    authorize(user,'invoices',edit=True)
    header,bookings=_booking_header(user,booking_header_id,lock)
    allowed={int(i) for i in line_ids} if line_ids is not None else None
    net=booking_invoiced_subquery('booking_credit_invoiced')
    already={int(i):int(q) for i,q in db.session.execute(select(net.c.booking_id,net.c.invoiced_qty).where(net.c.booking_id.in_([b.id for b in bookings])))}
    result=defaultdict(int)
    for booking in bookings:
        if allowed is not None and booking.operations_entry_id not in allowed:continue
        if booking.status!='AWAITING_DELIVERY':continue
        quantity=int(booking.booked_qty)-already.get(booking.id,0)
        if quantity<0:raise CustomerDeliveryError('This booking has conflicting invoice allocations; review its existing invoices.')
        result[int(booking.operations_entry_id)]+=quantity
    return dict(result)


def apply_booking_invoice_allocations(actor,booking_header_id,createdinvoice):
    user=actor if hasattr(actor,'id') else db.session.get(User,int(actor))
    authorize(user,'invoices',edit=True)
    header,bookings=_booking_header(user,booking_header_id,True)
    invoice=createdinvoice if isinstance(createdinvoice,Invoice) else db.session.get(Invoice,int(createdinvoice))
    if invoice is None or invoice.status!='ACTIVE':raise CustomerDeliveryError('The created invoice is unavailable.')
    lines=list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id==invoice.id).order_by(InvoiceLine.id).with_for_update()))
    booked_line_ids={booking.operations_entry_id for booking in bookings}
    if any(line.operations_order_line_id not in booked_line_ids for line in lines):raise CustomerDeliveryError('A booking invoice must use its actual booked Sales PO lines.')
    net=booking_invoiced_subquery('booking_apply_invoiced')
    used={int(i):int(q) for i,q in db.session.execute(select(net.c.booking_id,net.c.invoiced_qty).where(net.c.booking_id.in_([b.id for b in bookings])))}
    old=list(db.session.scalars(select(BookingInvoiceAllocation).where(BookingInvoiceAllocation.invoice_line_id.in_([l.id for l in lines]),
        BookingInvoiceAllocation.revoked_correction_id.is_(None))))
    if old:return old
    candidates=defaultdict(list)
    for booking in bookings:
        if booking.status=='AWAITING_DELIVERY':candidates[booking.operations_entry_id].append([booking,int(booking.booked_qty)-used.get(booking.id,0)])
    result=[]
    for line in lines:
        remaining=int(line.effective_qty)
        for pair in candidates[line.operations_order_line_id]:
            qty=min(remaining,pair[1])
            if qty<=0:continue
            row=BookingInvoiceAllocation(allocation_ref=next_serial_reference('BIA'),booking_id=pair[0].id,
                invoice_line_id=line.id,quantity=qty,created_by=user.id)
            db.session.add(row);result.append(row);pair[1]-=qty;remaining-=qty
        # Any excess is independently financed from canonical free Remaining;
        # only the exact booked overlap receives a deduction credit.
    db.session.flush()
    return result


def _load_sources(user,selections,lock=False,extra_line_ids=(),validate_delivery=True,lookup=False):
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine
    normalized=[];seen=set()
    for raw in _rows(selections,'Source documents'):
        kind=str(raw.get('kind') or raw.get('source_kind') or '').upper()
        if kind not in ('INVOICE','DELIVERY_NOTE'):raise CustomerDeliveryError('Select an Invoice or Delivery Note.')
        identity=integer(raw.get('id',raw.get('document_id')),'Source document ID')
        if (kind,identity) in seen:raise CustomerDeliveryError('A source document was selected twice.')
        seen.add((kind,identity));normalized.append((kind,identity))
    if lock:
        invoice_ids=[i for k,i in normalized if k=='INVOICE'];note_ids=[i for k,i in normalized if k=='DELIVERY_NOTE']
        all_ops=list(extra_line_ids)
        all_ops+=list(db.session.scalars(select(InvoiceLine.operations_order_line_id).where(InvoiceLine.invoice_id.in_(invoice_ids)))) if invoice_ids else []
        all_ops+=list(db.session.scalars(select(DeliveryNoteLine.operations_order_line_id).where(DeliveryNoteLine.delivery_note_id.in_(note_ids),DeliveryNoteLine.operations_order_line_id.is_not(None)))) if note_ids else []
        _lock_po_lines(all_ops)
    from .batch_sources import read, prior_transfers
    from ..celiac_notes.source import attached
    invoice_ids=[i for kind,i in normalized if kind=='INVOICE']
    documents,by_document,coverage_by_kind=read(user,normalized,lock,lookup)
    note_destinations=attached(invoice_ids,details=True)
    legacy_by_invoice=prior_transfers(invoice_ids)
    rows={}
    for (kind,identity),document in documents.items():
        lines=by_document[kind,identity]
        coverage=coverage_by_kind[kind]
        legacy=legacy_by_invoice.get(identity,{}) if kind=='INVOICE' else {}
        item_count=defaultdict(int)
        for line in lines:item_count[line.item_id]+=1
        for line in lines:
            delivery=_source_delivery_details(kind,document,line)
            # Area contracts may be issued without a destination. The attached
            # hospital is a signed-off shipment destination for this invoice.
            if kind == 'INVOICE' and identity in note_destinations:
                note = note_destinations[identity]
                delivery.update(customer_name=note.hospital, customer_key=_norm(note.hospital),
                                destination=note.hospital, destination_explicit=True,
                                area=note.area, customer_reference=note.internal_po,
                                celiac_note_reference=note.reference)
            if validate_delivery and int(line.effective_qty)>0:_validate_source_destination(kind,document,delivery)
            previous=int(coverage.get(line.id,0))
            ambiguous=kind=='INVOICE' and item_count[line.item_id]>1 and int(legacy.get(line.item_id,0))>0
            previous+=int(legacy.get(line.item_id,0)) if item_count[line.item_id]==1 else 0
            qty=int(line.effective_qty);key=f'{kind}:{identity}:{line.id}'
            rows[key]={'key':key,'kind':kind,'document_id':identity,'line_id':line.id,'line':line,'document':document,
                'item_id':line.item_id,'operations_line_id':line.operations_order_line_id,'operations_order_id':line.operations_order_id,
                **delivery,
                'requested_qty':qty,'covered_qty':previous,'outstanding_qty':0 if ambiguous else max(0,qty-previous),'legacy_review':ambiguous}
    return documents,rows


def _context(user,payload,lock=False,holding_internal=False):
    header_id=payload.get('booking_header_id');request_id=payload.get('request_id');request=None;holding=None
    if payload.get('holding_id'):
        if header_id or request_id:raise CustomerDeliveryError('A Holding delivery cannot consume a different booking or request.')
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.customer_delivery import customer_holding_context
        if not holding_internal:
            holding=customer_holding_context(user,payload['holding_id'],payload.get('holding_scope') or 'warehouse',lock=False)
        else:
            from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding
            from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import _authorize
            _authorize(user.id,'TRANSFER',permission_scope=payload.get('holding_scope') or 'warehouse',holding_id=int(payload['holding_id']))
            record=db.session.get(WarehouseStockHolding,int(payload['holding_id']))
            customer=record.hospital.name if record.hospital else record.held_for
            holding={'holding':record,'holding_id':str(record.id),'customer_name':customer,'customer_key':_norm(customer),'destination':customer}
    if request_id:
        from SIERRA_HEALTHCARE.app.modules.operations.delivery_actions import _authorize,_request,_related_bookings
        _authorize(user,transfer=False)
        request=_request(integer(request_id,'Delivery Request ID'),user,lock=lock)
        if request.status!='ACCEPTED':raise CustomerDeliveryError('This Delivery Request is not awaiting physical delivery.')
        if header_id and (not request.booking_header or int(header_id)!=request.booking_header.id):raise CustomerDeliveryError('The selected booking does not belong to this Delivery Request.')
        if request.booking_header:header_id=request.booking_header.id
    header,bookings=_booking_header(user,header_id,lock) if header_id else (None,[])
    if header and header.source_delivery_request_id and request is None:
        from SIERRA_HEALTHCARE.app.modules.operations.delivery_actions import _authorize,_request
        _authorize(user,transfer=False)
        request=_request(header.source_delivery_request_id,user,lock=lock)
        if request.status!='ACCEPTED':raise CustomerDeliveryError('The booked Delivery Request is not awaiting physical delivery.')
    if request and not bookings and not request.is_private:
        from SIERRA_HEALTHCARE.app.modules.operations.delivery_actions import _bookings
        bookings=_bookings(request,user,lock=lock)
        if not bookings:raise CustomerDeliveryError('This accepted request has no canonical booked physical obligation.')
    if header and request is None:
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        asn_statement=select(ASNBooking).where(ASNBooking.id==header.id)
        if lock:asn_statement=asn_statement.with_for_update().execution_options(populate_existing=True)
        asn=db.session.scalar(asn_statement)
        if asn is not None:
            from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
            require_action(user,'deliver')
            if asn.status!='Approved':raise CustomerDeliveryError('Only an Approved ASN may prepare a new physical delivery.')
        else:authorize(user,'operations_booked_qty',edit=True)
    pending=[b for b in bookings if b.status=='AWAITING_DELIVERY' and (request is None or int(b.source_workflow_cycle)==int(request.workflow_cycle))]
    if header and not pending:raise CustomerDeliveryError('This Booking has no pending quantities to deliver.')
    return {'header':header,'bookings':pending,'request':request,'holding':holding}


def _delivery_context_metadata(context):
    """Business reference and immutable schedule for the selected real source."""
    from .timing import booking_delivery_timing
    header, request = context['header'], context['request']
    asn = None
    if header:
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        asn = db.session.get(ASNBooking, header.id)
    timing = booking_delivery_timing(bookings=context['bookings'], request=request)
    default_remarks = f'Delivery for ASN: {asn.asn_number}' if asn else (
        f'Delivery Request {request.request_ref}' if request else '')
    return {**timing, 'asn_id':str(asn.id) if asn else None,
        'asn_number':asn.asn_number if asn else None,
        'booking_reference':header.booking_ref if header else None,
        'delivery_source_reference':asn.asn_number if asn else request.request_ref if request else header.booking_ref if header else None,
        'default_remarks':default_remarks}


def _delivery_remarks(context, supplied):
    value = _text(supplied, 'Remarks')
    metadata = _delivery_context_metadata(context)
    default = metadata['default_remarks']
    if not metadata['asn_number']:
        return value or default
    if not value or value in {f'Delivery for {metadata["booking_reference"]}', f'Delivery for {metadata["booking_reference"]}.'}:
        return default
    if value.casefold().startswith(default.casefold()):
        return value
    return _text(default + '\n' + value, 'Remarks')


def _assert_context_sources(context,source_rows):
    from ..celiac_notes.fulfillment import document
    nid=document(context.get('request'))
    for src in source_rows:
        internal=src['kind']=='DELIVERY_NOTE' and src['document'].note_ref.startswith('CV-')
        if (internal or nid) and not (internal and src['document_id']==nid and context.get('header')
                and src['document'].source_booking_header_id==context['header'].id):
            raise CustomerDeliveryError('Use only the assigned Delivery Note for this Celiac booking.')
    bookings=context['bookings'];request=context['request']
    if context.get('holding') and any(row['customer_key']!=context['holding']['customer_key'] for row in source_rows):
        raise CustomerDeliveryError('The source document must match the customer / facility of this Holding.')
    allowed={b.operations_entry_id for b in bookings}
    if bookings:
        for row in source_rows:
            if row['operations_line_id'] not in allowed:raise CustomerDeliveryError('The selected source does not belong to an exact pending booked PO line.')
    if request and not bookings:
        # A private request has no Sales PO. Match its exact requested item set,
        # canonical customer and destination, not an invented booking identity.
        expected=_norm(request.hospital_name)
        item_ids={line.item_id for line in request.lines}
        for row in source_rows:
            if row['item_id'] not in item_ids or (expected and row['customer_key']!=expected):raise CustomerDeliveryError('The source document does not match this Private delivery request.')


def _public_line(row):
    line=row['line'];item=line.item;ops=line.operations_line if row['operations_line_id'] else None
    document=row['document'];number=document.invoice_number if row['kind']=='INVOICE' else document.note_ref
    when=document.invoice_date if row['kind']=='INVOICE' else document.note_date
    return {'key':row['key'],'source_kind':row['kind'],'document_id':str(row['document_id']),'line_id':str(row['line_id']),
        'line_ref':line.line_ref,'uom':stock_label(item.stock_uom or 'H87'),'uom_key':item.stock_uom or 'H87',
        'document_number':number,'source_reference':number,'document_date':when.isoformat() if when else None,
        'item_id':str(row['item_id']),'item_name':item.item_name,'item_code':item.item_code,'nupco_code':item.nupco_code or '',
        'requested_qty':str(row['requested_qty']),'covered_qty':str(row['covered_qty']),'outstanding_qty':str(row['outstanding_qty']),
        'remaining_qty':str(row['outstanding_qty']),'remaining_eligible_qty':str(row['outstanding_qty']),
        'operations_line_id':str(row['operations_line_id']) if row['operations_line_id'] else None,
        'operations_order_id':str(row['operations_order_id']) if row['operations_order_id'] else None,
        'po_line':ops.line_number if ops else '', 'po_number':ops.order.external_po_number if ops else '',
        **{key:row[key] for key in ('customer_name','destination','facility_name','facility_type','city','area','customer_reference')},
        **{key:str(row[key]) if row.get(key) else None for key in ('customer_id','facility_id','facility_type_id')},
        'celiac_note_reference':row.get('celiac_note_reference'),
        'internal_po':row.get('customer_reference') if row.get('celiac_note_reference') else None,
        'legacy_review':row['legacy_review']}


def _stock_rows(user,context,allocation_ids=None,item_ids=None):
    from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import _active_source_statement
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import remaining_allocation
    booked_positions = {line.inventory_allocation_id for booking in context['bookings']
        for group in booking.active_batch_allocations for line in group.lines if remaining_allocation(line)}
    if context['request'] and context['request'].is_private and context['request'].offer:
        booked_positions.update(line.inventory_allocation_id for owner in context['request'].offer.lines
            for line in owner.allocation_lines if remaining_allocation(line))
    stmt=_active_source_statement(today=business_today(),allocation_ids=allocation_ids,item_ids=item_ids,exclude_booking_ids=[b.id for b in context['bookings']],
        booked_holding_ids=booked_positions,
        exclude_offer_id=context['request'].offer.id if context['request'] and context['request'].is_private and context['request'].offer else None)
    stmt=stmt.add_columns(Location.warehouse_id.label('warehouse_id'),InventoryReceipt.stock_uom.label('receipt_unit'),Item.stock_uom.label('item_unit'))
    from ..transfer_out.queries import product_source_scope
    stmt=product_source_scope(stmt,user)
    if allocation_ids is not None:stmt=stmt.where(InventoryReceiptLocation.id.in_([])) if not allocation_ids else stmt.where(stmt.selected_columns.allocation_id.in_(allocation_ids))
    return stmt


def _public_stock(row):
    if 'warehouse_code' not in row:return dict(row)
    from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
    return {'allocation_id':str(row['allocation_id']),'inventory_id':str(row['inventory_id']),'item_id':str(row['item_id']),
        'item_name':row['item_name'],'item_code':row['item_code'],'uom':'PCS' if row.get('item_unit')=='H87' else row.get('item_unit'),'flavour':row.get('flavour'),'nupco_code':row['nupco_code'] or '',
        'batch':row['batch'],'mfg_date':row['mfg_date'].isoformat() if row['mfg_date'] else None,
        'exp_date':row['exp_date'].isoformat() if row['exp_date'] else None,
        'warehouse_id':str(row['warehouse_id']) if row['warehouse_id'] else None,'warehouse':row['warehouse_code'],
        'location_id':str(row['location_id']),'location':format_location_display(row['warehouse_code'],row['rack'],row['level'],
            location_kind=row['location_kind'],aisle_name=row['aisle_name'],holding_name=row.get('holding_name')),'available_qty':str(row['available_qty'])}


def document_data(user,payload):
    """Connect the selected IDs before any booking or stock preparation.

    Document identity and access do not depend on an original booking PO.
    Required item, coverage, destination and physical-stock validation remains
    in source_data, stock_data and confirmation after this connection step.
    """
    from .document_lookup import document_read_budget
    with document_read_budget():
        authorize(user,'customer_delivery')
        selections=_rows(payload.get('sources'),'Source documents')
        documents,rows=_load_sources(user,selections,validate_delivery=False,lookup=True)
        return {'ok':True,'sources':[{'kind':kind,'id':str(identity),
            'number':document.invoice_number if kind=='INVOICE' else (document.customer_reference if document.note_ref.startswith('CV-') else document.note_ref),
            'status':document.status} for (kind,identity),document in documents.items()],
            'lines':[_public_line(row) for row in rows.values() if row['requested_qty']>0]}


def source_data(user,payload):
    authorize(user,'customer_delivery')
    selections={(str(row.get('kind') or '').upper(),str(row.get('id'))):row
        for row in _rows(payload.get('sources'),'Source documents')}
    if len(selections)!=len(payload['sources']):
        raise CustomerDeliveryError('A source document was selected twice.')
    documents,rows=_load_sources(user,list(selections.values()))
    from .preparation_context import resolve_source_context,preparation_method_metadata
    context,related,resolved=resolve_source_context(user,payload,documents)
    connected=connected_booking_sources(user,context=context)
    added=False
    for row in connected:
        key=(row['kind'],row['id'])
        if key not in selections:selections[key]={'kind':row['kind'],'id':row['id']};added=True
    if added:documents,rows=_load_sources(user,list(selections.values()))
    _limit_other_booking_connections(context,rows)
    relevant=[r for r in rows.values() if r['requested_qty']>0 and (not context['bookings'] or r['operations_line_id'] in {b.operations_entry_id for b in context['bookings']})]
    if not relevant:raise CustomerDeliveryError('These documents contain no pending booked PO line.')
    _assert_context_sources(context,relevant)
    if len(documents)>1:
        from .batch_sources import compatible, label
        eligible={(r['kind'],r['document_id']) for r in relevant}
        for k,doc in documents.items():
            if k not in eligible:
                ref=doc.invoice_number if k[0]=='INVOICE' else doc.note_ref
                raise CustomerDeliveryError(f'{ref} has no eligible line for this booking. Review the selected documents.')
        compatible(relevant)
    customers={r['customer_key'] for r in relevant}
    if len(customers)!=1:raise CustomerDeliveryError('Select source documents for the same customer / facility.')
    destination=_shared_destination(relevant)
    lines=[_public_line(r) for r in relevant]
    invoice_ids=[r['line_id'] for r in relevant if r['kind']=='INVOICE'];note_ids=[r['line_id'] for r in relevant if r['kind']=='DELIVERY_NOTE']
    arrangements=[{'id':str(i),'reference':ref} for i,ref in db.session.execute(select(DeliveryArrangement.id,DeliveryArrangement.arrangement_ref)
        .join(DeliveryShipment,DeliveryShipment.arrangement_id==DeliveryArrangement.id)
        .join(DeliveryCoverage,DeliveryCoverage.shipment_id==DeliveryShipment.id)
        .where(DeliveryArrangement.method=='REPLACEMENT',DeliveryCoverage.revoked_correction_id.is_(None),or_(DeliveryCoverage.invoice_line_id.in_(invoice_ids),DeliveryCoverage.delivery_note_line_id.in_(note_ids)))
        .distinct().order_by(DeliveryArrangement.id))]
    arrangement_lines=defaultdict(list)
    current_keys={(row['kind'],row['line_id']):row['key'] for row in relevant}
    for aid,iid,nid in db.session.execute(select(DeliveryShipment.arrangement_id,DeliveryCoverage.invoice_line_id,DeliveryCoverage.delivery_note_line_id)
            .join(DeliveryCoverage,DeliveryCoverage.shipment_id==DeliveryShipment.id)
            .where(DeliveryShipment.arrangement_id.in_([int(a['id']) for a in arrangements]),DeliveryCoverage.revoked_correction_id.is_(None),
                or_(DeliveryCoverage.invoice_line_id.in_(invoice_ids),DeliveryCoverage.delivery_note_line_id.in_(note_ids))).distinct()):
        key=current_keys.get(('INVOICE',int(iid)) if iid else ('DELIVERY_NOTE',int(nid)))
        if key:arrangement_lines[int(aid)].append(key)
    corrected=list(db.session.execute(select(DeliveryArrangement.id,DeliveryArrangement.arrangement_ref,DeliveryReconciliationCoverage.invoice_line_id)
        .join(DeliveryShipment,DeliveryShipment.arrangement_id==DeliveryArrangement.id)
        .join(DeliveryPhysical,DeliveryPhysical.shipment_id==DeliveryShipment.id)
        .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.delivery_physical_id==DeliveryPhysical.id)
        .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id==DeliveryReconciliationPhysical.reconciliation_id)
        .join(DeliveryReconciliation,DeliveryReconciliation.id==DeliveryReconciliationCoverage.reconciliation_id)
        .where(DeliveryArrangement.method=='REPLACEMENT',DeliveryReconciliation.method=='REPLACEMENT',DeliveryReconciliation.revoked_correction_id.is_(None),
            DeliveryReconciliationCoverage.invoice_line_id.in_(invoice_ids)).distinct()))
    known={int(row['id']) for row in arrangements}
    for aid,reference,line_id in corrected:
        if int(aid) not in known:arrangements.append({'id':str(aid),'reference':reference});known.add(int(aid))
        key=current_keys.get(('INVOICE',int(line_id)))
        if key:arrangement_lines[int(aid)].append(key)
    arrangements.sort(key=lambda row:int(row['id']))
    for arrangement in arrangements:arrangement['line_keys']=sorted(set(arrangement_lines[int(arrangement['id'])]))
    sample=relevant[0]
    result={'ok':True,'mode':'BOOKING' if context['bookings'] or context['request'] else 'DIRECT','lines':lines,'allowed':True,'group_allowed':True,
        'sources':[{'kind':kind,'id':str(identity),'number':document.invoice_number if kind=='INVOICE' else (document.customer_reference if document.note_ref.startswith('CV-') else document.note_ref),
            'connected':any(row['id']==str(identity) and row['kind']==kind for row in connected)}
            for (kind,identity),document in documents.items()],
        'arrangements':arrangements,'business_today':business_today().isoformat(),
        'request':{'id':str(context['request'].id) if context['request'] else None,'reference':context['request'].request_ref if context['request'] else context['header'].booking_ref if context['header'] else 'Customer delivery',
            'customer_name':sample['customer_name'],'hospital':sample['customer_name'],'destination':destination,
            **{key:', '.join(dict.fromkeys(r[key] for r in relevant if r.get(key))) for key in ('facility_name','facility_type','city','area','customer_reference')},
            'celiac_note_reference':', '.join(dict.fromkeys(line['celiac_note_reference'] for line in lines if line['celiac_note_reference'])),
            'internal_po':', '.join(dict.fromkeys(line['internal_po'] for line in lines if line['internal_po'])),
            'document_numbers':', '.join(dict.fromkeys(line['document_number'] for line in lines)),
            'document_dates':', '.join(dict.fromkeys(line['document_date'] for line in lines if line['document_date'])),
            'remarks':'','po_number':', '.join(dict.fromkeys(l['po_number'] for l in lines if l['po_number']))},
        'booking_header_id':str(context['header'].id) if context['header'] else None,'request_id':str(context['request'].id) if context['request'] else None}
    if context['bookings'] or context['request']:
        result.update(_booking_plans(user,context,relevant,auto_only=payload.get('auto_connections_only') is True,arrangements=arrangements))
        result['request']['reference'] = result['delivery_source_reference'] or result['request']['reference']
        result['request']['asn_number'] = result['asn_number']
    result.update(preparation_method_metadata(context,result.get('plans',()),options=related))
    return result


def connected_booking_sources(user,payload=None,*,context=None):
    """Read existing document choices; opening preparation never creates a link."""
    from .booking_connections import pending_connection_rows
    context=context or _context(user,payload or {})
    if not context['bookings'] and not context.get('request'):return []
    from ..celiac_notes.fulfillment import document
    nid=document(context.get('request'))
    if nid:
        from ..delivery_notes.services import load_note
        note,_=load_note(user,nid)
        if not context['header'] or note.source_booking_header_id!=context['header'].id:
            raise CustomerDeliveryError('Check the Celiac note and booking header.')
        return [dict(kind='DELIVERY_NOTE',id=str(nid),number=note.customer_reference,connected=True)]
    rows=pending_connection_rows(context)
    identities={int(row['invoice_id']):row['invoice_number'] for row in rows}
    if not identities:return []
    # Reuse the exact invoice access checks used by the existing picker.
    result=[]
    for identity in sorted(identities):
        _load_invoice(user,identity,active=True)
        result.append({'kind':'INVOICE','id':str(identity),'number':identities[identity],'connected':True})
    return result


def _booking_source_assignments(context,source_rows,*,auto_only=False):
    """Use already connected invoice quantities first, then explicit additions."""
    from .booking_connections import pending_connection_rows
    connections=pending_connection_rows(context)
    from ..celiac_notes.fulfillment import by_value
    if by_value(context.get('request')):
        auto_only=False
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import booking_outstanding, offer_outstanding
    available={row['key']:int(row['outstanding_qty']) for row in source_rows}
    rows_by_key={row['key']:row for row in source_rows}
    by_source=defaultdict(list)
    for row in connections:
        source=('BOOKING',int(row['booking_id'])) if row['booking_id'] else ('PRIVATE',int(row['offer_line_id']))
        by_source[source].append(row)
    result={};pending=[]
    def assign(source,need,candidates):
        assigned=defaultdict(int)
        for connection in by_source[source]:
            key=f"INVOICE:{connection['invoice_id']}:{connection['invoice_line_id']}"
            if key not in rows_by_key:continue
            amount=min(need,int(connection['quantity']),available.get(key,0))
            if amount:assigned[key]+=amount;available[key]-=amount;need-=amount
        pending.append([source,need,candidates,assigned])
    by_ops=defaultdict(list)
    for row in source_rows:by_ops[row['operations_line_id']].append(row)
    for booking in context['bookings']:
        assign(('BOOKING',int(booking.id)),booking_outstanding(booking),by_ops[booking.operations_entry_id])
    request=context['request']
    if request and request.is_private:
        by_item=defaultdict(list)
        for row in source_rows:by_item[row['item_id']].append(row)
        for offer_line in request.offer.lines:
            if offer_line.disposition=='STOCK_PROPOSED' and (context.get('private_offer_line_ids') is None or offer_line.id in context['private_offer_line_ids']):
                assign(('PRIVATE',int(offer_line.id)),offer_outstanding(offer_line),
                    by_item[offer_line.request_line.item_id])
    missing=0
    # Reserve every existing exact connection before filling any uncovered
    # sibling. An earlier row must never consume another booking's invoice.
    for source,need,candidates,assigned in pending:
        if not auto_only:
            for row in candidates:
                key=row['key'];amount=min(need,available[key])
                if amount:assigned[key]+=amount;available[key]-=amount;need-=amount
        missing+=need
        result[source]=[{'key':key,'qty_to_cover':quantity,'covered_qty':quantity} for key,quantity in assigned.items()]
    return result,missing


def _limit_other_booking_connections(context,source_rows):
    """An explicitly invoiced sibling booking keeps its own financial coverage."""
    if not context['bookings'] and not context.get('request'):return
    from .queries import booking_invoice_allocation_subquery
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest,DeliveryRequestOffer,DeliveryRequestOfferLine
    line_ids=[row['line_id'] for row in source_rows.values() if row['kind']=='INVOICE']
    if not line_ids:return
    linked_bookings=select(BookingInvoiceAllocation.booking_id).where(BookingInvoiceAllocation.invoice_line_id.in_(line_ids),BookingInvoiceAllocation.booking_id.is_not(None),BookingInvoiceAllocation.revoked_correction_id.is_(None))
    linked_offers=select(BookingInvoiceAllocation.delivery_request_offer_line_id).where(BookingInvoiceAllocation.invoice_line_id.in_(line_ids),BookingInvoiceAllocation.delivery_request_offer_line_id.is_not(None),BookingInvoiceAllocation.revoked_correction_id.is_(None))
    allocated=booking_invoice_allocation_subquery('delivery_other_booking_invoices',booking_ids=linked_bookings,offer_line_ids=linked_offers,pending=True)
    bids={booking.id for booking in context['bookings']}
    request=context.get('request');offer_ids={line.id for line in request.offer.lines} if request and request.is_private and request.offer else set()
    statement=(select(allocated.c.booking_id,allocated.c.delivery_request_offer_line_id,allocated.c.invoice_line_id,allocated.c.effective_qty)
        .outerjoin(OperationsBooking,OperationsBooking.id==allocated.c.booking_id)
        .outerjoin(DeliveryRequestOfferLine,DeliveryRequestOfferLine.id==allocated.c.delivery_request_offer_line_id)
        .outerjoin(DeliveryRequestOffer,DeliveryRequestOffer.id==DeliveryRequestOfferLine.offer_id)
        .outerjoin(DeliveryRequest,DeliveryRequest.id==DeliveryRequestOffer.delivery_request_id)
        .where(allocated.c.invoice_line_id.in_(line_ids),allocated.c.effective_qty>0,or_(
            OperationsBooking.status=='AWAITING_DELIVERY',
            and_(DeliveryRequest.status=='ACCEPTED',DeliveryRequestOffer.requires_delivery_confirmation.is_(True),DeliveryRequestOffer.workflow_cycle==DeliveryRequest.workflow_cycle))))
    reserved=defaultdict(int)
    for booking_id,offer_id,line_id,quantity in db.session.execute(statement):
        if booking_id not in bids and offer_id not in offer_ids:reserved[int(line_id)]+=int(quantity)
    for row in source_rows.values():
        if row['kind']=='INVOICE':row['outstanding_qty']=max(0,int(row['outstanding_qty'])-reserved[row['line_id']])


def stock_data(user,payload):
    authorize(user,'customer_delivery')
    documents,rows=_load_sources(user,payload.get('sources'))
    from .preparation_context import resolve_source_context
    context,_,_=resolve_source_context(user,payload,documents,require_selection=True)
    keys=payload.get('line_keys') or []
    if isinstance(keys,str):keys=[k for k in keys.split(',') if k]
    if not keys or any(k not in rows for k in keys):raise CustomerDeliveryError('Select actual source lines before choosing stock.')
    chosen=[rows[k] for k in keys];_assert_context_sources(context,chosen)
    if len({r['customer_key'] for r in chosen})!=1:raise CustomerDeliveryError('One stock group must have one customer / facility.')
    method=str(payload.get('method') or '').upper()
    if method not in ('ORIGINAL','REPLACEMENT'):raise CustomerDeliveryError('Choose Original or Replacement.')
    from ..items.stock_match import resolve
    matches=resolve(r['item_id'] for r in chosen)
    items=set().union(*matches.values())
    def mapped(row):
        return {**row,'eligible_item_ids':[str(key) for key,sources in matches.items() if int(row['item_id']) in sources]}
    if context.get('holding'):
        values=[mapped(r) for r in context['holding']['stock_rows']];q=_norm(payload.get('q'));wid=str(payload.get('warehouse_id') or '')
        if method=='ORIGINAL':values=[r for r in values if int(r['item_id']) in items]
        if q:values=[r for r in values if q in _norm(' '.join(str(r.get(k,'')) for k in ('item_name','item_code','nupco_code','batch')))]
        warehouses=[{'id':identity,'label':label} for identity,label in sorted({(r['warehouse_id'],r['warehouse']) for r in values})]
        if wid:values=[r for r in values if r['warehouse_id']==wid]
        total=len(values);pages=max(1,(total+14)//15);page=min(pages,max(1,integer(payload.get('page',1),'Page')));values=values[(page-1)*15:page*15]
        return {'ok':True,'rows':values,'items':values,'total':total,'pages':pages,'page':page,'warehouses':warehouses}
    stmt=_stock_rows(user,context,item_ids=sorted(items) if method=='ORIGINAL' else None)
    search=_text(payload.get('q'),'Search',180)
    if search:
        escaped=search.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        stmt=stmt.where(or_(*(c.ilike('%'+escaped+'%',escape='\\') for c in (Item.item_code,Item.item_name,Item.nupco_code,Item.nupco_shared_code,InventoryReceipt.batch,stmt.selected_columns.item_code,stmt.selected_columns.item_name))))
    scope=stmt.order_by(None).subquery('delivery_warehouses')
    warehouses=[{'id':str(i),'label':n} for i,n in db.session.execute(select(scope.c.warehouse_id,scope.c.warehouse_code).where(scope.c.warehouse_id.is_not(None)).distinct().order_by(scope.c.warehouse_code))]
    if payload.get('warehouse_id'):stmt=stmt.where(Location.warehouse_id==integer(payload['warehouse_id'],'Warehouse'))
    total=int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0);pages=max(1,(total+14)//15)
    page=min(pages,max(1,integer(payload.get('page',1),'Page')))
    result=[mapped(_public_stock(r)) for r in db.session.execute(stmt.order_by(InventoryReceipt.exp_date,InventoryReceipt.id,stmt.selected_columns.allocation_id).limit(15).offset((page-1)*15)).mappings()]
    return {'ok':True,'rows':result,'items':result,'page':page,'pages':pages,'total':total,'warehouses':warehouses}


def _booking_plans(user,context,source_rows,*,auto_only=False,arrangements=()):
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import remaining_allocation, booking_physical_outstanding, offer_physical_outstanding
    from SIERRA_HEALTHCARE.app.modules.operations.booking_services import _active_batch_allocations
    assignments,missing=_booking_source_assignments(context,source_rows,auto_only=auto_only)
    plans=[]
    def continuation(plan):
        if plan['originals'] or plan['method']!='replacement':return plan
        predicate=DeliveryShipment.operations_booking_id==int(plan['booking_id']) if plan.get('booking_id') else DeliveryShipment.delivery_request_offer_line_id==int(plan['offer_line_id'])
        valid=set(db.session.scalars(select(DeliveryShipment.arrangement_id).where(predicate)))
        available={row['key'] for row in source_rows}
        candidates=[row for row in arrangements if int(row['id']) in valid and set(row['line_keys']) & available]
        if not candidates:raise CustomerDeliveryError('The remaining Replacement stock needs its current invoice or Delivery Note connection. Review its reconciliation before delivery.')
        saved=candidates[-1];plan['arrangement_id']=saved['id']
        plan['originals']=[{'key':key,'qty_to_cover':0,'covered_qty':0} for key in saved['line_keys'] if key in available]
        return plan
    owners=[b for b in context['bookings'] if not b.fulfillment_owner_booking_id]
    source_ids={int(line.inventory_allocation_id) for owner in owners for group in _active_batch_allocations(owner.id) for line in group.lines}
    stock={int(r['allocation_id']):r for r in db.session.execute(_stock_rows(user,context,source_ids)).mappings()} if source_ids else {}
    for owner in owners:
        members=[b for b in context['bookings'] if b.id==owner.id or b.fulfillment_owner_booking_id==owner.id]
        totals=defaultdict(int)
        for member in members:
            for row in assignments[('BOOKING',int(member.id))]:totals[row['key']]+=row['covered_qty']
        originals=[{'key':key,'qty_to_cover':quantity,'covered_qty':quantity} for key,quantity in totals.items()]
        stocks=[];total=0;eligible=True
        for group in _active_batch_allocations(owner.id):
            for allocation in group.lines:
                identity=int(allocation.inventory_allocation_id);qty=remaining_allocation(allocation);raw=stock.get(identity)
                if not qty:continue
                if raw is None or int(raw['available_qty'])<qty:eligible=False;continue
                value=_public_stock(raw);value['quantity']=qty
                if owner.fulfillment_mode=='NORMAL':value['eligible_item_ids']=[str(owner.item_id)]
                stocks.append(value);total+=qty
        plans.append({'key':f'booking-{owner.id}','booking_id':str(owner.id),'method':'replacement' if owner.fulfillment_mode=='REPLACEMENT' else 'original',
            'originals':originals,'stocks':stocks,'reason':owner.remarks or f'Approved booking {owner.booking_ref}',
            'allow_partial':True,'complete':eligible and total==booking_physical_outstanding(owner),'preserved':bool(stocks),
            'physical_required_qty':str(booking_physical_outstanding(owner))})
    if context['request'] and context['request'].is_private:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.private_delivery import private_stock_context
        request=context['request'];physical=private_stock_context(request,error_type=CustomerDeliveryError)
        for offer_line in request.offer.lines:
            if offer_line.disposition!='STOCK_PROPOSED' or offer_line.fulfillment_owner_line_id:continue
            members=[line for line in request.offer.lines if line.id==offer_line.id or line.fulfillment_owner_line_id==offer_line.id]
            totals=defaultdict(int)
            for member in members:
                for row in assignments[('PRIVATE',int(member.id))]:totals[row['key']]+=row['covered_qty']
            originals=[{'key':key,'qty_to_cover':quantity,'covered_qty':quantity} for key,quantity in totals.items()]
            stocks=[]
            for row in physical:
                quantity=sum(int(ref['quantity']) for ref in row['allocation_references'] if int(ref['offer_line_id'])==offer_line.id)
                if quantity:
                    value={**row,'quantity':quantity}
                    if offer_line.preparation_method!='REPLACEMENT' and not offer_line.has_actual_replacement:
                        value['eligible_item_ids']=[str(offer_line.request_line.item_id)]
                    stocks.append(value)
            plans.append({'key':f'private-{offer_line.id}','offer_line_id':str(offer_line.id),
                'method':'replacement' if getattr(offer_line,'preparation_method',None)=='REPLACEMENT' or offer_line.has_actual_replacement else 'original',
                'physical_required_qty':str(offer_physical_outstanding(offer_line)),
                'originals':originals,'stocks':stocks,'reason':request.remarks or f'Approved response {request.request_ref}', 'allow_partial':True,'complete':True})
    plans=[continuation(plan) for plan in plans]
    timing = _delivery_context_metadata(context)
    scheduled = timing['scheduled_delivery']
    return {'plans':plans,'preserved_plans':plans,'allocation_complete':bool(plans and all(p['complete'] for p in plans) and not missing),
        'missing_source_qty':str(missing),'requested_timing':scheduled,
        'delivery_date':timing['transfer_date'], **timing}


def source_candidates(user,payload):
    """Keep exact lookup for existing flows and page the customer picker separately."""
    from .document_lookup import document_candidates
    authorize(user,'customer_delivery')
    if payload.get('picker')=='multi':
        from .batch_sources import candidates
        return candidates(user,str(payload.get('kind') or 'INVOICE').upper(),payload.get('q'),payload.get('page'))
    return document_candidates(user,str(payload.get('kind') or 'INVOICE').upper(),payload.get('q'))


@dataclass
class ValidatedCustomerDelivery:
    actor_id:int
    groups:list
    stock:dict
    context:dict
    used:bool=False


def validate_transfer_capability(capability,actor_id,parsed):
    if not isinstance(capability,ValidatedCustomerDelivery) or capability.actor_id!=actor_id or capability.used:
        raise CustomerDeliveryError('Select an Invoice or Delivery Note in Customer Delivery before confirming customer stock.')
    actual=defaultdict(int)
    for identity,quantity in parsed:actual[int(identity)]+=int(quantity)
    if dict(actual)!=capability.stock:raise CustomerDeliveryError('The physical stock changed after source authorization.')
    if not capability.groups or not all(g['coverage'] for g in capability.groups):raise CustomerDeliveryError('Every customer shipment requires exact source coverage.')
    capability.used=True


def _prepare_delivery(user,payload,lock=False,physical_override=None):
    authorize(user,'customer_delivery',edit=lock)
    raw_groups=_rows(payload.get('groups'),'Delivery groups')
    selections={};raw_keys=set();ops=[]
    for group in raw_groups:
        for row in _rows(group.get('coverage'),'Source coverage'):
            kind=str(row.get('kind') or row.get('source_kind') or '').upper();document_id=integer(row.get('document_id'),'Source document ID')
            selections[(kind,document_id)]={'kind':kind,'id':document_id}
    # Direct entry from an Invoice or Delivery Note must use its real pending
    # booking, exactly as entering through Delivery Schedule would. Discovery
    # reads only permanent source links and never chooses a same-PO booking.
    inferred_context=not any(payload.get(key) for key in ('booking_header_id','request_id','holding_id'))
    if inferred_context:
        initial_documents,initial_rows=_load_sources(user,list(selections.values()))
        from .preparation_context import resolve_source_context
        _,_,payload=resolve_source_context(user,payload,initial_documents,require_selection=True)
    initial_connections=connected_booking_sources(user,payload) if payload.get('booking_header_id') or payload.get('request_id') else []
    for row in initial_connections:selections[(row['kind'],int(row['id']))]={'kind':row['kind'],'id':int(row['id'])}
    locked_sources=None;locked_invoice_ids=[]
    if lock and (payload.get('booking_header_id') or payload.get('request_id')):
        from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import (
            invoice_booking_sources,lock_booking_sources)
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequestOffer,DeliveryRequestOfferLine
        header_ids=set();request_ids=set()
        if payload.get('booking_header_id'):header_ids.add(integer(payload['booking_header_id'],'Booking Header ID'))
        if payload.get('request_id'):request_ids.add(integer(payload['request_id'],'Delivery Request ID'))
        if request_ids:header_ids.update(db.session.scalars(select(OperationsBookingHeader.id).where(OperationsBookingHeader.source_delivery_request_id.in_(request_ids))))
        if header_ids:request_ids.update(value for value in db.session.scalars(select(OperationsBookingHeader.source_delivery_request_id).where(OperationsBookingHeader.id.in_(header_ids))) if value)
        source_bookings=select(OperationsBooking.id).where(OperationsBooking.booking_header_id.in_(header_ids))
        source_offers=select(DeliveryRequestOfferLine.id).join(DeliveryRequestOffer,DeliveryRequestOffer.id==DeliveryRequestOfferLine.offer_id).where(DeliveryRequestOffer.delivery_request_id.in_(request_ids))
        invoice_ids={identity for kind,identity in selections if kind=='INVOICE'}
        invoice_ids.update(db.session.scalars(select(InvoiceLine.invoice_id).join(BookingInvoiceAllocation,BookingInvoiceAllocation.invoice_line_id==InvoiceLine.id)
            .where(BookingInvoiceAllocation.revoked_correction_id.is_(None),or_(BookingInvoiceAllocation.booking_id.in_(source_bookings),BookingInvoiceAllocation.delivery_request_offer_line_id.in_(source_offers)))))
        locked_invoice_ids=sorted(invoice_ids)
        locked_sources=lock_booking_sources(invoice_booking_sources(locked_invoice_ids)
            | {('booking',identity) for identity in header_ids} | {('request',identity) for identity in request_ids})
    # Global parent locks precede request, booking and all document locks.
    if payload.get('booking_header_id'):
        ops=list(db.session.scalars(select(OperationsBooking.operations_entry_id).where(OperationsBooking.booking_header_id==integer(payload['booking_header_id'],'Booking Header ID'))))
    if payload.get('request_id'):
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequestLine
        ops+=list(db.session.scalars(select(DeliveryRequestLine.operations_entry_id).where(DeliveryRequestLine.delivery_request_id==integer(payload['request_id'],'Delivery Request ID'),DeliveryRequestLine.operations_entry_id.is_not(None))))
    if inferred_context and not lock and not initial_connections:
        documents,rows=initial_documents,initial_rows
    else:
        documents,rows=_load_sources(user,list(selections.values()),lock=lock,extra_line_ids=ops)
    context=_context(user,payload,lock=lock,holding_internal=physical_override is not None)
    if lock and inferred_context:
        # Source/document locks serialize cancellation and amendment. A newly
        # connected arrangement discovered after those locks requires review,
        # instead of silently turning a direct delivery into booked stock.
        from .preparation_context import related_arrangements
        current_options,_=related_arrangements(user,documents)
        current_keys={option['key'] for option in current_options}
        selected_key=(f"BOOKING:{context['header'].id}" if context['header'] else
            f"REQUEST:{context['request'].id}" if context['request'] else None)
        if current_keys and (len(current_keys)>1 or selected_key not in current_keys):
            raise CustomerDeliveryError('The source delivery arrangement changed. Review its current booking before confirming.')
    if locked_sources is not None:
        from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import assert_invoice_booking_sources
        assert_invoice_booking_sources(locked_invoice_ids,locked_sources)
        if context['header'] and ('booking',context['header'].id) not in locked_sources or context['request'] and ('request',context['request'].id) not in locked_sources:
            raise CustomerDeliveryError('The booking source changed while this delivery was opening. Review its current connections.')
        current_connections=connected_booking_sources(user,context=context)
        if {row['id'] for row in current_connections}-{row['id'] for row in initial_connections}:
            raise CustomerDeliveryError('A new invoice was connected to this booking. Review its current connections before confirming delivery.')
    _limit_other_booking_connections(context,rows)
    stock_ids=sorted({integer(s.get('allocation_id'),'Stock position') for group in raw_groups for s in _rows(group.get('stock'),'Physical stock')})
    from ..items.stock_match import resolve
    from ..transfer_out.queries import product_source_scope
    matches=resolve({r['item_id'] for r in rows.values()},lock=lock)
    if physical_override is not None:
        from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
        stock={}
        positions=list(db.session.scalars(product_source_scope(select(InventoryReceiptLocation)
            .join(InventoryReceipt,InventoryReceipt.id==InventoryReceiptLocation.receipt_id)
            .join(Item,Item.id==InventoryReceipt.item_id).join(Location,Location.id==InventoryReceiptLocation.location_id)
            .where(InventoryReceiptLocation.id.in_(stock_ids)),user)))
        for position in positions:
            receipt=position.receipt;location=position.location;item=receipt.item
            stock[position.id]={'allocation_id':str(position.id),'inventory_id':str(receipt.id),'item_id':str(item.id),'item_name':receipt.stock_name,'item_code':receipt.stock_code,'nupco_code':item.nupco_code or '',
                'batch':receipt.batch,'mfg_date':receipt.mfg_date.isoformat(),'exp_date':receipt.exp_date.isoformat(),'warehouse_id':str(location.warehouse_id),'warehouse':location.warehouse.warehouse_code,
                'location_id':str(location.id),'location':location_display_name(location),'available_qty':str(physical_override.get(position.id,0))}
    elif context.get('holding'):
        stock={int(r['allocation_id']):r for r in context['holding']['stock_rows'] if int(r['allocation_id']) in stock_ids}
    else:stock={int(r['allocation_id']):r for r in db.session.execute(_stock_rows(user,context,stock_ids)).mappings()}
    if len(stock)!=len(stock_ids):
        missing=next(i for i in stock_ids if i not in stock)
        raise CustomerDeliveryError(f'Stock position {missing} is unavailable or outside your current access. Review the selected batches.')
    selected_coverage=defaultdict(int);selected_stock=defaultdict(int);groups=[];customers=set()
    chosen_method=str(payload.get('delivery_method') or '').upper()
    if chosen_method and chosen_method not in ('ORIGINAL','REPLACEMENT'):
        raise CustomerDeliveryError('Choose Original Delivery or Replacement Delivery.')
    for index,raw in enumerate(raw_groups):
        method=str(raw.get('method') or '').upper()
        if method not in ('ORIGINAL','REPLACEMENT'):raise CustomerDeliveryError('Choose Original or Replacement for every group.')
        if chosen_method and not context['bookings'] and not context['request'] and method!=chosen_method:
            raise CustomerDeliveryError('The selected stock must use the chosen delivery method. Review the source items and stock after changing the method.')
        coverage=[];seen=set()
        for entry in raw['coverage']:
            kind=str(entry.get('kind') or entry.get('source_kind') or '').upper();did=integer(entry.get('document_id'),'Source document');lid=integer(entry.get('line_id'),'Source line')
            key=f'{kind}:{did}:{lid}';source=rows.get(key)
            if source is None or key in seen:raise CustomerDeliveryError('Source lines must belong to the selected document and appear once per group.')
            if source['requested_qty']<=0:raise CustomerDeliveryError('A cancelled source line cannot authorize another physical delivery.')
            if entry.get('uom_key') and entry['uom_key']!=(source['line'].item.stock_uom or 'H87'):
                raise CustomerDeliveryError(f"{source['line'].line_ref} · Stock unit changed. Review the source again.")
            if entry.get('reviewed_outstanding') is not None and str(entry['reviewed_outstanding'])!=str(source['outstanding_qty']):
                from .batch_sources import label
                raise CustomerDeliveryError(f"{label(source)} · {source['line'].line_ref} changed. Review its outstanding quantity.")
            seen.add(key);quantity=integer(entry.get('qty',entry.get('covered_qty')),'Covered quantity',allow_zero=True)
            selected_coverage[key]+=quantity;customers.add(source['customer_key']);coverage.append({'source':source,'qty':quantity})
            if selected_coverage[key]>source['outstanding_qty']:raise CustomerDeliveryError(f"{source['line'].line_ref} · This line no longer has enough outstanding quantity. Refresh this delivery.")
        _assert_context_sources(context,[c['source'] for c in coverage])
        physical=[];seen_stock=set()
        for entry in raw['stock']:
            identity=integer(entry['allocation_id'],'Stock position');qty=integer(entry.get('qty',entry.get('quantity')),'Physical quantity')
            if identity in seen_stock:raise CustomerDeliveryError('Combine repeated stock positions within the same group.')
            current=stock[identity]
            review=entry.get('reviewed_position')
            if review is not None:
                live=_public_stock(current)
                if not isinstance(review,dict) or any(str(review.get(k,''))!=str(live.get(k) or '')
                        for k in ('inventory_id','location_id','item_id','batch','mfg_date','exp_date','available_qty')):
                    raise CustomerDeliveryError(f"{current['item_code']} · batch {current['batch']} changed. Review the location and available quantity.")
            seen_stock.add(identity);selected_stock[identity]+=qty
            physical.append({'allocation_id':identity,'qty':qty,'stock':current,'reviewed':review is not None})
            if selected_stock[identity]>int(stock[identity]['available_qty']):
                raise CustomerDeliveryError(f"{stock[identity]['item_code']} · batch {stock[identity]['batch']} exceeds current availability. Review stock.")
        reason=_text(raw.get('reason'),'Replacement reason',4000)
        arrangement=None
        if raw.get('arrangement_id'):
            arrangement=db.session.scalar(select(DeliveryArrangement).where(DeliveryArrangement.id==integer(raw['arrangement_id'],'Arrangement')).with_for_update() if lock else select(DeliveryArrangement).where(DeliveryArrangement.id==integer(raw['arrangement_id'],'Arrangement')))
            if arrangement is None or arrangement.method!='REPLACEMENT' or method!='REPLACEMENT':raise CustomerDeliveryError('Choose an existing Replacement arrangement for additional physical stock.')
            existing={(str('INVOICE' if iid else 'DELIVERY_NOTE'),int(iid or nid)) for iid,nid in db.session.execute(select(DeliveryCoverage.invoice_line_id,DeliveryCoverage.delivery_note_line_id)
                .join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id).where(DeliveryShipment.arrangement_id==arrangement.id,DeliveryCoverage.revoked_correction_id.is_(None)))}
            existing.update(('INVOICE',int(line_id)) for line_id in db.session.scalars(select(DeliveryReconciliationCoverage.invoice_line_id)
                .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.reconciliation_id==DeliveryReconciliationCoverage.reconciliation_id)
                .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id)
                .join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)
                .join(DeliveryReconciliation,DeliveryReconciliation.id==DeliveryReconciliationCoverage.reconciliation_id)
                .where(DeliveryShipment.arrangement_id==arrangement.id,DeliveryReconciliation.method=='REPLACEMENT',DeliveryReconciliation.revoked_correction_id.is_(None))))
            if any((c['source']['kind'],c['source']['line_id']) not in existing for c in coverage):raise CustomerDeliveryError('An additional shipment must keep its exact original arrangement source lines.')
            if arrangement.customer_key!=coverage[0]['source']['customer_key']:raise CustomerDeliveryError('The arrangement belongs to another customer.')
        total_coverage=sum(c['qty'] for c in coverage)
        if not total_coverage:
            if not arrangement or not reason or (not context['bookings'] and not context['request'] and any(c['source']['outstanding_qty'] for c in coverage)):raise CustomerDeliveryError('Zero additional coverage requires a fully covered existing Replacement arrangement and a reason.')
        elif any(c['qty']==0 for c in coverage):raise CustomerDeliveryError('Use positive coverage for every selected source line.')
        if method=='REPLACEMENT' and not reason:raise CustomerDeliveryError('Explain the authorized Replacement delivery.')
        note_documents={c['source']['document_id'] for c in coverage if c['source']['kind']=='DELIVERY_NOTE'}
        if method=='REPLACEMENT' and (len(note_documents)>1 or note_documents and any(c['source']['kind']=='INVOICE' for c in coverage)):
            raise CustomerDeliveryError('Keep each Delivery Note replacement pool in its own group so its physical stock has an exact owner.')
        groups.append({'method':method,'coverage':coverage,'physical':physical,'reason':reason,'arrangement':arrangement,
            'booking_id':integer(raw['booking_id'],'Booking') if raw.get('booking_id') else None,
            'offer_line_id':integer(raw['offer_line_id'],'Accepted response line') if raw.get('offer_line_id') else None})
    if len(documents)>1:
        from .batch_sources import compatible
        compatible([c['source'] for group in groups for c in group['coverage']])
    if len(customers)!=1:raise CustomerDeliveryError('A customer transfer must contain documents for the same customer / facility.')
    raw_date=payload.get('transfer_date') or payload.get('delivery_date')
    timing=payload.get('delivery_timing') or {}
    if not raw_date:raw_date=timing.get('delivery_date') or timing.get('date') or timing.get('from')
    from apex_runtime.business_dates import actual
    try:delivery_date=actual(raw_date,'Transfer Out Date')
    except ValueError as exc:raise CustomerDeliveryError(str(exc)) from None
    if delivery_date>business_today():raise CustomerDeliveryError('A confirmed physical delivery cannot have a future date.')
    expected_destination=_shared_destination([c['source'] for g in groups for c in g['coverage']])
    destination=_text(payload.get('destination_name') or expected_destination,'Delivery destination',500,True)
    if _norm(destination)!=_norm(expected_destination):raise CustomerDeliveryError('The delivery destination must match every selected source document.')
    if context['bookings'] or context['request']:
        from .timing import validate_booking_delivery_window
        validate_booking_delivery_window(bookings=context['bookings'], request=context['request'], error_type=CustomerDeliveryError)
        _validate_booking_groups(user,context,groups)
        _validate_existing_booking_connections(context,groups,rows)
    for group in groups:
        if group['method']=='ORIGINAL':_split_original_stock(group,matches)
    from ..celiac_notes.fulfillment import by_value,validate as validate_note
    if by_value(context.get('request')):
        validate_note(context['request'],lock)
    from ..celiac_notes.source import validate_transfer
    celiac_event = validate_transfer(groups)
    return {'documents':documents,'rows':rows,'groups':groups,'stock':dict(selected_stock),'context':context,'celiac_event':celiac_event,
        'delivery_date':delivery_date,'destination_name':destination,'destination_type':'Customer',
        'remarks':_delivery_remarks(context,payload.get('remarks') or payload.get('warehouse_reply_remarks')),
        'customer_key':next(iter(customers))}


def _validate_existing_booking_connections(context,groups,source_rows):
    """Use existing invoice coverage first, without changing unshipped bindings."""
    required,_=_booking_source_assignments(context,list(source_rows.values()),auto_only=True)
    owners={b.id:b.fulfillment_owner_booking_id or b.id for b in context['bookings']}
    private_owners={line.id:line.fulfillment_owner_line_id or line.id for line in context['request'].offer.lines} if context['request'] and context['request'].is_private else {}
    expected=defaultdict(lambda:defaultdict(int))
    for (kind,identity),rows in required.items():
        owner=('BOOKING',owners[identity]) if kind=='BOOKING' else ('PRIVATE',private_owners[identity])
        for row in rows:expected[owner][row['key']]+=int(row['covered_qty'])
    for group in groups:
        owner=('BOOKING',group['booking_id']) if context['bookings'] else ('PRIVATE',group['offer_line_id'])
        by_line=defaultdict(lambda:[0,0,0])
        for key,qty in expected[owner].items():
            source=source_rows[key];identity=source['operations_line_id'] if context['bookings'] else source['item_id']
            by_line[identity][0]+=qty
        for row in group['coverage']:
            source=row['source'];identity=source['operations_line_id'] if context['bookings'] else source['item_id']
            by_line[identity][1]+=row['qty']
            by_line[identity][2]+=min(row['qty'],expected[owner].get(source['key'],0))
        if any(used<min(total,available) for available,total,used in by_line.values()):
            raise CustomerDeliveryError('Use the booking’s existing valid invoice coverage before adding another document for the same quantity.')


def _connect_booking_delivery_documents(user,context,groups):
    """Record explicit new invoice overlap in the same final delivery transaction."""
    from ..celiac_notes.fulfillment import by_value
    if by_value(context.get('request')):return
    from .models import DeliveryConnectionCorrection
    from .booking_connections import pending_connection_rows
    current=pending_connection_rows(context)
    known={(('BOOKING',int(row['booking_id'])) if row['booking_id'] else ('PRIVATE',int(row['offer_line_id'])),
        int(row['invoice_line_id'])):int(row.get('total_quantity',row['quantity'])) for row in current}
    from .booking_connections import delivered_connection_quantities
    delivered_connections=delivered_connection_quantities(context)
    assignments={}
    if context['bookings']:
        for group in groups:
            members=[booking for booking in context['bookings'] if (booking.fulfillment_owner_booking_id or booking.id)==group['booking_id']]
            sources=[{**row['source'],'outstanding_qty':row['qty']} for row in group['coverage']]
            selected,_=_booking_source_assignments({**context,'bookings':members},sources)
            assignments.update(selected)
    elif context['request'] and context['request'].is_private:
        for group in groups:
            members={line.id for line in context['request'].offer.lines if (line.fulfillment_owner_line_id or line.id)==group['offer_line_id']}
            sources=[{**row['source'],'outstanding_qty':row['qty']} for row in group['coverage']]
            selected,_=_booking_source_assignments({**context,'private_offer_line_ids':members},sources)
            assignments.update(selected)
    changed=[]
    for (source_kind,source_id),entries in assignments.items():
        for entry in entries:
            kind,invoice_id,line_id=entry['key'].split(':')
            if kind!='INVOICE':continue
            invoice_id=int(invoice_id);line_id=int(line_id);quantity=int(entry['covered_qty'])+delivered_connections.get((source_kind,source_id,line_id),0)
            if quantity<=known.get(((source_kind,source_id),line_id),0):continue
            scope=BookingInvoiceAllocation.booking_id==source_id if source_kind=='BOOKING' else BookingInvoiceAllocation.delivery_request_offer_line_id==source_id
            old=db.session.scalar(select(BookingInvoiceAllocation).where(scope,
                BookingInvoiceAllocation.invoice_line_id==line_id,BookingInvoiceAllocation.revoked_correction_id.is_(None)).with_for_update())
            if old:
                replacement=DeliveryConnectionCorrection(correction_ref=next_serial_reference('DCC'),scope_kind='INVOICE',
                    invoice_id=invoice_id,reason='Additional invoice coverage connected for this confirmed booked delivery.',
                    actor_id=user.id,actor_name=user.username,
                    previous_values={'booking_connection_id':str(old.id),'quantity':str(old.quantity)},
                    new_values={'source_kind':source_kind,'source_id':str(source_id),'invoice_line_id':str(line_id),'quantity':str(quantity)})
                db.session.add(replacement);db.session.flush();old.revoked_correction_id=replacement.id;db.session.flush()
            connection=BookingInvoiceAllocation(allocation_ref=next_serial_reference('BIA'),
                booking_id=source_id if source_kind=='BOOKING' else None,
                delivery_request_offer_line_id=source_id if source_kind=='PRIVATE' else None,
                invoice_line_id=line_id,quantity=quantity,created_by=user.id)
            db.session.add(connection);db.session.flush()
            changed.append({'id':str(connection.id),'reference':connection.allocation_ref,'source_kind':source_kind,
                'source_id':str(source_id),'invoice_id':str(invoice_id),'invoice_line_id':str(line_id),'quantity':str(quantity)})
    if changed:add_audit_event(module='customer_delivery',action='booking_invoice_connected',
        summary='Existing invoices connected to their exact booked delivery quantities.',entity_type='booking_invoice_allocation',
        entity_id=int(changed[0]['id']),reference=changed[0]['reference'],actor_id=user.id,metadata={'connections':changed})


def _validate_booking_groups(user,context,groups):
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import (
        booking_outstanding, booking_physical_outstanding, offer_outstanding,
        offer_physical_outstanding, remaining_allocation)
    owners={b.id:b for b in context['bookings'] if not b.fulfillment_owner_booking_id}
    request=context['request']
    private=bool(request and request.is_private)
    if private:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.private_delivery import private_stock_context
        private_stock_context(request,error_type=CustomerDeliveryError)
        owners={line.id:line for line in request.offer.lines if line.disposition=='STOCK_PROPOSED' and not line.fulfillment_owner_line_id}
    seen=set()
    for group in groups:
        if not owners:break
        identity=group['offer_line_id'] if private else group['booking_id']
        if identity is None:
            candidates=[]
            keys={entry['source']['item_id'] if private else entry['source']['operations_line_id'] for entry in group['coverage']}
            for oid,owner in owners.items():
                members=[r for r in request.offer.lines if (r.fulfillment_owner_line_id or r.id)==oid] if private else [r for r in context['bookings'] if (r.fulfillment_owner_booking_id or r.id)==oid]
                expected={r.request_line.item_id if private else r.operations_entry_id for r in members}
                if keys.issubset(expected):candidates.append(oid)
            if len(candidates)!=1:raise CustomerDeliveryError('Keep each physical group with its exact approved booking line.')
            identity=candidates[0];group['offer_line_id' if private else 'booking_id']=identity
        if identity not in owners or identity in seen:raise CustomerDeliveryError('Select each approved physical group at most once.')
        seen.add(identity);owner=owners[identity]
        members=[r for r in request.offer.lines if (r.fulfillment_owner_line_id or r.id)==identity] if private else [r for r in context['bookings'] if (r.fulfillment_owner_booking_id or r.id)==identity]
        required=defaultdict(int);covered=defaultdict(int)
        for member in members:
            required[member.request_line.item_id if private else member.operations_entry_id]+=offer_outstanding(member) if private else booking_outstanding(member)
        for entry in group['coverage']:covered[entry['source']['item_id'] if private else entry['source']['operations_line_id']]+=entry['qty']
        if any(key not in required or qty>required[key] for key,qty in covered.items()):
            raise CustomerDeliveryError('Covered quantities exceed this booking’s remaining original approved lines.')
        method=('REPLACEMENT' if owner.preparation_method=='REPLACEMENT' or owner.has_actual_replacement else 'ORIGINAL') if private else ('REPLACEMENT' if owner.fulfillment_mode=='REPLACEMENT' else 'ORIGINAL')
        if group['method']!=method:raise CustomerDeliveryError('Preserve the approved booking delivery method.')
        remaining=offer_physical_outstanding(owner) if private else booking_physical_outstanding(owner)
        selected={entry['allocation_id']:entry['qty'] for entry in group['physical']}
        total=sum(selected.values())
        if not 0<total<=remaining:raise CustomerDeliveryError('Physical quantity exceeds the approved stock still awaiting delivery.')
        available=defaultdict(int)
        allocations=owner.allocation_lines if private else [line for parent in owner.active_batch_allocations for line in parent.lines]
        for allocation in allocations:available[int(allocation.inventory_allocation_id)]+=remaining_allocation(allocation)
        if method=='ORIGINAL':
            group['reserved_by_position']=available
            group['reserved_item_id']=owner.request_line.item_id if private else owner.item_id
        missing=max(0,remaining-sum(available.values()))
        if sum(max(0,qty-available.get(aid,0)) for aid,qty in selected.items())>missing:
            raise CustomerDeliveryError('Use the booking’s actual current batch allocations. Only genuinely missing stock may be added.')
        if total==remaining and any(covered[key]!=qty for key,qty in required.items()):
            raise CustomerDeliveryError('Completing the approved physical delivery must also complete its remaining original coverage.')


def _touch_notes(user,note_ids,action,before=None,after=None,reason=None):
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import history
    keys=sorted(set(note_ids))
    references=reserve_serial_references('DNH',len(keys))
    for identity,reference in zip(keys,references):
        note=db.session.get(DeliveryNote,int(identity));old=int(note.version)
        note.version=old+1;note.updated_at=utcnow();note.updated_by=user.id
        history(note,user,action,before or {'version':old},after or {'version':note.version},reason,history_ref=reference)


def _split_original_stock(group,matches):
    """Allocate unique physical quantities to permanent document owners exactly once."""
    required=defaultdict(int)
    for entry in group['coverage']:
        required[int(entry['source']['item_id'])]+=entry['qty']
    reserved=group.get('reserved_by_position',{})
    owner=group.get('reserved_item_id')
    for entry in group['physical']:
        source=int(entry['stock']['item_id'])
        entry['commercial_splits']=[]
        remaining=entry['qty']
        # Honour only the quantity already pinned to this booking's exact
        # position if a subsequent name change has removed its eligibility.
        if owner in required and source not in matches.get(owner,()):
            take=min(remaining,required[owner],reserved.get(entry['allocation_id'],0))
            if take:
                entry['commercial_splits'].append((owner,take))
                remaining-=take
                required[owner]-=take
        for target in sorted(required,key=lambda key:(key!=source,key)):
            if not remaining:break
            if not required[target] or source not in matches.get(target,()):continue
            take=min(remaining,required[target])
            entry['commercial_splits'].append((target,take))
            remaining-=take
            required[target]-=take
        if remaining:raise CustomerDeliveryError('Original stock must match the selected product, stock unit and covered quantity.')
    if any(required.values()):raise CustomerDeliveryError('Original stock does not cover all selected source quantities.')


def _record_delivery(user,transfer,groups,context):
    physical_by_source={int(row.inventory_receipt_location_id):row for row in transfer.lines}
    touched_notes=set();touched_invoices=set();created=[]
    for group in groups:
        arrangement=group['arrangement']
        if arrangement is None:
            arrangement=DeliveryArrangement(arrangement_ref=next_serial_reference('DRA'),method=group['method'],
                customer_key=group['coverage'][0]['source']['customer_key'],reason=group['reason'] or None,authorized_by=user.id)
            db.session.add(arrangement);db.session.flush()
        shipment=DeliveryShipment(shipment_ref=next_serial_reference('DLS'),transfer_out_id=transfer.id,arrangement_id=arrangement.id,
            operations_booking_id=group['booking_id'],delivery_request_offer_line_id=group['offer_line_id'],delivery_request_id=context['request'].id if context['request'] else None,
            remarks=group['reason'],created_by=user.id)
        db.session.add(shipment);db.session.flush();created.append(shipment)
        allocations=defaultdict(list)
        references=reserve_serial_references('DCV',len(group['coverage']))
        for entry,reference in zip(group['coverage'],references):
            source=entry['source'];is_invoice=source['kind']=='INVOICE'
            coverage=DeliveryCoverage(coverage_ref=reference,shipment_id=shipment.id,
                invoice_line_id=source['line_id'] if is_invoice else None,delivery_note_line_id=None if is_invoice else source['line_id'],covered_qty=entry['qty'])
            db.session.add(coverage)
            allocations[source['item_id']].append([coverage,entry['qty'],None if is_invoice else source['document_id']])
            (touched_invoices if is_invoice else touched_notes).add(source['document_id'])
        db.session.flush()  # obtain all coverage identities together
        note_ids={entry['source']['document_id'] for entry in group['coverage'] if entry['source']['kind']=='DELIVERY_NOTE'}
        splits=[]
        for entry in group['physical']:
            line=physical_by_source[entry['allocation_id']]
            if group['method']=='REPLACEMENT':
                splits.append((line.id,entry['qty'],None,next(iter(note_ids),None)))
            else:
                if int(line.item_id)!=int(entry['stock']['item_id']):
                    raise CustomerDeliveryError('The selected receipt item changed. Review the physical stock.')
                for target,remaining in entry['commercial_splits']:
                    for pair in allocations[target]:
                        quantity=min(remaining,pair[1])
                        if quantity:
                            splits.append((line.id,quantity,pair[0].id,pair[2]))
                            pair[1]-=quantity;remaining-=quantity
                    if remaining:raise CustomerDeliveryError('The original physical pool could not be assigned to exact source lines.')
        refs=reserve_serial_references('DPH',len(splits))
        db.session.add_all(DeliveryPhysical(physical_ref=ref,shipment_id=shipment.id,
            transfer_out_line_id=lid,physical_qty=amount,original_coverage_id=cid,delivery_note_id=nid)
            for ref,(lid,amount,cid,nid) in zip(refs,splits))
    transfer.replacement_mode=any(g['method']=='REPLACEMENT' for g in groups)
    for identity in touched_invoices:
        invoice=db.session.get(Invoice,identity);invoice.workflow_version+=1;invoice.updated_by_user_id=user.id;invoice.updated_at=utcnow()
    _touch_notes(user,touched_notes,'DELIVERY_CONFIRMED',after={'transfer_id':str(transfer.id),'transfer_ref':transfer.transfer_ref,
        'shipments':[str(row.id) for row in created]},reason=transfer.remarks)
    from SIERRA_HEALTHCARE.app.modules.transfer_out.presentation import delivery_details_snapshot
    timing_snapshot = _delivery_context_metadata(context)
    add_audit_event(module='customer_delivery',action='customer_delivery_confirmed',summary=f'{transfer.transfer_ref}: customer sources and physical stock confirmed.',
        entity_type='transfer_out',entity_id=transfer.id,reference=transfer.transfer_ref,actor_id=user.id,
        metadata={'shipment_ids':[row.id for row in created],'invoice_ids':sorted(touched_invoices),'delivery_note_ids':sorted(touched_notes),
            'delivery_details_snapshot':delivery_details_snapshot(groups, context),
            'scheduled_delivery':timing_snapshot['scheduled_delivery'],
            'asn_id':timing_snapshot['asn_id'],'asn_number':timing_snapshot['asn_number'],
            'transfer_date':transfer.transfer_date.isoformat() if transfer.transfer_date else None})
    db.session.flush()
    return created


def lock_delivery_sources(user,payload):
    selections={}
    for group in _rows(payload.get('groups'),'Delivery groups'):
        for row in _rows(group.get('coverage'),'Source coverage'):
            key=(str(row.get('kind') or row.get('source_kind') or '').upper(),integer(row.get('document_id'),'Source document'))
            selections[key]={'kind':key[0],'id':key[1]}
    _load_sources(user,list(selections.values()),lock=True)


def confirm_delivery(user,payload,commit=False,_holding_sources=None,_physical_lines=None,_holding_internal=False):
    authorize(user,'customer_delivery',edit=True);authorize(user,'transfer_out',edit=True)
    if payload.get('holding_id') and not _holding_internal:
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.customer_delivery import confirm_customer_holding
        return confirm_customer_holding(user,payload,commit=commit)
    action,replay=begin_action(user,'customer_delivery_confirm',payload)
    if replay:
        sources={(s['kind'],s['document_id']) for group in payload.get('groups',[]) for s in group.get('coverage',[])}
        _load_sources(user,[{'kind':k,'id':pk} for k,pk in sorted(sources)])
        return dict(action.result)
    prepared=_prepare_delivery(user,payload,lock=True,physical_override=_physical_lines)
    if _physical_lines is not None and prepared['stock']!={int(i):int(q) for i,q in _physical_lines.items()}:
        raise CustomerDeliveryError('Source authorization must match the exact selected Holding physical quantities.')
    from ..transfer_out.verification import customer_claim
    customer_claim(user, payload.get('verification_key'), prepared)
    context=prepared['context'];transfers=[];shipments=[]
    if prepared['celiac_event']:
        # All physical owners in one confirmed action share a dated event.
        # A rollback discards both the transaction-local group and every shipment.
        from uuid import uuid4
        db.session.execute(select(func.set_config('apex.celiac_action', str(uuid4()), True)))
    if context['bookings'] or context['request']:
        _connect_booking_delivery_documents(user,context,prepared['groups'])
    from SIERRA_HEALTHCARE.app.modules.transfer_out.services import confirm_transfer_out
    from SIERRA_HEALTHCARE.app.modules.operations.booking_services import deliver_booking_with_transfer_out
    if context['bookings']:
        # All physical owners share one final transaction. Lock every selected
        # inventory root in canonical order before the first owner writes a TO;
        # otherwise opposite owner order could deadlock on the serial counter.
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation,OperationsBatchAllocationLine
        bids=[b.id for b in context['bookings']]
        allocation_ids=list(db.session.scalars(select(OperationsBatchAllocation.id).where(OperationsBatchAllocation.operations_booking_id.in_(bids),OperationsBatchAllocation.status=='ACTIVE').order_by(OperationsBatchAllocation.id).with_for_update()))
        if allocation_ids:list(db.session.scalars(select(OperationsBatchAllocationLine.id).where(OperationsBatchAllocationLine.allocation_id.in_(allocation_ids)).order_by(OperationsBatchAllocationLine.id).with_for_update()))
        from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
        lock_inventory_receipts(sorted({int(row['stock']['inventory_id']) for group in prepared['groups'] for row in group['physical']}))
        for group in prepared['groups']:
            stock={r['allocation_id']:r['qty'] for r in group['physical']}
            capability=ValidatedCustomerDelivery(user.id,[group],stock,context)
            _,transfer=deliver_booking_with_transfer_out(booking_id=group['booking_id'],actor_id=user.id,
                destination_type=prepared['destination_type'],destination_name=prepared['destination_name'],
                external_reference=_delivery_context_metadata(context)['delivery_source_reference'],transfer_date=prepared['delivery_date'],remarks=prepared['remarks'],
                lines=[{'allocation_id':i,'quantity':q} for i,q in stock.items()],_customer_delivery=capability)
            transfers.append(transfer);shipments.extend(_record_delivery(user,transfer,[group],context))
            from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.booked import consume_staged_transfer
            consume_staged_transfer(user,transfer,booking_ids=[group['booking_id']])
    else:
        request=context['request']
        if request and request.is_private:
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.offer_services import _lock_offer_graph
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.private_delivery import private_stock_context
            _lock_offer_graph(request.offer.id);private_stock_context(request,transfer_date=prepared['delivery_date'],lock=True,error_type=CustomerDeliveryError)
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.private_issuance import consume_private_delivery
            consume_private_delivery(request,prepared['groups'],error_type=CustomerDeliveryError)
        capability=ValidatedCustomerDelivery(user.id,prepared['groups'],prepared['stock'],context)
        transfer=confirm_transfer_out(actor_id=user.id,destination_type=prepared['destination_type'],destination_name=prepared['destination_name'],
            external_reference=request.request_ref if request else None,transfer_date=prepared['delivery_date'],remarks=prepared['remarks'],
            lines=[{'allocation_id':i,'quantity':q} for i,q in sorted(prepared['stock'].items())],replacement_mode=False,commit=False,
            source_type='Customer Delivery',source_record_id=None,_customer_delivery=capability,_holding_sources=_holding_sources)
        if request:transfer.delivery_request_id=request.id
        transfers.append(transfer);shipments.extend(_record_delivery(user,transfer,prepared['groups'],context))
        if request and request.is_private:
            from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.booked import consume_staged_transfer
            consume_staged_transfer(user,transfer,offer_line_ids=[g['offer_line_id'] for g in prepared['groups']],
                owner_quantities=[{'offer_line_id':g['offer_line_id'],'allocation_id':p['allocation_id'],'quantity':p['qty']}
                    for g in prepared['groups'] for p in g['physical']])
    if context['request']:
        from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import request_delivery_progress
        request=context['request'];progress=request_delivery_progress(request)
        complete=progress['complete'];request.status='COMPLETED' if complete else 'ACCEPTED';request.updated_at=utcnow()
        if complete:
            for line in request.lines:
                if line.status=='ACCEPTED':line.status='COMPLETED';line.updated_at=request.updated_at
            from SIERRA_HEALTHCARE.app.modules.operations.delivery_actions import _notify
            _notify(request,user=user,action='delivered',message=f'{request.request_ref} has been delivered.')
        add_audit_event(module='delivery_requests',action='delivery_request_delivered' if complete else 'delivery_request_partial_delivery',
            summary=f'{request.request_ref}: {"completed" if complete else "partial"} customer delivery confirmed.',
            entity_type='delivery_request',entity_id=request.id,reference=request.request_ref,actor_id=user.id,
            metadata={'transfer_ids':[t.id for t in transfers],'booking_ids':[b.id for b in context['bookings']], 'progress':progress})
    from ..celiac_notes.fulfillment import by_value
    if by_value(context.get('request')):
        row=context['request']
        cfg=row.celiac_calculation_snapshot
        row.celiac_calculation_snapshot={**cfg,'delivery_groups':[*cfg.get('delivery_groups',[]),
            dict(actor=str(user.id),transfers=[str(t.id) for t in transfers])]}
    result={'ok':True,'transfer_ids':[str(t.id) for t in transfers],'transfers':[{'id':str(t.id),'reference':t.transfer_ref} for t in transfers],
        'shipment_ids':[str(s.id) for s in shipments],'message':'Customer delivery confirmed.'}
    action.result=result;db.session.flush()
    if prepared['celiac_event']:
        db.session.execute(select(func.set_config('apex.celiac_action', '', True)))
    if context['bookings']:
        from ..invoices.asn_links import apply_pending
        apply_pending(user)
    # Only derived recipient action flags can be rebuilt asynchronously.
    db.session.info['refresh_delivery_actions'] = True
    if commit:db.session.commit()
    return result


def delivery_summary(user,payload):
    prepared=_prepare_delivery(user,payload)
    groups=[]
    for group in prepared['groups']:
        groups.append({'method':group['method'],'reason':group['reason'],
            'coverage':[{**_public_line(c['source']),'qty':str(c['qty'])} for c in group['coverage']],
            'stock':[{**_public_stock(p['stock']),'qty':str(p['qty'])} for p in group['physical']]})
    return {'customer_name':next(iter(prepared['rows'].values()))['customer_name'],'destination':prepared['destination_name'],
        **_delivery_context_metadata(prepared['context']),
        'delivery_date':prepared['delivery_date'].isoformat(),'transfer_date':prepared['delivery_date'].isoformat(),
        'invoice_numbers':list(dict.fromkeys(row['document'].invoice_number for row in prepared['rows'].values() if row['kind']=='INVOICE')),
        'remarks':prepared['remarks'],'groups':groups}


def prepare_reconciliation(user,payload,target='INVOICE',lock=False,purpose=None,extra_line_ids=()):
    """Validate real net DN stock and independent original PO/invoice coverage.

    Returned quantities and already assigned physical rows cannot be reused.
    CONVERSION validates the same proposed PO targets without creating a PO link.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote,DeliveryNoteLine,DeliveryNotePOLink,DeliveryNotePOLinkCoverage,DeliveryNotePOLinkPhysical
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import authorize_notes
    from SIERRA_HEALTHCARE.app.modules.invoices.manual import _line_statement,_options
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.po_links import active_predicate as active_po_link,current_scope as po_scope
    authorize_notes(user,reconcile=True)
    target=str(target).upper();purpose=str(purpose or payload.get('purpose') or 'CONNECT').upper()
    if target not in ('INVOICE','PO','ITEM') or purpose not in ('CONNECT','CONVERSION') or (target=='ITEM' and purpose!='CONVERSION'):raise CustomerDeliveryError('Choose a supported reconciliation action.')
    method=str(payload.get('method') or '').upper()
    if method not in ('ORIGINAL','REPLACEMENT'):raise CustomerDeliveryError('Choose Original or Replacement reconciliation.')
    reason=_text(payload.get('reason'),'Reconciliation reason',4000,method=='REPLACEMENT') or 'Original item reconciliation.'
    if target=='PO' and purpose=='CONNECT' and any(isinstance(row,dict) and row.get('delivery_note_line_id') for row in payload.get('sources',[])):
        from SIERRA_HEALTHCARE.app.modules.delivery_notes.planned_connections import prepare
        return prepare(user,payload,lock=lock,extra_line_ids=extra_line_ids)
    source_input={}
    for row in _rows(payload.get('sources'),'Delivered physical sources'):
        identity=integer(row.get('delivery_physical_id'),'Delivered physical source ID');quantity=integer(row.get('physical_qty'),'Assigned physical quantity')
        if identity in source_input:raise CustomerDeliveryError('A delivered physical source was selected twice.')
        source_input[identity]=quantity
    physical_rows=list(db.session.scalars(select(DeliveryPhysical).where(DeliveryPhysical.id.in_(source_input))))
    if len(physical_rows)!=len(source_input) or any(row.delivery_note_id is None for row in physical_rows):raise CustomerDeliveryError('Select actual confirmed Delivery Note physical lines.')
    note_ids=sorted({row.delivery_note_id for row in physical_rows})
    target_input=[];invoice_ids=set();ops_ids=set();seen=set()
    for raw in _rows(payload.get('targets'),'Original target coverage'):
        key={'INVOICE':'invoice_line_id','PO':'operations_line_id','ITEM':'item_id'}[target]
        identity=integer(raw.get(key),'Target line ID');qty=integer(raw.get('covered_qty'),'Covered original quantity',allow_zero=target=='INVOICE' and method=='REPLACEMENT')
        nid=integer(raw.get('delivery_note_id'),'Target Delivery Note') if raw.get('delivery_note_id') else None
        if nid and nid not in note_ids:raise CustomerDeliveryError('Target coverage must refer to a selected physical source Delivery Note.')
        signature=(identity,nid)
        if signature in seen:raise CustomerDeliveryError('Combine duplicate target coverage rows.')
        seen.add(signature);target_input.append({'id':identity,'qty':qty,'note_id':nid})
    if target=='INVOICE':
        lines=list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.id.in_([r['id'] for r in target_input]))))
        if len(lines)!=len({r['id'] for r in target_input}):raise CustomerDeliveryError('An invoice target line is unavailable.')
        invoice_ids={line.invoice_id for line in lines};ops_ids={line.operations_order_line_id for line in lines}
    elif target=='PO':ops_ids={r['id'] for r in target_input}
    selections=[{'kind':'DELIVERY_NOTE','id':nid} for nid in note_ids]+[{'kind':'INVOICE','id':iid} for iid in sorted(invoice_ids)]
    if lock:
        from .reconciliation import lock_transfer_reconciliation
        lock_transfer_reconciliation(db.session.scalars(select(DeliveryShipment.transfer_out_id).where(DeliveryShipment.id.in_([p.shipment_id for p in physical_rows]))))
    documents,source_lines=_load_sources(user,selections,lock=lock,extra_line_ids=set(ops_ids)|set(extra_line_ids),validate_delivery=False)
    notes={nid:documents[('DELIVERY_NOTE',nid)] for nid in note_ids}
    if lock:
        # Return and reconciliation share document -> physical transfer locks.
        transfer_ids=sorted(set(db.session.scalars(select(DeliveryShipment.transfer_out_id).where(DeliveryShipment.id.in_([p.shipment_id for p in physical_rows])))))
        if transfer_ids:list(db.session.scalars(select(TransferOut.id).where(TransferOut.id.in_(transfer_ids)).order_by(TransferOut.id).with_for_update()))
        physical_rows=list(db.session.scalars(select(DeliveryPhysical).where(DeliveryPhysical.id.in_(source_input)).order_by(DeliveryPhysical.id).with_for_update().execution_options(populate_existing=True)))
    # Source descriptions are historical display values, not reconciliation keys.
    customer_key=_norm(next(iter(notes.values())).customer_name)
    net=physical_quantities_subquery('reconcile_physical_net')
    physical_data={int(row['physical_id']):dict(row) for row in db.session.execute(select(net).where(net.c.physical_id.in_(source_input))).mappings()}
    invoice_used={int(i):int(q) for i,q in db.session.execute(select(DeliveryReconciliationPhysical.delivery_physical_id,func.sum(DeliveryReconciliationPhysical.physical_qty))
        .where(DeliveryReconciliationPhysical.delivery_physical_id.in_(source_input),DeliveryReconciliationPhysical.reconciliation_id.in_(select(DeliveryReconciliation.id).where(DeliveryReconciliation.revoked_correction_id.is_(None)))).group_by(DeliveryReconciliationPhysical.delivery_physical_id))}
    from .queries import note_po_physical_used_by_ids
    po_used=note_po_physical_used_by_ids(source_input,include_excluded=bool(po_scope().physical_credits)) if target=='PO' and purpose!='CONVERSION' else {}
    from .reconciliation import _physical_rows
    common_sources=_physical_rows(source_input)
    sources=[];actual_items=defaultdict(int);physical_per_note_item=defaultdict(int)
    for physical in sorted(physical_rows,key=lambda r:r.id):
        row=physical_data.get(physical.id);qty=source_input[physical.id]
        if row is None:raise CustomerDeliveryError('A selected physical source is not confirmed.')
        used=po_used.get(physical.id,0) if target=='PO' and purpose!='CONVERSION' else invoice_used.get(physical.id,0)
        if target=='PO' and purpose!='CONVERSION':used=max(0,used-int(po_scope().physical_credits.get(physical.id,0)))
        remaining=max(0,int(row['net_qty'])-used)
        if qty>remaining:raise CustomerDeliveryError('A Delivery Note physical quantity was already assigned or returned. Refresh its current net availability.')
        note=notes[physical.delivery_note_id]
        transfer_line=physical.transfer_line
        source={'physical':physical,'physical_id':physical.id,'note_id':note.id,'qty':qty,'available_qty':remaining,
            'item_id':int(row['item_id']),'transfer_out_id':int(row['transfer_out_id']),'net_qty':int(row['net_qty']),
            'item_name':transfer_line.item.item_name,'item_code':transfer_line.item.item_code,'batch':transfer_line.batch,
            'note_ref':note.note_ref,'transfer_ref':physical.shipment.transfer.transfer_ref}
        owner_item=common_sources[physical.id].get('_owner_item_id',source['item_id'])
        sources.append(source);actual_items[owner_item]+=qty;physical_per_note_item[(note.id,owner_item)]+=qty
    targets=[];required_items=defaultdict(int);target_totals=defaultdict(int);note_credits={};booking_header_id=None;reuse_plan=None
    if target=='INVOICE':
        loaded={row['line_id']:row for row in source_lines.values() if row['kind']=='INVOICE'}
        for raw in target_input:
            source=loaded.get(raw['id'])
            if source is None:raise CustomerDeliveryError('The selected invoice target is unavailable.')
            target_totals[source['line_id']]+=raw['qty']
            if target_totals[source['line_id']]>source['outstanding_qty']:raise CustomerDeliveryError('Invoice coverage exceeds its current outstanding original quantity.')
            targets.append({'line':source['line'],'invoice_line_id':source['line_id'],'operations_line_id':source['operations_line_id'],
                'item_id':source['item_id'],'qty':raw['qty'],'note_id':raw['note_id'],'item_name':source['line'].item.item_name,
                'item_code':source['line'].item.item_code,'line_ref':source['line'].line_ref,'document_ref':source['document'].invoice_number,
                'version':int(source['document'].workflow_version),'outstanding_qty':source['outstanding_qty']})
            required_items[source['item_id']]+=raw['qty']
    elif target=='PO':
        po_lines={line.id:line for line in db.session.scalars(_line_statement(user).where(OperationsOrderLine.id.in_(ops_ids)).options(*_options()))}
        if len(po_lines)!=len(ops_ids):raise CustomerDeliveryError('Select eligible original PO lines in your authorized scope.')
        tracking=tracking_quantity_snapshots_by_line_ids(ops_ids)
        all_commitments=unbilled_note_commitments_by_line_ids(ops_ids)
        excluding=unbilled_note_commitments_by_line_ids(ops_ids,exclude_note_ids=note_ids)
        from .queries import note_po_link_overlap_credit
        represented=note_po_link_overlap_credit(note_ids,ops_ids)
        # Conversion uses financial Invoiceable Qty; bookings and holds stay intact.
        booking_credits={}
        for raw in target_input:
            line=po_lines[raw['id']]
            target_totals[line.id]+=raw['qty'];required_items[line.item_id]+=raw['qty']
            targets.append({'line':line,'operations_line_id':line.id,'item_id':line.item_id,'qty':raw['qty'],'note_id':raw['note_id'],
                'item_name':line.item.item_name,'item_code':line.item.item_code,'line_ref':line.line_number,
                'document_ref':line.order.external_po_number,'outstanding_qty':max(0,int(tracking[line.id].quantity)-int(tracking[line.id].invoiced_qty)) if purpose=='CONVERSION' else max(0,int(tracking[line.id].remaining_qty)-int(all_commitments.get(line.id,0))+int(represented.get(line.id,0))),
                'version':str(line.updated_at)})
    else:
        from SIERRA_HEALTHCARE.app.modules.invoices.manual import _item_statement
        items={item.id:item for item in db.session.scalars(_item_statement(user).where(Item.id.in_([r['id'] for r in target_input])))}
        if len(items)!=len({r['id'] for r in target_input}):raise CustomerDeliveryError('Select eligible actual Item Master records.')
        for raw in target_input:
            item=items[raw['id']]
            targets.append({'line':item,'operations_line_id':None,'item_id':item.id,'qty':raw['qty'],'note_id':raw['note_id'],
                'item_name':item.item_name,'item_code':item.item_code,'line_ref':item.item_code,'document_ref':'Direct Customers',
                'outstanding_qty':raw['qty'],'version':0})
            required_items[item.id]+=raw['qty']
    if target=='PO' and purpose=='CONNECT' and len(note_ids)==1 and not po_scope().excluded_ids:
        # An existing planned PO promise can acquire its real confirmed sources.
        # Reuse its original connection/coverage IDs rather than promising the
        # same financial quantity again when Warehouse later delivers the note.
        candidates=list(db.session.scalars(select(DeliveryNotePOLink).where(
            DeliveryNotePOLink.delivery_note_id==note_ids[0],DeliveryNotePOLink.planned.is_(True),
            DeliveryNotePOLink.method==method,active_po_link()).order_by(DeliveryNotePOLink.id)))
        for link in candidates:
            coverage_rows=list(db.session.scalars(select(DeliveryNotePOLinkCoverage).where(DeliveryNotePOLinkCoverage.link_id==link.id)))
            caps={row.operations_order_line_id:int(row.covered_qty) for row in coverage_rows}
            if not all(quantity<=caps.get(identity,0) for identity,quantity in target_totals.items()):continue
            if method=='ORIGINAL':
                used_item=defaultdict(int)
                from ..delivery_notes.models import DeliveryNoteLine as SourceNoteLine
                owner_item=func.coalesce(SourceNoteLine.item_id,TransferOutLine.item_id)
                for item_id,quantity in db.session.execute(select(owner_item,func.sum(DeliveryNotePOLinkPhysical.physical_qty)).select_from(DeliveryNotePOLinkPhysical)
                    .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryNotePOLinkPhysical.delivery_physical_id)
                    .join(TransferOutLine,TransferOutLine.id==DeliveryPhysical.transfer_out_line_id)
                    .outerjoin(DeliveryCoverage,DeliveryCoverage.id==DeliveryPhysical.original_coverage_id)
                    .outerjoin(SourceNoteLine,SourceNoteLine.id==DeliveryCoverage.delivery_note_line_id)
                    .where(DeliveryNotePOLinkPhysical.link_id==link.id).group_by(owner_item)):
                    used_item[int(item_id)]+=int(quantity)
                item_caps=defaultdict(int)
                for row in coverage_rows:
                    line=db.session.get(OperationsOrderLine,row.operations_order_line_id);item_caps[line.item_id]+=int(row.covered_qty)
                if any(quantity+used_item[item]>item_caps[item] for item,quantity in actual_items.items()):continue
            reuse_plan=link;break
    total_original=sum(row['qty'] for row in targets)
    continuation_id=None
    if not total_original:
        if target!='INVOICE' or method!='REPLACEMENT' or not payload.get('arrangement_id'):
            raise CustomerDeliveryError('Zero new invoice coverage requires an existing authorized Replacement arrangement.')
        continuation_id=integer(payload['arrangement_id'],'Replacement arrangement')
        arrangement=db.session.get(DeliveryArrangement,continuation_id)
        if arrangement is None or arrangement.method!='REPLACEMENT':
            raise CustomerDeliveryError('Select the existing authorized Replacement arrangement.')
        if any(source['physical'].shipment.arrangement_id!=continuation_id for source in sources):
            raise CustomerDeliveryError('Every additional physical quantity must belong to this exact existing Replacement arrangement.')
        prior=set(db.session.scalars(select(DeliveryReconciliationCoverage.invoice_line_id)
            .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.reconciliation_id==DeliveryReconciliationCoverage.reconciliation_id)
            .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id)
            .join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)
            .where(DeliveryShipment.arrangement_id==continuation_id,DeliveryReconciliationCoverage.covered_qty>0,DeliveryReconciliationCoverage.reconciliation_id.in_(select(DeliveryReconciliation.id).where(DeliveryReconciliation.revoked_correction_id.is_(None))))))
        if any(row['invoice_line_id'] not in prior or row['outstanding_qty'] for row in targets):
            raise CustomerDeliveryError('An additional shipment must retain already fully covered invoice lines from the same arrangement.')
    elif any(row['qty']==0 for row in targets):raise CustomerDeliveryError('Use positive coverage for every normal reconciliation target.')
    from .reconciliation import validate_targets,_invoice_target
    if target=='INVOICE':
        common_targets=[{**_invoice_target(user,{'invoice_line_id':row['invoice_line_id']},validate_delivery=False),'covered_qty':row['qty']} for row in targets]
    else:
        common_targets=[{'item_id':row['item_id'],'operations_order_line_id':row['operations_line_id'],'covered_qty':row['qty']} for row in targets]
    validate_targets(method,[{**common_sources[identity],'assigned_qty':str(qty)} for identity,qty in source_input.items()],common_targets,
        enforce_po_authority=target=='INVOICE' or purpose=='CONVERSION')
    # PO obligations belong to exact notes. Replacement quantity is never split
    # using a fabricated physical/original ratio.
    target_ownership=[]
    if target=='PO':
        budgets=dict(physical_per_note_item)
        for row in targets:
            if row['note_id'] is not None:
                owners=[row['note_id']]
            elif len(note_ids)==1:owners=note_ids
            elif method=='ORIGINAL':owners=note_ids
            elif purpose=='CONVERSION':
                # One shared Replacement group may cover several notes. An exact
                # financial target need not be split by a fabricated stock ratio.
                target_ownership.append({**row,'note_id':None});continue
            else:raise CustomerDeliveryError('Specify the Delivery Note for each original PO coverage row in a multiple-note PO connection.')
            remaining=row['qty']
            for nid in owners:
                qty=remaining if method=='REPLACEMENT' else min(remaining,budgets.get((nid,row['item_id']),0))
                if qty:
                    target_ownership.append({**row,'note_id':nid,'qty':qty});remaining-=qty
                    if method=='ORIGINAL':budgets[(nid,row['item_id'])]-=qty
            if remaining:raise CustomerDeliveryError('The selected note does not have enough exact original physical quantity for its target.')
        if purpose!='CONVERSION' and set(r['note_id'] for r in target_ownership)!=set(note_ids):raise CustomerDeliveryError('Each selected physical Delivery Note requires its own explicit PO coverage.')
        # Attribute a conversion credit to its exact DN and PO obligation only.
        # Physical replacement pool size never determines original coverage.
        if purpose=='CONVERSION':
            budgets={}
            for nid in note_ids:
                others=unbilled_note_commitments_by_line_ids(ops_ids,exclude_note_ids=(nid,))
                for identity in ops_ids:budgets[(nid,identity)]=max(0,all_commitments.get(identity,0)-others.get(identity,0))
            for row in target_ownership:
                remaining=row['qty']
                for nid in ([row['note_id']] if row['note_id'] else note_ids):
                    key=(nid,row['operations_line_id']);credit=min(remaining,budgets.get(key,0))
                    if credit:note_credits[key[1]]=note_credits.get(key[1],0)+credit;budgets[key]-=credit;remaining-=credit
        for identity,quantity in target_totals.items():
            capacity=(int(tracking[identity].quantity)-int(tracking[identity].invoiced_qty)) if purpose=='CONVERSION' else int(tracking[identity].remaining_qty)-int(all_commitments.get(identity,0))+int(represented.get(identity,0))
            if purpose!='CONVERSION':capacity=max(capacity,po_scope().target_credits.get(identity,0))
            if reuse_plan is None and quantity>capacity:raise CustomerDeliveryError('Target original PO coverage exceeds its current free quantity after existing commitments.')
    if target=='ITEM':target_ownership=[{**row,'note_id':row['note_id']} for row in targets]
    review={'target':target,'reuses_planned_link_id':str(reuse_plan.id) if reuse_plan else None,'purpose':purpose,'method':method,'reason':reason,'arrangement_id':str(continuation_id) if continuation_id else None,'arrangement_ref':arrangement.arrangement_ref if continuation_id else None,'additional_replacement':bool(continuation_id),'customer_name':next(iter(notes.values())).customer_name,
        'sources':[{'delivery_physical_id':str(row['physical_id']),'delivery_note_id':str(row['note_id']),'note_ref':row['note_ref'],
            'transfer_id':str(row['transfer_out_id']),'transfer_ref':row['transfer_ref'],'item_id':str(row['item_id']),
            'item_name':row['item_name'],'item_code':row['item_code'],'batch':row['batch'],'physical_qty':str(row['qty']),
            'net_qty':str(row['net_qty']),'available_qty':str(row['available_qty']),'note_version':int(notes[row['note_id']].version)} for row in sources],
        'targets':[{'invoice_line_id':str(row['invoice_line_id']) if row.get('invoice_line_id') else None,'operations_line_id':str(row['operations_line_id']) if row['operations_line_id'] else None,
            'delivery_note_id':str(row['note_id']) if row['note_id'] else None,'item_id':str(row['item_id']),
            'item_name':row['item_name'],'item_code':row['item_code'],'line_ref':row['line_ref'],'document_ref':row['document_ref'],
            'covered_qty':str(row['qty']),'outstanding_qty':str(row['outstanding_qty']),'version':row['version']} for row in (target_ownership if target=='PO' else targets)],
        'physical_qty':str(sum(source_input.values())),'covered_qty':str(sum(row['qty'] for row in targets)),
        'note_credits':{str(k):str(v) for k,v in note_credits.items()},'booking_header_id':str(booking_header_id) if booking_header_id else None}
    return {'sources':sources,'targets':targets,'target_ownership':target_ownership,'notes':notes,'method':method,'reason':reason,
        'target':target,'purpose':purpose,'planned':False,'reuse_plan':reuse_plan,'customer_key':customer_key,'review':review,'note_credits':note_credits,'booking_header_id':booking_header_id}


def reconciliation_preview(user,payload,target='INVOICE',purpose=None):
    from SIERRA_HEALTHCARE.app.modules.invoices.manual import review_token
    prepared=prepare_reconciliation(user,payload,target=target,purpose=purpose)
    return {'review':prepared['review'],'review_token':review_token(user,'customer-delivery-reconcile:'+str(target).upper(),prepared['review']),
        'note_credits':prepared['note_credits'],'booking_header_id':str(prepared['booking_header_id']) if prepared['booking_header_id'] else None}


def _record_financial_commitment_releases(reconciliation,prepared):
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine,DeliveryNotePOLink,DeliveryNotePOLinkCoverage
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.po_links import active_predicate as active_po_link
    note_ids=set(prepared['notes']);used_note=defaultdict(int);used_link=defaultdict(int)
    # A live invoice may have been amended; reuse only its exact effective
    # commitment release budget, never released physical quantities.
    from .queries import reconciliation_commitments_subquery
    operations_ids={r['operations_line_id'] for r in prepared['targets'] if r['operations_line_id'] is not None}
    if not operations_ids:return
    current=reconciliation_commitments_subquery('record_financial_commitment_used',line_ids=operations_ids)
    for nid,cid,qty in db.session.execute(select(current.c.delivery_note_line_id,current.c.po_link_coverage_id,func.sum(current.c.qty))
            .where(or_(current.c.delivery_note_line_id.in_(select(DeliveryNoteLine.id).where(DeliveryNoteLine.delivery_note_id.in_(note_ids))),
                current.c.po_link_coverage_id.in_(select(DeliveryNotePOLinkCoverage.id).join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkCoverage.link_id).where(DeliveryNotePOLink.delivery_note_id.in_(note_ids)))))
            .group_by(current.c.delivery_note_line_id,current.c.po_link_coverage_id)):
        if nid:used_note[int(nid)]+=int(qty)
        if cid:used_link[int(cid)]+=int(qty)
    obligations=defaultdict(list)
    for line in db.session.scalars(select(DeliveryNoteLine).where(DeliveryNoteLine.delivery_note_id.in_(note_ids),DeliveryNoteLine.operations_order_line_id.is_not(None)).order_by(DeliveryNoteLine.id)):
        obligations[line.operations_order_line_id].append(['NOTE',line.id,max(0,int(line.effective_qty)-used_note[line.id]),line.delivery_note_id])
    for row in db.session.execute(select(DeliveryNotePOLinkCoverage,DeliveryNotePOLink.delivery_note_id).join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkCoverage.link_id)
            .where(DeliveryNotePOLink.delivery_note_id.in_(note_ids),active_po_link()).order_by(DeliveryNotePOLinkCoverage.id)):
        line,nid=row;obligations[line.operations_order_line_id].append(['LINK',line.id,max(0,int(line.covered_qty)-used_link[line.id]),nid])
    for target in prepared['targets']:
        remaining=target['qty']
        for obligation in obligations[target['operations_line_id']]:
            if target['note_id'] and obligation[3]!=target['note_id']:continue
            qty=min(remaining,obligation[2])
            if qty:
                db.session.add(DeliveryReconciliationCommitment(commitment_ref=next_serial_reference('DRC'),reconciliation_id=reconciliation.id,
                    invoice_line_id=target['invoice_line_id'],delivery_note_line_id=obligation[1] if obligation[0]=='NOTE' else None,
                    po_link_coverage_id=obligation[1] if obligation[0]=='LINK' else None,quantity=qty))
                remaining-=qty;obligation[2]-=qty



def save_po_links(user,prepared,*,created_correction_id=None):
    """Persist validated PO relationships; callers own transaction and audit."""
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNotePOLink,DeliveryNotePOLinkCoverage,DeliveryNotePOLinkPhysical
    links=[]
    for nid,note in prepared['notes'].items():
        owned=[r for r in prepared['target_ownership'] if r['note_id']==nid]
        po_ids={r['line'].operations_order_id for r in owned}
        if len(po_ids)!=1:raise CustomerDeliveryError('Each Delivery Note PO connection must have one exact Sales PO.')
        link=prepared.get('reuse_plan')
        if link is None:
            link=DeliveryNotePOLink(link_ref=next_serial_reference('DNP'),delivery_note_id=nid,operations_order_id=next(iter(po_ids)),
                method=prepared['method'],planned=bool(prepared.get('planned')),remarks=prepared['reason'],actor_id=user.id,created_correction_id=created_correction_id)
            db.session.add(link);db.session.flush();totals=defaultdict(int)
            for row in owned:totals[row['operations_line_id']]+=row['qty']
            for line_id,qty in totals.items():db.session.add(DeliveryNotePOLinkCoverage(line_ref=next_serial_reference('DNC'),link_id=link.id,operations_order_line_id=line_id,covered_qty=qty))
        for source in prepared['sources']:
            if source['note_id']==nid:
                existing=db.session.scalar(select(DeliveryNotePOLinkPhysical).where(DeliveryNotePOLinkPhysical.link_id==link.id,
                    DeliveryNotePOLinkPhysical.delivery_physical_id==source['physical_id'])) if source.get('physical_id') else None
                if existing:
                    existing.physical_qty+=source['qty']
                else:
                    db.session.add(DeliveryNotePOLinkPhysical(line_ref=next_serial_reference('DNPF'),link_id=link.id,
                        delivery_physical_id=source.get('physical_id'),physical_qty=source['qty'] if source.get('physical_id') else None,
                        delivery_note_line_id=source.get('delivery_note_line_id'),planned_qty=source['qty'] if not source.get('physical_id') else None))
        links.append(link)
    return links

def reconcile_delivery_notes(user,payload,target='INVOICE',purpose=None):
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNotePOLink,DeliveryNotePOLinkCoverage,DeliveryNotePOLinkPhysical
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import authorize_notes
    from SIERRA_HEALTHCARE.app.modules.invoices.manual import validate_review_token
    authorize_notes(user,reconcile=True)
    target=str(target).upper();action,replay=begin_action(user,'delivery_note_reconcile_'+target.lower(),payload)
    if replay:
        for identity in action.result.get('note_ids',[]):
            from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import load_note
            load_note(user,identity)
        return dict(action.result)
    prepared=prepare_reconciliation(user,payload,target=target,lock=True,purpose=purpose)
    validate_review_token(user,'customer-delivery-reconcile:'+target,prepared['review'],payload.get('review_token'))
    if target=='PO' and prepared['purpose']=='CONVERSION':raise CustomerDeliveryError('Conversion review must create an invoice and reconcile its actual lines atomically.')
    if target=='PO':
        links=save_po_links(user,prepared)
        result={'ok':True,'target':'PO','link_ids':[str(r.id) for r in links],'references':[r.link_ref for r in links],
            'note_ids':[str(i) for i in prepared['notes']],'planned':bool(prepared.get('planned')),
            'message':'Planned Delivery Note PO relationship recorded.' if prepared.get('planned') else 'Delivery Note PO connection confirmed.'}
    else:
        from ..celiac_notes.source import require_independent
        require_independent(row['line'].invoice_id for row in prepared['targets'])
        recon=DeliveryReconciliation(reconciliation_ref=next_serial_reference('DNR'),method=prepared['method'],reason=prepared['reason'],created_by=user.id)
        db.session.add(recon);db.session.flush();totals=defaultdict(int);invoice_ids=set()
        for source in prepared['sources']:db.session.add(DeliveryReconciliationPhysical(physical_ref=next_serial_reference('DRP'),
            reconciliation_id=recon.id,delivery_physical_id=source['physical_id'],physical_qty=source['qty']))
        for row in prepared['targets']:totals[row['invoice_line_id']]+=row['qty'];invoice_ids.add(row['line'].invoice_id)
        for identity,qty in totals.items():db.session.add(DeliveryReconciliationCoverage(coverage_ref=next_serial_reference('DRI'),reconciliation_id=recon.id,invoice_line_id=identity,covered_qty=qty))
        _record_financial_commitment_releases(recon,prepared)
        for identity in invoice_ids:
            invoice=db.session.get(Invoice,identity);invoice.workflow_version+=1;invoice.updated_at=utcnow();invoice.updated_by_user_id=user.id
        result={'ok':True,'target':'INVOICE','reconciliation_id':str(recon.id),'reference':recon.reconciliation_ref,
            'note_ids':[str(i) for i in prepared['notes']],'invoice_ids':[str(i) for i in sorted(invoice_ids)],'message':'Delivery Note invoice connection confirmed.'}
    _touch_notes(user,prepared['notes'],'PO_CONNECTED' if target=='PO' else 'INVOICE_CONNECTED',after={**result,'review':prepared['review']},reason=prepared['reason'])
    action.result=result;db.session.flush()
    return result


def lock_transfer_sources(transfer_id,actor_id):
    """Lock source documents before the stock-return/lifecycle transfer lock."""
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine
    transfer_id=int(transfer_id);user=db.session.get(User,int(actor_id)) if actor_id else None
    from .reconciliation import lock_transfer_reconciliation
    lock_transfer_reconciliation([transfer_id])
    arrangement_ids=list(db.session.scalars(select(DeliveryShipment.arrangement_id).where(DeliveryShipment.transfer_out_id==transfer_id)))
    direct=list(db.session.execute(select(DeliveryCoverage.invoice_line_id,DeliveryCoverage.delivery_note_line_id)
        .join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id).where(DeliveryShipment.arrangement_id.in_(arrangement_ids),DeliveryCoverage.revoked_correction_id.is_(None))))
    invoice_line_ids={int(row.invoice_line_id) for row in direct if row.invoice_line_id}
    note_line_ids={int(row.delivery_note_line_id) for row in direct if row.delivery_note_line_id}
    note_ids=set(db.session.scalars(select(DeliveryPhysical.delivery_note_id).join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)
        .where(DeliveryShipment.transfer_out_id==transfer_id,DeliveryPhysical.delivery_note_id.is_not(None))))
    note_ids.update(db.session.scalars(select(DeliveryNoteLine.delivery_note_id).where(DeliveryNoteLine.id.in_(note_line_ids))))
    invoice_line_ids.update(db.session.scalars(select(DeliveryReconciliationCoverage.invoice_line_id)
        .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.reconciliation_id==DeliveryReconciliationCoverage.reconciliation_id)
        .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id).join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)
        .where(DeliveryShipment.transfer_out_id==transfer_id,DeliveryReconciliationCoverage.reconciliation_id.in_(select(DeliveryReconciliation.id).where(DeliveryReconciliation.revoked_correction_id.is_(None))))))
    invoice_ids=set(db.session.scalars(select(InvoiceLine.invoice_id).where(InvoiceLine.id.in_(invoice_line_ids))))
    transfer=db.session.get(TransferOut,transfer_id)
    if transfer and transfer.source_type=='Invoice' and transfer.source_record_id and not arrangement_ids:invoice_ids.add(int(transfer.source_record_id))
    selections=[{'kind':'INVOICE','id':i} for i in sorted(invoice_ids)]+[{'kind':'DELIVERY_NOTE','id':i} for i in sorted(note_ids)]
    if selections:
        from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import load_note
        ops=list(db.session.scalars(select(InvoiceLine.operations_order_line_id).where(InvoiceLine.invoice_id.in_(invoice_ids))))
        ops+=list(db.session.scalars(select(DeliveryNoteLine.operations_order_line_id).where(DeliveryNoteLine.delivery_note_id.in_(note_ids),DeliveryNoteLine.operations_order_line_id.is_not(None))))
        _lock_po_lines(ops)
        for identity in sorted(invoice_ids):_load_invoice(user,identity,lock=True,active=False)
        for identity in sorted(note_ids):load_note(user,identity,lock=True)
    return {'note_ids':sorted(note_ids),'invoice_ids':sorted(invoice_ids)}


def record_transfer_return(user,transfer,return_txn,source_context):
    if not source_context:return
    _touch_notes(user,source_context['note_ids'],'PHYSICAL_RETURN',after={'transfer_id':str(transfer.id),
        'transfer_ref':transfer.transfer_ref,'return_id':str(return_txn.id),'return_ref':return_txn.return_ref},reason=return_txn.reason)
    for identity in source_context['invoice_ids']:
        invoice=db.session.get(Invoice,identity);invoice.workflow_version+=1;invoice.updated_at=utcnow();invoice.updated_by_user_id=user.id


def adjust_replacement_return_coverage(user,payload):
    """An authorized explicit correction; replacement physical units have no ratio."""
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine
    authorize(user,'customer_delivery',edit=True);authorize(user,'delivery_notes_reconcile',edit=True);authorize(user,'transfer_return',edit=True)
    reason=_text(payload.get('reason'),'Coverage correction reason',4000,True)
    return_id=integer(payload.get('transfer_return_id'),'Transfer Return ID')
    action,replay=begin_action(user,'replacement_return_coverage',payload)
    if replay:return dict(action.result)
    returned=db.session.get(TransferOutReturn,return_id)
    if returned is None or returned.status!='Confirmed':raise CustomerDeliveryError('Select an actual confirmed Transfer Return.')
    context=lock_transfer_sources(returned.transfer_out_id,user.id)
    adjustments=_rows(payload.get('adjustments'),'Coverage corrections')
    prepared=[];seen=set();extra_selections={}
    for raw in adjustments:
        direct=raw.get('coverage_id');reconciled=raw.get('reconciliation_coverage_id')
        if bool(direct)==bool(reconciled):raise CustomerDeliveryError('Select one exact coverage row for each correction.')
        identity=integer(direct or reconciled,'Coverage ID');kind='DIRECT' if direct else 'RECONCILED';qty=integer(raw.get('released_qty'),'Released original quantity')
        if (kind,identity) in seen:raise CustomerDeliveryError('A coverage row was selected twice.')
        seen.add((kind,identity))
        if direct:
            row=db.session.get(DeliveryCoverage,identity)
            if row is None or row.revoked_correction_id is not None:raise CustomerDeliveryError('The source coverage is no longer active; review its current corrected connection.')
            shipment=row.shipment
            if shipment.arrangement.method!='REPLACEMENT':raise CustomerDeliveryError('Original returns already reduce coverage by their exact physical quantity.')
            matching=db.session.scalar(select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id==returned.transfer_out_id,DeliveryShipment.arrangement_id==shipment.arrangement_id))
            if matching is None:raise CustomerDeliveryError('The physical return does not belong to this Replacement arrangement.')
            if row.invoice_line_id:
                line=db.session.get(InvoiceLine,row.invoice_line_id);extra_selections[('INVOICE',line.invoice_id)]={'kind':'INVOICE','id':line.invoice_id}
            else:
                line=db.session.get(DeliveryNoteLine,row.delivery_note_line_id);extra_selections[('DELIVERY_NOTE',line.delivery_note_id)]={'kind':'DELIVERY_NOTE','id':line.delivery_note_id}
        else:
            row=db.session.get(DeliveryReconciliationCoverage,identity)
            if row is None:raise CustomerDeliveryError('Reconciled coverage not found.')
            reconciliation=db.session.get(DeliveryReconciliation,row.reconciliation_id)
            if reconciliation.revoked_correction_id is not None:raise CustomerDeliveryError('The reconciled coverage is no longer active; review its current corrected connection.')
            if reconciliation.method!='REPLACEMENT':raise CustomerDeliveryError('Original returns already reduce exact original coverage.')
            matching=db.session.scalar(select(DeliveryPhysical.id).join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)
                .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.delivery_physical_id==DeliveryPhysical.id)
                .where(DeliveryShipment.transfer_out_id==returned.transfer_out_id,DeliveryReconciliationPhysical.reconciliation_id==row.reconciliation_id).limit(1))
            if matching is None:raise CustomerDeliveryError('The returned physical stock is not part of this invoice reconciliation.')
            line=db.session.get(InvoiceLine,row.invoice_line_id);extra_selections[('INVOICE',line.invoice_id)]={'kind':'INVOICE','id':line.invoice_id}
        prepared.append((kind,row,qty))
    if extra_selections:_load_sources(user,list(extra_selections.values()),lock=True)
    db.session.execute(select(TransferOut.id).where(TransferOut.id==returned.transfer_out_id).with_for_update())
    results=[]
    for kind,row,qty in prepared:
        predicate=DeliveryCoverageAdjustment.coverage_id==row.id if kind=='DIRECT' else DeliveryCoverageAdjustment.reconciliation_coverage_id==row.id
        used=int(db.session.scalar(select(func.coalesce(func.sum(DeliveryCoverageAdjustment.released_qty),0)).where(predicate)) or 0)
        if qty>int(row.covered_qty)-used:raise CustomerDeliveryError('The original coverage correction exceeds the remaining declared coverage.')
        adjustment=DeliveryCoverageAdjustment(adjustment_ref=next_serial_reference('DCA'),coverage_id=row.id if kind=='DIRECT' else None,
            reconciliation_coverage_id=row.id if kind!='DIRECT' else None,transfer_return_id=return_id,released_qty=qty,reason=reason,actor_id=user.id)
        db.session.add(adjustment);db.session.flush();results.append({'id':str(adjustment.id),'reference':adjustment.adjustment_ref,'released_qty':str(qty)})
    _touch_notes(user,context['note_ids'],'RETURN_COVERAGE_CORRECTED',after={'return_id':str(return_id),'adjustments':results},reason=reason)
    for kind,identity in extra_selections:
        if kind=='INVOICE':
            invoice=db.session.get(Invoice,identity);invoice.workflow_version+=1;invoice.updated_at=utcnow();invoice.updated_by_user_id=user.id
    add_audit_event(module='customer_delivery',action='replacement_return_coverage_corrected',summary=f'{returned.return_ref}: explicit original coverage corrected.',
        entity_type='transfer_out_return',entity_id=returned.id,reference=returned.return_ref,actor_id=user.id,
        metadata={'reason':reason,'adjustments':results})
    result={'ok':True,'adjustments':results,'return_id':str(returned.id),'message':'Replacement original coverage corrected.'}
    action.result=result;db.session.flush();return result
