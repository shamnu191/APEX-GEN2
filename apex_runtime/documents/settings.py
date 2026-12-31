"""Workspace-local OneDrive settings. No Graph work on the ordinary read path."""
from dataclasses import dataclass
import hashlib
import hmac
import re
import uuid
from flask import current_app
from itsdangerous import Signer
from sqlalchemy import text
from . import graph
from .graph import Problem, ROOTS, required, identifier
from .registry import (db, one, rows, enc, audit, DEFAULT, FORMATS, ACTIONS,
                       identity, discover, diagnostics)


@dataclass(frozen=True)
class Actor:
    workspace: str
    id: int
    admin: bool


def clean_label(s):
    required(isinstance(s,str) and 0<len(s.strip())<=100 and
             not re.search(r'[\x00-\x1f]',s),'Enter a document label.',400)
    return s.strip()


def provider(actor, *, setup=False, anchor=True):
    state=one(db(),'SELECT * FROM apex_doc_state WHERE workspace=:w',w=actor.workspace)
    required(state and state['verified'] and state['workspace_root'],'Test Connection is required in Document Storage Settings.')
    required(setup or graph.enabled() and state['approved'],'OneDrive uploads are disabled or awaiting approval.')
    service=graph.Graph(actor.workspace)
    required(state['verified']==service.fingerprint,'Certificate or target changed. Test Connection again.')
    service.top=state['workspace_root']
    if anchor:
        db().rollback()
        service.anchor(service.top)
    return service


def _confirmation_context(actor,auth):
    # Bind a settings page to the current approver and target without exposing
    # the identity fingerprint, credentials or drive configuration to the client.
    signer=Signer(current_app.secret_key,salt='apex.documents.outside.v1',digest_method=hashlib.sha256)
    return signer.get_signature(f'{actor.workspace}:{actor.id}:{auth.fingerprint}').decode('ascii')


def _outside_confirmed(actor,service,outside,approval):
    if approval is None:
        # Old settings pages can only use the original direct 403 check.
        return False
    required(isinstance(approval,dict) and approval.get('verified') is True and outside
             and approval.get('folder_id')==outside,
             'Independently verify the exact folder ID outside Apex in this drive and confirm it again.',400)
    context=approval.get('context')
    required(isinstance(context,str) and context.isascii() and
             hmac.compare_digest(context,_confirmation_context(actor,service.auth)),
             'The OneDrive settings or administrator changed. Reopen settings and verify the folder again.',409)
    return True


def connection(actor,state,*,settings_page=False):
    ready=approved=False
    verification=None
    expiration=None
    message='Connection not verified'
    try:
        auth=graph.identity()
        auth.check_time()
        if settings_page and actor.admin:
            verification=dict(context=_confirmation_context(actor,auth),driveSuffix=auth.drive[-8:])
        expiration=auth.expiry.date().isoformat() if auth.expiry else None
        ready=bool(state and state['verified']==auth.fingerprint)
        approved=bool(ready and state['approved'])
        if ready:
            message='Verified' if approved else 'Verified for testing only'
    except Problem:
        message='Check OneDrive runtime settings'
    return dict(verified=ready,approved=approved,enabled=graph.enabled(),active=bool(approved and graph.enabled()),
                message=message,expires=expiration,root='Apex/'+ROOTS[actor.workspace],verification=verification,
                rootId=state['workspace_root'] if ready and actor.admin else None,
                tested=state['tested_at'].isoformat() if state and state['tested_at'] else None)


def test(actor,approve,outside_folder=None,*,outside_confirmation=None):
    required(actor.admin)
    required(type(approve) is bool,'Choose whether to approve this connection.',400)
    db().rollback()
    error=None
    boundary=None
    try:
        required(outside_folder is None or isinstance(outside_folder,str),'Enter a valid test folder ID.',400)
        outside=(outside_folder or '').strip() or None
        service=graph.Graph(actor.workspace)
        required(not approve or service.auth.method!='Test secret','A test secret cannot enable uploads.')
        confirmed=approve and _outside_confirmed(actor,service,outside,outside_confirmation)
        top=service.test(outside=outside,require_outside=approve,outside_confirmed=confirmed)
        boundary=service.boundary_result
        required(not approve or boundary['outside_denied'],'Verify denial outside Apex before production approval.',403)
        if boundary.get('outside_status')==404:
            required(confirmed and boundary['outside_confirmed'],'Outside folder verification is missing.')
        verified=service.fingerprint
    except Exception as exc:
        error=exc if isinstance(exc,Problem) else Problem('Microsoft could not verify this connection.',503)
        top=verified=None
    before=one(db(),'SELECT * FROM apex_doc_state WHERE workspace=:w FOR UPDATE',w=actor.workspace)
    required(before,'Run PRE_DEPLOY to register document storage.')
    after=one(db(),"""UPDATE apex_doc_state SET verified=:verified,workspace_root=:top,approved=:ok,
           tested_at=now(),tested_by=:uid WHERE workspace=:w RETURNING *""",
           w=actor.workspace,verified=verified,top=top,uid=actor.id,ok=bool(not error and approve))
    evidence=dict(after,boundary=boundary)
    if not error and approve and confirmed:
        # Keep a comparison key for audit, never the outside location or response body.
        evidence['outside_id_sha256']=hashlib.sha256(f'{service.drive}:{outside}'.encode()).hexdigest()
    audit(db(),actor.id,'connection_failed' if error else 'connection_verified','connection',after['id'],before,evidence)
    db().commit()
    if error:
        raise error
    return dict(connection(actor,after),boundary=boundary)


def governed_action(code, field, choice, fallback):
    if code == 'invoices' and field == 'documents' and choice in ('pod','gr'):
        return 'Confirm documents at the saved '+choice.upper()+' stage'
    return {('physical','receipt'):'Confirm Receipt',
            ('physical','damage'):'Confirm Receipt with damage',
            ('physical','issue_damage'):'Earlier inventory damage records',
            ('shelf','proof'):'Mark as Damaged',
            ('shelf','destruction'):'Clear from Warehouse',
            ('load','dispatch'):'Confirm dispatch',
            ('load','evidence'):'Record proof of delivery'}.get((code,field),fallback)


def setup_view(actor):
    required(actor.admin)
    try:
        diagnostics(actor.workspace,db())
    except ValueError:
        raise Problem('Document registration is incomplete. Run the reviewed PRE_DEPLOY job.') from None
    spec=discover(actor.workspace)
    state=one(db(),'SELECT * FROM apex_doc_state WHERE workspace=:w',w=actor.workspace)
    groups={}
    fields={}
    items=rows(db(),"""SELECT m.id mid,m.title,m.code,m.version,m.base_id,m.base_path,
        f.id fid,f.code fcode,f.title label,f.generic,
        t.id tid,t.code choice,t.title caption,t.enabled,t.policy,t.sort_key,t.folder,t.path,t.custom,t.version ver
        FROM apex_doc_modules m JOIN apex_doc_fields f ON f.module_id=m.id AND f.registered
        LEFT JOIN apex_doc_types t ON t.field_id=f.id AND t.registered
        WHERE m.registered ORDER BY m.title,f.id,t.sort_key,t.id""")
    for r in items:
        if r['code'] not in spec:
            continue
        group=groups.setdefault(r['mid'],dict(code=r['code'],title=r['title'],version=str(r['version']),
              base=r['base_id'],path=r['base_path'],fields=[],action=spec[r['code']].action))
        if r['fid'] not in fields:
            field=fields[r['fid']]=dict(key=r['fcode'],label=r['label'],generic=r['generic'],items=[])
            group['fields'].append(field)
        if r['tid'] is not None:
            fields[r['fid']]['items'].append(dict(id=str(r['tid']),version=str(r['ver']),label=r['caption'],
                order=r['sort_key'],enabled=r['enabled'],folder=r['folder'],path=r['path'],
                policy=r['policy'],custom=r['custom'],
                governs=governed_action(r['code'],r['fcode'],r['choice'],group['action'])))
    return dict(connection=connection(actor,state,settings_page=True),groups=list(groups.values()),defaults=DEFAULT,formats=FORMATS)


def group_row(actor,code,lock=False):
    required(actor.admin and code in discover(actor.workspace))
    row=one(db(),'SELECT * FROM apex_doc_modules WHERE code=:k AND registered'+(' FOR UPDATE' if lock else ''),k=code)
    required(row,'Submodule unavailable.',404)
    return row


def picker(actor,params):
    group_row(actor,params.get('group'))
    service=provider(actor,setup=True)
    base=params.get('within')
    if base:
        base=identifier(base)
        service.path(base)
        required(base!=service.top,'Select a submodule base folder.')
    floor=base or service.top
    key=identifier(params.get('folder') or floor)
    if key!=floor:
        service.path(key,base)
    if params.get('create'):
        required(params.get('confirmed') is True,'Confirm creation of this OneDrive folder.',400)
        key=service.mkdir(key,params['create'])
        audit(db(),actor.id,'folder_created','folder',None,after=dict(id=key,path=service.path(key),drive=service.drive))
        db().commit()
    return dict(id=key,path=service.path(key),parent=None if key==floor else service.folder(key)['parentReference']['id'],
                folders=service.folders(key),selectable=key!=floor)


def policy(raw,life):
    required(isinstance(raw,dict) and set(raw)==set(DEFAULT),'Use the single-file policy fields.',400)
    name=raw.get('naming')
    required(name in ('reference_type','reference','reference_type_date','original'),'Invalid naming rule.',400)
    limit=raw.get('limit')
    required(type(limit) is int and 1<=limit<=(8 if life else 32),'Invalid maximum file size.',400)
    kinds=raw.get('formats')
    required(isinstance(kinds,list) and kinds and all(ext in FORMATS for ext in kinds),
             'Choose allowed PDF, JPEG or PNG extensions.',400)
    access=raw.get('access')
    required(isinstance(access,dict) and set(access)==set(ACTIONS) and type(raw['required']) is bool
             and all(v in ('admin','edit','view','off') for v in access.values())
             and access['upload']!='view','Invalid document permissions.',400)
    return dict(naming=name,limit=limit,formats=sorted(set(kinds)),access=access,required=raw['required'])


def configure(actor,params):
    required(set(params)<=set(('group','version','items','base')),'Only registered settings may be changed.',400)
    code=params.get('group')
    mod=group_row(actor,code)
    required(str(mod['version'])==params.get('version'),'Settings changed. Reload this group.',409)
    items=params.get('items')
    required(isinstance(items,list),'Choose document settings.',400)
    base=params.get('base') or None
    change_base=base!=mod['base_id']
    previous=rows(db(),"""SELECT t.*,f.code field,f.generic FROM apex_doc_fields f
       LEFT JOIN apex_doc_types t ON t.field_id=f.id AND t.registered
       WHERE f.module_id=:m AND f.registered""",m=mod['id'])
    by_id={str(v['id']):v for v in previous if v['id']}
    generic={r['code']:r['id'] for r in rows(db(),"""SELECT id,code FROM apex_doc_fields
        WHERE registered AND generic AND module_id=:m""",m=mod['id'])}
    selected={};new=[];check_remote=bool(change_base and base)
    for v in items:
        required(isinstance(v,dict) and set(v)<=set(('field','id','version','label','policy','order','enabled','folder')),
                 'Only single-file settings can be saved.',400)
        t=by_id.get(v.get('id'))
        if v.get('id'):
            required(t and v['id'] not in selected and t['field']==v.get('field')
                     and str(t['version'])==v.get('version'),'The document settings have changed.')
            selected[v['id']]=v
        else:
            required(v.get('field') in generic,'New types require a generic Attachments field.',400)
            new.append(v)
        v['policy']=policy(v.get('policy'), actor.workspace=='life')
        if code=='delivery_notes':
            required(not v['policy']['required'], 'Delivery Note Proof is optional after delivery.',400)
            v['policy']['naming']='reference_type'
        if code=='tasks':
            required(not v['policy']['required'], 'Task attachments must remain optional.',400)
            v['policy']['naming']='original'
        v['label']=clean_label(v.get('label')) if not t or t['custom'] else t['title']
        val=v.get('order')
        required(type(val) is int and 0<=val<=1000000000 and type(v.get('enabled')) is bool,
                 'Check the display order and enabled state.',400)
        if not v['enabled']:
            v['policy']['required']=False
        v['folder']=v.get('folder') or None
        if v['folder']:
            required(base,'Choose a base folder first.',400)
            check_remote=check_remote or not t or t['folder']!=v['folder'] or v['policy']['required'] and not t['required_since']
        required(not v['policy']['required'] or
                 (v['folder'] and v['enabled'] and v['policy']['access']['upload']!='off' and v['policy']['access']['view']!='off'),
                 'A required type needs an enabled destination, viewing and upload rights.')
    required(selected.keys()==by_id.keys(),'Reopen this group to include all current document types.')
    builtin={t['title'].casefold() for t in by_id.values() if not t['custom']}
    custom=set()
    for v in items:
        if not v.get('id') or by_id[v['id']]['custom']:
            label=v['label'].casefold()
            key=(v['field'],label)
            required(label not in builtin and key not in custom,'This type already has a field. Use a distinct label.',400)
            custom.add(key)
    drive=mod['drive'] if base else None
    path=mod['base_path'] if base else None
    verified=None
    if check_remote:
        service=provider(actor,setup=True)
        verified=service.fingerprint
        path=service.path(identifier(base))
        required(base!=service.top,'Choose a folder beneath the workspace.')
        drive=service.drive
    for v in items:
        old=by_id.get(v.get('id'))
        folder=v['folder']
        if folder and check_remote:
            v['path']=service.path(identifier(folder),base)
        else:
            v['path']=old['path'] if old and folder else None
    # Do not hold a transaction during Microsoft calls. Compare revisions again here.
    latest=group_row(actor,code,True)
    required(latest['version']==mod['version'],'Settings changed. Reload before saving.',409)
    if verified:
        required(one(db(),'SELECT id FROM apex_doc_state WHERE verified=:v',v=verified),
                 'Connection changed. Test and save again.')
    current=one(db(),"""UPDATE apex_doc_modules SET base_id=:b,base_path=:p,drive=:d,version=version+1
        WHERE id=:m RETURNING *""",m=mod['id'],b=base,p=path,d=drive)
    audit(db(),actor.id,'mapping','module',mod['id'],mod,current)
    for v in items:
        prior=by_id.get(v.get('id'))
        values=dict(title=v['label'],sort=v['order'],enabled=v['enabled'],policy=enc(v['policy']),
                    folder=v['folder'],drive=drive if v['folder'] else None,path=v['path'],req=v['policy']['required'])
        if prior:
            if all(prior[k]==v[j] for k,j in [('title','label'),('sort_key','order'),('enabled','enabled'),
                           ('folder','folder'),('path','path'),('policy','policy')]) and prior['drive']==values['drive']:
                continue
            record=one(db(),"""UPDATE apex_doc_types SET title=:title,sort_key=:sort,enabled=:enabled,
                    version=version+1,policy=CAST(:policy AS json),folder=:folder,path=:path,drive=:drive,
                    required_since=CASE WHEN :req THEN coalesce(required_since,now()) ELSE NULL END
                    WHERE id=:t AND registered AND version=:ver RETURNING *""",
                    t=prior['id'],ver=prior['version'],**values)
            required(record,'This mapping changed. Reopen settings.')
        else:
            record=one(db(),"""INSERT INTO apex_doc_types
                 (field_id,code,title,enabled,sort_key,folder,path,drive,registered,custom,version,policy,required_since)
                 VALUES(:f,:code,:title,:enabled,:sort,:folder,:path,:drive,true,true,1,CAST(:policy AS json),
                  CASE WHEN :req THEN now() ELSE NULL END) RETURNING *""",
                  f=generic[v['field']],code='type.'+uuid.uuid4().hex,**values)
        audit(db(),actor.id,'mapping','type',record['id'],prior,record)
    db().commit()

