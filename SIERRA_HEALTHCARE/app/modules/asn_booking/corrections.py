"""Correct one reviewed ASN by immutable header ID, inside the booking transaction."""
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError

from ...core.audit import add_audit_event
from ...core.timezone import utcnow
from ...extensions import db
from ..operations import booking_services as canonical
from ..operations.models import (OperationsBooking as Booking, OperationsBookingHeader as Header,
                                 OperationsBatchAllocation as Allocation, OperationsBatchAllocationLine as Part)
from ..guarantee_letters.models import GuaranteeLetterASN as Link, GuaranteeLetterASNAllocation as Split
from ..delivery_requests.models import (DeliveryRequest, current_cycle_offer, DELIVERY_REQUEST_ACCEPTED,
    DELIVERY_REQUEST_REVISION, OFFER_STATUS_CHANGES_REQUESTED, OFFER_STATUS_ACCEPTED)
from . import editor, services
from .access import require_action
from .models import ASNBooking
from .lifecycle import locked_bookings

DUPLICATE = 'This ASN number already exists. Enter a different number.'


def _review(user, identity, data, action):
    require_action(user,action)
    a=services.get_header(user,identity,manage=True,lock=True)
    locked=locked_bookings(a.id)
    if not locked or a.asn_number!=data.get('current'):
        raise ValueError('This ASN changed. Reopen Full Details and review the current booking.')
    ids=[b.id for b in locked]
    alloc=select(Allocation.id).where(Allocation.operations_booking_id.in_(ids))
    list(db.session.scalars(alloc.order_by(Allocation.id).with_for_update()))
    list(db.session.scalars(select(Part.id).where(Part.allocation_id.in_(alloc)).order_by(Part.id).with_for_update()))
    rows=services.visible_bookings(user,a.id,fresh=True)
    if {b.id for b in rows}!=set(ids):raise PermissionError('Access to every ASN line is required.')
    editor.assert_snapshot(a,rows,data)
    return a,rows


def _audit(user,a,kind,metadata):
    add_audit_event(module='asn_booking',action=kind,summary=(
        'Deleted mistaken ASN '+a.asn_number if kind=='asn_deleted' else
        'ASN number changed from '+metadata['old']+' to '+a.asn_number),
        entity_type='asn_booking',entity_id=a.id,reference=a.asn_number[:64],actor_id=user.id,
        metadata={'original_id':str(a.id),'time':utcnow().isoformat(),**metadata})


def _invoice_references(asn_id, lines, old, value, actor_id):
    """Resolve identities first. Archived line workflows and issued documents stay immutable."""
    import re
    from ..invoices.models import Invoice, InvoiceWorkflow, InvoiceLine, InvoiceLineWorkflow
    from ..customer_delivery.models import BookingInvoiceAllocation as Applied
    ids = select(InvoiceWorkflow.invoice_id).where(InvoiceWorkflow.asn_booking_id == asn_id).union(
        select(InvoiceLine.invoice_id).join(InvoiceLineWorkflow,
            InvoiceLineWorkflow.invoice_line_id == InvoiceLine.id).where(InvoiceLineWorkflow.asn_booking_id == asn_id),
        select(InvoiceLine.invoice_id).join(Applied, Applied.invoice_line_id == InvoiceLine.id)
            .join(Booking, Booking.id == Applied.booking_id)
            .where(Booking.id.in_([b.id for b in lines]), Applied.revoked_correction_id.is_(None),
                   InvoiceLine.operations_order_line_id == Booking.operations_entry_id,
                   InvoiceLine.item_id == Booking.item_id))
    invoices = db.session.scalars(select(Invoice).where(Invoice.id.in_(ids))
        .order_by(Invoice.id).with_for_update().execution_options(populate_existing=True))
    changed = []
    for invoice in invoices:
        current = invoice.asn_number or ''
        parts = re.split(r'(\s+-\s+|\s*[,;|\n]\s*)', current)
        if current.strip().upper() == old.upper():
            result = value
        else:
            matches = [i for i in range(0,len(parts),2) if parts[i].strip().upper() == old.upper()]
            for i in matches:
                parts[i] = value
            result = ''.join(parts)
            if not matches and value not in (s.strip().upper() for s in parts[::2]):
                result = (result + ' - ' if result.strip() else '') + value
        if result != current:
            invoice.asn_number = result
            invoice.workflow_version += 1
            invoice.updated_by_user_id = actor_id
            changed.append(str(invoice.id))
    db.session.flush()
    return changed


def rename(user,identity,data):
    value=services.normalize_number(data.get('number'))
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:'+value,0))))
    a,lines=_review(user,identity,data,'create')
    old=a.asn_number
    if services.normalize_number(old)==value:
        return dict(number=old,snapshot=data['snapshot'],changed=False)
    if db.session.scalar(select(ASNBooking.id).where(ASNBooking.asn_number==value)):
        raise ValueError(DUPLICATE)
    try:
        a.asn_number=value
        a.header.updated_at=utcnow()
        for b in lines:b.updated_at=utcnow()
        db.session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig,'sqlstate',None)=='23505':
            raise ValueError(DUPLICATE) from exc
        raise
    changed=_invoice_references(a.id,lines,old,value,user.id)
    _audit(user,a,'asn_number_corrected',dict(old=old,new=value,invoices=changed))
    return dict(number=value,invoice_ids=changed,snapshot=editor.snapshot(a,lines),changed=True)


def _protected(a,ids):
    # Use real foreign keys. Unrelated text references can be reused over time.
    checks=(
        ('Invoice','SELECT i.invoice_number FROM invoice_workflows w JOIN invoices i ON i.id=w.invoice_id WHERE w.asn_booking_id=:id'),
        ('Invoice','SELECT i.invoice_number FROM invoice_line_workflows w JOIN invoice_lines l ON l.id=w.invoice_line_id JOIN invoices i ON i.id=l.invoice_id WHERE w.asn_booking_id=:id'),
        ('Invoice','SELECT i.invoice_number FROM customer_booking_invoice_allocations x JOIN invoice_lines l ON l.id=x.invoice_line_id JOIN invoices i ON i.id=l.invoice_id WHERE x.booking_id=ANY(:ids)'),
        ('Transfer Out','SELECT t.transfer_ref FROM transfer_outs t JOIN transfer_out_lines x ON x.transfer_out_id=t.id WHERE x.operations_booking_id=ANY(:ids)'),
        ('Transfer Out','SELECT t.transfer_ref FROM transfer_outs t JOIN transfer_out_replacement_original_lines x ON x.transfer_out_id=t.id WHERE x.operations_booking_id=ANY(:ids)'),
        ('Shipment','SELECT shipment_ref FROM customer_delivery_shipments WHERE operations_booking_id=ANY(:ids)'),
        ('Delivery Note','SELECT id FROM delivery_notes WHERE source_booking_header_id=:id'),
        ('Warehouse holding','SELECT h.holding_ref FROM warehouse_stock_holding_lines l JOIN warehouse_stock_holdings h ON h.id=l.holding_id WHERE l.operations_booking_id=ANY(:ids)'),
        ('Warehouse staging','SELECT h.holding_ref FROM warehouse_booking_staging_origins s JOIN warehouse_stock_holdings h ON h.id=s.holding_id WHERE s.booking_header_id=:id'),
        ('Related booking','SELECT booking_ref FROM operations_bookings WHERE fulfillment_owner_booking_id=ANY(:ids) AND NOT (id=ANY(:ids))'))
    for label,sql in checks:
        ref=db.session.scalar(text(sql+' LIMIT 1'),dict(ids=ids,id=a.id))
        if ref is not None:
            raise ValueError(f'{label} {ref} depends on this ASN. Review and correct or reverse that document first. Posted history is protected.')


def _return_request(header,bookings,actor):
    if not header.source_delivery_request_id:return
    row=db.session.scalar(select(DeliveryRequest).where(DeliveryRequest.id==header.source_delivery_request_id)
                          .with_for_update().execution_options(populate_existing=True))
    offer=current_cycle_offer(row)
    if (not offer or offer.status!=OFFER_STATUS_ACCEPTED or row.status!=DELIVERY_REQUEST_ACCEPTED or
        any(b.source_workflow_cycle!=row.workflow_cycle for b in bookings)):
        raise ValueError(f'Review Delivery Request {row.request_ref} and its current response before removing this booking.')
    reason='Mistaken ASN deleted. Review the original request and issue a corrected response.'
    offer.status=OFFER_STATUS_CHANGES_REQUESTED
    offer.version+=1
    offer.rejection_reason=reason
    offer.responded_by_user_id=actor.id
    offer.responded_at=offer.updated_at=row.updated_at=utcnow()
    row.status=DELIVERY_REQUEST_REVISION
    for line in row.lines:
        if line.status!='COMPLETED':
            line.status=DELIVERY_REQUEST_REVISION
            line.updated_at=row.updated_at
    add_audit_event(module='delivery_requests',action='asn_correction_requested',summary=reason,
        entity_type='delivery_request',entity_id=row.id,reference=row.request_ref,actor_id=actor.id,
        metadata={'booking_header_id':str(header.id),'offer_id':str(offer.id)})


def remove(user,identity,data):
    a,rows=_review(user,identity,data,'cancel')
    ids=[b.id for b in rows]
    _protected(a,ids)
    for b in rows:
        if (a.status in ('Delivered','Returned') or b.status not in ('AWAITING_DELIVERY','CANCELLED')
                or b.transfer_out_id or b.delivered_coverage_qty or b.delivered_at
                or any(x.status=='CONSUMED' or x.consumed_transfer_out_id or any(y.issued_qty for y in x.lines)
                       for x in b.batch_allocations)):
            raise ValueError(f'Booking {b.booking_ref} has a delivery, return or stock issue. Use the authorized Transfer Out correction first.')
    links=list(db.session.scalars(select(Link).where(Link.asn_id==a.id).order_by(Link.id).with_for_update()))
    links_ids=[l.id for l in links]
    header=a.header
    _audit(user,a,'asn_deleted',dict(number=a.asn_number,status=a.status,proforma=a.proforma_number,
        source_request=str(header.source_delivery_request_id or ''),letters=[str(l.letter_id) for l in links],
        splits=[dict(line=str(s.letter_line_id),source=str(s.allocation_line_id),quantity=str(s.quantity))
                for l in links for s in l.allocations],
        lines=[dict(id=str(b.id),ref=b.booking_ref,po_line=str(b.operations_entry_id),status=b.status,
            booked=str(b.booked_qty),request_line=str(b.source_delivery_request_line_id or ''),sources=editor.sources(b)) for b in rows]))
    _return_request(header,rows,user)
    for b in sorted(rows,key=lambda b:(b.operations_entry_id,b.id)):
        if b.status=='AWAITING_DELIVERY':
            canonical._cancel_single_booking(booking_id=b.id,reason='Delete mistaken ASN '+a.asn_number,actor_id=user.id)
        elif any(g.status=='ACTIVE' for g in b.batch_allocations):
            canonical.release_active_booking_allocation(booking=b,reason='Delete mistaken ASN '+a.asn_number,actor_id=user.id)
    db.session.flush()
    def drop(model,condition):
        db.session.execute(delete(model).where(condition).execution_options(synchronize_session=False))
    drop(Split,Split.link_id.in_(links_ids))
    drop(Link,Link.id.in_(links_ids))
    db.session.execute(text('UPDATE auto_allocation_draft_lines SET booking_id=NULL WHERE booking_id=ANY(:ids)'),dict(ids=ids))
    groups=Allocation.operations_booking_id.in_(ids)
    db.session.execute(update(Allocation).where(groups).values(replaces_allocation_id=None).execution_options(synchronize_session=False))
    drop(Part,Part.allocation_id.in_(select(Allocation.id).where(groups)))
    drop(Allocation,groups)
    drop(Booking,Booking.id.in_(ids) & Booking.fulfillment_owner_booking_id.is_not(None))
    drop(Booking,Booking.id.in_(ids))
    drop(ASNBooking,ASNBooking.id==identity)
    drop(Header,Header.id==identity)
    return dict(deleted=True,id=str(identity))

