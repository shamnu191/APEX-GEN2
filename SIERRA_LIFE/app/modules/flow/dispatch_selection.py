"""One live stock review and one atomic confirmation for Life dispatch.

Unprepared allocations and approved historical preparations share this read
projection. The existing Ready/Dispatch/inventory services own all quantities;
the confirmation and transfer rows retain only identity and audit provenance.
"""
from collections import defaultdict
import json
from uuid import uuid4

from flask import abort, g, jsonify, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import BigInteger, String, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import joinedload

from ...core.timezone import business_today
from ...extensions import db
from ...independent.models import LifeCustomerOrder
from ..items.models import Item, MeasurementUnit
from ..procurement.confirmation_rules import exact_qty, idempotency_key, MAX_BIGINT
from ..procurement.models import PurchaseOrder, PurchaseOrderLine
from ..procurement.ready_models import ReadyToShipRelease
from ..procurement.ready_service import _digest
from . import bp
from .common import (audit, can, page, require, serialize, tr, warehouse_work_scope,
                     verified_healthcare_order)
from .models import Work
from .production_models import Batch, BatchAllocation as Alloc
from .shipping_models import (DispatchConfirmation, Load, LoadLine, LoadPick, LoadPickPosition,
    PreparedPickTransfer, PreparedPositionRelease)

MAX_PICKS = 200
MAX_ORDERS = 50


def _source_key(allocation_id, prepared_pick_id=None):
    return f'prepared:{prepared_pick_id}' if prepared_pick_id else f'allocation:{allocation_id}'


def _ids(values, label):
    if values is None:
        return []
    if not isinstance(values, (list, tuple)) or len(values) > MAX_PICKS:
        raise ValueError(f'Choose up to {MAX_PICKS} {label}.')
    result = [exact_qty(value, label, positive=True) for value in values]
    if len(result) != len(set(result)):
        raise ValueError(f'Select each {label} once.')
    return result


def _picks(values, *, optional=False):
    if values in (None, '') and optional:
        return []
    if isinstance(values, str):
        if len(values) > 250000:
            raise ValueError('The selected dispatch is too large.')
        try:
            values = json.loads(values)
        except (ValueError, TypeError):
            raise ValueError('Check the selected dispatch quantities.') from None
    if not isinstance(values, list) or not (0 if optional else 1) <= len(values) <= MAX_PICKS:
        raise ValueError(f'Select 1–{MAX_PICKS} positive dispatch quantities.')
    result, seen = [], set()
    total = 0
    for value in values:
        if not isinstance(value, dict) or set(value) - {'source_key','allocation_id','prepared_pick_id','qty','positions'}:
            raise ValueError('Submit only exact stock identities and dispatch quantities.')
        aid = exact_qty(value.get('allocation_id'), 'Stock allocation', positive=True)
        pid = exact_qty(value['prepared_pick_id'], 'Prepared pick', positive=True) if value.get('prepared_pick_id') else None
        qty = exact_qty(value.get('qty'), 'Dispatch quantity', positive=True)
        key = _source_key(aid, pid)
        if key in seen or (value.get('source_key') and value['source_key'] != key):
            raise ValueError('The selected stock identity is repeated or inconsistent.')
        seen.add(key)
        positions = value.get('positions') or []
        if not isinstance(positions, list) or len(positions) > 100:
            raise ValueError('Choose up to 100 exact positions per batch.')
        clean, used = [], set()
        for position in positions:
            if not isinstance(position, dict) or set(position) - {'position_id','qty'}:
                raise ValueError('Invalid physical stock selection.')
            identity = exact_qty(position.get('position_id'), 'Stock position', positive=True)
            amount = exact_qty(position.get('qty'), 'Position quantity', positive=True)
            if identity in used:
                raise ValueError('Select each position once per source.')
            used.add(identity)
            clean.append({'position_id':identity,'qty':amount})
        if clean and sum(p['qty'] for p in clean) != qty:
            raise ValueError('Exact source quantities must match the dispatch quantity.')
        result.append(dict(source_key=key, allocation_id=aid, prepared_pick_id=pid, qty=qty,
                           positions=sorted(clean, key=lambda p:p['position_id'])))
        total += qty
    if total > MAX_BIGINT:
        raise ValueError('The selected quantity exceeds the supported range.')
    return sorted(result, key=lambda r:(r['allocation_id'], r['prepared_pick_id'] or 0))


def _request_row(identifier, *, lock=False):
    from .delivery import FactoryDeliveryRequest as Request, _request_statement
    if not identifier:
        return None, None
    require('dispatch_requests')
    identifier = exact_qty(identifier, 'Dispatch Request', positive=True)
    statement, remaining = _request_statement(select(Work.id).where(warehouse_work_scope()))
    statement = statement.where(Request.id == identifier, Request.state == 'ACCEPTED',
        Request.recovery_note.is_(None), remaining > 0)
    if lock:
        statement = statement.with_for_update(of=Request).execution_options(populate_existing=True)
    value = db.session.execute(statement).one_or_none()
    if value is None:
        raise ValueError('This Dispatch Request is unavailable or has already been fulfilled. Refresh its remaining quantity.')
    return value[0], int(value[1])


def source_statement(*, work_ids=None, po_id=None, batch_id=None, batch_ids=None, source_keys=None, q=''):
    """One eligible physical source projection shared by both operational lists."""
    from . import shipping
    from .shipping_positions import pick_remaining_expression
    base = (shipping._stock_query(include_prepared=True)
        .join(PurchaseOrder, PurchaseOrder.id == Work.po_id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == Work.po_line_id)
        .join(LifeCustomerOrder, LifeCustomerOrder.purchase_order_id == Work.po_id)
        .outerjoin(MeasurementUnit, MeasurementUnit.id == Item.uom_id)
        .where(PurchaseOrder.issued_version > 0,
            PurchaseOrder.issued_version == PurchaseOrder.document_version,
            PurchaseOrderLine.item_id == Work.item_id,
            PurchaseOrder.status.not_in(('CANCELLED','CANCELLATION_REQUESTED')),
            PurchaseOrder.supplier.has(is_active=True)))
    if work_ids is not None:
        base = base.where(Work.id.in_(work_ids))
    if po_id is not None:
        base = base.where(Work.po_id == int(po_id))
    if batch_id is not None:
        base = base.where(Batch.id == int(batch_id))
    if batch_ids is not None:
        base = base.where(Batch.id.in_(batch_ids))
    if source_keys is not None:
        allocation_ids = [int(k.split(':',1)[1]) for k in source_keys if k.startswith('allocation:')]
        prepared_ids = [int(k.split(':',1)[1]) for k in source_keys if k.startswith('prepared:')]
        base = base.where(or_(Alloc.id.in_(allocation_ids), Alloc.id.in_(
            select(LoadPick.allocation_id).where(LoadPick.id.in_(prepared_ids)))))
    if q:
        base = base.where(or_(*(column.icontains(q,autoescape=True) for column in
            (Work.item_line_reference,Item.item_name,Item.item_code,Batch.batch_number,PurchaseOrder.po_ref,LifeCustomerOrder.customer_order_reference))))
    # Scope the canonical physical ledger before computing balances. Request
    # reviews and exact confirmations never aggregate unrelated warehouse stock.
    physical_stock = shipping._physical_stock(base.with_only_columns(Batch.id).correlate(None),
                                               'dispatch_selected_physical')
    healthcare = verified_healthcare_order(Work.po_id, LifeCustomerOrder.source_instance, LifeCustomerOrder.customer_id)
    fields = [Alloc.id.label('allocation_id'), Work.id.label('work_id'), Work.po_id.label('po_id'),
        Work.po_line_id.label('po_line_id'), Work.item_id.label('item_id'),
        PurchaseOrder.po_ref.label('po_ref'), LifeCustomerOrder.customer_order_reference.label('customer_ref'),
        Work.item_line_reference.label('item_ref'), PurchaseOrderLine.line_number.label('line_number'), Item.item_name.label('item_name'),
        Item.item_code.label('item_code'), func.coalesce(MeasurementUnit.display_label, Item.uom_legacy_value, '').label('uom'),
        Batch.id.label('batch_id'), Batch.batch_number.label('batch'), Batch.mfg_date.label('mfg'), Batch.exp_date.label('exp'),
        healthcare.label('healthcare')]
    free = shipping._available_stock(physical_stock)
    ordinary = base.with_only_columns((literal('allocation:') + cast(Alloc.id, String)).label('source_key'),
        literal('allocation').label('source_kind'), literal(None, BigInteger).label('prepared_pick_id'),
        literal(None, BigInteger).label('load_id'), *fields, free.label('available')).where(free > 0)
    remaining = pick_remaining_expression()
    physical = func.greatest(physical_stock - shipping._batch_staged() + remaining, 0)
    amount = func.least(remaining, physical)
    legal = select(Work.id).where(warehouse_work_scope()).correlate(None)
    prepared = (base.join(LoadPick, LoadPick.allocation_id == Alloc.id)
        .join(LoadLine, LoadLine.id == LoadPick.load_line_id).join(Load, Load.id == LoadLine.load_id)
        .with_only_columns((literal('prepared:') + cast(LoadPick.id, String)).label('source_key'),
            literal('prepared').label('source_kind'), LoadPick.id.label('prepared_pick_id'),
            Load.id.label('load_id'), *fields, amount.label('available'))
        .where(Load.dispatch_id.is_(None), Load.approval == 'APPROVED', amount > 0,
            Load.version == PurchaseOrder.issued_version, Batch.exp_date > Load.eta,
            ~Load.lines.any(~LoadLine.work_id.in_(legal))))
    return union_all(ordinary, prepared).subquery('flow_dispatch_sources_0322')


def _source_rows(source, *, keys=None, work_ids=None, q='', limit=None):
    statement = select(source)
    if keys is not None:
        statement = statement.where(source.c.source_key.in_(keys))
    if work_ids is not None:
        statement = statement.where(source.c.work_id.in_(work_ids))
    if q:
        statement = statement.where(source.c.batch.icontains(q, autoescape=True))
    statement = statement.order_by(source.c.exp, source.c.batch_id,
        source.c.prepared_pick_id.is_(None), source.c.prepared_pick_id, source.c.allocation_id)
    if limit:
        statement = statement.limit(limit)
    return [dict(row) for row in db.session.execute(statement).mappings()]


def _public(row):
    value = {k:str(row[k]) if row[k] is not None else None for k in
        ('allocation_id','prepared_pick_id','work_id','po_id','po_line_id','item_id','batch_id')}
    value.update(source_key=row['source_key'], source_kind=row['source_kind'],
        reference=f"{row['item_ref']} · {row['customer_ref'] or row['po_ref']} · {row['line_number']}",
        po_ref=row['po_ref'], item_name=row['item_name'], item_code=row['item_code'],uom=row['uom'],
        batch=row['batch'],mfg=str(row['mfg']) if row['mfg'] else '',exp=str(row['exp']) if row['exp'] else '',
        available=str(max(0,int(row['available']))), positions=[],
        can_confirm=bool(row['healthcare'] and can('shipping',edit=True)),
        legacy_url=url_for('flow.shipping_detail',load_id=row['load_id']) if row['load_id'] else
            url_for('flow.shipping',po_id=row['po_id'],legacy=1))
    return value


def ready_page(q='', *, po_id=None, work_id=None, batch_id=None):
    source = source_statement(work_ids=[work_id] if work_id else None, po_id=po_id, batch_id=batch_id,q=q)
    statement = select(source.c.source_key)
    paging = page(statement.order_by(source.c.exp,source.c.po_id,source.c.work_id,source.c.source_key))
    values = _source_rows(source_statement(work_ids=[work_id] if work_id else None,po_id=po_id,
        batch_id=batch_id,source_keys=paging.items,q=q),keys=paging.items) if paging.items else []
    by_key = {row['source_key']:_public(row) for row in values}
    ready_rows = [by_key[key] for key in paging.items]
    # Request references are display context only. They never become another
    # stock reservation or a second Ready row for the same physical source.
    if ready_rows:
        from .delivery import requests
        references = defaultdict(list)
        for row,left in requests(list({int(row['work_id']) for row in ready_rows}),limit=100):
            references[row.work_id].append(row.source_reference or f"#{row.source_id}")
        for row in ready_rows:
            row['request_reference']=', '.join(references[int(row['work_id'])][:3])
    from .shipping import _unassigned_stock_query
    unassigned,_ = _unassigned_stock_query()
    return render_template('flow/shipping.html',title=tr('Ready to Dispatch','جاهز للإرسال'),
        mode='ready',rows=paging,ready_rows=ready_rows,q=q,can_edit=can('shipping',edit=True),
        request_key=uuid4().hex, today=business_today(),
        has_unassigned=bool(db.session.scalar(unassigned.with_only_columns(Batch.id).limit(1))))


def review(data):
    """Bounded live read; no stock lock, mutation or complete-register download."""
    require('shipping', edit=True)
    requested,left = _request_row(data.get('delivery_request_id'))
    aids = _ids(data.get('allocation_id',[]), 'stock allocations')
    pids = _ids(data.get('prepared_pick_id',[]), 'prepared picks')
    drafted = _picks(data.get('picks'),optional=True)
    keys = {_source_key(a) for a in aids} | {f'prepared:{p}' for p in pids} | {r['source_key'] for r in drafted}
    if len(keys)>MAX_PICKS or (not keys and requested is None):
        raise ValueError(f'Select 1–{MAX_PICKS} Ready items or an outstanding Dispatch Request.')
    selected = _source_rows(source_statement(work_ids=[requested.work_id] if requested else None,
        batch_id=requested.batch_id if requested else None,source_keys=keys),keys=keys) if keys else []
    if keys != {r['source_key'] for r in selected}:
        raise ValueError('A selected batch is no longer eligible or is outside the request scope. Refresh Ready quantities.')
    work_ids = {row['work_id'] for row in selected} | ({requested.work_id} if requested else set())
    q = str(data.get('q') or '').strip()[:120]
    source = source_statement(work_ids=work_ids,batch_id=requested.batch_id if requested else None)
    alternatives = _source_rows(source,work_ids=work_ids,q=q,limit=MAX_PICKS+1)
    truncated = len(alternatives)>MAX_PICKS
    all_rows = {r['source_key']:r for r in alternatives[:MAX_PICKS]}
    all_rows.update({r['source_key']:r for r in selected})
    ordered = sorted(all_rows.values(),key=lambda r:(r['work_id'],r['exp'],r['batch_id'],r['prepared_pick_id'] is None,r['prepared_pick_id'] or 0,r['allocation_id']))
    if not ordered:
        raise ValueError('No quality-released, physically allocated stock is currently eligible for this request.')
    if any(not r['healthcare'] for r in selected) or len({r['po_id'] for r in ordered})>MAX_ORDERS:
        raise ValueError('Use the existing approved customer dispatch workflow for the selected order, or choose fewer orders.')
    from ..factory.dispatch import dispatch_line_payloads_many
    authority = dispatch_line_payloads_many({r['po_id'] for r in ordered},{r['po_line_id'] for r in ordered})
    works = {w.id:w for w in db.session.scalars(select(Work).where(Work.id.in_(work_ids),warehouse_work_scope()))}
    draft = {r['source_key']:r for r in drafted}
    groups = []
    for wid in sorted(work_ids):
        choices = [_public(r) for r in ordered if r['work_id']==wid and r['healthcare']]
        if not choices:
            continue
        first = choices[0]
        canonical = authority.get(int(first['po_line_id']))
        work = works[wid]
        if not canonical:
            raise ValueError('The selected order no longer has an authoritative confirmed quantity.')
        capacity = max(0,min(work.ordered,work.confirmed,int(canonical['permitted_confirmed_qty']))-int(canonical['committed_qty']))
        limit = min(capacity, sum(int(r['available']) for r in choices),left if requested else MAX_BIGINT)
        proposed, remaining = [],limit
        candidates = choices if requested and not drafted else [r for r in choices if r['source_key'] in keys]
        for row in candidates:
            given = draft.get(row['source_key'])
            amount = given['qty'] if given else min(int(row['available']),remaining)
            if given and (given['allocation_id']!=int(row['allocation_id']) or amount>int(row['available']) or amount>remaining):
                raise ValueError('A draft dispatch quantity exceeds the current batch, order or request balance.')
            if amount:
                proposed.append(dict(source_key=row['source_key'],allocation_id=row['allocation_id'],
                    prepared_pick_id=row['prepared_pick_id'],qty=str(amount),positions=[]))
                remaining -= amount
        groups.append(dict(work_id=str(wid),po_id=first['po_id'],reference=first['reference'],item_id=first['item_id'],
            item_name=first['item_name'],item_code=first['item_code'],uom=first['uom'],limit_qty=str(limit),
            requested_qty=str(left) if requested else None,choices=choices,picks=proposed))
    from apex_runtime.documents.service import dispatch_document_required, now
    return dict(ok=True,requires_dispatch_file=dispatch_document_required(now()),request_key=uuid4().hex,groups=groups,choices_truncated=truncated,
        request=dict(id=str(requested.id),source_id=str(requested.source_id),reference=requested.source_reference or f'#{requested.source_id}',
                     requested=str(requested.qty),remaining=str(left)) if requested else None)


def _release_prepared(selected, records, operation, pos):
    """Release only selected prepared units; preserve original rows and history."""
    from . import shipping, production
    requested = {r['prepared_pick_id']:r for r in selected if r['prepared_pick_id']}
    if not requested:
        return {},{}
    load_ids = {records[r['source_key']]['load_id'] for r in requested.values()}
    loads = list(db.session.scalars(shipping._loads().where(Load.id.in_(load_ids)).order_by(Load.id)
        .with_for_update(of=Load).execution_options(populate_existing=True)))
    pick_map = {pick.id:(load,line,pick) for load in loads for line in load.lines for pick in line.picks}
    for load in loads:
        shipping._ready_source(load,pos[load.ready.purchase_order_id])
    groups, plans, movements = defaultdict(list),{},defaultdict(int)
    for identifier,row in requested.items():
        load,line,pick = pick_map[identifier]
        po = pos[load.ready.purchase_order_id]
        if load.approval!='APPROVED' or load.dispatch_id or load.version!=po.issued_version or row['qty']>pick.current_qty:
            raise ValueError('A prepared quantity changed or requires approval. Refresh the selected stock.')
        if pick.allocation_id!=row['allocation_id']:
            raise ValueError('The prepared pick belongs to another stock allocation.')
        groups[line.ready_line_id].append((load,line,pick,row['qty']))
        releases,remaining = [],row['qty']
        for source in pick.positions:
            qty = min(remaining,source.current_qty)
            if qty:
                releases.append((source,qty))
                remaining -= qty
        if pick.positions and remaining:
            raise ValueError('Prepared source-position history does not reconcile. Review its actual stock before dispatch.')
        plans[identifier]=dict(load=load,line=line,pick=pick,qty=row['qty'],positions=releases,
            legacy=row['qty'] if not pick.positions else 0)
        movements[(pick.allocation_id,line.work_id)] += row['qty']
    for ready_id,values in groups.items():
        release=ReadyToShipRelease(ready_line_id=ready_id,actor_id=current_user.id,
            released_qty=sum(v[3] for v in values),request_key=_digest(['dispatch-transfer',operation.request_key,ready_id]),
            payload_sha256=operation.payload_sha256,remarks='Selected prepared quantity transferred to a confirmed dispatch; original history retained.')
        db.session.add(release)
        db.session.flush([release])
        for _,_,pick,_ in values:
            plans[pick.id]['release']=release
    production.bulk_stock_change([(aid,wid,-qty,0,'Prepared stock selected for immediate dispatch')
        for (aid,wid),qty in sorted(movements.items())])
    return plans,groups


def _result(operation, loads, *, replay=False):
    if any(not load.dispatch_id for load in loads):
        return dict(ok=True, committed=True, prepared=True, confirmation_id=str(operation.id), replayed=replay,
            loads=[dict(id=str(load.id),reference=load.ready.ready_ref,
                   url=url_for('flow.shipping_detail',load_id=load.id)) for load in loads],
            url=url_for('flow.shipping_detail',load_id=loads[0].id),
            message=tr('Prepared for upload. Open each shipment, attach the dispatch document and confirm dispatch.',
                       'تم التجهيز. افتح كل شحنة وأرفق مستند الإرسال ثم أكد الإرسال.'))
    from .shipping import dispatch_summaries
    summaries=dispatch_summaries(loads) if replay else {}
    return dict(ok=True,committed=True,confirmation_id=str(operation.id),replayed=replay,
        loads=[dict(id=str(load.id),reference=load.dispatch.dispatch_ref,
            url=url_for('flow.dispatched',selected=load.id)) for load in loads],
        url=url_for('flow.dispatched',selected=loads[0].id),
        sync_pending=any(row['sync_pending'] for row in summaries.values()) if replay else True,
        message=tr('Dispatch confirmed. Healthcare arrival will update through signed synchronization.',
                   'تم تأكيد الإرسال. سيتم تحديث الوصول إلى هيلث كير عبر المزامنة الآمنة.'))


def confirm(data):
    """One local transaction for every selected order and exact stock source."""
    from . import shipping
    from .shipping_positions import submitted
    require('shipping',edit=True)
    if not isinstance(data,dict) or set(data)-{'request_key','picks','delivery_request_id'}:
        raise ValueError('Submit the selected batches and quantities from the current dispatch review.')
    selected = _picks(data.get('picks'))
    key = idempotency_key(data.get('request_key'))
    request_id = exact_qty(data['delivery_request_id'],'Dispatch Request',positive=True) if data.get('delivery_request_id') else None
    digest = _digest([int(current_user.id),request_id,selected])
    serialize()
    operation = db.session.scalar(select(DispatchConfirmation).where(DispatchConfirmation.request_key==key))
    if operation:
        if operation.actor_id!=current_user.id or operation.payload_sha256!=digest:
            raise ValueError('This confirmation identity belongs to a different dispatch. Reopen the current selection.')
        loads = list(db.session.scalars(shipping._loads().where(Load.confirmation_id==operation.id).order_by(Load.id)))
        if not loads or any(not shipping.load_visible(load.id) for load in loads):
            raise ValueError('The saved dispatch is outside your current authorized scope. Review the Dispatched register.')
        return _result(operation,loads,replay=True)
    keys = {r['source_key'] for r in selected}
    source = source_statement(source_keys=keys)
    records = {r['source_key']:r for r in _source_rows(source,keys=keys)}
    if set(records)!=keys or any(not r['healthcare'] for r in records.values()):
        raise ValueError('A selected batch is no longer eligible for Healthcare dispatch. Refresh the selection.')
    po_ids = sorted({r['po_id'] for r in records.values()})
    if len(po_ids)>MAX_ORDERS:
        raise ValueError(f'Choose at most {MAX_ORDERS} orders in one confirmation.')
    pos = {pid:shipping._lock_po(pid) for pid in po_ids}
    # Re-read after canonical parent locks. Cached display quantities never
    # authorize a transaction, including a repeated or delayed browser request.
    records = {r['source_key']:r for r in _source_rows(source,keys=keys)}
    if set(records)!=keys:
        raise ValueError('Stock eligibility changed while dispatch was being prepared. Refresh and review.')
    requested,left = _request_row(request_id,lock=True)
    totals = defaultdict(int)
    for row in selected:
        record = records[row['source_key']]
        if record['allocation_id']!=row['allocation_id'] or row['qty']>int(record['available']):
            raise ValueError('The selected dispatch exceeds the current eligible batch quantity.')
        if requested and (record['work_id']!=requested.work_id or
                (requested.batch_id and record['batch_id']!=requested.batch_id)):
            raise ValueError('Select only the exact item and permitted batches of this Dispatch Request.')
        totals[record['work_id']] += row['qty']
    if requested and sum(totals.values())>left:
        raise ValueError('The dispatch quantity exceeds the remaining Dispatch Request quantity.')
    operation = DispatchConfirmation(request_key=key,payload_sha256=digest,actor_id=current_user.id)
    db.session.add(operation)
    db.session.flush([operation])
    plans,_ = _release_prepared(selected,records,operation,pos)
    loads=[]
    day=business_today().isoformat()
    for po_id in po_ids:
        members=[r for r in selected if records[r['source_key']]['po_id']==po_id]
        amounts,manual=defaultdict(int),defaultdict(lambda:defaultdict(int))
        for row in members:
            amounts[row['allocation_id']] += row['qty']
            for position in row['positions']:
                manual[row['allocation_id']][position['position_id']] += position['qty']
        # Mixing an explicit partial location selection with an automatic pick
        # of the same allocation is ambiguous. The compact UI uses live FEFO.
        if any(sum(manual[aid].values())!=amounts[aid] for aid in manual):
            raise ValueError('Choose all exact positions for a batch, or use automatic FEFO for that batch.')
        source_positions=[dict(allocation_id=str(aid),positions=[dict(position_id=str(pid),qty=str(qty))
            for pid,qty in sorted(values.items())]) for aid,values in manual.items()]
        form={'request_key':_digest(['dispatch-confirmation',operation.id,po_id]),'planned':day,'eta':day,
            'source_positions':source_positions,'delivery_request_id':str(requested.id) if requested else '',
            **{f'pick_{aid}':str(qty) for aid,qty in amounts.items()}}
        released_positions,released_legacy=defaultdict(int),defaultdict(int)
        prepared_positions=defaultdict(lambda:defaultdict(int))
        for row in members:
            plan=plans.get(row['prepared_pick_id'])
            if not plan:continue
            for position,qty in plan['positions']:
                released_positions[position.position_id] += qty
                if not row['positions']:
                    prepared_positions[row['allocation_id']][position.position_id] += qty
            if plan['legacy']:
                released_legacy[records[row['source_key']]['batch_id']] += plan['legacy']
        load=shipping._stage(pos[po_id],form,releasing_positions=released_positions,
            releasing_legacy=released_legacy,prepared_positions=prepared_positions)
        load.confirmation_id=operation.id
        targets={p.allocation_id:p for line in load.lines for p in line.picks}
        for row in members:
            plan=plans.get(row['prepared_pick_id'])
            if not plan:continue
            transfer=PreparedPickTransfer(source_pick_id=plan['pick'].id,target_pick_id=targets[row['allocation_id']].id,
                ready_release_id=plan['release'].id,qty=plan['qty'])
            plan['pick'].transfers.append(transfer)
            db.session.flush([transfer])
            for source_position,qty in plan['positions']:
                source_position.releases.append(PreparedPositionRelease(transfer_id=transfer.id,qty=qty))
            audit('Prepared stock transferred to confirmed dispatch',transfer,
                after=dict(source_pick=str(plan['pick'].id),target_pick=str(targets[row['allocation_id']].id),
                    qty=str(plan['qty']),confirmation=str(operation.id)),work_id=plan['line'].work_id)
        db.session.flush()
        loads.append(load)
    # A required pre-dispatch upload needs the permanent load owner. Keep
    # the ordinary staged reservations until the existing detail action.
    if shipping.dispatch_document_required(max(x.created_at for x in loads)):
        audit('Prepared for dispatch documents',operation,after={'load_ids':[str(x.id) for x in loads]})
        response = _result(operation,loads)
        g.flow_dispatch_commit_started = True
        db.session.commit()
        return response
    for po_id,load in zip(po_ids,loads):
        shipping._dispatch(load,pos[po_id],shipping._works(pos[po_id],[line.work_id for line in load.lines]),
                           {'dispatch_date':day},'')
        shipping._log(load,'Shipment dispatched from compact confirmation')
    response = _result(operation,loads)
    audit('Dispatch confirmation completed',operation,
        after={'load_ids':[str(load.id) for load in loads],'source_keys':sorted(keys),'qty':str(sum(totals.values()))})
    g.flow_dispatch_commit_started = True
    db.session.commit()
    # The durable signed outbox was captured in the same commit. Network
    # delivery belongs to the existing worker and cannot roll back this issue.
    return response


@bp.route('/shipping/review',methods=['GET','POST'])
def shipping_review():
    if request.is_json:
        data=request.get_json(silent=True)
        if not isinstance(data,dict):
            raise ValueError('Submit the current dispatch selection.')
    else:
        data=request.values.to_dict()
        data['allocation_id']=request.values.getlist('allocation_id')
        data['prepared_pick_id']=request.values.getlist('prepared_pick_id')
    response=jsonify(review(data))
    response.headers['Cache-Control']='private, no-store'
    return response


@bp.post('/shipping/dispatch')
def shipping_dispatch():
    data=request.get_json(silent=True) if request.is_json else request.form.to_dict()
    response=jsonify(confirm(data))
    response.headers['Cache-Control']='private, no-store'
    return response
