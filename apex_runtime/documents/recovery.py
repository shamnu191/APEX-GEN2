"""Read-only OneDrive recovery. Leases and checkpoints live in the workspace file ledger."""
from datetime import timedelta
from threading import Thread
from flask import current_app, g, session
from flask_login import current_user
from . import service as svc
from .settings import Actor
from .registry import db, one, rows, discover
from .graph import Problem, required, LIMIT
import re
from werkzeug.exceptions import Forbidden, NotFound

OUTCOMES=('restored','already_removed','deferred','review_required')
IDENTITY=('id','owner_id','type_id','record_id','document_group','field','choice','kind',
          'provider','drive','folder','item','stored','bytes','etag','digest','lease','reference','original','media','request_id')


def bound(actor, fid):
    required(actor.workspace == current_app.config['APPLICATION_WORKSPACE'], 'Wrong document workspace.')
    r=one(db(),"""SELECT a.*,o.record_id,m.code document_group,m.kind,f.code field,t.code choice
        FROM apex_doc_files a JOIN apex_doc_owners o ON o.id=a.owner_id
        JOIN apex_doc_modules m ON m.id=o.module_id JOIN apex_doc_types t ON t.id=a.type_id
        JOIN apex_doc_fields f ON f.id=t.field_id AND f.module_id=m.id
        WHERE a.id=:id AND a.live=1 AND m.registered AND f.registered AND t.registered FOR UPDATE OF a FOR SHARE OF o,m,t,f""",id=fid)
    required(r,'The attachment no longer has a live document owner.')
    code=r['document_group']
    module=discover(actor.workspace).get(code)
    field=next((x for x in module.fields if x.key==r['field']),None) if module else None
    required(field and module.table==r['kind'] and (field.generic or field.catalog or
             r['choice'] in dict(field.options or (('file',field.label),))),
             'The registered document owner or type changed.')
    pk=r['record_id']
    if code=='tasks':
        link=one(db(),"""SELECT task_id FROM task_attachments WHERE id=:pk AND file_id=:id
             AND published_at IS NOT NULL FOR SHARE""",pk=pk,id=fid)
        required(link,'The task attachment is unpublished or its link changed.')
        r['record_id']=link['task_id']
    elif code=='shelf':
        required(one(db(),"""SELECT l.id FROM shelf_proof_files l
            JOIN shelf_proofs p ON p.id=l.proof_id
            WHERE p.id=:pk AND l.file_id=:id AND p.field=:field
              AND (p.event_id IS NULL OR EXISTS (
                SELECT 1 FROM damage_shelf_events e JOIN damage_shelf_records r ON r.id=e.record_id
                WHERE e.id=p.event_id AND r.id=p.record_id AND r.item_id=p.item_id
                  AND r.receipt_id=p.receipt_id AND r.kind='DAMAGE'))
            FOR SHARE OF l,p""",pk=pk,id=fid,field=r['field']),
            'The damage proof or destruction form association changed.')
    elif svc.life_invoice(actor,code):
        required(one(db(),'SELECT id FROM life_invoice_files WHERE invoice_id=:pk AND file_id=:id FOR SHARE',
                     pk=pk,id=fid),'The original Sierra Life invoice attachment link changed.')
    elif code=='delivery_notes':
        required(one(db(),'SELECT id FROM delivery_note_proofs WHERE note_id=:pk AND file_id=:id FOR SHARE',
                     pk=pk,id=fid),'The delivery note proof association changed.')
    else:
        required(r.get(module.table+'_id')==pk,'The original business record link changed.')
    return r


def refresh_life(actor):
    # The browser's actor is request-scoped. Recheck the signed login after
    # Graph I/O, before taking any local business or document locks.
    from SIERRA_LIFE.app.federation.identity import principal, state, remote_call
    from SIERRA_LIFE.app.independent.models import LifeIdentity
    from ..identity_binding import binding_problem
    from ..user_access import local_life_authorized
    token=session.get('federation_token')
    required(token,'Reopen the document in an authenticated Sierra Life session.')
    response=remote_call('identity/session/introspect',{'token':token})
    required(response.get('active'),'The shared login is no longer active.')
    person=principal(response['user'])
    link=db().query(LifeIdentity).filter_by(user_id=actor.id).one_or_none()
    required(not binding_problem(link,current_user,person) and not person.must_change_password
             and current_user.auth_version==person.auth_version and local_life_authorized(current_user,person),
             'The shared identity or Sierra Life access changed.')
    g.shared_identity=person
    g.shared_identity_access=state(person)
    g.shared_identity_access['life']=True
    g.life_actor_id=actor.id


def recheck(actor,row,remote,*,remove=False):
    required(actor.workspace == current_app.config['APPLICATION_WORKSPACE'], 'Wrong document workspace.')
    if actor.id is not None:
        from ..user_access import invalidate_user
        from ..application import PACKAGES
        from importlib import import_module
        invalidate_user(actor.id)
        db().expire_all()
        if actor.workspace=='life':
            refresh_life(actor)
        state=import_module(PACKAGES[actor.workspace]+'.core.workspaces').access_state(current_user)
        required(current_user.is_active and current_user.id==actor.id and state.get('active')
                 and state.get(actor.workspace) and bool(state.get('admin'))==actor.admin,
                 'Account or workspace permission changed.')
        code=row['document_group']
        owner,live=svc.file_for(actor,code,row['record_id'],row['id'],lock=True)
        required((not remove and actor.admin) or (remove and svc.can_remove(actor,code,live,owner,live['policy'])),
                 'Document permission changed.')
        if row['state']=='deleting':
            linked=bound(actor,row['id'])
            required(all(linked.get(k)==live.get(k) for k in IDENTITY),'The original document link changed.')
    else:
        live=bound(actor,row['id'])
    required(all(live.get(k)==row.get(k) for k in IDENTITY) and live['state']==row['state']
             and live['modified']==row['claim'] and live['expires'] and live['expires']>svc.now(),
             'Attachment identity or operation changed. Refresh before retrying.')
    current=svc.provider(actor,anchor=False)
    required(current.drive==remote.drive and current.top==remote.top and current.fingerprint==remote.fingerprint,
             'OneDrive configuration changed. Verify the original storage connection.')


def intent(row):
    if (not row.get('item') or not row.get('etag') or row.get('provider')!='OneDrive'
            or not 0<row['bytes']<=LIMIT or not re.fullmatch('[0-9a-f]{64}',row.get('digest') or '')):
        return False
    # A previously verified *restoration* invalidates all older delete intents.
    # A 0398 lost response may have no byte-count field in its audit event.
    match=one(db(),"""SELECT operation,result FROM apex_doc_events WHERE file_id=:id AND
          operation IN ('removal_verified_identity','verify_restored','active','upload_recovered')
          ORDER BY id DESC LIMIT 1""",id=row['id'])
    prior=match and match['operation']=='removal_verified_identity' and match['result']
    return bool(prior and prior.get('workspace')==current_app.config['APPLICATION_WORKSPACE'] and all(str(prior.get(k))==str(row[k]) for k in (
        'owner_id','type_id','drive','item','folder','stored','digest','etag','record_id','document_group','field','choice'))
        and prior.get('bytes',row['bytes'])==row['bytes'])


def restore(actor,row,attempt=1):
    required(row['state'] in ('delete_pending','deleting') and
             (row['state']!='deleting' or row['expires'] is not None) and
             (not row['expires'] or row['expires']<=svc.now()), 'Refresh the pending operation.')
    fid=row['id']
    evidence=intent(row)
    claim=one(db(),"""UPDATE apex_doc_files SET state='deleting',modified=clock_timestamp(),
        expires=clock_timestamp()+interval '4 minutes' WHERE id=:id AND modified=:old AND live=1
        AND state IN ('deleting','delete_pending') AND (expires IS NULL OR expires<=clock_timestamp())
        RETURNING modified""",id=fid,old=row['modified'])
    required(claim,'Another worker is verifying this attachment.')
    row.update(state='deleting',claim=claim['modified'],modified=claim['modified'])
    svc.record(db(),actor,row,'verification_started',attempt=attempt)
    db().commit()
    try:
        check=bound(actor,fid)
        required(all(check.get(k)==row.get(k) for k in IDENTITY),'The original document link changed.')
        required(row['item'] and row['provider']=='OneDrive','Original OneDrive item ID unavailable.')
        required(re.fullmatch('[0-9a-f]{64}',row.get('digest') or '') and 0<row['bytes']<=LIMIT,
                 'Original digest or byte count missing or invalid. Administrator review required.')
        remote=svc.provider(actor,anchor=False)
        required(remote.drive==row['drive'],'The original drive does not match.')
        db().rollback()
        remote.anchor(remote.top)
        remote.path(row['folder'])
        obj=remote.removal_item(row['item'])
        if obj is None:
            required(evidence,'Original item unavailable without verified removal evidence. Administrator review required.')
            remote.confirm_absence(row['folder'],row['item'],[row['stored']])
            outcome='already_removed'
        else:
            tag=svc.stable_version(remote,row,obj)
            outcome='restored'
        recheck(actor,row,remote)
        if outcome=='restored':
            row['expected_tag']=row['etag']
            row['etag']=tag
    except Exception as exc:
        db().rollback()
        if isinstance(exc,(Forbidden,NotFound,PermissionError)):
            exc=Problem('Record or document access changed. Administrator review required.',403)
        transient=not isinstance(exc,Problem) or exc.status>=500 or exc.remote in (401,403,429)
        outcome='deferred' if transient and attempt<4 else 'review_required'
        detail=str(exc)[:320] if isinstance(exc,Problem) else 'Verification incomplete. Check the connection and retry.'
    else:
        detail=None
    row['recovery_meta']=dict(attempt=attempt,workspace=actor.workspace)
    if outcome=='deferred':
        row['recovery_meta']['retry_at']=(svc.now()+timedelta(seconds=(30,120,600)[attempt-1])).isoformat()
    svc.transition(actor,row,{'restored':'active','already_removed':'removed'}.get(outcome,'delete_pending'),
                   release=outcome=='already_removed',detail=detail,action='verify_'+outcome)
    return dict(outcome=outcome,detail=detail)


# The state/modified index scopes the queue. The file/happened index finds the
# marker for that exact generation. Subsequent user operations change modified.
QUEUE="""WITH pending AS (
 SELECT a.id, a.modified, a.expires, e.operation, e.result
 FROM apex_doc_files a LEFT JOIN LATERAL (
   SELECT operation,result FROM apex_doc_events WHERE file_id=a.id
   ORDER BY id DESC LIMIT 1
 ) e ON TRUE WHERE a.live=1 AND a.state IN ('delete_pending','deleting')
 AND (a.state='delete_pending' OR a.expires IS NOT NULL)
), eligible AS (
 SELECT id,modified,coalesce(expires, (result->>'retry_at')::timestamptz,now()) due,
 CASE WHEN operation='verify_deferred' THEN (result->>'attempt')::integer+1
      WHEN operation='verification_started' THEN coalesce((result->>'attempt')::integer,1)
      ELSE 1 END attempt
 FROM pending WHERE operation IS DISTINCT FROM 'verify_review_required'
) """


def step(workspace):
    required(workspace==current_app.config['APPLICATION_WORKSPACE'],'Wrong document workspace.')
    pick=one(db(),QUEUE+"""SELECT a.id,e.attempt FROM eligible e JOIN apex_doc_files a
      ON a.id=e.id AND a.modified=e.modified WHERE e.due<=now() AND a.live=1
      AND a.state IN ('delete_pending','deleting') ORDER BY e.due,a.id LIMIT 1 FOR UPDATE OF a SKIP LOCKED""")
    if not pick:
        pause=one(db(),QUEUE+"SELECT extract(epoch FROM min(due)-now()) delay FROM eligible")
        db().rollback()
        return None if pause['delay'] is None else max(3,float(pause['delay'])+.2)
    actor=Actor(workspace,None,False)
    try:
        row=bound(actor,pick['id'])
    except Problem as error:
        row=one(db(),"""UPDATE apex_doc_files SET state='delete_pending',detail=:reason,
            modified=clock_timestamp(),expires=NULL WHERE id=:id RETURNING *""",id=pick['id'],reason=str(error))
        svc.record(db(),actor,row,'verify_review_required',detail=str(error),workspace=workspace)
        db().commit()
        return .25
    restore(actor,row,pick['attempt'])
    return .25


def summary(actor):
    """Workspace administrators only. No provider values, URLs, hashes or filenames."""
    required(actor.admin and actor.workspace==current_app.config['APPLICATION_WORKSPACE'])
    data=dict.fromkeys(OUTCOMES,0)
    recent=[]
    checks=rows(db(),"""WITH last_check AS (
        SELECT DISTINCT ON (file_id) id,operation FROM apex_doc_events
        WHERE operation IN ('verify_restored','verify_already_removed','verify_deferred','verify_review_required')
        ORDER BY file_id,id DESC
    ), totals AS (
        SELECT id,operation,count(*) OVER (PARTITION BY operation) n,
               row_number() OVER (PARTITION BY operation ORDER BY id DESC) seq
        FROM last_check
    )
    SELECT t.operation,t.n,e.id,e.result->>'reference' reference,
           e.result->>'label' label,e.result->>'detail' detail
    FROM totals t JOIN apex_doc_events e ON e.id=t.id WHERE t.seq<=10 ORDER BY t.id DESC""")
    for check in checks:
        outcome=check['operation'][7:]
        data[outcome]=int(check['n'])
        if len(recent)<10:
            recent.append(dict(id=str(check['id']),reference=check['reference'],label=check['label'],
                               detail=check['detail'],outcome=outcome))
    return dict(counts=data,recent=recent)


def start(combined):
    from ..background import draining
    from ..readiness import databases_ready
    def worker(app,workspace):
        delay=2
        failures=0
        while not draining.wait(delay):
            try:
                if not databases_ready(combined.applications):
                    delay=30
                    continue
                with app.app_context():
                    delay=step(workspace)
                if delay is None:
                    return
                failures=0
            except Exception:
                failures+=1
                app.logger.warning('Document verification interrupted in %s. No remote changes requested.',workspace)
                if failures>=5:
                    return
                delay=15*failures
    for workspace,app in combined.applications.items():
        if 'document_recovery' not in app.extensions:
            thread=Thread(target=worker,args=(app,workspace),name='document-verify-'+workspace,daemon=True)
            app.extensions['document_recovery']=dict(thread=thread,stop=draining)
            thread.start()
