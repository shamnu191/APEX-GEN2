"""Explicit, non-destructive legacy Factory transition with signed review manifests.

Normal Copy Module never invokes this. Source history stays in Healthcare.
Existing mapped/live orders are not overwritten by a historical import.
"""
from collections import Counter
from datetime import datetime, timezone
import hashlib
from sqlalchemy import select,func,text
from sqlalchemy.dialects.postgresql import insert
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User,UserModulePermission,AuditEvent
from SIERRA_LIFE.app.extensions import db as life_db
from SIERRA_LIFE.app.core.models import AuditEvent as LifeAuditEvent
from SIERRA_HEALTHCARE.app.independent.database import business_context
from .transition_support import new_session, verify_pair, ensure_ready, history_snapshot, preserve_history, verify_history
from SIERRA_HEALTHCARE.app.independent.integration import order_graph,_encode,canonical,sign,enqueue_order,dispatch_pending,ALLOWED,fk_target
from SIERRA_LIFE.app.independent.identity import local_actor,grant
from SIERRA_LIFE.app.independent.models import IntercompanyOutbox,IntercompanyMapping,LifeFactoryCutover,LifeFactoryScope,IntercompanyPeer

PLAN_VERSION = 3


class TransitionError(ValueError):
    """Actionable operator error; never an instruction to bypass validation."""


def _fingerprint_value(value):
    # PostgreSQL timestamptz represents an instant; its connection timezone is
    # not a business change. Keep dates/naive timestamps and all values intact.
    if isinstance(value, datetime) and value.utcoffset() is not None:
        value = value.astimezone(timezone.utc)
    return _encode(value)


def _graph_components(graph, acknowledgements=()):
    safe = {
        name: [
            {key: _fingerprint_value(value) for key, value in row.items()}
            if name != 'users' else {'id': row['id']}
            for _, row in sorted(records.items())
        ]
        for name, records in sorted(graph.items())
    }
    # A relational result has no guaranteed order unless requested. Canonical
    # sorting here also protects callers that use a different query plan/order.
    safe['customer_receipt_acknowledgements'] = sorted(
        ({key: _fingerprint_value(value) for key, value in row.items()}
         for row in acknowledgements), key=canonical)
    return safe


def _graph_digest(graph, acknowledgements=()):
    return hashlib.sha256(canonical(_graph_components(graph, acknowledgements))).hexdigest()


def _snapshot(conn, identifier):
    from SIERRA_HEALTHCARE.app.independent.receipts import source_acknowledgements
    graph = order_graph(conn, identifier)
    acknowledgements = source_acknowledgements(conn, identifier)
    components = _graph_components(graph, acknowledgements)
    return graph, {
        'sha256': hashlib.sha256(canonical(components)).hexdigest(),
        'component_sha256': {name: hashlib.sha256(canonical(rows)).hexdigest()
                             for name, rows in components.items()},
        'receipt_acknowledgements': len(acknowledgements),
    }


def _validate_manifest(manifest):
    import hmac
    plan = manifest.get('plan', {})
    signature = manifest.get('signature', '')
    if not isinstance(signature, str) or not hmac.compare_digest(sign(plan), signature):
        raise TransitionError('Transition plan signature is invalid. Use the original signing key and reviewed file.')
    if plan.get('version') != PLAN_VERSION:
        raise TransitionError('This review file uses the old fingerprint format. Keep it for reference and run '
                              'tools/factory_transition.py plan --file factory-review.json, review the new summary, '
                              'then apply with its new digest. Do not reuse the old confirmation digest.')
    core = {key: value for key, value in plan.items() if key != 'digest'}
    if hashlib.sha256(canonical(core)).hexdigest() != plan.get('digest'):
        raise TransitionError('Transition plan digest is invalid. Generate and review a new plan.')
    return plan


def _assert_snapshot(reviewed, current, *, phase, queued=False):
    if current['sha256'] == reviewed['sha256']:
        return
    expected = reviewed.get('component_sha256', {})
    actual = current['component_sha256']
    changed = ', '.join(name for name in sorted(set(expected) | set(actual))
                        if expected.get(name) != actual.get(name)) or 'order graph'
    recovery = ('Keep this manifest and reconcile the source and delivered history before retrying verification. '
                'Do not generate an empty plan to skip these records.' if queued else
                'Nothing was queued. Keep ERP stopped; generate and review a new plan.')
    raise TransitionError(
        f"Healthcare PO ID {reviewed['healthcare_po_id']} changed {phase}: {changed}. "
        f'No cutover was completed. {recovery} Do not edit hashes or bypass the confirmation check.')


def build_plan():
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from SIERRA_HEALTHCARE.app.modules.factory.models import FactorySupplierAccess
    ensure_ready(); pair=verify_pair(); counts=Counter(); orders=[]
    for name in ('healthcare','life'):
        with new_session(name) as s:
            if s.scalar(select(s.info['outbox_model'].id).where(s.info['outbox_model'].acknowledged_at.is_(None)).limit(1)):
                raise ValueError('Deliver or reconcile pending intercompany events before preparing the cutover plan.')
    with new_session('life') as life:
        mapped=set(life.scalars(select(IntercompanyMapping.external_id).where(
            IntercompanyMapping.table_name=='purchase_orders',IntercompanyMapping.origin_instance==pair['healthcare']['instance'])))
    with new_session('healthcare') as source:
        ids=list(source.scalars(select(PurchaseOrder.id).join(Supplier).where(Supplier.name.ilike('%sierra%'),
            PurchaseOrder.issued_version>0).order_by(PurchaseOrder.id).limit(10001)))
        if len(ids)>10000: raise ValueError('More than 10,000 legacy orders require a separately reviewed staged transition.')
        for identifier in ids:
            if identifier in mapped: continue
            graph,fingerprint=_snapshot(source.connection(),identifier)
            per={name:len(rows) for name,rows in graph.items()}
            counts.update(per);orders.append({'healthcare_po_id':identifier,**fingerprint,'counts':per})
        users=[]
        for user in source.scalars(select(User).where(User.is_factory_account.is_(True)).order_by(User.id)):
            permissions=[{'key':p.permission_key,'view':p.can_view,'edit':p.can_edit} for p in source.scalars(
                select(UserModulePermission).where(UserModulePermission.user_id==user.id,
                    UserModulePermission.permission_key.in_(('factory_order_requests','factory_confirmed_orders')))
                    .order_by(UserModulePermission.permission_key))]
            if user.is_admin:
                permissions=[{'key':key,'view':True,'edit':True} for key in ('factory_order_requests','factory_confirmed_orders')]
            scopes=[{'supplier_id':r.supplier_id,'active':r.is_active} for r in source.scalars(
                select(FactorySupplierAccess).where(FactorySupplierAccess.user_id==user.id).order_by(FactorySupplierAccess.id))]
            users.append({'identity_id':user.id,'username':user.username,'permissions':permissions,'supplier_scopes':scopes})
    core={'version':PLAN_VERSION,'source_instance':pair['healthcare']['instance'],'destination_instance':pair['life']['instance'],
        'orders':orders,'all_source_order_ids':ids,'already_mapped_orders':len(set(ids)&mapped),'factory_identities':users,
        'record_counts':dict(counts),'source_records_deleted':0,'healthcare_stock_copied':False,
        'history':history_snapshot(source_ids=ids)}
    core['digest']=hashlib.sha256(canonical(core)).hexdigest()
    return {'plan':core,'signature':sign(core)}


def apply_plan(manifest, confirmation):
    plan=_validate_manifest(manifest)
    if confirmation != plan['digest']: raise TransitionError('Explicit --confirm must match the new reviewed plan digest.')
    fresh=build_plan()
    if fresh['plan']['digest'] != plan['digest']: raise TransitionError('Source orders, permissions or target mappings changed. Nothing was queued. Generate and review a fresh plan.')
    # Pin both identities in separately committed, idempotent setup transactions.
    for name,peer_name,peer_id in [('healthcare','life',plan['destination_instance']),('life','healthcare',plan['source_instance'])]:
        with new_session(name) as s:
            Peer=s.info['peer_model']; existing=s.get(Peer,peer_name)
            if existing and existing.instance_id!=peer_id:raise ValueError('A different peer is already paired. A reviewed re-pairing is required.')
            if not existing:s.add(Peer(workspace=peer_name,instance_id=peer_id))
            s.commit()
    # Lock the reviewed PO set while checking each fingerprint and queuing its snapshot.
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    with business_context('healthcare'):
        db.session.info['integration_suppress']=True
        ids=[row['healthcare_po_id'] for row in plan['orders']]
        if ids:list(db.session.scalars(select(PurchaseOrder).where(PurchaseOrder.id.in_(ids)).order_by(PurchaseOrder.id).with_for_update()))
        # Validate the whole reviewed set before constructing any outbox event.
        # Any later failure still rolls back this complete queue transaction.
        for row in plan['orders']:
            _, fingerprint = _snapshot(db.session.connection(),row['healthcare_po_id'])
            _assert_snapshot(row, fingerprint, phase='during the locked pre-queue check')
        for row in plan['orders']:
            enqueue_order(db.session(),row['healthcare_po_id'],transition=True)
        db.session.add(AuditEvent(module='intercompany',action='factory_transition_queued',summary='Reviewed legacy Factory transition queued; source records retained.',
            event_metadata={'plan_digest':plan['digest'],'orders':len(ids),'source_records_deleted':0}))
        db.session.commit()
    outcome={'delivered':0,'failed':0}
    for _ in range(max(1,(len(plan['orders'])+199)//200)):
        part=dispatch_pending(limit=200)
        outcome={k:outcome[k]+part[k] for k in outcome}
        if part['failed']: raise ValueError('Some events require reconciliation. Source history is intact; inspect Intercompany Delivery and retry. No cutover was marked complete.')
    preserve_history(plan)
    return verify_and_finish(manifest)


def verify_and_finish(manifest):
    plan=_validate_manifest(manifest)
    ensure_ready(); pair=verify_pair(require_paired=True)
    verify_history(plan)
    if pair['healthcare']['instance']!=plan['source_instance'] or pair['life']['instance']!=plan['destination_instance']:
        raise ValueError('Database identities changed since the transition plan.')
    from SIERRA_LIFE.app.independent.models import LifeIdentity
    verified=Counter()
    with new_session('healthcare') as source, new_session('life') as life:
        expected_ids = {row['healthcare_po_id'] for row in plan['orders']}
        from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
        if expected_ids:
            list(source.scalars(select(PurchaseOrder).where(PurchaseOrder.id.in_(expected_ids))
                .order_by(PurchaseOrder.id).with_for_update()))
        mapped = set(life.scalars(select(IntercompanyMapping.external_id).where(
            IntercompanyMapping.origin_instance == plan['source_instance'],
            IntercompanyMapping.table_name == 'purchase_orders',
            IntercompanyMapping.external_id.in_(expected_ids)))) if expected_ids else set()
        if mapped != expected_ids:
            raise TransitionError(
                f'Transition is not complete: {len(mapped)} of {len(expected_ids)} reviewed orders are mapped. '
                'Verify does not copy missing records. If apply stopped before queuing, correct the error '
                'and apply a newly reviewed plan. If events were queued, use Intercompany Delivery to '
                'resolve/retry them, then verify this same plan. Do not reset either database.')
        for name in ('healthcare','life'):
            with new_session(name) as queue:
                if queue.scalar(select(queue.info['outbox_model'].id).where(queue.info['outbox_model'].acknowledged_at.is_(None)).limit(1)):
                    raise TransitionError('Intercompany events are still awaiting acknowledgement. Resolve/retry '
                                          'them in Intercompany Delivery before verifying the cutover.')
        for record in plan['orders']:
            graph, fingerprint = _snapshot(source.connection(),record['healthcare_po_id'])
            _assert_snapshot(record, fingerprint, phase='before final verification', queued=True)
            mapped_ids={(r.table_name,r.external_id):r.local_id for r in life.execute(select(IntercompanyMapping.__table__).where(
                IntercompanyMapping.origin_instance==plan['source_instance'],IntercompanyMapping.table_name.in_(graph))).mappings()}
            mapped_ids.update({('users',r.healthcare_identity_id):r.user_id for r in life.execute(select(LifeIdentity.__table__).where(
                LifeIdentity.healthcare_identity_id.in_(tuple(graph.get('users',{}))))).mappings()})
            for name, rows in graph.items():
                if name=='users':
                    count=life.scalar(select(func.count()).select_from(LifeIdentity).where(LifeIdentity.healthcare_identity_id.in_(tuple(rows))))
                else:
                    mapping=dict(life.execute(select(IntercompanyMapping.external_id,IntercompanyMapping.local_id).where(
                        IntercompanyMapping.origin_instance==plan['source_instance'],IntercompanyMapping.table_name==name,
                        IntercompanyMapping.external_id.in_(tuple(rows)))).all())
                    count=len(mapping)
                    table=life_db.metadata.tables[name]
                    local_rows={r.id:r for r in life.execute(select(table).where(table.c.id.in_(tuple(mapping.values())))).mappings()}
                    for external,local in mapping.items():
                        for col,value in rows[external].items():
                            parent=fk_target(table.c[col])
                            if parent and value is not None and local_rows[local][col]!=mapped_ids.get((parent,value)):
                                raise ValueError(f'Historical relationship verification failed: {name}.{col}.')
                            if col.endswith('_qty') or col in ('quantity','document_version','issued_version','review_status','is_active','eta','ready_date','dispatch_date','batch_number','mfg_date','exp_date','response_recorded') or (col=='status' and name!='purchase_orders'):
                                if local_rows[local][col]!=value: raise ValueError(f'Quantity/status verification failed: {name}.{col}.')
                if count!=len(rows): raise ValueError('Mapped record count mismatch: '+name)
                verified[name]+=count
            from SIERRA_LIFE.app.independent.models import LifeReceiptAcknowledgement
            from SIERRA_HEALTHCARE.app.independent.receipts import source_acknowledgements
            acknowledgements=source_acknowledgements(source.connection(),record['healthcare_po_id'])
            local_po=mapped_ids[('purchase_orders',record['healthcare_po_id'])]
            local_acks={r.source_receipt_id:r for r in life.scalars(select(LifeReceiptAcknowledgement).where(
                LifeReceiptAcknowledgement.purchase_order_id==local_po))}
            if len(local_acks)!=len(acknowledgements):raise ValueError('Historical receipt acknowledgement count mismatch.')
            for row in acknowledgements:
                ack=local_acks.get(row['receipt_id'])
                if not ack or any(getattr(ack,k)!=row[k] for k in ('accounted','received','good','damage')):
                    raise ValueError('Historical receipt acknowledgement quantity mismatch.')
            verified['customer_receipt_acknowledgements']+=len(acknowledgements)
        existing_cutover=life.get(LifeFactoryCutover,1)
        if existing_cutover and existing_cutover.source_instance!=plan['source_instance']:
            raise TransitionError('Existing Factory cutover belongs to another Healthcare database.')
        for reviewed in ([] if existing_cutover else plan['factory_identities']):
            principal=source.get(User,reviewed['identity_id'])
            actor=local_actor(life,principal)
            for p in reviewed['permissions']:grant(life,actor,p['key'],p['view'],p['edit'])
            for scope in reviewed['supplier_scopes']:
                life.execute(insert(LifeFactoryScope).values(user_id=actor.id,source_instance=plan['source_instance'],
                    external_supplier_id=scope['supplier_id'],active=scope['active']).on_conflict_do_update(
                    index_elements=['user_id','source_instance','external_supplier_id'],set_={'active':scope['active']}))
        if not existing_cutover:life.add(LifeFactoryCutover(id=1,source_instance=plan['source_instance'],plan_sha256=plan['digest'],verified_counts=dict(verified)))
        life.add(LifeAuditEvent(module='intercompany',action='factory_cutover_verified',summary='Factory history counts, local relationships and quantities verified; source history retained.',event_metadata={'plan_digest':plan['digest'],'counts':dict(verified)}))
        life.commit()
    return {'verified_counts':dict(verified),'source_records_deleted':0,'factory_cutover':'verified'}
