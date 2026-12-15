"""Bounded recovery of original signed customer requests on the local worker.

No remote database connection, synthetic request, stock movement or rewritten
envelope is involved. One correction event supplies authenticated provenance
when an older receiver already acknowledged a request before the 0323 repair.
"""
from hmac import compare_digest
from hashlib import sha256
from datetime import datetime
from sqlalchemy import select,func,text
from flask import current_app
from ...core.models import AuditEvent
from ...core.timezone import utcnow
from ...independent import integration
from ...independent.database import new_session
from ...independent.models import IntercompanyOutbox,IntercompanyPeer
from .factory_delivery import FactoryDeliveryRequest,dispatched_by_line
from .models import PurchaseOrder,PurchaseOrderLine
from .factory_progress import Progress
from apex_runtime.flow_exchange import queue


def _signed(row):
    return isinstance(row.payload,dict) and compare_digest(integration.sign(row.payload),row.signature)


def _original_terms(session,row,event,instance,*,include_order=False):
    """Recover Item ID and printed references from the original signed PO."""
    body=event.payload['body']
    version=int(event.payload['issued_version'])
    order=session.scalar(select(IntercompanyOutbox).where(
        IntercompanyOutbox.stream==f'{instance}:po:{row.po_id}',
        IntercompanyOutbox.id<event.id,
        IntercompanyOutbox.payload['document_version'].astext==str(version))
        .order_by(IntercompanyOutbox.id.desc()).limit(1))
    if not order or not _signed(order):
        raise ValueError('The original signed PO version is unavailable for request reconciliation.')
    records=order.payload.get('records',[])
    lines=[v for v in records if v.get('table')=='purchase_order_lines'
        and str(v.get('source_local_id'))==str(row.line_id)]
    parents=[v for v in records if v.get('table')=='purchase_orders'
        and str(v.get('source_local_id'))==str(row.po_id)]
    if len(lines)!=1 or len(parents)!=1:
        raise ValueError('The original signed request PO line needs review.')
    requester=parents[0]['fields']['requester_id'].get('reference')
    actors=[v for v in records if requester and v.get('table')==requester[0]
        and v.get('origin')==requester[1] and str(v.get('external_id'))==str(requester[2])]
    if len(actors)!=1 or str(actors[0].get('source_local_id'))!=str(row.actor_id):
        raise ValueError('The request actor is not the requester on its original signed PO.')
    reference=lines[0]['fields']['item_id'].get('reference')
    items=[v for v in records if reference and v.get('table')==reference[0]
        and v.get('origin')==reference[1] and str(v.get('external_id'))==str(reference[2])]
    if len(items)!=1 or not 0<int(items[0]['source_local_id'])<2**63:
        raise ValueError('The original signed Item ID needs review.')
    item_id=int(items[0]['source_local_id'])
    if body.get('item_id') is not None and str(body['item_id'])!=str(item_id):
        raise ValueError('The original request Item ID differs from its signed PO line.')
    if row.item_id is not None and row.item_id!=item_id:
        raise ValueError('The saved source request Item ID differs from its original event.')
    requested_at=body.get('requested_at') or row.created_at.isoformat()
    if datetime.fromisoformat(requested_at)!=row.created_at:
        raise ValueError('The signed request creation time differs from its original source record.')
    terms=dict(item_id=str(item_id),po_reference=body.get('po_reference') or parents[0]['fields']['po_ref'],
        line_number=str(body.get('line_number') or lines[0]['fields']['line_number']),
        request_reference=body.get('request_reference') or '#'+str(row.id),
        requested_at=requested_at)
    return (terms,order) if include_order else terms


def delivery_packet(session,event):
    """Carry creation-time authority beside an unchanged queued envelope.

    The extra proof is signed independently and bound to the exact original
    request digest. The receiver also requires the original signed PO inbox.
    This preserves valid prior requester authority across later PO revisions.
    """
    envelope=event.payload;body=envelope.get('body',{})
    row=session.scalar(select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.id==int(body['request_id'])))
    if row is None or any(str(body.get(key,''))!=str(getattr(row,field)) for key,field in
            (('request_id','id'),('line_id','line_id'),('actor','actor_id'),('qty','qty'),
             ('warehouse_id','warehouse_id'),('desired','desired'))):
        raise ValueError('The queued dispatch request differs from its immutable source record.')
    instance=integration.database_identity(session.connection(),'healthcare')
    if not _signed(event) or envelope.get('source_instance')!=instance:
        raise ValueError('The original dispatch request signature needs review.')
    terms,order=_original_terms(session,row,event,instance,include_order=True)
    proof=dict(version='0323',event_id=event.event_id,
        request_sha256=sha256(integration.canonical(envelope)).hexdigest(),
        source_instance=instance,destination_instance=envelope['destination_instance'],
        source_state=row.state,source=terms,order_envelope=order.payload,order_signature=order.signature)
    return dict(envelope=envelope,signature=event.signature,
        request_authority=dict(proof=proof,signature=integration.sign(proof)))


def _repair(session,row):
    po=session.scalar(select(PurchaseOrder).where(PurchaseOrder.id==row.po_id).with_for_update())
    line=session.get(PurchaseOrderLine,row.line_id)
    instance=integration.database_identity(session.connection(),'healthcare')
    peer=session.scalar(select(IntercompanyPeer.instance_id).where(IntercompanyPeer.workspace=='life'))
    if not po or not line or line.purchase_order_id!=po.id or not peer:
        raise ValueError('The original request PO, line or paired destination needs review.')
    events=list(session.scalars(select(IntercompanyOutbox).where(
        text("payload->>'protocol'='flow-v1' AND payload->'body'->>'kind'='delivery_request'"),
        text("payload->'body'->>'request_id'=:source_request_id"))
        .params(source_request_id=str(row.id)).order_by(IntercompanyOutbox.id).limit(2)
        .with_for_update()))
    if len(events)!=1:
        raise ValueError('The unique original signed request event is unavailable; review its source history.')
    event=events[0];envelope=event.payload;body=envelope.get('body',{})
    if (not _signed(event) or envelope.get('source')!='healthcare' or envelope.get('destination')!='life'
            or envelope.get('source_instance')!=instance or envelope.get('destination_instance')!=peer
            or str(envelope.get('po_id'))!=str(row.po_id)
            or envelope.get('stream')!=f'{instance}:flow:{row.po_id}'
            or event.event_id!=envelope.get('event_id')
            or any(str(body.get(key,''))!=str(getattr(row,field)) for key,field in
                (('request_id','id'),('line_id','line_id'),('actor','actor_id'),('qty','qty'),
                 ('warehouse_id','warehouse_id'),('desired','desired')))
            or str(body.get('reason') or '').strip()!=(row.reason or '').strip()):
        raise ValueError('The request differs from its original authenticated source event.')
    terms=_original_terms(session,row,event,instance)
    row.item_id=int(terms['item_id']);row.issued_version=int(envelope['issued_version']);row.outbox_id=event.id
    if event.acknowledged_at is None:
        # Only reopen the specific old application-validation failures corrected
        # here. Invalid signatures, ownership errors and other review cases stay
        # paused; automatic transport retry handles transient failures normally.
        if event.review_required:
            if not any(message in (event.last_error or '') for message in
                    ('Delivery request PO revision changed.','Unknown source PO line.',
                     'Delivery request needs the authorized customer identity.')):
                raise ValueError('The original request delivery is paused for a separate integration review.')
            retried=session.scalar(select(AuditEvent.id).where(
                AuditEvent.action=='factory_request_retry_repaired',
                AuditEvent.entity_type=='customer_factory_delivery_request',AuditEvent.entity_id==row.id).limit(1))
            if retried:
                raise ValueError('The original dispatch request still needs integration review after its bounded repair retry.')
            previous=event.last_error
            event.review_required=False;event.retry_after=None
            session.add(AuditEvent(module='procurement',action='factory_request_retry_repaired',
                entity_type='customer_factory_delivery_request',entity_id=row.id,reference=po.po_ref,
                summary='The original signed dispatch request was released for normal idempotent retry.',
                event_metadata={'request_id':str(row.id),'event_id':event.event_id,'previous_error':previous}))
        # After the unchanged original event acknowledges, the next bounded pass
        # can prove its inbox identity and send the once-only metadata correction.
        return False
    progress=session.scalar(select(Progress).where(Progress.po_id==po.id))
    snapshot=next((value for value in (progress.snapshot or {}).get('lines',[])
        if value.get('line_id')==str(row.line_id)),None) if progress else None
    others=int(session.scalar(select(func.coalesce(func.sum(
        FactoryDeliveryRequest.qty-FactoryDeliveryRequest.fulfilled_qty),0)).where(
        FactoryDeliveryRequest.po_id==row.po_id,FactoryDeliveryRequest.line_id==row.line_id,
        FactoryDeliveryRequest.id!=row.id,FactoryDeliveryRequest.state.in_(('QUEUED','ACCEPTED')))))
    remaining=max(0,row.qty-row.fulfilled_qty)
    dispatched=max(int(snapshot.get('dispatched',0)) if snapshot else 0,
        dispatched_by_line(session,row.po_id,[row.line_id]).get(str(row.line_id),0))
    reopen=bool(row.state!='CANCELLED' and po.status!='CANCELLED' and snapshot
        and progress.issued_version==po.issued_version==po.document_version
        and str(snapshot.get('item_id'))==terms['item_id'] and line.item_id==int(terms['item_id'])
        and snapshot.get('status') not in ('CANCELLED','REJECTED') and remaining>0
        and max(0,int(snapshot.get('confirmed',0))-dispatched-others)>=remaining)
    if row.recovery_event_id is None:
        event_id=queue(integration,session,customer_instance=instance,customer_po=po.id,
            version=row.issued_version,body=dict(kind='delivery_request_reconcile',recovery_version='0323',
                original_envelope=envelope,original_signature=event.signature,
                source=dict(**terms,state=row.state,allow_reopen=reopen)))
        session.flush()
        row.recovery_event_id=session.scalar(select(IntercompanyOutbox.id).where(IntercompanyOutbox.event_id==event_id))
        session.add(AuditEvent(module='procurement',action='factory_request_reconciliation_queued',
            entity_type='purchase_order',entity_id=po.id,reference=po.po_ref,
            summary='Original signed dispatch request provenance queued for one bounded reconciliation.',
            event_metadata={'request_id':str(row.id),'original_event_id':event.event_id,
                'recovery_event_id':event_id,'recovery_version':'0323','allow_reopen':reopen}))
    row.recovery_checked=True;row.recovery_note=None
    return True


def reconcile_existing(limit=25):
    """Claim only indexed, unfinished source rows; each transaction is local."""
    with new_session('healthcare') as session:
        ids=list(session.scalars(select(FactoryDeliveryRequest.id).where(
            FactoryDeliveryRequest.recovery_checked.is_(False)).outerjoin(IntercompanyOutbox,
                IntercompanyOutbox.id==FactoryDeliveryRequest.outbox_id)
            .where((FactoryDeliveryRequest.outbox_id.is_(None)) |
                (IntercompanyOutbox.acknowledged_at.is_not(None)) | (IntercompanyOutbox.review_required))
            .order_by(FactoryDeliveryRequest.id).limit(max(1,min(100,limit)))))
    completed=0
    for identifier in ids:
        with new_session('healthcare') as session:
            po_id=session.scalar(select(FactoryDeliveryRequest.po_id).where(FactoryDeliveryRequest.id==identifier))
            if po_id is None or session.scalar(select(PurchaseOrder.id).where(
                    PurchaseOrder.id==po_id).with_for_update(skip_locked=True)) is None:
                continue
            row=session.scalar(select(FactoryDeliveryRequest).where(FactoryDeliveryRequest.id==identifier,
                FactoryDeliveryRequest.recovery_checked.is_(False)).with_for_update(skip_locked=True))
            if row is None:continue
            try:
                completed+=int(_repair(session,row))
            except (ValueError,KeyError,TypeError) as exc:
                row.recovery_checked=True;row.recovery_note=str(exc)[:300]
                session.add(AuditEvent(module='procurement',action='factory_request_reconciliation_review',
                    entity_type='purchase_order',entity_id=row.po_id,
                    summary='An existing dispatch request requires source identity review.',
                    event_metadata={'request_id':str(row.id),'reason':row.recovery_note,'recovery_version':'0323'}))
                current_app.logger.warning('Existing factory request %s needs review: %s',row.id,row.recovery_note)
            session.commit()
    return completed
