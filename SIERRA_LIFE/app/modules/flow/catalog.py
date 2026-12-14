"""Healthcare's signed product projection, applied only inside Sierra Life.

The canonical local Item and IntercompanyMapping retain their original IDs.
CatalogState is a stream cursor and a review queue, not a second Item master.
Only conflicts retain data necessary for a local retry.
"""
from hashlib import sha256
from hmac import compare_digest
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB

from ...core.audit import add_audit_event
from ...core.delivery_cost_access import is_delivery_cost_label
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
    eligible = db.Column(db.Boolean, nullable=False)
    problem = db.Column(db.String(500))
    pending_data = db.Column(JSONB(none_as_null=True))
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
    'duplicate': ('Code belongs to another item. Correct the code in its original master, then retry.',
                  'الرمز مستخدم لصنف آخر. صحح الرمز في السجل الأصلي ثم أعد المحاولة.'),
    'raw': ('Code belongs to a raw material. Review both item codes. The raw material was left unchanged.',
            'الرمز مستخدم لمادة خام. راجع الرمزين. لم يتم تعديل المادة الخام.'),
    'name': ('Name differs for this code. Check the original product identity and correct the source master.',
             'الاسم مختلف لهذا الرمز. تحقق من هوية المنتج وصحح السجل الأصلي.'),
    'unit': ('Check the Healthcare unit and the saved Life unit. Both must use the same active piece or package code.',
             'راجع وحدة الرعاية الصحية ووحدة المخزون في لايف. يلزم تطابق رمز القطعة أو العبوة الفعّال.'),
    'supplier': ('Supplier identity conflict. Check the Sierra supplier in both workspaces before retrying.',
                 'تعارض هوية المورد. تحقق من مورد سييرا في مساحتي العمل قبل إعادة المحاولة.'),
    'mapping': ('Existing product identity conflicts with the source. Review the original mapping and item history.',
                'هوية المنتج المسجلة تتعارض مع المصدر. راجع الربط وسجل الصنف الأصلي.'),
}


def conflicts(page=1, size=10, keyword=''):
    size=max(1,min(int(size),100))
    data=CatalogState.pending_data['record']
    code,name=data['code'].astext,data['name'].astext
    stmt=select(CatalogState.id,CatalogState.source_id,CatalogState.problem,
                code.label('code'),name.label('name')).where(CatalogState.problem.is_not(None))
    if keyword:
        stmt=stmt.where(or_(code.icontains(keyword[:300],autoescape=True),
                            name.icontains(keyword[:300],autoescape=True)))
    total=db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows=db.session.execute(stmt.order_by(CatalogState.id).offset((max(1,int(page))-1)*size).limit(size)) if total else []
    return [dict(id=str(r.id),code=r.code,name=r.name,problem=tr(*_ERRORS[r.problem]),
                 external_id=str(r.source_id)) for r in rows], total


def _positive(x):
    return isinstance(x,str) and x.isascii() and x.isdigit() and len(x)<=19 and 0<int(x)<=9223372036854775807 and str(int(x))==x


def _string(x,n):
    return isinstance(x,str) and 0<len(x)<=n and bool(x.strip()) and '\x00' not in x


def _validate_records(records,suppliers):
    if not isinstance(records,list) or not 1<=len(records)<=250 or not isinstance(suppliers,dict):
        raise ValueError('Invalid product page.')
    ids=set()
    codes=set()
    wanted=set()
    for row in records:
        if (not isinstance(row,dict) or not _positive(row.get('id')) or row['id'] in ids
                or type(row.get('eligible')) is not bool):
            raise ValueError('Missing or repeated source item.')
        ids.add(row['id'])
        if not row['eligible']:
            if set(row)!={'id','eligible'}:
                raise ValueError('A withdrawal must contain only its identity.')
            continue
        if (set(row)!={'id','eligible','name','unit','code','supplier','active'}
                or not _string(row['name'],300) or is_delivery_cost_label(row['name'])
                or not _string(row['code'],100) or row['code'] in codes
                or not isinstance(row['unit'],str) or row['unit'] not in ORDER_UNITS
                or not _positive(row['supplier']) or type(row['active']) is not bool):
            raise ValueError('Invalid Healthcare product, unit or canonical supplier.')
        wanted.add(row['supplier'])
        codes.add(row['code'])
    if wanted!=set(suppliers):
        raise ValueError('Invalid Healthcare supplier references.')
    for entry in suppliers.values():
        if (not isinstance(entry,dict) or set(entry)!={'key','name','email'}
                or not _string(entry['name'],300) or 'sierra' not in entry['name'].casefold()
                or not _string(entry['key'],300) or not _string(entry['email'],255)):
            raise ValueError('Incomplete Sierra supplier details.')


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


def _suppliers(peer,suppliers):
    """Match as in signed PO intake. Do not overwrite a native supplier."""
    if not suppliers:
        return {}
    mapped=_mapped(peer,'suppliers',[int(k) for k in suppliers])
    rows=list(db.session.scalars(select(Supplier).where(or_(Supplier.id.in_(mapped.values()),
                  Supplier.identity_key.in_([v['key'] for v in suppliers.values()])))
                  .order_by(Supplier.id).with_for_update()))
    by_id={s.id:s for s in rows}
    by_key={s.identity_key:s for s in rows}
    owners=_owners('suppliers',list(by_id))
    ready={}
    new=[]
    for key,data in suppliers.items():
        external=int(key)
        if external in mapped:
            if mapped[external] in by_id:
                ready[key]=by_id[mapped[external]]
            continue
        match=by_key.get(data['key'])
        if match:
            if match.id not in owners:
                ready[key]=match
                _bind(peer,'suppliers',external,match.id)
                owners[match.id]=(peer,external)
            continue
        new.append((key,data))
    refs=reserve_serial_references('SUP',len(new))
    for ref,(key,data) in zip(refs,new):
        row=Supplier(supplier_ref=ref,name=data['name'],identity_key=data['key'],email=data['email'])
        ready[key]=row
        db.session.add(row)
    db.session.flush()
    for key,_ in new:
        _bind(peer,'suppliers',int(key),ready[key].id)
    return ready


def _problem(row,match,mapped,slot,profile,owners,peer,unit_id,proof,manufacturer):
    ext=int(row['id'])
    if profile and profile.kind=='RAW':
        return 'raw'
    if not manufacturer:
        return 'supplier'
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
        if match.uom_id!=unit_id or match.uom_correction_required:
            # The older signed PO intake could create a unit-less placeholder.
            # Only an unclassified, provably signed mirror can receive its
            # first unit. Never replace a chosen unit or a saved legacy value.
            unassigned=(not profile and not match.uom_id and not match.uom_legacy_value)
            units=proof.get((ext,match.id),set())
            legacy_piece=bool(mapped and not units and row['unit']=='H87')
            if not unassigned or not (legacy_piece or units=={row['unit']}):
                return 'unit'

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


def _sync(peer,revision,records,suppliers,*,retry=False):
    from .orders import revalidate
    # Last writer wins per source ID, never per page. A delayed delivery can
    # still supply an unrelated product missing from a newer page.
    entries={int(v['id']):v for v in records}
    prior={p.source_id:p for p in db.session.scalars(select(CatalogState).where(
        CatalogState.source_instance==peer,CatalogState.source_id.in_(entries)).with_for_update())}
    entries={k:v for k,v in entries.items() if retry or k not in prior or prior[k].revision<revision}
    if not entries:
        return {}
    used={v['supplier'] for v in entries.values() if v['eligible']}
    suppliers_by_key=_suppliers(peer,{k:suppliers[k] for k in used})
    mapped=_mapped(peer,'items',list(entries))
    codes={row['code'] for row in entries.values() if row['eligible']}
    rows=list(db.session.scalars(select(Item).where(or_(Item.id.in_(mapped.values()),Item.item_code.in_(codes)))
                                      .order_by(Item.id).with_for_update()))
    by_code={row.item_code:row for row in rows}
    by_id={row.id:row for row in rows}
    owners=_owners('items',list(by_id))
    profiles={obj.item_id:obj for obj in db.session.scalars(select(FactoryItem).where(
        FactoryItem.item_id.in_(by_id)).with_for_update())}
    units=dict(db.session.execute(select(MeasurementUnit.code,MeasurementUnit.id).where(
        MeasurementUnit.code.in_({r['unit'] for r in entries.values() if r['eligible']}),
        MeasurementUnit.is_active,MeasurementUnit.kind=='STANDARD')
        .order_by(MeasurementUnit.id).with_for_update(read=True)).all())
    unknown={i.id for i in rows if not i.uom_id}
    proof={}
    if unknown:
        for ext,item_id,unit in db.session.execute(select(
                SourceLine.source_item_id,SourceLine.item_id,SourceLine.uom)
                .where(SourceLine.source_instance==peer,SourceLine.source_item_id.in_(entries),
                       SourceLine.item_id.in_(unknown),~SourceLine.conflict).distinct()):
            proof.setdefault((ext,item_id),set()).add(_canonical_unit(unit))
    changed=[]
    created=[]
    configured=[]
    issues={}
    for ext,data in entries.items():
        own=mapped.get(ext)
        slot=by_code.get(data.get('code'))
        item=by_id.get(own) if own is not None else slot
        profile=profiles.get(item.id) if item else None
        state=prior.get(ext)
        if state is None:
            state=CatalogState(source_instance=peer,source_id=ext)
            db.session.add(state)
        state.eligible=data['eligible']
        state.revision=revision
        state.updated_at=utcnow()
        state.problem=state.pending_data=None
        if not state.eligible:
            # Never bind or create by a withdrawn item's former name/code.
            if item and (not profile or profile.kind!='RAW'):
                state.item_id=item.id
                if item.is_active:
                    item.is_active=False
                    item.updated_at=utcnow()
                    changed.append((ext,item))
            continue
        manufacturer=suppliers_by_key.get(data['supplier'])
        unit_id=units.get(data['unit'])
        error=_problem(data,item,own,slot,profile,owners,peer,unit_id,proof,manufacturer)
        if state.item_id and state.item_id!=own:
            error='mapping'
        if error:
            # Review is durable even if other products on this page succeeded.
            # Do not assign an incompatible candidate as the permanent Item.
            state.problem=issues[ext]=error
            state.pending_data={'record':data,'supplier':suppliers[data['supplier']]}
            if own and item and (not profile or profile.kind!='RAW'):
                state.item_id=own
            continue
        if not item:
            item=Item(manufacturer=manufacturer.name,supplier_id=manufacturer.id)
            created.append(item)
            db.session.add(item)
        original=(item.item_code,item.item_name,item.uom_id,item.is_active)
        current=(data['code'],data['name'],unit_id,data['active'])
        if original!=current:
            item.item_code,item.item_name,item.uom_id,item.is_active=current
            item.uom_correction_required=False
            item.updated_at=utcnow()
        if original!=current or not own or not profile or retry:
            changed.append((ext,item))
        configured.append((state,ext,item,own,profile))
    # Reserve the references before flushing unsaved Items.
    with db.session.no_autoflush:
        for item,ref in zip(created,reserve_serial_references('ITM',len(created))):
            item.item_ref=ref
    db.session.flush()
    for state,ext,item,own,profile in configured:
        state.item_id=item.id
        if not own:
            _bind(peer,'items',ext,item.id)
        if not profile:
            db.session.add(FactoryItem(item_id=item.id,kind='FINISHED'))
    db.session.flush()
    _resolve_setup_placeholders(peer,{ext:(item,entries[ext]['unit']) for _,ext,item,own,_ in configured if not own})
    add_audit_event(module='factory',action='catalog_retry' if retry else 'catalog_received',
        entity_type='flow_catalog_state',summary='Healthcare finished-product changes processed.',
        metadata=dict(source=peer,revision=str(revision),created=[str(i.id) for i in created],
                      items={str(ext):str(i.id) for ext,i in changed},
                      conflicts={str(ext):msg for ext,msg in issues.items()}))
    if changed:
        revalidate({item.id for _,item in changed})
    return issues


def retry_conflict(id):
    """Recheck only the previously signed, unresolved row against live masters."""
    serialize()
    peer=db.session.scalar(select(IntercompanyPeer.instance_id).where(
        IntercompanyPeer.workspace=='healthcare').with_for_update(read=True))
    state=db.session.scalar(select(CatalogState).where(CatalogState.id==id,
        CatalogState.source_instance==peer, CatalogState.problem.is_not(None)).with_for_update())
    if not peer or not state:
        raise ValueError(tr('The conflict has changed. Review the list again.',
                            'تغير التعارض. راجع القائمة مرة أخرى.'))
    record=state.pending_data['record']
    suppliers={record['supplier']:state.pending_data['supplier']}
    _validate_records([record],suppliers)
    issues=_sync(peer,state.revision,[record],suppliers,retry=True)
    if issues:
        raise ValueError(tr(*_ERRORS[issues[state.source_id]]))
    return state.item_id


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
    _validate_records(event['records'],event['suppliers'])
    session.info['integration_suppress']=True
    _sync(peer,revision,event['records'],event['suppliers'])
    session.add(IntercompanyInbox(source_instance=peer,event_id=event_id,stream=stream,
                                  revision=revision,payload_sha256=digest))
    session.commit()
    return {'status':'delivered','event_id':event_id}

