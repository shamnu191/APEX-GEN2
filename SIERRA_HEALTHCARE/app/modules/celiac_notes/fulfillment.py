"""Booking-bound, non-financial source lines for the existing Transfer Out pipeline.

DeliveryCoverage has a mandatory invoice-line OR delivery-note-line FK. Value
assignments cannot be linked to a different invoice item. Materialize just the
physical instruction in the delivery document registry and keep its source
booking, request and invoice contribution identities together.
"""
from ...extensions import db
from ...core.models import User
from ...core.timezone import business_today
from ..delivery_notes.models import DeliveryNote,DeliveryNoteLine
from ..delivery_notes.services import history
from . import ledger


def by_value(row):
    return bool(row and getattr(row,'celiac_note_id',None) and
                (row.celiac_calculation_snapshot or {}).get('mode')=='VALUE')


def validate(row,lock):
    from ..delivery_requests.services import DeliveryRequestValidationError
    try:
        note=ledger.get(row.requested_by,row.celiac_note_id,lock=lock)
        if (note.order_id,note.internal_po,note.hospital_id,note.area_id,note.status)!=(
                row.operations_order_id,row.celiac_internal_po,row.celiac_hospital_id,row.celiac_area_id,'ACTIVE'):
            raise ValueError('The Delivery Note no longer matches the request.')
        # Includes its own reservation. Any overlapping spend fails on the original contribution.
        return ledger.snapshot(note,row.requested_by)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc


def issue(row,header,bookings,actor_id):
    if not by_value(row) or not bookings:return
    view=validate(row,True)
    note=view['note']
    actor=db.session.get(User,actor_id)
    config=dict(row.celiac_calculation_snapshot)
    docs=dict(config.get('fulfillment_documents',{}))
    cycle=str(row.workflow_cycle)
    if cycle in docs:
        raise ValueError('This booking already has a delivery instruction.')
    doc=DeliveryNote(note_ref='CV-'+str(header.id)+'-'+cycle,note_date=business_today(),
        po_mode='WITH_PO',operations_order_id=note.order_id,source_booking_header_id=header.id,
        customer_name=note.hospital,facility_name=note.hospital,customer_reference=note.reference,
        area=note.area,destination=row.delivery_location or note.hospital,
        remarks=f'{note.reference} · {row.request_ref} · SAR {config["actual"]} incl. VAT',
        created_by=actor_id,updated_by=actor_id)
    db.session.add(doc)
    db.session.flush()
    plans={int(p['line']):dict(p) for p in config['assignments']}
    for b in bookings:
        plan=plans[b.operations_entry_id]
        if b.booked_qty>plan['qty'] or str(b.item_id)!=plan['item']:
            raise ValueError('The approved physical mix changed. Review the note assignment.')
        line=DeliveryNoteLine(delivery_note_id=doc.id,line_ref='CVL-'+str(b.id),item_id=b.item_id,
            operations_order_line_id=b.operations_entry_id,issued_qty=b.booked_qty,
            item_code_snapshot=b.item.item_code,item_name_snapshot=b.item.item_name)
        db.session.add(line)
        db.session.flush()
        plan['document_line']=str(line.id)
        plan['document_lines']=[*plan.get('document_lines',[]),str(line.id)]
    docs[cycle]=str(doc.id)
    row.celiac_calculation_snapshot={**config,'fulfillment_documents':docs,'assignments':list(plans.values())}
    history(doc,actor,'DELIVERY_NOTE_CREATED',{},dict(request=str(row.id),note=str(note.id),cycle=cycle,
        booking_header=str(header.id),assignments=list(plans.values())))
    db.session.flush()


def document(row):
    if not by_value(row):return None
    identity=row.celiac_calculation_snapshot.get('fulfillment_documents',{}).get(str(row.workflow_cycle))
    if not identity:raise ValueError('This request has no active delivery instruction.')
    return int(identity)

