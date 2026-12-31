"""One reviewed hospital return, one stock posting per physical quantity."""
from collections import defaultdict
from datetime import date
from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select, func, exists
from sqlalchemy.orm import lazyload, contains_eager
from apex_runtime.business_dates import actual, parse
from apex_runtime.stock_units import label
from ...extensions import db
from ...core.timezone import business_today
from ...core.audit import add_audit_event
from ...core.references import next_serial_reference
from ...core.workflow_actions import authorize, begin_action
from ...core.security import verify_current_password
from ..warehouse_stock_holdings.accounting import whole, request_token
from ..operations.models import SalesArea
from ..items.models import Item
from ..locations.models import Location
from ..warehouses.models import Warehouse
from ..inventory.models import InventoryReceipt as Lot, InventoryReceiptLocation as Position
from ..inventory import services as stock
from ..stock_adjustment.services import position_scope, active_item, item_scope, unit_display
from ..expired_return.models import ExpiredReturn
from ..expired_return.services import _digest, _text
from ..transfer_out.models import TransferOut
from ..transfer_out.queries import transfer_out_by_id_statement
from ..transfer_out.services import confirm_transfer_return
from .models import HospitalReturn as Return, ReturnBatch as Batch, ReturnPlace as Place, ExpiryPortion


def scoped(user, expired_only=False):
    hidden=select(Batch.id).join(Item,Item.id==Batch.item_id).where(
        Batch.return_id==Return.id,~item_scope(user))
    if expired_only:
        hidden=hidden.where(Batch.classification!='NORMAL')
    return ~exists(hidden.correlate(Return))


def transfer_sources(user, ref):
    authorize(user,'transfer_out',True)
    ref=_text(ref,'Transfer Out reference',32,True)
    ids=list(db.session.scalars(select(TransferOut.id).where(func.lower(TransferOut.transfer_ref)==ref.lower(),
                    TransferOut.status=='Confirmed').limit(2)))
    if len(ids)!=1:
        raise ValueError('Enter an exact confirmed Transfer Out reference.')
    original=db.session.scalar(transfer_out_by_id_statement(ids[0]).execution_options(populate_existing=True))
    allowed=set(db.session.scalars(select(Item.id).where(active_item(user),Item.id.in_(
        {line.item_id for line in original.lines}))))
    sources={}
    for line in original.lines:
        receipt=line.inventory_receipt
        if line.item_id not in allowed or not line.returnable_quantity:continue
        if (receipt.item_id,receipt.batch,receipt.mfg_date,receipt.exp_date)!=(line.item_id,line.batch,line.mfg_date,line.exp_date):
            raise ValueError('The issued batch has changed. Review the Transfer Out history.')
        source=sources.setdefault(str(receipt.id),dict(receipt_id=str(receipt.id),ref=receipt.display_reference,
            item_id=str(line.item_id),flavour_id=str(receipt.flavour_id or ''),label=f'{receipt.stock_code} · {receipt.stock_name}',unit=unit_display(receipt,line.item),
            batch=line.batch,mfg_date=line.mfg_date.isoformat(),exp_date=line.exp_date.isoformat(),remaining=0))
        source['remaining']+=int(line.returnable_quantity)
    if not sources:raise ValueError('No authorized returnable quantity remains on this transfer.')
    return dict(id=str(original.id),reference=original.transfer_ref,destination=original.destination_name or '',
                date=original.transfer_date.isoformat(),sources=[dict(v,remaining=str(v['remaining'])) for v in sources.values()])


def _rows(value,what):
    if not isinstance(value,list) or not 1<=len(value)<=100 or any(not isinstance(x,dict) for x in value):
        raise ValueError(f'Provide 1 to 100 {what}.')
    return value


def normalize(user,payload,lock=False):
    hospital=_text(payload.get('hospital'),'Hospital / facility',200,True)
    reference=_text(payload.get('reference'),'PO or delivery reference',120)
    remarks=_text(payload.get('remarks'),'Remarks',2000)
    day=actual(payload.get('return_date'),'Return date')
    area_id=whole(payload.get('area_id'),'Area')
    area=db.session.scalar(select(SalesArea).where(SalesArea.id==area_id))
    if not area:raise ValueError('Choose an existing area.')
    ref=_text(payload.get('transfer_ref'),'Transfer Out reference',32)
    if not ref and reference and db.session.scalar(select(TransferOut.id).where(
            func.lower(TransferOut.transfer_ref)==reference.lower()).limit(1)):
        raise ValueError('Use Link Transfer Out for a Transfer Out reference.')
    tro=transfer_sources(user,ref) if ref else None
    if tro and (str(payload.get('transfer_id'))!=tro['id'] or day.isoformat()<tro['date']):
        raise ValueError('Check the selected Transfer Out and its issue date.')
    sources={x['receipt_id']:x for x in tro['sources']} if tro else {}
    lines=_rows(payload.get('lines'),'batch lines')
    item_ids={whole(x.get('item_id'),'Item') for x in lines}
    location_ids={whole(a.get('location_id'),'Location') for x in lines for a in _rows(x.get('allocations'),'locations')}
    items=select(Item).where(active_item(user),Item.id.in_(item_ids)).options(lazyload('*')).order_by(Item.id)
    places=(select(Location).join(Warehouse,Warehouse.id==Location.warehouse_id)
            .options(contains_eager(Location.warehouse)).where(Location.id.in_(location_ids),position_scope())
            .order_by(Warehouse.id,Location.id))
    if lock:
        items=items.with_for_update(read=True,of=Item)
        places=places.with_for_update(read=True,of=(Location,Warehouse))
    catalog={i.id:i for i in db.session.scalars(items.execution_options(populate_existing=True))}
    from ..items.flavours import choices_for,resolve_choice,stock_name,stock_code
    variants=choices_for(catalog,active_only=False,lock=lock)
    locations={l.id:l for l in db.session.scalars(places.execution_options(populate_existing=True))}
    seen=set()
    result=[]
    for n,x in enumerate(lines,1):
        item=catalog.get(whole(x.get('item_id'),'Item'))
        if not item:raise ValueError(f'Line {n} — item is inactive or outside your access.')
        quantity=whole(x.get('received_qty'),'Returned quantity')
        batch=_text(x.get('batch'),'Batch',128,True)
        mfg=actual(x.get('mfg_date'),'MFG')
        exp=parse(x.get('exp_date'),'EXP')
        if exp<=mfg or mfg>day:raise ValueError(f'Line {n} — MFG must precede EXP and cannot follow the return date.')
        if type(x.get('expired',False)) is not bool:raise ValueError('Check the Expired selection.')
        kind='AUTOMATIC' if exp<business_today() else ('MANUAL' if x.get('expired') else 'NORMAL')
        rid=str(x.get('receipt_id') or '')
        unit=label(item.stock_uom or 'H87') or item.stock_uom or 'PCS'
        if tro:
            source=sources.get(rid)
            if not source or rid in seen or (str(item.id),batch,mfg.isoformat(),exp.isoformat())!=tuple(
                    source[k] for k in ('item_id','batch','mfg_date','exp_date')):
                raise ValueError(f'Line {n} — choose one exact original transfer batch once.')
            if quantity>int(source['remaining']):
                raise ValueError(f"Line {n} — only {source['remaining']} returnable.")
            unit=source['unit']
            seen.add(rid)
        elif rid or payload.get('transfer_id'):
            raise ValueError('Reload the linked transfer before confirming.')
        allocations=stock.normalize_allocations(x['allocations'],received_qty=quantity,_locked_locations=locations)
        if tro:
            variant=next((v for v in variants[item.id] if str(v.id)==source['flavour_id']),None)
        else:
            variant=resolve_choice(variants[item.id],x.get('flavour_id'))
        result.append(dict(item_id=str(item.id),item_name=stock_name(item,variant),item_code=stock_code(item,variant),unit=unit,
            flavour_id=str(variant.id) if variant else '',
            receipt_id=rid, batch=batch,mfg_date=mfg.isoformat(),exp_date=exp.isoformat(),
            received_qty=str(quantity),classification=kind,
            allocations=[dict(location_id=str(a.location.id),warehouse=a.location.warehouse.warehouse_code,
                              location=a.location.display_name,quantity=str(a.quantity)) for a in allocations]))
    return dict(hospital=hospital,reference=reference,remarks=remarks,area_id=str(area.id),area=area.name,
        return_date=day.isoformat(),transfer_id=tro['id'] if tro else '',transfer_ref=tro['reference'] if tro else '',
        destination=tro['destination'] if tro else '',lines=result)


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key,salt='healthcare.hospital.return.v1')


def preview(user,payload):
    authorize(user,'inventory_hospital_return')
    authorize(user,'inventory_hospital_return_create',True)
    data=normalize(user,payload)
    key=request_token(payload.get('request_key'))
    return dict(review=data,review_token=_signer().dumps([str(user.id),key,_digest(data)]))


def confirm(user,payload):
    authorize(user,'inventory_hospital_return')
    authorize(user,'inventory_hospital_return_create',True)
    authorize(user,'inventory_hospital_return_confirm',True)
    password=payload.get('current_password')
    if payload.get('transfer_ref'):
        authorize(user,'transfer_out',True)
        if not password or not verify_current_password(user,password):
            raise ValueError('Enter your current password to confirm a Transfer Out return.')
    action,replay=begin_action(user,'hospital_return',{k:v for k,v in payload.items() if k!='current_password'})
    if replay:return action.result
    if payload.get('confirmed') is not True:raise ValueError('Review all returned batches first.')
    try: signed=_signer().loads(str(payload.get('review_token') or ''),max_age=1800)
    except BadSignature:raise ValueError('Review expired. Please review again.') from None
    data=normalize(user,payload,lock=True)
    if signed!=[str(user.id),action.request_key,_digest(data)]:
        raise ValueError('A date, batch, destination or classification changed. Please review again.')
    linked=None
    if data['transfer_id']:
        linked=confirm_transfer_return(transfer_out_id=int(data['transfer_id']),actor_id=user.id,
            reason=data['remarks'] or 'Hospital return from '+data['hospital'],
            groups=[dict(inventory_id=row['receipt_id'],return_qty=row['received_qty'],
                         locations=row['allocations']) for row in data['lines']],
            idempotency_key=action.request_key,commit=False)
    expired=None
    if any(row['classification']!='NORMAL' for row in data['lines']):
        expired=ExpiredReturn(return_ref=next_serial_reference('EXR'),area_id=int(data['area_id']),
            customer_name=data['hospital'],po_number=data['reference'] or data['transfer_ref'] or None,
            remarks=data['remarks'] or None,received_by=user.id)
        db.session.add(expired)
        db.session.flush()
    parent=Return(return_ref=next_serial_reference('HRT'),action_id=action.id,actor_id=user.id,
        hospital=data['hospital'],area_id=int(data['area_id']),reference=data['reference'] or None,
        remarks=data['remarks'] or None,return_date=date.fromisoformat(data['return_date']),
        expired_return_id=expired.id if expired else None,transfer_return_id=linked.id if linked else None)
    db.session.add(parent)
    db.session.flush()
    from ..items.flavours import choices_for
    definitions=choices_for([int(line['item_id']) for line in data['lines']],active_only=False,lock=True)
    posted=[]
    for line in data['lines']:
        if linked:
            receipt=db.session.get(Lot,int(line['receipt_id']))
        else:
            receipt,_=stock._persist_validated_receipt(actor_id=user.id,item_id=int(line['item_id']),flavour_id=line['flavour_id'],_flavour_choices=definitions,
                allocations=line['allocations'],values=dict(batch=line['batch'],received_qty=int(line['received_qty']),
                    mfg_date=date.fromisoformat(line['mfg_date']),exp_date=date.fromisoformat(line['exp_date'])))
        record=Batch(return_id=parent.id,receipt_id=receipt.id,item_id=receipt.item_id,item_name=line['item_name'],
            item_code=line['item_code'],batch=receipt.batch,quantity=int(line['received_qty']),uom=line['unit'],
            classification=line['classification'],mfg_date=receipt.mfg_date,exp_date=receipt.exp_date)
        db.session.add(record)
        posted.append((line,receipt,record))
    db.session.flush()
    rows=db.session.execute(select(Position.receipt_id,Position.location_id,Position.id)
        .where(Position.receipt_id.in_([lot.id for _,lot,_ in posted])))
    positions={(rid,lid):pid for rid,lid,pid in rows}
    placed=[]
    for line,receipt,record in posted:
        for alloc in line['allocations']:
            loc=int(alloc['location_id'])
            quantity=int(alloc['quantity'])
            pid=positions[(receipt.id,loc)]
            place=Place(batch_id=record.id,position_id=pid,location_id=loc,
                warehouse=alloc['warehouse'],location=alloc['location'],quantity=quantity)
            db.session.add(place)
            placed.append((record,place))
            if not linked:
                stock.record_stock_activity(receipt=receipt,activity_type='RECEIVED',reason='Hospital return received',
                    actor_id=user.id,old_quantity=0,new_quantity=quantity,quantity_in=quantity,to_location_id=loc,
                    metadata=dict(return_ref=parent.return_ref,hospital_return_id=parent.id,source_type='HOSPITAL_RETURN',
                        inventory_allocation_id=pid,quantity=quantity,classification=record.classification))
    db.session.flush()
    for record,place in placed:
        if record.classification!='NORMAL':
            db.session.add(ExpiryPortion(action_id=action.id,receipt_id=record.receipt_id,
                position_id=place.position_id,location_id=place.location_id,place_id=place.id,
                quantity=place.quantity,pending_qty=place.quantity,actor_id=user.id))
    db.session.flush()
    action.result=dict(id=str(parent.id),reference=parent.return_ref,
        receipts=[str(lot.id) for _,lot,_ in posted],expired=expired.return_ref if expired else '',
        transfer_return=linked.return_ref if linked else '')
    add_audit_event(module='inventory',action='hospital_return_received',summary=f'{parent.return_ref} received.',
        entity_type='hospital_return',entity_id=parent.id,reference=parent.return_ref,actor_id=user.id,
        metadata=dict(review=data,posted=action.result,action_id=str(action.id)))
    return action.result
