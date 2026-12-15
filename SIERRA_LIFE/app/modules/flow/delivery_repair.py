"""Local, identity-preserving reconciliation of signed Healthcare requests."""
from hashlib import sha256
from hmac import compare_digest
from datetime import datetime
from sqlalchemy import select,func
from ...extensions import db
from ...core.models import AuditEvent
from ...independent import integration
from ...independent.database import new_session
from ...independent.models import IntercompanyInbox,IntercompanyMapping
from ...independent.return_orders import customer_order
from ...core.audit import add_audit_event
from ..procurement.models import PurchaseOrder,PurchaseOrderDispatch,PurchaseOrderDispatchLine
from .models import Work
from .bridge import SourceLine
from .delivery import FactoryDeliveryRequest,_fulfilled,incoming,backfill_dispatched_request

OLD_AUTOMATIC_REJECTION='Confirmed quantity or schedule changed. Review and request again.'


def request_authority(envelope,attachment):
    """Verify creation-time requester authority without changing an old event.

    Both signatures, the request digest, and the original PO inbox are required.
    A current requester edit therefore cannot erase an older legitimate request,
    while a merely asserted actor or item remains insufficient.
    """
    proof=attachment.get('proof') if isinstance(attachment,dict) else None
    signature=attachment.get('signature') if isinstance(attachment,dict) else None
    if (not isinstance(proof,dict) or not isinstance(signature,str)
            or not compare_digest(integration.sign(proof),signature)
            or proof.get('version')!='0323' or proof.get('event_id')!=envelope['event_id']
            or proof.get('request_sha256')!=sha256(integration.canonical(envelope)).hexdigest()
            or proof.get('source_instance')!=envelope['source_instance']
            or proof.get('destination_instance')!=envelope['destination_instance']
            or proof.get('source_state') not in ('QUEUED','ACCEPTED','REJECTED','CANCELLED')):
        raise ValueError('Invalid authenticated dispatch request authority.')
    order=proof.get('order_envelope');order_signature=proof.get('order_signature')
    if (not isinstance(order,dict) or not isinstance(order_signature,str)
            or not compare_digest(integration.sign(order),order_signature)
            or order.get('source')!='healthcare' or order.get('destination')!='life'
            or order.get('source_instance')!=envelope['source_instance']
            or order.get('destination_instance')!=envelope['destination_instance']
            or order.get('order')!=[envelope['source_instance'],int(envelope['po_id'])]
            or order.get('stream')!=f"{envelope['source_instance']}:po:{envelope['po_id']}"
            or str(order.get('document_version'))!=envelope['issued_version']):
        raise ValueError('The request authority differs from its original signed PO version.')
    inbox=db.session.scalar(select(IntercompanyInbox).where(
        IntercompanyInbox.event_id==order.get('event_id'),
        IntercompanyInbox.source_instance==envelope['source_instance'],
        IntercompanyInbox.stream==order['stream'],IntercompanyInbox.revision==order.get('revision')))
    if inbox is None or inbox.payload_sha256!=sha256(integration.canonical(order)).hexdigest():
        raise ValueError('The original signed PO authority has not yet arrived or needs review.')
    body=envelope['body'];records=order.get('records',[]);source=proof.get('source')
    parents=[v for v in records if v.get('table')=='purchase_orders'
        and str(v.get('source_local_id'))==envelope['po_id']]
    lines=[v for v in records if v.get('table')=='purchase_order_lines'
        and str(v.get('source_local_id'))==str(body['line_id'])]
    if len(parents)!=1 or len(lines)!=1 or not isinstance(source,dict):
        raise ValueError('The original request PO and source line authority are unavailable.')
    def referenced(value):
        reference=value.get('reference') if isinstance(value,dict) else None
        matches=[v for v in records if reference and v.get('table')==reference[0]
            and v.get('origin')==reference[1] and str(v.get('external_id'))==str(reference[2])]
        if len(matches)!=1:
            raise ValueError('The original request actor or item authority is ambiguous.')
        return str(matches[0]['source_local_id'])
    if (referenced(parents[0]['fields']['requester_id'])!=str(body['actor'])
            or referenced(lines[0]['fields']['item_id'])!=str(source.get('item_id'))
            or referenced(lines[0]['fields']['purchase_order_id'])!=envelope['po_id']):
        raise ValueError('The request actor, line or Item ID differs from its original signed PO.')
    if (set(source)!={'item_id','po_reference','line_number','request_reference','requested_at'}
            or str(source['po_reference'])!=str(parents[0]['fields']['po_ref'])
            or str(source['line_number'])!=str(lines[0]['fields']['line_number'])):
        raise ValueError('The original request metadata differs from its signed PO references.')
    return {'source':source,'source_state':proof['source_state']}


def receive(po,body,peer,event_id,customer_po,version):
    """The old inbox digest proves original authorization, despite later edits.

    The correction has its own signed stream position. It can enrich only the
    original identity and may reopen only the old automatic eligibility error;
    explicit cancellations or other rejections remain historical.
    """
    original=body.get('original_envelope');source=body.get('source');signature=body.get('original_signature')
    if (body.get('recovery_version')!='0323' or not isinstance(original,dict)
            or not isinstance(source,dict) or not isinstance(signature,str)
            or not compare_digest(integration.sign(original),signature)
            or original.get('protocol')!='flow-v1'
            or original.get('source')!='healthcare' or original.get('destination')!='life'
            or original.get('source_instance')!=peer
            or original.get('destination_instance')!=integration.database_identity(db.session.connection(),'life')
            or str(original.get('po_id'))!=str(customer_po) or str(original.get('issued_version'))!=str(version)
            or original.get('stream')!=f'{peer}:flow:{customer_po}'
            or original.get('body',{}).get('kind')!='delivery_request'
            or source.get('state') not in ('QUEUED','ACCEPTED','REJECTED','CANCELLED')
            or type(source.get('allow_reopen')) is not bool):
        raise ValueError('Invalid signed dispatch request reconciliation.')
    inbox=db.session.scalar(select(IntercompanyInbox).where(
        IntercompanyInbox.event_id==original.get('event_id'),IntercompanyInbox.source_instance==peer,
        IntercompanyInbox.stream==original['stream'],IntercompanyInbox.revision==original.get('revision')))
    if inbox is None or inbox.payload_sha256!=sha256(integration.canonical(original)).hexdigest():
        raise ValueError('The original signed dispatch request must arrive before reconciliation.')
    previous=db.session.scalar(select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.source_id==int(original['body']['request_id'])).with_for_update())
    if previous is None:
        # An acknowledged event already created a destination identity. Without
        # it, the correct response is history review, never a replacement row.
        raise ValueError('The acknowledged original Dispatch Request is missing; review its permanent destination history.')
    terms=dict(original['body'])
    for name in ('item_id','request_reference','po_reference','line_number','requested_at'):
        if name not in source or not str(source[name]):
            raise ValueError('The original source request metadata is incomplete.')
        equivalent=(datetime.fromisoformat(terms[name])==datetime.fromisoformat(source[name])) if name=='requested_at' and terms.get(name) is not None else str(terms.get(name))==str(source[name])
        if terms.get(name) is not None and not equivalent:
            raise ValueError('Dispatch request reconciliation changed original signed terms.')
        terms[name]=source[name]
    row=incoming(po,terms,peer,original['event_id'],customer_po=customer_po,version=version,
        trusted_recovery=True)
    work=db.session.get(Work,row.work_id)
    src=db.session.scalar(select(SourceLine).where(SourceLine.po_line_id==work.po_line_id,
        SourceLine.po_id==po.id,SourceLine.source_instance==peer,SourceLine.verified,
        SourceLine.item_id==work.item_id,SourceLine.source_item_id==int(source['item_id'])))
    if src is None:
        raise ValueError('The signed request no longer matches its verified PO line and Item ID.')
    requested_at=datetime.fromisoformat(source['requested_at'])
    if requested_at.tzinfo is None or requested_at>inbox.received_at:
        raise ValueError('Invalid original dispatch request creation time.')
    metadata=dict(source_po_id=customer_po,source_line_id=src.source_line_id,
        source_item_id=src.source_item_id,source_actor_id=int(terms['actor']),source_version=version,
        source_event_id=original['event_id'],source_reference=str(source['request_reference']),
        source_po_reference=str(source['po_reference']),source_line_number=str(source['line_number']),
        source_requested_at=requested_at)
    for field,value in metadata.items():
        prior=getattr(row,field)
        if prior is not None and prior!=value:
            raise ValueError('Original dispatch request provenance is immutable.')
        setattr(row,field,value)
    before=row.state;before_response=row.response;row.recovery_note=None
    if source['state']=='CANCELLED':
        row.state='CANCELLED'
        if before!='CANCELLED':
            row.response='The authenticated source request is cancelled.'
    elif source['state']=='REJECTED' and row.state=='ACCEPTED':
        row.state='REJECTED'
        row.recovery_note='The source and destination request states differ; review the original rejection before dispatch.'
    elif row.state=='REJECTED' and row.response==OLD_AUTOMATIC_REJECTION:
        done=dict(db.session.execute(_fulfilled(request_ids=[row.id])).all()).get(row.id,0)
        shipped=int(db.session.scalar(select(func.coalesce(func.sum(PurchaseOrderDispatchLine.dispatched_qty),0))
            .join(PurchaseOrderDispatch,PurchaseOrderDispatch.id==PurchaseOrderDispatchLine.dispatch_id)
            .where(PurchaseOrderDispatch.is_active,PurchaseOrderDispatchLine.purchase_order_line_id==work.po_line_id,
                PurchaseOrderDispatchLine.item_id==work.item_id)))
        totals=_fulfilled(work_ids=[work.id]).subquery()
        other=int(db.session.scalar(select(func.coalesce(func.sum(func.greatest(0,
            FactoryDeliveryRequest.qty-func.coalesce(totals.c.qty,0))),0))
            .outerjoin(totals,totals.c.id==FactoryDeliveryRequest.id).where(
                FactoryDeliveryRequest.work_id==work.id,FactoryDeliveryRequest.id!=row.id,
                FactoryDeliveryRequest.state=='ACCEPTED')))
        if (source['allow_reopen'] and source['state']!='CANCELLED'
                and work.status=='CONFIRMED' and po.status!='CANCELLED'
                and max(0,work.confirmed-shipped-other)>=max(0,row.qty-int(done))):
            row.state='ACCEPTED'
            # Retain the previous explanation in the immutable audit below.
            row.response=None
        else:
            row.recovery_note='The original request needs review because current order demand or a replacement request prevents automatic reopening.'
    row.recovery_checked=True;row.projection_pending=True
    backfill_dispatched_request(row,po)
    add_audit_event(module='FactoryFlow',action='dispatch_request_reconciled',
        entity_type='flow_delivery_request',entity_id=row.id,reference=po.po_ref,
        summary='Original authenticated Healthcare request provenance reconciled without a stock movement.',
        metadata={'source_id':str(row.source_id),'original_event_id':original['event_id'],
            'recovery_event_id':event_id,'recovery_version':'0323','before_state':before,
            'after_state':row.state,'previous_response':before_response,
            'review':row.recovery_note})
    return row


def reconcile_existing(limit=25):
    """Make historical local requests reviewable while signed proof catches up.

    Existing signed mappings supply only their proven stable identifiers. Actor,
    event, version and creation metadata wait for the authenticated source event;
    an old rejection is never reopened solely by this local scan.
    """
    with new_session('life') as session:
        ids=list(session.scalars(select(FactoryDeliveryRequest.id).where(
            FactoryDeliveryRequest.recovery_checked.is_(False))
            .order_by(FactoryDeliveryRequest.id).limit(max(1,min(100,limit)))))
    completed=0
    for identifier in ids:
        with new_session('life') as session:
            po_id=session.scalar(select(Work.po_id).join(FactoryDeliveryRequest,
                FactoryDeliveryRequest.work_id==Work.id).where(FactoryDeliveryRequest.id==identifier))
            po=session.scalar(select(PurchaseOrder).where(PurchaseOrder.id==po_id)
                .with_for_update(skip_locked=True)) if po_id else None
            if po is None:continue
            row=session.scalar(select(FactoryDeliveryRequest).where(FactoryDeliveryRequest.id==identifier,
                FactoryDeliveryRequest.recovery_checked.is_(False)).with_for_update(skip_locked=True))
            if row is None:continue
            work=session.get(Work,row.work_id)
            src=session.scalar(select(SourceLine).where(SourceLine.po_line_id==work.po_line_id,
                SourceLine.po_id==work.po_id,SourceLine.source_instance==row.source_instance,
                SourceLine.item_id==work.item_id,SourceLine.verified)) if work else None
            origin=customer_order(session.connection(),work.po_id) if work else None
            if not src or not origin or origin[0]!=row.source_instance:
                row.recovery_note='Review the original authenticated customer PO, PO line and Item mapping.'
            else:
                row.source_po_id=row.source_po_id or origin[1]
                row.source_line_id=row.source_line_id or src.source_line_id
                row.source_item_id=row.source_item_id or src.source_item_id
                row.source_reference=row.source_reference or '#'+str(row.source_id)
                if row.state=='REJECTED' and row.response==OLD_AUTOMATIC_REJECTION:
                    row.recovery_note='Awaiting authenticated source reconciliation of the original request.'
            row.recovery_checked=True
            if src and origin and origin[0]==row.source_instance:
                backfill_dispatched_request(row,po,session=session)
            session.add(AuditEvent(module='FactoryFlow',action='dispatch_request_history_checked',
                entity_type='flow_delivery_request',entity_id=row.id,
                summary='Existing dispatch request identity checked without changing stock or original quantities.',
                event_metadata={'source_id':str(row.source_id),'recovery_version':'0323','review':row.recovery_note}))
            session.commit();completed+=1
    return completed
