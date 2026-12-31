"""Verified OneDrive proof slots. MS Graph runs outside shelf transactions."""
from collections import defaultdict
from uuid import UUID

from flask import jsonify, request
from flask_login import current_user
from sqlalchemy import text
from apex_runtime.documents import service as documents
from apex_runtime.documents.registry import Owner, applicable, audit, one, rows
from apex_runtime.documents.settings import Actor, connection
from ...extensions import db
from . import services
from .permanent_uploads import DOCUMENTS, describe
from .routes import bp

FIELDS={'MARK':'proof','CLEAR':'destruction'}


def context(user):
    actor=Actor('healthcare',user.id,bool(user.is_admin))
    state=one(db.session,"SELECT * FROM apex_doc_state WHERE workspace='healthcare'")
    return actor,connection(actor,state)


def metadata(user, entries, reference=None, auth=None):
    """One policy and file read for the entire operation, including replacements."""
    if not entries:
        return []
    actor,storage=auth or context(user)
    edit=services.grants(user)['edit']
    grouped=defaultdict(list)
    for r in documents._slot_rows('shelf',[e['id'] for e in entries]):
        grouped[r['target_pk']].append(r)
    out=[]
    for e in entries:
        owner=describe(e,edit,reference)
        info=documents._listing(actor,'shelf',e['id'],DOCUMENTS[0],owner,storage,grouped[e['id']],False)
        out.append(dict(id=str(e['id']),field=e['field'],ticket=e['ticket'],info=info))
    return out


def detail(user,record):
    if record.kind!='DAMAGE':
        return []
    saved=rows(db.session,"""SELECT p.id,p.field,e.created_at,p.ticket FROM shelf_proofs p
        JOIN damage_shelf_events e ON e.id=p.event_id AND e.record_id=p.record_id
        WHERE p.record_id=:r ORDER BY p.event_id,p.id""",r=record.id)
    return metadata(user,saved,record.reference)


def digest(data):
    # Every operation has a new random nonce. A review covers the exact selected
    # locations. A clearance version also binds all remaining locations.
    fields=('item','receipt','kind','changes','review') if data['action']=='MARK' else ('record','version')
    return services.fingerprint('shelf',data['action'],data['token'],*[data.get(k) for k in fields])


def rule_for(field,lock):
    rules,_=documents.lock_requirements('shelf',lock=lock)
    rule=next((r for r in rules if r['field']==field and r['choice']=='file'),None)
    if rule is None:
        raise ValueError('Review Damage and Samples in Document Storage Settings.')
    return rule


def prepare(user,data,tickets):
    from .shelf import authorized_record,preview
    action=data.get('action')
    if action=='MARK' and data.get('kind')=='DAMAGE':
        if not data.get('review') or preview(user,data)!=data['review']:
            raise ValueError('Review the damage quantities again.')
        item=services.identifier(data['item'])
        receipt=services.identifier(data['receipt'])
        rid=None
    elif action=='CLEAR':
        record=authorized_record(user,services.identifier(data['record']),edit=True)
        if record.kind!='DAMAGE' or str(record.version)!=str(data.get('version')) or record.status!='PENDING_CLEARANCE':
            raise ValueError('Review the current damage balance before uploading the destruction form.')
        rid,item,receipt=record.id,record.item_id,record.receipt_id
    else:
        raise ValueError('Choose the damage operation first.')
    if not isinstance(tickets,list) or len(tickets)>(1 if action=='CLEAR' else 100):
        raise ValueError('Choose one destruction form or up to 100 files per upload.')
    try:
        tickets=[str(UUID(str(t))) for t in tickets]
        operation=str(UUID(str(data.get('token'))))
    except ValueError:
        raise ValueError('Reopen the proof dialog.') from None
    field=FIELDS[action]
    rule=rule_for(field,False)
    actor,state=context(user)
    policy=rule['policy']
    view=documents.allow('view',actor,Owner('draft',True),policy)
    ready=bool(view and rule['enabled'] and rule['folder'] and rule['base_drive'] and state['active'] and
               documents.allow('upload',actor,Owner('draft',True),policy))
    config=dict(enabled=bool(rule['enabled'] and view),required=applicable(rule,documents.now()),ready=ready,
                formats=policy['formats'],limit=policy['limit'],label=rule['caption'])
    if not tickets or not ready:
        return dict(ok=True,config=config,entries=[])
    if len(set(tickets))!=len(tickets):
        raise ValueError('Each file needs its own upload slot.')
    params=dict(actor=user.id,item=item,receipt=receipt,rid=rid,operation=operation,
                field=field,signature=digest(data),tickets=tickets)
    created=rows(db.session,"""INSERT INTO shelf_proofs
        (actor_id,created_at,item_id,receipt_id,record_id,operation,field,fingerprint,ticket)
        SELECT :actor,now(),:item,:receipt,:rid,:operation,:field,:signature,t
        FROM unnest(CAST(:tickets AS text[])) t ORDER BY t
        ON CONFLICT (actor_id, operation, ticket) DO NOTHING RETURNING id""",**params)
    entries=rows(db.session,"""SELECT id,created_at,ticket,field FROM shelf_proofs
        WHERE actor_id=:actor AND operation=:operation AND ticket=ANY(:tickets)
          AND fingerprint=:signature AND event_id IS NULL""",**params)
    if len(entries)!=len(tickets):
        raise ValueError('Check the saved operation and reopen this review.')
    if created:
        audit(db.session,user.id,'prepared','shelf',created[0]['id'],
              after=dict(action=action,receipt=receipt,slots=[r['id'] for r in created]))
    result=dict(ok=True,config=config,entries=metadata(user,entries,auth=(actor,state)))
    db.session.commit()
    return result


@bp.post('/proofs')
def proof_stage():
    payload=request.get_json()
    try:
        if not isinstance(payload,dict) or not isinstance(payload.get('data'),dict):
            raise ValueError('Review the selected operation.')
        return jsonify(prepare(current_user,payload['data'],payload.get('tickets',[])))
    except ValueError as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc)),409


def link(user,record,event,data):
    """Claim exact verified proof files with the inventory posting. Never commit here."""
    field=FIELDS[data['action']]
    keys=data.get('proofs',[])
    if not isinstance(keys,list):
        raise ValueError('Review the selected files.')
    ids=[services.identifier(k) for k in keys]
    if len(set(ids))!=len(ids) or (field=='destruction' and len(ids)>1):
        raise ValueError('Review the selected evidence.')
    rule=rule_for(field,True)
    mandatory=applicable(rule,documents.now())
    if not ids:
        if mandatory:
            raise ValueError('Upload and verify '+rule['caption']+' before confirming. Refresh the attachment settings.')
        return
    actor=Actor('healthcare',user.id,bool(user.is_admin))
    if not rule['enabled'] or not all(documents.allow(a,actor,Owner('pending',True),rule['policy'])
                                      for a in ('view','upload')):
        raise ValueError('Evidence settings changed. Check your permissions and review the attachments.')
    params=dict(actor=user.id,ids=ids,op=str(event.token),field=field,sig=digest(data),item=record.item_id,
                receipt=record.receipt_id,rid=record.id,eid=event.id,tid=rule['tid'])
    slots=rows(db.session,"""SELECT id FROM shelf_proofs WHERE id=ANY(:ids)
        AND actor_id=:actor AND operation=:op AND fingerprint=:sig AND field=:field
        AND item_id=:item AND receipt_id=:receipt AND event_id IS NULL
        AND (record_id IS NULL OR record_id=:rid) ORDER BY id FOR UPDATE""",**params)
    if len(slots)!=len(ids):
        raise ValueError('The files belong to a different operation or have already been used.')
    files=rows(db.session,"""SELECT a.id,a.state,a.item,a.etag,a.digest,l.proof_id
        FROM shelf_proof_files l JOIN apex_doc_files a ON a.id=l.file_id AND a.live=1
        JOIN apex_doc_owners o ON o.id=a.owner_id AND o.record_id=l.proof_id
        JOIN apex_doc_modules m ON m.id=o.module_id AND m.code='shelf'
        WHERE l.proof_id=ANY(:ids) AND a.type_id=:tid AND a.actor_id=:actor
        ORDER BY a.id FOR SHARE OF a""",**params)
    if sorted(ids)!=sorted(f['proof_id'] for f in files) or not all(documents.verified(f) for f in files):
        raise ValueError('Verify each selected file before confirming.')
    db.session.execute(text("""UPDATE shelf_proofs SET record_id=:rid,event_id=:eid WHERE id=ANY(:ids)"""),params)
    audit(db.session,user.id,'posted','shelf',ids[0],
          after=dict(record=record.id,event=event.id,files=[f['id'] for f in files]))
