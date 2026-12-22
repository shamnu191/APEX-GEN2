"""Healthcare's signed product projection, applied only inside Sierra Life.

The canonical local Item and IntercompanyMapping retain their original IDs.
CatalogState is a stream cursor and a review queue, not a second Item master.
Only conflicts retain data necessary for a local retry.
"""
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB

from ...core.audit import add_audit_event
from ...core.references import reserve_serial_references
from ...core.timezone import utcnow
from ...extensions import db
from ...independent import integration
from ...independent.database import database_identity, target
from ...independent.models import IntercompanyInbox, IntercompanyMapping, IntercompanyPeer
from ..items.models import Item, MeasurementUnit
from ..items.units import clean_name
from ..suppliers.models import Supplier
from .bridge import SourceLine
from .common import serialize, tr
from .master_models import FactoryItem
from .order_units import PACK_CODES

ORDER_UNITS = PACK_CODES | {'H87'}


def _canonical_unit(code):
    # Older signed Healthcare order snapshots carried the PCS alias.
    return 'H87' if code=='PCS' else code


class CatalogState(db.Model):
    __tablename__ = 'flow_catalog_state'
    __table_args__ = (db.UniqueConstraint('source_instance','source_id'),
                      db.Index('ix_flow_catalog_problems','id',postgresql_where=db.text('problem IS NOT NULL')))
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    source_instance = db.Column(db.String(36), nullable=False)
    source_id = db.Column(db.BigInteger, nullable=False)
    item_id = db.Column(db.BigInteger, db.ForeignKey('items.id'), unique=True)
    revision = db.Column(db.BigInteger, nullable=False)
    source_active = db.Column(db.Boolean)
    verified_at = db.Column(db.DateTime(timezone=True))
    eligible = db.Column(db.Boolean, nullable=False)
    problem = db.Column(db.String(500))
    pending_data = db.Column(JSONB(none_as_null=True))
    last_result = db.Column(db.String(16))
    resolved_at = db.Column(db.DateTime(timezone=True))
    retry_at = db.Column(db.DateTime(timezone=True))
    retry_count = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


def linked(item_id):
    """Exclude source-owned, unclassified procurement mirrors from raw adoption."""
    return or_(exists(select(IntercompanyMapping.id).where(IntercompanyMapping.table_name=='items',
                   IntercompanyMapping.local_id==item_id)),
               exists(select(CatalogState.id).where(CatalogState.item_id==item_id)),
               exists(select(SourceLine.id).where(SourceLine.item_id==item_id)))


def can_configure(item_id):
    return bool(db.session.scalar(select(Item.id).outerjoin(CatalogState,CatalogState.item_id==Item.id)
        .where(Item.id==item_id, Item.is_active, CatalogState.problem.is_(None),
               or_(CatalogState.id.is_(None), CatalogState.eligible))))


_ERRORS = {
    'duplicate': ('Code belongs to another item. Updates resume automatically when the source code changes.',
                  'الرمز مستخدم لصنف آخر. تُستأنف التحديثات تلقائياً عند تغير رمز المصدر.'),
    'raw': ('Code belongs to a raw material. Review both item codes. The raw material was left unchanged.',
            'الرمز مستخدم لمادة خام. راجع الرمزين. لم يتم تعديل المادة الخام.'),
    'name': ('Name differs for this code. Check the original product identity and correct the source master.',
             'الاسم مختلف لهذا الرمز. تحقق من هوية المنتج وصحح السجل الأصلي.'),
    'unit': ('The signed order unit is unavailable in Life. Automatic retries continue.',
             'وحدة الطلب الموثقة غير متاحة في لايف. تستمر إعادة المحاولة تلقائيًا.'),
    'unverified': ('This code exists without a verified signed product link. Review the original item identity.',
                   'هذا الرمز موجود دون رابط موثق للصنف. راجع هوية الصنف الأصلي.'),
    'mapping': ('Existing product identity conflicts with the source. Review the original mapping and item history.',
                'هوية المنتج المسجلة تتعارض مع المصدر. راجع الربط وسجل الصنف الأصلي.'),
}


def recovery_counts():
    """One current outcome per signed source ID, independent of UI pagination."""
    rows=db.session.execute(select(CatalogState.last_result,
        CatalogState.problem.is_not(None).label('blocked'),func.count().label('total'),
        func.count(CatalogState.resolved_at).label('resolved'))
        .join(IntercompanyPeer,IntercompanyPeer.instance_id==CatalogState.source_instance)
        .where(IntercompanyPeer.workspace=='healthcare')
        .group_by(CatalogState.last_result,CatalogState.problem.is_not(None)))
    counts={k:0 for k in ('scanned','created','updated','current','deactivated','resolved','retrying','unresolved')}
    for row in rows:
        if row.last_result:
            counts['scanned']+=row.total
        counts['resolved']+=row.resolved
        if row.last_result in counts:
            counts[row.last_result]+=row.total
        elif row.blocked:
            counts['retrying']+=row.total
    return counts


def conflicts(page=1, size=10, keyword=''):
    size=max(1,min(int(size),100))
    data=CatalogState.pending_data['record']
    code,name=data['code'].astext,data['name'].astext
    stmt=select(CatalogState.id,CatalogState.source_id,CatalogState.problem,CatalogState.last_result,
                code.label('code'),name.label('name')).join(
                IntercompanyPeer,IntercompanyPeer.instance_id==CatalogState.source_instance).where(
                IntercompanyPeer.workspace=='healthcare',CatalogState.problem.is_not(None))
    if keyword:
        stmt=stmt.where(or_(code.icontains(keyword[:300],autoescape=True),
                            name.icontains(keyword[:300],autoescape=True)))
    total=db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows=db.session.execute(stmt.order_by(CatalogState.id).offset((max(1,int(page))-1)*size).limit(size)) if total else []
    return [dict(id=str(r.id),code=r.code,name=r.name,problem=tr(*_ERRORS[r.problem]) if r.last_result else
                 tr('Waiting for an updated signed Healthcare record.', 'بانتظار تحديث موثّق من الرعاية الصحية.'),
                 external_id=str(r.source_id)) for r in rows], total


def _positive(x):
    return isinstance(x,str) and x.isascii() and x.isdigit() and len(x)<=19 and 0<int(x)<=9223372036854775807 and str(int(x))==x


def _string(x,n):
    return isinstance(x,str) and 0<len(x)<=n and bool(x.strip()) and '\x00' not in x


def _validate_records(records,*,legacy=False):
    if not isinstance(records,list) or not 1<=len(records)<=250:
        raise ValueError('Invalid product page.')
    ids=set()
    codes=set()
    fields={'id','eligible','name','unit','code','active'}
    if legacy:
        fields.add('supplier')
    for row in records:
        if (not isinstance(row,dict) or not _positive(row.get('id')) or row['id'] in ids
                or type(row.get('eligible')) is not bool):
            raise ValueError('Missing or repeated source item.')
        ids.add(row['id'])
        if not row['eligible']:
            if set(row)!={'id','eligible'}:
                raise ValueError('A withdrawal must contain only its identity.')
            continue
        if (set(row)!=fields or not _string(row['name'],300)
                or not _string(row['code'],100) or row['code'] in codes
                or not isinstance(row['unit'],str) or row['unit'] not in ORDER_UNITS
                or type(row['active']) is not bool):
            raise ValueError('Invalid Healthcare product or order unit.')
        codes.add(row['code'])


def _mapped(peer,table,source_ids):
    return dict(db.session.execute(select(IntercompanyMapping.external_id,IntercompanyMapping.local_id)
            .where(IntercompanyMapping.origin_instance==peer,IntercompanyMapping.table_name==table,
                   IntercompanyMapping.external_id.in_(source_ids))).all())


def _owners(table,ids):
    return {i:(origin,external) for i,origin,external in db.session.execute(
        select(IntercompanyMapping.local_id,IntercompanyMapping.origin_instance,IntercompanyMapping.external_id)
        .where(IntercompanyMapping.table_name==table,IntercompanyMapping.local_id.in_(ids)))}


def _bind(peer,table,source,local):
    db.session.add(IntercompanyMapping(origin_instance=peer,table_name=table,
                                       external_id=source,local_id=local))


def _free_refs(column, prefix, count):
    """Preserve old serial values, including imported values above the counter."""
    values=[]
    while len(values)<count:
        candidates=reserve_serial_references(prefix,count-len(values))
        existing=set(db.session.scalars(select(column).where(column.in_(candidates))))
        values.extend(ref for ref in candidates if ref not in existing)
    return values


def _local_supplier():
    """Satisfy the required local FK only for new products.

    Catalog delivery holds the factory serialization lock. Use one local
    manufacturer, regardless of purchasing status. On an empty installation
    create a single inactive internal record that cannot route a new PO.
    Existing item suppliers and purchasing mappings stay untouched.
    """
    key='apex:internal:life-finished-products'
    internal=Supplier.identity_key==key
    supplier=db.session.scalar(select(Supplier).where(or_(internal,
        func.lower(func.btrim(Supplier.name))=='sierra life'))
        .order_by(internal.desc(),Supplier.id).limit(1).with_for_update(read=True))
    if not supplier:
        supplier=Supplier(supplier_ref=_free_refs(Supplier.supplier_ref,'SUP',1)[0],
            identity_key=key,name='Sierra Life',email='',is_active=False,is_sierra_factory=False)
        db.session.add(supplier)
        db.session.flush()
        add_audit_event(module='factory',action='catalog_internal_supplier',
            entity_type='suppliers',entity_id=supplier.id,
            summary='Created the internal Life supplier for new Healthcare products.')
    return supplier


def _problem(row,match,mapped,slot,profile,owners,peer,unit_id):
    ext=int(row['id'])
    if profile and profile.kind=='RAW':
        return 'raw'
    if not unit_id:
        return 'unit'
    if mapped and not match:
        return 'mapping'
    if slot and (not match or slot.id!=match.id):
        return 'duplicate'
    if match:
        if owners.get(match.id,(peer,ext))!=(peer,ext):
            return 'mapping'
        if not mapped and (match.item_code!=row['code'] or clean_name(match.item_name)!=clean_name(row['name'])):
            return 'name'


def _resolve_setup_placeholders(peer,bound):
    """Resolve blocked, never-verified PO mirrors after a code clash is fixed.

    0309 retained a mandatory local item FK even for an incompatible same-code
    record. Only a new verified binding to the *same signed source ID*, with
    the exact original code, name and authenticated unit, can resolve one. No order
    identity, issued quantity, reviewed work or original master is rewritten.
    """
    if not bound:
        return
    from ...independent.models import LifeCustomerOrder
    from ..procurement.models import PurchaseOrderLine as Line, PurchaseOrderDispatchLine, SupplierResponseLine
    from .models import Work, Change
    stmt=(select(SourceLine,Work,Line).select_from(SourceLine)
        .join(Work,Work.po_line_id==SourceLine.po_line_id)
        .join(Line,Line.id==SourceLine.po_line_id)
        .join(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==Line.purchase_order_id)
        .join(IntercompanyMapping,and_(IntercompanyMapping.origin_instance==peer,
            IntercompanyMapping.table_name=='purchase_order_lines',
            IntercompanyMapping.external_id==SourceLine.source_line_id,IntercompanyMapping.local_id==Line.id))
        .where(SourceLine.source_instance==peer,LifeCustomerOrder.source_instance==peer,
               SourceLine.source_item_id.in_(bound), ~SourceLine.verified,
               SourceLine.uom.in_(ORDER_UNITS | {'PCS'}),Line.purchase_order_id==SourceLine.po_id,
               Work.po_id==SourceLine.po_id,Work.item_id==SourceLine.item_id,Line.item_id==Work.item_id,
               Work.status=='SETUP',Work.confirmed==0,Work.produced==0,Work.child_id.is_(None),
               Work.bom_id.is_(None), Work.pack_rate_id.is_(None),
               ~exists(select(Change.id).where(Change.work_id==Work.id)),
               ~exists(select(SupplierResponseLine.id).where(SupplierResponseLine.purchase_order_line_id==Line.id)),
               ~exists(select(PurchaseOrderDispatchLine.id).where(PurchaseOrderDispatchLine.purchase_order_line_id==Line.id)))
        .order_by(SourceLine.id).with_for_update(of=(SourceLine,Work,Line)))
    for source,work,line in db.session.execute(stmt):
        item,unit=bound[source.source_item_id]
        if (_canonical_unit(source.uom)!=unit or source.item_id==item.id or item.item_code!=source.item_code or
                clean_name(item.item_name)!=clean_name(source.item_name)):
            continue
        previous=source.item_id
        # This is a local projection correction, never a new outbound order.
        db.session.info['integration_suppress']=True
        source.conflict=False
        line.item_id=work.item_id=source.item_id=item.id
        add_audit_event(module='factory',action='catalog_mirror_resolved',entity_type='flow_source_line',
            entity_id=source.id,summary='Unverified setup placeholder resolved against its signed item.',
            metadata=dict(source=peer,source_item=str(source.source_item_id),line=str(line.id),
                          previous_item=str(previous),item=str(item.id)))


def _sync(peer,revision,records,*,retry=False):
    from .orders import revalidate
    # Revision is fenced per original signed item, never per page. A delayed
    # page can still supply an unrelated product missing from newer pages.
    entries={int(v['id']):v for v in records}
    prior={p.source_id:p for p in db.session.scalars(select(CatalogState).where(
        CatalogState.source_instance==peer,CatalogState.source_id.in_(entries)).with_for_update())}
    if retry:
        entries={k:v for k,v in entries.items() if k in prior and prior[k].revision==revision and prior[k].problem}
    else:
        entries={k:v for k,v in entries.items() if k not in prior or prior[k].revision<revision}
    if not entries:
        return {}
    local_supplier=None
    mapped=_mapped(peer,'items',list(entries))
    codes={row['code'] for row in entries.values() if row['eligible']}
    # A verified signed order line or previous catalog link can reconstruct
    # a missing shared item link. Code/name matches alone prove no ownership.
    evidence={k:set() for k in entries}
    signed_units={}
    for ext,item_id,unit,verified in db.session.execute(select(
            SourceLine.source_item_id,SourceLine.item_id,SourceLine.uom,SourceLine.verified)
            .where(SourceLine.source_instance==peer,SourceLine.source_item_id.in_(entries),
                   ~SourceLine.conflict).distinct()):
        signed_units.setdefault((ext,item_id),set()).add(_canonical_unit(unit))
        if verified:
            evidence[ext].add(item_id)
    for ext in entries:
        if ext in mapped:
            evidence[ext].add(mapped[ext])
        if ext in prior and prior[ext].item_id:
            evidence[ext].add(prior[ext].item_id)
    ids={i for known in evidence.values() for i in known}
    rows=list(db.session.scalars(select(Item).where(or_(Item.id.in_(ids),Item.item_code.in_(codes)))
                                      .order_by(Item.id).with_for_update()))
    by_code={row.item_code:row for row in rows}
    by_id={row.id:row for row in rows}
    owners=_owners('items',list(by_id))
    claims={}
    for item_id,origin,ext in db.session.execute(select(CatalogState.item_id,CatalogState.source_instance,
            CatalogState.source_id).where(CatalogState.item_id.in_(by_id))):
        claims.setdefault(item_id,set()).add((origin,ext))
    for ext,known in evidence.items():
        for item_id in known:
            claims.setdefault(item_id,set()).add((peer,ext))
    profiles={obj.item_id:obj for obj in db.session.scalars(select(FactoryItem).where(
        FactoryItem.item_id.in_(by_id)).with_for_update())}
    units=dict(db.session.execute(select(MeasurementUnit.code,MeasurementUnit.id).where(
        MeasurementUnit.code.in_({r['unit'] for r in entries.values() if r['eligible']}),
        MeasurementUnit.is_active,MeasurementUnit.kind=='STANDARD')
        .order_by(MeasurementUnit.id).with_for_update(read=True)).all())
    changed,created,configured=[],[],[]
    issues,repairs={},{}
    resolved=[]
    now=utcnow()
    for ext,data in entries.items():
        known=evidence[ext]
        own=next(iter(known),None)
        slot=by_code.get(data.get('code'))
        item=by_id.get(own) if own is not None else slot
        profile=profiles.get(item.id) if item else None
        state=prior.get(ext)
        if state is None:
            state=CatalogState(source_instance=peer,source_id=ext)
            db.session.add(state)
        was_blocked=state.problem
        state.eligible=data['eligible']
        state.source_active=data.get('active')
        state.verified_at=utcnow()
        state.revision=revision
        state.updated_at=now
        state.problem=state.pending_data=state.retry_at=None
        error=None
        if len(known)>1 or (own and not item) or (item and (
                claims.get(item.id,set())-{(peer,ext)} or owners.get(item.id,(peer,ext))!=(peer,ext))):
            error='mapping'
        if not state.eligible:
            # Never bind or create by a withdrawn item's former name/code.
            if own and item and not error and (not profile or profile.kind!='RAW'):
                state.item_id=item.id
                if item.is_active:
                    item.is_active=False
                    item.updated_at=now
                    changed.append((ext,item))
            state.last_result='deactivated' if state.item_id else 'current'
            state.retry_count=0
            continue
        unit_id=units.get(data['unit'])
        error=error or _problem(data,item,own,slot,profile,owners,peer,unit_id)
        if not error and item and not own:
            # A newly issued PO may precede its catalog page and create a
            # required, unclassified local FK with no chosen UOM. Only that
            # specific signed placeholder is eligible for first assignment.
            if (profile or item.uom_id or not item.uom_correction_required or
                    signed_units.get((ext,item.id))!={data['unit']}):
                error='unverified'
        if error:
            state.problem=issues[ext]=error
            state.pending_data={'record':data}
            state.retry_count=(state.retry_count or 0)+1 if retry else 0
            state.retry_at=now+timedelta(seconds=min(3600,30*2**min(state.retry_count,7)))
            state.last_result=('retrying' if error=='unit' and
                               state.retry_count<2 else 'unresolved')
            state.resolved_at=None
            continue
        if was_blocked:
            resolved.append(str(ext))
            state.resolved_at=now
        state.retry_count=0
        if not item:
            if local_supplier is None:
                local_supplier=_local_supplier()
            item=Item(supplier_id=local_supplier.id,manufacturer=local_supplier.name)
            created.append(item)
            db.session.add(item)
        # Only these fields are source-owned. Order UOM is independent of
        # content weight, manufacturing units, BOM versions and PO snapshots.
        original=(item.item_code,item.item_name,item.uom_id,item.is_active)
        current=(data['code'],data['name'],unit_id,data['active'])
        if item.id and (item.uom_id!=unit_id or ext not in mapped):
            repairs[str(ext)]={'item':str(item.id),'old_order_unit_id':str(item.uom_id) if item.uom_id else None,
                               'order_unit_id':str(unit_id),'restored_item_link':ext not in mapped}
        amended=original!=current or item.uom_correction_required
        if amended:
            item.item_code,item.item_name,item.uom_id,item.is_active=current
            item.uom_correction_required=False
            item.updated_at=now
        updated=amended or ext not in mapped or not profile
        if updated or was_blocked:
            changed.append((ext,item))
        state.last_result=('deactivated' if not data['active'] else 'created' if not item.id
                           else 'updated' if updated else 'current')
        configured.append((state,ext,item,profile))
    with db.session.no_autoflush:
        for item,ref in zip(created,_free_refs(Item.item_ref,'ITM',len(created))):
            item.item_ref=ref
    db.session.flush()
    for state,ext,item,profile in configured:
        state.item_id=item.id
        if ext not in mapped:
            _bind(peer,'items',ext,item.id)
        if not profile:
            db.session.add(FactoryItem(item_id=item.id,kind='FINISHED'))
    db.session.flush()
    _resolve_setup_placeholders(peer,{ext:(item,entries[ext]['unit']) for _,ext,item,_ in configured if ext not in mapped})
    if changed or not retry:
        add_audit_event(module='factory',action='catalog_retry' if retry else 'catalog_received',
            entity_type='flow_catalog_state',summary='Healthcare finished-product changes processed.',
            metadata=dict(source=peer,revision=str(revision),created=[str(i.id) for i in created],
                          items={str(ext):str(i.id) for ext,i in changed},resolved=resolved,repairs=repairs,
                          reason='Applied signed Healthcare product identities and order data.',
                          conflicts={str(ext):msg for ext,msg in issues.items()}))
    if changed:
        revalidate({item.id for _,item in changed})
    return issues


def retry_pending(limit=20):
    """Retry only the latest authenticated blocked records, in bounded pages."""
    if target()!='life':
        return 0
    peer=db.session.scalar(select(IntercompanyPeer.instance_id).where(IntercompanyPeer.workspace=='healthcare'))
    due=select(CatalogState).where(CatalogState.source_instance==peer,
        CatalogState.problem.is_not(None),CatalogState.retry_at<=func.now()).order_by(
        CatalogState.retry_at,CatalogState.id)
    if not peer or not db.session.scalar(due.with_only_columns(CatalogState.id).limit(1)):
        db.session.rollback()
        return 0
    if (peer==database_identity(db.session.connection(),'life') or
            peer!=db.session.scalar(select(IntercompanyPeer.instance_id).where(
            IntercompanyPeer.workspace=='healthcare').with_for_update(read=True)) or
            not db.session.scalar(select(func.pg_try_advisory_xact_lock(309110)))):
        db.session.rollback()
        return 0
    db.session.info['integration_suppress']=True
    pages={}
    for state in db.session.scalars(due.limit(max(1,min(limit,25))).with_for_update(skip_locked=True)):
        pages.setdefault(state.revision,[]).append(state.pending_data['record'])
    for revision,records in sorted(pages.items()):
        _validate_records(records)
        _sync(peer,revision,records,retry=True)
    db.session.commit()
    return sum(len(records) for records in pages.values())


def receive(event,signature):
    if (not isinstance(signature,str) or not compare_digest(integration.sign(event),signature)
            or event.get('protocol')!='catalog-v1' or target()!='life'):
        raise ValueError('Invalid catalog signature or destination.')
    session=db.session()
    here=database_identity(session.connection(),'life')
    peer=session.scalar(select(IntercompanyPeer.instance_id).where(
        IntercompanyPeer.workspace=='healthcare').with_for_update(read=True))
    stream=f'{peer}:finished-products'
    revision=event['revision']
    event_id=event['event_id']
    if (not peer or here==peer or event['source']!='healthcare' or event['destination']!='life'
            or event['source_instance']!=peer or event['destination_instance']!=here
            or event['stream']!=stream or not isinstance(event_id,str) or str(UUID(event_id))!=event_id
            or type(revision) is not int or not 1<=revision<=9223372036854775807):
        raise ValueError('Check catalog source, pairing and revision.')
    serialize()
    digest=sha256(integration.canonical(event)).hexdigest()
    previous=session.scalar(select(IntercompanyInbox).where(or_(
        IntercompanyInbox.event_id==event_id,
        and_(IntercompanyInbox.source_instance==peer,IntercompanyInbox.stream==stream,
             IntercompanyInbox.revision==revision))))
    if previous:
        if previous.payload_sha256!=digest:
            raise ValueError('A catalog identity cannot be replayed with changed data.')
        session.rollback()
        return {'status':'duplicate','event_id':event_id}
    version=event.get('catalog_version',1)
    if type(version) is not int or version not in (1,2,3,4):
        raise ValueError('Unknown Healthcare catalog version.')
    if version!=4: _validate_records(event['records'],legacy=version<3)
    session.info['integration_suppress']=True
    receipt = None
    if version==4:
        _sync_raw(peer,revision,event['records'])
        # Keep signed proof with this exact source revision. Never assign a
        # new manufacturing unit to an already configured Life material.
        proof = {}
        for row in event['records']:
            prior = row.get('corrected_labels')
            if row.get('eligible') and row.get('unit') and prior:
                if not isinstance(prior, list) or not all(isinstance(v, str) and v for v in prior):
                    raise ValueError('Invalid raw label history.')
                proof[str(int(row['id']))] = [row['unit'], prior]
        if proof:
            receipt = {'stock_labels': proof}
    elif version==3:
        _sync(peer,revision,event['records'])
    else:
        # Old pages used incompatible supplier filters or combined the item
        # and supplier status. Retain the receipt without replaying them. The
        # migration queues an authoritative signed refresh for each item.
        add_audit_event(module='factory',action='catalog_refresh_pending',
            entity_type='flow_catalog_state',summary='Legacy product page retained pending authenticated refresh.',
            metadata=dict(source=peer,revision=str(revision),event=event_id))
    session.add(IntercompanyInbox(source_instance=peer,event_id=event_id,stream=stream,
                                  revision=revision,payload_sha256=digest,result_payload=receipt))
    session.commit()
    return {'status':'delivered','event_id':event_id}


def _sync_raw(peer,revision,records):
    from sqlalchemy import text
    session=db.session
    if not isinstance(records,list) or not 1<=len(records)<=100:
        raise ValueError('Invalid raw page')
    units=dict(session.execute(select(MeasurementUnit.code,MeasurementUnit.id).where(
        MeasurementUnit.code.in_([r.get('unit') for r in records if r.get('unit')]),
        MeasurementUnit.kind=='STANDARD',MeasurementUnit.is_active)).all())
    touched=[]
    suppliers={}
    ids=[int(r['id']) for r in records]
    supplier_ids=[int(r['supplier']) for r in records if r['eligible']]
    mapped=_mapped(peer,'suppliers',supplier_ids)
    raw_suppliers=_mapped(peer,'raw_suppliers',supplier_ids)
    mapped.update(raw_suppliers)
    links={r.healthcare_item_id:r for r in session.execute(text("""
        SELECT healthcare_item_id,life_item_id,source_revision FROM raw_links
        WHERE healthcare_instance=:peer AND healthcare_item_id=ANY(:ids)
        ORDER BY healthcare_item_id FOR UPDATE"""),dict(peer=peer,ids=ids))}
    items=list(session.scalars(select(Item).where(or_(
        Item.id.in_([r.life_item_id for r in links.values()]),
        Item.item_code.in_([r['code'] for r in records if r['eligible']])
    )).order_by(Item.id).with_for_update()))
    by_id={r.id:r for r in items}
    by_code={r.item_code:r for r in items}
    new_count=sum(r['eligible'] and int(r['id']) not in links and r['code'] not in by_code for r in records)
    refs=_free_refs(Item.item_ref,'ITM',new_count)
    for row in records:
        source=int(row['id'])
        args=dict(peer=peer,source=source,rev=revision)
        link=links.get(source)
        if link and link.source_revision>=revision:
            continue
        item=by_id[link.life_item_id] if link else None
        if not row['eligible']:
            if item:
                item.is_active=False
                session.execute(text("UPDATE raw_links SET source_revision=:rev WHERE life_item_id=:local"),dict(args,local=item.id))
            continue
        external=int(row['supplier'])
        key=f'apex:raw:{peer}:{external}'
        supplier=suppliers.get(external)
        if not supplier:
            sid=mapped.get(external)
            supplier=session.scalar(select(Supplier).where(Supplier.id==sid if sid else Supplier.identity_key==key).with_for_update())
            if not supplier:
                supplier=Supplier(supplier_ref=_free_refs(Supplier.supplier_ref,'SUP',1)[0],
                    identity_key=key,name=row['company'],email=row['email'],is_active=row['enabled'],is_sierra_factory=False)
                session.add(supplier)
                session.flush()
            if session.execute(text("""UPDATE suppliers SET raw_source_revision=:rev
                WHERE id=:id AND raw_source_revision<:rev RETURNING id"""),dict(id=supplier.id,rev=revision)).first():
                supplier.name=row['company']
                supplier.email=row['email']
                supplier.is_active=row['enabled']
            if external not in raw_suppliers:
                _bind(peer,'raw_suppliers',external,supplier.id)
            suppliers[external]=supplier
        code=row['code']
        slot=by_code.get(code)
        if not item and slot and slot.item_name==row['name'] and session.execute(text("""
            SELECT 1 FROM flow_item f WHERE f.item_id=:id AND f.kind='RAW'
            AND NOT EXISTS(SELECT FROM raw_links WHERE life_item_id=:id)"""),dict(id=slot.id)).first():
            item=slot
        if slot and slot!=item or 'sierra life' in row['company'].casefold():
            code=f'{code[:64]}~RAW-{source}'
        if not item:
            item=Item(item_ref=refs.pop(0) if refs else _free_refs(Item.item_ref,'ITM',1)[0],item_code=code,item_name=row['name'],
                      supplier_id=supplier.id,manufacturer=supplier.name,uom_correction_required=True)
            session.add(item)
        item.item_code=code
        item.item_name=row['name']
        item.supplier_id=supplier.id
        item.manufacturer=supplier.name
        item.is_active=row['active']
        unit=units.get(row['unit'])
        if row.get('custom') and row['unit'].startswith('CUS-'):
            unit_key=f"apex:{peer}:{row['unit']}"
            custom=session.scalar(select(MeasurementUnit).where(MeasurementUnit.custom_identity_key==unit_key))
            if not custom:
                custom=MeasurementUnit(code=row['unit'],name=row['custom'],display_label=row['custom']+' — Custom',
                    custom_identity_key=unit_key,kind='CUSTOM',priority=500,is_active=True)
                session.add(custom)
                session.flush()
            unit=custom.id if custom.is_active else None
        if unit and not item.uom_id:
            item.uom_id=unit
            item.uom_correction_required=False
        if not item.id:
            session.flush()
            session.add(FactoryItem(item_id=item.id,kind='RAW'))
        session.flush()
        session.execute(text("""INSERT INTO raw_links(healthcare_instance,healthcare_item_id,life_item_id,unit_code,source_revision)
            VALUES(:peer,:source,:local,:unit,:rev) ON CONFLICT(healthcare_instance,healthcare_item_id)
            DO UPDATE SET source_revision=excluded.source_revision,unit_code=excluded.unit_code"""),
            dict(args,local=item.id,unit=row['unit'] or 'PENDING'))
        touched.append(str(item.id))
    if touched:
        add_audit_event(module='factory',action='raw_catalog',entity_type='raw_links',
            summary='Applied signed Healthcare raw material and supplier changes.',
            metadata=dict(source=peer,revision=str(revision),materials=touched))
