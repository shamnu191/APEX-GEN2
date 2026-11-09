"""Offline, reviewed cutover coordinator. Never used by a business request.

Each side retains its own model registry/engine. Only explicit order envelopes
and reviewed historical snapshots cross the boundary. Source rows are retained.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import importlib
from sqlalchemy import select, or_, text
from sqlalchemy.orm import Session
from .application import PACKAGES
from .database import status

_applications=ContextVar('reviewed_transition_applications')

@contextmanager
def coordinator(application):
    token=_applications.set(application.applications)
    try:
        with application.applications['healthcare'].app_context():yield
    finally:_applications.reset(token)

def module(workspace, name):return importlib.import_module(PACKAGES[workspace]+'.'+name)

def new_session(workspace):
    app=_applications.get()[workspace]
    with app.app_context():
        db=app.extensions['sqlalchemy']
        s=Session(db.engine,expire_on_commit=False)
    models=module(workspace,'independent.models')
    s.info.update(outbox_model=models.IntercompanyOutbox,peer_model=models.IntercompanyPeer)
    return s

def ensure_ready():
    for workspace,app in _applications.get().items():
        if not status(workspace,app)['schema_ready']:
            raise ValueError(workspace+' schema is not ready; complete its reviewed migrations first.')

def verify_pair(require_paired=False):
    result={}
    for workspace,app in _applications.get().items():
        with app.app_context():result[workspace]=module(workspace,'independent.database').local_status()
    if result['healthcare']['instance']==result['life']['instance']:
        raise ValueError('Healthcare and Life must have distinct database identities.')
    for workspace in result:
        peer='life' if workspace=='healthcare' else 'healthcare'
        with new_session(workspace) as s:
            row=s.get(s.info['peer_model'],peer)
            if row and row.instance_id!=result[peer]['instance']:
                raise ValueError('A different database is already paired. Re-pairing needs a separate reviewed recovery.')
            if require_paired and not row:raise ValueError('Pairing is incomplete; apply the reviewed plan first.')
    return result

def history_snapshot(source_ids):
    """Preserve Factory audit/notification history and linked task threads.

    Generic tasks without a Factory notification have no reliable ownership
    relation. They stay actionable in Healthcare and are never guessed/copied.
    """
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.independent.integration import canonical,_encode
    from .transition import _fingerprint_value
    tables=db.metadata.tables
    records={}
    with new_session('healthcare') as s:
        s.execute(text('SET TRANSACTION READ ONLY'))
        a=tables['audit_events']; n=tables['notifications']
        conditions=[a.c.module.in_(('factory','factory_dispatch','factory_orders'))]
        if source_ids:conditions.append((a.c.entity_type=='purchase_order') & a.c.entity_id.in_(source_ids))
        records['audit_events']=s.execute(select(a).where(or_(*conditions)).order_by(a.c.id).limit(20001)).mappings().all()
        records['notifications']=s.execute(select(n).where(or_(n.c.source_type.ilike('%FACTORY%'),n.c.category=='FACTORY',n.c.target_action.ilike('factory%'))).order_by(n.c.id).limit(20001)).mappings().all()
        task_ids={row.task_id for row in records['notifications'] if row.task_id}
        for name in ('tasks','task_assignments','task_messages'):
            t=tables[name]; col=t.c.id if name=='tasks' else t.c.task_id
            records[name]=s.execute(select(t).where(col.in_(task_ids)).order_by(t.c.id).limit(20001)).mappings().all() if task_ids else []
    if any(len(rows)>20000 for rows in records.values()):raise ValueError('Factory communication history exceeds the bounded cutover limit; a staged reviewed transition is required.')
    data={name:[{key:_fingerprint_value(value) for key,value in row.items()} for row in rows] for name,rows in records.items()}
    return {'counts':{name:len(rows) for name,rows in data.items()},
            'sha256':hashlib.sha256(canonical(data)).hexdigest(), 'records':data,
            'policy':'Read-only historical archive in Life Audit History. Original tasks/notifications remain in Healthcare; no duplicate actionable tasks or emails.'}

def _history_rows(session,source):
    Audit=module('life','core.models').AuditEvent
    return session.scalars(select(Audit).where(Audit.module=='factory_transition_history',
        Audit.event_metadata['source_instance'].astext==source)).all()

def preserve_history(plan):
    from SIERRA_HEALTHCARE.app.independent.integration import canonical
    expected=plan['history']
    current=history_snapshot(plan['all_source_order_ids'])
    if current['sha256']!=expected['sha256']:raise ValueError('Factory audit/task/notification history changed. Reconcile it before cutover; original history is intact.')
    Audit=module('life','core.models').AuditEvent
    with new_session('life') as s:
        s.execute(text("SELECT pg_advisory_xact_lock(hashtext('apex_factory_history_cutover'))"))
        found={(r.entity_type,r.entity_id):r for r in _history_rows(s,plan['source_instance'])}
        for name,rows in expected['records'].items():
            for row in rows:
                checksum=hashlib.sha256(canonical(row)).hexdigest()
                prior=found.get((name,row['id']))
                if prior:
                    if prior.event_metadata['sha256']!=checksum:raise ValueError('Archived Factory history differs; reviewed reconciliation is required.')
                    continue
                s.add(Audit(module='factory_transition_history',action='legacy_snapshot',entity_type=name,
                    entity_id=row['id'],reference=row.get('reference') or row.get('task_ref'),
                    summary='Preserved Factory history from Healthcare; original record retained.',
                    event_metadata={'source_instance':plan['source_instance'],'sha256':checksum,'record':row}))
        s.commit()

def verify_history(plan):
    from SIERRA_HEALTHCARE.app.independent.integration import canonical
    if history_snapshot(plan['all_source_order_ids'])['sha256']!=plan['history']['sha256']:
        raise ValueError('Factory source communication/audit history changed; reconcile before cutover.')
    with new_session('life') as s:
        found={(r.entity_type,r.entity_id):r for r in _history_rows(s,plan['source_instance'])}
        for name,rows in plan['history']['records'].items():
            for row in rows:
                archive=found.get((name,row['id']))
                if not archive or archive.event_metadata['sha256']!=hashlib.sha256(canonical(row)).hexdigest():
                    raise ValueError('Factory historical archive is incomplete; retry the reviewed apply/reconcile operation.')
