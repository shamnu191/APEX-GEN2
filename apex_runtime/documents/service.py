"""Record-scoped documents. No implicit remote reconciliation or per-file reads."""
from datetime import datetime, timezone, timedelta
import hashlib
import re
import tempfile
from urllib.parse import unquote
import uuid

from flask import abort, current_app, request, has_request_context
from flask_login import current_user
from itsdangerous import URLSafeTimedSerializer, BadData
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .graph import required, Problem, identifier, LIMIT, TransferStopped
from .registry import (db, one, rows, audit, identity, discover, applicable, FORMATS)
from .settings import provider, connection
from . import task_files


def now():
    return datetime.now(timezone.utc)


def target(actor,code,pk,*,reserve=False):
    required(actor.workspace==current_app.config['APPLICATION_WORKSPACE'],'Wrong document workspace.')
    module=discover(actor.workspace).get(code)
    if not module:
        abort(404)
    resolve=module.resolve_for_reservation if reserve and module.resolve_for_reservation else module.resolve
    owner=resolve(current_user,identity(pk))
    required(owner and owner.ref,'The record has no business reference.')
    return module,owner


def allow(action,actor,owner,policy):
    role=policy['access'].get(action,'off')
    if action=='upload' and not (owner.edit and owner.upload):
        return False
    return role=='view' or (role=='admin' and actor.admin) or (role=='edit' and owner.edit)


def access(action,actor,owner,policy):
    required(allow('view',actor,owner,policy) and allow(action,actor,owner,policy),
             'Document permission required.')


def token_for(actor,row,code,pk):
    return [actor.workspace,str(actor.id),removal_proof(actor,code,pk,row)]


def signer():
    return URLSafeTimedSerializer(current_app.secret_key,salt='apex-doc-admin-v1')


# A page hosting a picker does not own its files. Check the canonical owner
# in addition to the record resolver, including any row and field restrictions.
REMOVAL_OWNERS = {
    'healthcare': {
        'tasks': ('tasks.list_tasks',),
        'invoices': ('invoices.list_invoices',),
        'products': ('items.list_items',),
        'receipts': ('warehouse_receipts.list_receipts',),
        'shipments': ('shipments.upcoming_shipments',),
        'purchases': ('procurement.purchase_orders',),
        'sales_po': ('operations.order_tracking',),
        'letters': ('guarantee_letters.index',),
        'asn': ('asn_booking.index',),
        'delivery_notes': ('delivery_notes.list_notes',),
        'shelf': ('damage_samples.index',),
        'delivery': ('delivery_requests.list_requests', 'delivery_requests.operations_requests'),
        # The evidence resolver checks the receipt, damage report or direct issue separately.
        'transfer_verification': ('transfer_out.list_transfers',),
        'physical': ('warehouse_receipts.list_receipts', 'damage_reports.list_reports', 'damage_samples.index'),
    },
    'life': {
        'tasks': ('tasks.list_tasks',),
        'invoices': ('invoices.list_invoices',),
        'work': ('factory.order_requests', 'factory.confirmed_orders'),
        'requirement': ('flow.materials',),
        'load': ('flow.shipping',),
    },
}


def can_remove(actor, code, row, owner, policy):
    if not allow('view',actor,owner,policy) or not owner.permits_type(row['field'],row['choice']):
        return False
    if actor.admin:
        return True
    # Unfinished uploads and exceptional missing-file recovery remain administrative.
    if row['state'] not in ('active', 'delete_pending', 'deleting') or not row['item']:
        return False
    if not owner.permits_removal(row['field'],row['choice']):
        return False
    from ..submodule_access import submodule_permissions
    for key in REMOVAL_OWNERS[actor.workspace].get(code, ()):
        grant = submodule_permissions(current_user, actor.workspace, key)
        if grant['view'] and grant['edit']:
            return True
    return False


def removal_proof(actor,code,pk,row):
    # Bind the confirmation to both permanent identities and the exact stored object.
    from .registry import enc
    bound = [actor.workspace, actor.id, code, pk, *[row[k] for k in (
        'owner_id','field','choice','type_id','id','state','modified','drive','folder',
        'provider','item','etag','bytes','digest','original','stored','label','reference','lease')]]
    return hashlib.sha256(enc(bound).encode()).hexdigest()


def removal_signer():
    return URLSafeTimedSerializer(current_app.secret_key,salt='apex-doc-removal-v1')


def public_file(actor,row,owner,policy,*,code,pk):
    active=row['state']=='active'
    busy=bool(row['expires'] and row['expires']>now())
    remove=not busy and can_remove(actor,code,row,owner,policy)
    name=row['stored'] if owner.filename_rule(row['field'],row['choice']) else row['original']
    data = dict(id=str(row['id']),name=name,stored=row['stored'],size=row['bytes'],
                reference=row['reference'],type=row['label'],status=row['state'],message=row['detail'],
                preview=active and allow('preview',actor,owner,policy),
                download=active and allow('download',actor,owner,policy),
                busy=busy,remove=remove,
                removal_token=removal_signer().dumps(removal_proof(actor,code,pk,row)) if remove else None,
                admin=signer().dumps(token_for(actor,row,code,pk)) if actor.admin else None)
    if code=='tasks' and row['actor_id']==actor.id:
        data['request_id']=row['request_id']
    return data


def listing(actor,code,pk,confirm=False):
    if code=='tasks':
        required(not confirm, 'Task attachments are optional.',400)
        return task_files.listing(actor,pk)
    module,owner=target(actor,code,pk)
    if confirm:
        required(owner.edit and module.action=='Confirm documents')
        lock_requirements(code, pk)
    state=one(db(),'SELECT * FROM apex_doc_state WHERE workspace=:w',w=actor.workspace)
    status=connection(actor,state)
    return _listing(actor, code, pk, module, owner, status, _slot_rows(code,[pk]), confirm)


def verification_reviews(actor, owners):
    """Drafts already authorized by Transfer Out. One local metadata read for the set."""
    code='transfer_verification'
    module=discover(actor.workspace)[code]
    state=one(db(),'SELECT * FROM apex_doc_state WHERE workspace=:w',w=actor.workspace)
    status=connection(actor,state)
    grouped={pk:[] for pk in owners}
    for row in _slot_rows(code,list(owners)):
        grouped[row['target_pk']].append(row)
    return {pk:_listing(actor,code,pk,module,owner,status,grouped[pk],False)
            for pk,owner in owners.items()}


def _slot_rows(code, ids):
    return rows(db(),"""SELECT r.target_pk,t.id tid,t.policy,t.code choice,t.title caption,t.enabled,t.required_since,
        t.folder destination,t.custom,t.registered AND f.registered AND m.registered effective,
        f.code field,f.title field_label,m.base_id,m.kind,a.*,
        CASE WHEN (m.code IN ('products','physical') OR t.required_since IS NOT NULL) AND a.id IS NULL THEN EXISTS(
          SELECT 1 FROM apex_doc_files past WHERE past.owner_id=o.id AND past.type_id=t.id
          AND past.live IS NULL AND past.state IN ('removed','deleted','missing_verified')) ELSE false END removed
        FROM apex_doc_modules m JOIN apex_doc_fields f ON m.id=f.module_id
        JOIN apex_doc_types t ON t.field_id=f.id
        CROSS JOIN unnest(CAST(:pks AS bigint[])) AS r(target_pk)
        LEFT JOIN apex_doc_owners o ON o.module_id=m.id AND o.record_id=r.target_pk
        LEFT JOIN apex_doc_files a ON a.owner_id=o.id AND a.type_id=t.id AND a.live=1
        WHERE m.code=:code AND ((m.registered AND f.registered AND t.registered AND t.enabled) OR a.id IS NOT NULL)
        ORDER BY f.id,t.sort_key,t.id""",pks=ids,code=code)


def _listing(actor,code,pk,module,owner,status,result,confirm):
    missing=[]
    out=[]
    for r in result:
        if not owner.permits_type(r['field'],r['choice']):
            continue
        policy=r['policy']
        mandatory=applicable(r,owner.created) and owner.applies_at_confirmation(r['field'],r['choice'])
        if mandatory and not verified(r):
            missing.append(r['caption'])
        if not allow('view',actor,owner,policy):
            continue
        configured=bool(r['destination'] and r['base_id'])
        out.append(dict(id=str(r['tid']),field=r['field'],choice=r['choice'],group=r['field_label'],label=r['caption'],
            required=mandatory,enabled=bool(r['effective'] and r['enabled']),configured=configured,formats=policy['formats'],limit=policy['limit'],
            upload=bool(not r['id'] and r['enabled'] and r['effective'] and configured and
                        status['active'] and owner.permits_upload(r['field'],r['choice']) and
                        allow('upload',actor,owner,policy)),
            removed=r['removed'],file=public_file(actor,r,owner,policy,code=code,pk=pk) if r['id'] else None))
    if confirm:
        required(owner.edit and module.action=='Confirm documents')
        required(not missing,'Upload and verify before confirming documents — '+', '.join(missing))
        audit(db(),actor.id,'documents_confirmed',code,pk,after=dict(reference=owner.ref,
              documents=[str(r['id']) for r in result if r['state']=='active']))
        db().commit()
    display_ref = getattr(owner, 'business_ref', None)
    return dict(reference=(display_ref+' · '+owner.ref if display_ref else owner.ref),slots=out,active=status['active'],action=module.action,
                canConfirm=bool(owner.edit and module.action=='Confirm documents' and
                                any(s['required'] for s in out)),complete=not missing)


def verified(row):
    return bool(row and row['state']=='active' and row['item'] and row['etag'] and row['digest'])


def lock_requirements(code, pk=None, *, lock=True):
    """Read the local policy and exact evidence under transaction locks."""
    rules=rows(db(),"""SELECT m.kind,m.drive base_drive,f.code field,t.id tid,t.code choice,
           t.title caption,t.enabled,t.policy,t.required_since,t.folder,t.drive
        FROM apex_doc_modules m JOIN apex_doc_fields f ON m.id=f.module_id
        JOIN apex_doc_types t ON t.field_id=f.id
        WHERE m.code=:code AND m.registered AND f.registered AND t.registered
        ORDER BY t.id""" + (" FOR SHARE OF m,f,t" if lock else ""),code=code)
    if pk is None or not rules:
        return rules,{}
    table=discover(current_app.config['APPLICATION_WORKSPACE'])[code].table
    linked=rows(db(),f"""SELECT d.* FROM apex_doc_modules m JOIN apex_doc_owners o ON o.module_id=m.id
        JOIN apex_doc_files d ON d.owner_id=o.id AND d.live=1
        WHERE m.code=:code AND o.record_id=:pk AND d.{table}_id=:pk
        ORDER BY d.id FOR SHARE OF d""",code=code,pk=pk)
    return rules,{f['type_id']:f for f in linked}


def load_proof(identity_,created,*,delivering):
    rules,files=lock_requirements('load',identity_)
    if not {'dispatch','evidence'}.issubset({r['field'] for r in rules}):
        raise ValueError('Dispatch document settings are unavailable. Refresh and retry.')
    missing=[r['caption'] for r in rules if (r['field']!='dispatch')==delivering
             and applicable(r,created) and not verified(files.get(r['tid']))]
    if missing:
        raise ValueError('Upload and verify before '+('recording delivery' if delivering else 'dispatch')+' — '+', '.join(missing))


def delivery_requirements(created):
    rules,_=lock_requirements('load', lock=False)
    return [r['caption'] for r in rules if r['field']!='dispatch' and applicable(r,created)]


def dispatch_document_required(created):
    rules,_=lock_requirements('load', lock=not has_request_context() or request.method!='GET')
    return any(r['field']=='dispatch' and applicable(r,created) for r in rules)


def clean(text_):
    name=re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|#%~\u202a-\u202e\u2066-\u2069]','_',str(text_)).strip(' .')
    if name.casefold().split('.')[0] in ('con','prn','aux','nul','desktop','forms') or re.match(r'^(?:com|lpt)\d\b',name,re.I):
        name='_'+name
    return name


def filename(reference,caption,original,policy):
    base,ext=original.rsplit('.',1)
    parts={'reference_type':[reference,caption],'reference':[reference],
           'reference_type_date':[reference,caption,now().astimezone(timezone(timedelta(hours=3))).strftime('%d-%m-%Y')],
           'original':[base]}[policy['naming']]
    stem='_'.join(clean(x) for x in parts).strip(' .')
    required(stem and len(stem)<=234,'Choose a shorter document name or naming rule.',400)
    return stem+'.'+ext.lower()


def validate_name(name,media,size,policy):
    required(isinstance(name,str) and 0<len(name)<=255 and not re.search(r'[\x00-\x1f\x7f/\\]',name)
             and '.' in name and name.rsplit('.',1)[0].strip(' .'),'Invalid original filename.',400)
    ext=name.rsplit('.',1)[1].lower()
    required(ext in policy['formats'] and media==FORMATS.get(ext),'File type, extension and policy do not match.',415)
    required(0<size<=min(LIMIT,policy['limit']*1024*1024),'Invalid size or file exceeds this type’s limit.',413)


def validate_contents(stream,media):
    try:
        stream.seek(0)
        if media=='application/pdf':
            from pypdf import PdfReader
            if stream.read(5)!=b'%PDF-':
                raise ValueError()
            stream.seek(0)
            tail=b''
            while data:=stream.read(65536):
                chunk=tail+data
                if re.search(br'/(?:JavaScript|JS|OpenAction|Launch|EmbeddedFile|RichMedia|AA|XFA)\b',chunk):
                    raise ValueError()
                tail=chunk[-1024:]
            if b'%%EOF' not in tail:
                raise ValueError()
            stream.seek(0)
            reader=PdfReader(stream,strict=True)
            if reader.is_encrypted or '/Pages' not in reader.root_object:
                raise ValueError()
        else:
            from PIL import Image
            stream.seek(0)
            with Image.open(stream) as image:
                if (image.width*image.height>24000000 or Image.MIME.get(image.format)!=media
                        or getattr(image,'is_animated',False)):
                    raise ValueError()
                image.verify()
        stream.seek(0)
    except Exception:
        raise Problem('Choose a valid non-encrypted PDF, JPEG or PNG without active content.',415) from None


def slot(actor,code,pk,tid,lock=False):
    module,owner=target(actor,code,pk,reserve=lock)
    row=one(db(),"""SELECT m.id mid,m.kind,m.base_id,m.drive base_drive,f.code field,t.*
        FROM apex_doc_modules m JOIN apex_doc_fields f ON m.id=f.module_id
        JOIN apex_doc_types t ON t.field_id=f.id
        WHERE m.code=:code AND t.id=:tid AND f.registered AND t.registered
            AND m.registered AND t.enabled""" + (' FOR SHARE OF m, f, t' if lock else ''),
            code=code,tid=identity(tid))
    required(row and module.table==row['kind'])
    required(owner.permits_type(row['field'],row['code']),'This document type is unavailable for this record.')
    access('upload',actor,owner,row['policy'])
    required(owner.permits_upload(row['field'],row['code']),
             'Only fully delivered notes can receive proof.' if code=='delivery_notes' else
             'Upload requires a matching saved receipt status on an active invoice. Refresh the invoice first.',409)
    required(row['folder'] and row['base_id'],'Storage destination not configured')
    return module,owner,row


def life_invoice(actor, code):
    return actor.workspace == 'life' and code == 'invoices'


def file_for(actor,code,pk,file_id,*,lock=False):
    if code=='tasks':
        return task_files.file_for(actor,pk,file_id,lock)
    module,owner=target(actor,code,pk)
    row=one(db(),"""SELECT a.*,t.policy,m.kind,f.code field,t.code choice FROM apex_doc_files a
         JOIN apex_doc_owners o ON a.owner_id=o.id JOIN apex_doc_modules m ON m.id=o.module_id
         JOIN apex_doc_types t ON a.type_id=t.id JOIN apex_doc_fields f ON f.id=t.field_id AND f.module_id=m.id
         WHERE a.id=:id AND a.live=1 AND m.code=:code AND o.record_id=:pk"""+
            (' FOR UPDATE OF a FOR SHARE OF m, f, t' if lock else ''),id=identity(file_id),code=code,pk=pk)
    if row and code=='delivery_notes':
        required(one(db(),'SELECT id FROM delivery_note_proofs WHERE note_id=:pk AND file_id=:fid',
                     pk=pk, fid=row['id']), 'No matching proof for this Delivery Note.',404)
    if row and code=='shelf':
        required(one(db(),'SELECT id FROM shelf_proof_files WHERE proof_id=:pk AND file_id=:fid',
                     pk=pk, fid=row['id']), 'No matching evidence for this operation.',404)
    if row and life_invoice(actor,code):
        required(one(db(),'SELECT id FROM life_invoice_files WHERE invoice_id=:pk AND file_id=:fid'
                     + (' FOR SHARE' if lock else ''),pk=pk,fid=row['id']),
                 'No matching Sierra Life invoice attachment.',404)
    required(row and row['kind']==module.table and (code in ('delivery_notes','shelf')
             or life_invoice(actor,code) or row.get(module.table+'_id')==pk),
             'No matching attachment in this workspace.',404)
    required(owner.permits_type(row['field'],row['choice']),'This document type is unavailable for this record.')
    access('view',actor,owner,row['policy'])
    row.update(document_group=code,record_id=pk)
    return owner,row


def record(c,actor,row,action,**extra):
    metadata={k:row.get(k) for k in ('reference','label','original','stored','drive','item','owner_id',
                  'type_id','state','actor_id','started','modified','detail','digest','folder')}
    if row.get('document_group'):
        metadata.update(workspace=actor.workspace, performed_by=actor.id,
            document_group=row['document_group'], record_id=row['record_id'],
            field=row['field'], choice=row['choice'], outcome=action)
    metadata.update(extra)
    audit(c,actor.id,action,'file',row['id'],after=metadata)


def transition(actor,row,state,*,detail=None,release=False,action=None):
    pk=row['id']
    required(row['kind'] in {m.table for m in discover(actor.workspace).values()})
    task = row['kind']=='task_attachments'
    if task:
        task_files.publish(actor,row,state,release)
    proof = row['kind']=='delivery_notes'
    if proof and state=='active' and row['state']=='uploading':
        # Revalidate after OneDrive I/O, including recovery. Never hold a note
        # or policy lock during an upload. An interrupted link remains pending.
        link=one(db(),'SELECT note_id FROM delivery_note_proofs WHERE file_id=:id',id=pk)
        required(link, 'Proof link unavailable.',409)
        _,owner,policy=slot(actor,'delivery_notes',link['note_id'],row['type_id'],True)
        required(owner.ref==row['reference'] and policy['drive']==row['drive'] and
                 policy['folder']==row['folder'],'The note or destination changed. Review the proof.',409)
        validate_name(row['original'], row['media'], row['bytes'], policy['policy'])
    shelf = row['kind']=='shelf_proofs'
    if shelf and state=='active' and row['state']=='uploading':
        link=one(db(),'SELECT proof_id FROM shelf_proof_files WHERE file_id=:id',id=pk)
        required(link, 'Evidence link unavailable.',409)
        _,owner,policy=slot(actor,'shelf',link['proof_id'],row['type_id'],True)
        required(owner.ref==row['reference'] and policy['drive']==row['drive'] and
                 policy['folder']==row['folder'],'The destination changed. Review the evidence.',409)
        validate_name(row['original'], row['media'], row['bytes'], policy['policy'])
    separate_link = task or proof or shelf or life_invoice(actor,row.get('document_group'))
    unlink=', '+row['kind']+'_id=NULL' if release and not separate_link else ''
    # A timed-out document operation must not finish a later retry.
    claim=' AND modified=:claim' if 'claim' in row else ''
    # A later repair, claim, replacement or owner change invalidates this write.
    if row['state']=='deleting':
        claim+=(' AND owner_id=:oid AND type_id=:tid AND drive=:drive AND folder=:folder'
                ' AND item IS NOT DISTINCT FROM :item AND stored=:stored AND bytes=:size AND digest=:digest'
                ' AND etag IS NOT DISTINCT FROM :expected_tag')
    updated=one(db(),"""UPDATE apex_doc_files SET state=:status,modified=clock_timestamp(),detail=:detail,
                live=:occupied,item=:item,etag=:tag,expires=NULL"""+unlink+"""
                WHERE id=:pk AND live=1 AND lease IS NOT DISTINCT FROM :lease AND state=:prior"""+claim+" RETURNING *",
                pk=pk,claim=row.get('claim'),lease=row['lease'],prior=row['state'],status=state,item=row.get('item'),
                tag=row.get('etag'),occupied=None if release else 1,detail=detail,
                oid=row['owner_id'],tid=row['type_id'],drive=row['drive'],folder=row['folder'],
                stored=row['stored'],size=row['bytes'],digest=row['digest'],expected_tag=row.get('expected_tag',row.get('etag')))
    required(updated,'Document operation changed. Refresh attachments.')
    if row.get('document_group'):
        updated.update({k:row[k] for k in ('document_group','record_id','field','choice')})
    record(db(),actor,updated,action or state,prior=row['state'], **row.get('recovery_meta',{}))
    db().commit()


def reservation(actor,code,pk,tid,name,media,size,digest,request_id):
    module,owner,t=slot(actor,code,pk,tid,True)
    validate_name(name,media,size,t['policy'])
    service=provider(actor,anchor=False)
    required(t['drive']==t['base_drive']==service.drive,'Reconfigure the destination for this drive.')
    if code=='tasks':
        return task_files.reserve(actor,pk,owner,t,service,name,media,size,digest,request_id)
    rule=owner.filename_rule(t['field'],t['code'])
    if rule:
        parts=[clean(part).strip(' -') for part in rule(pk,owner.ref,t['code'])]
        required(all(parts),'Check the saved references before naming this document.',400)
        stem='-'.join(parts)
        required(len(stem)<=234,'The combined document references exceed the filename limit.',400)
        stored=stem+'.'+name.rsplit('.',1)[1]
    else:
        stored=filename(owner.ref,t['title'],name,t['policy'])
    anchor=one(db(),"""INSERT INTO apex_doc_owners(module_id,record_id,reference) VALUES(:m,:pk,:ref)
        ON CONFLICT(module_id,record_id) DO NOTHING RETURNING id""",m=t['mid'],pk=pk,ref=owner.ref)
    if not anchor:
        anchor=one(db(),'SELECT id FROM apex_doc_owners WHERE module_id=:m AND record_id=:pk',m=t['mid'],pk=pk)
    # The immutable owner FK and the live business FK protect both history and
    # the actual record. One non-null occupancy value spans all pending states.
    # A dedicated immutable FK pair keeps old workers compatible without
    # altering the shared table. The owner/type/live uniqueness still applies.
    separate_link = code in ('delivery_notes','shelf') or life_invoice(actor,code)
    ref_column,ref_value = ('','') if separate_link else (','+module.table+'_id',',:pk')
    row=one(db(),f"""INSERT INTO apex_doc_files(owner_id,type_id,live,state,request_id,actor_id,started,modified,
            provider,drive,folder,original,stored,media,bytes,digest,reference,label,lease,expires{ref_column})
        VALUES(:o,:t,1,'uploading',:key,:actor,now(),now(),'OneDrive',:drive,:folder,:name,:stored,:mime,
          :size,:digest,:ref,:label,:lease,now()+interval '10 minutes'{ref_value})
        ON CONFLICT DO NOTHING RETURNING *""",o=anchor['id'],t=tid,key=request_id,actor=actor.id,
        drive=service.drive,folder=t['folder'],name=name,stored=stored,mime=media,size=size,
        digest=digest,ref=owner.ref,label=t['title'],lease=uuid.uuid4().hex,pk=pk)
    if not row:
        old=one(db(),"""SELECT id,state,stored FROM apex_doc_files WHERE request_id=:k AND actor_id=:a AND
           owner_id=:o AND type_id=:t AND digest=:d AND original=:n""",k=request_id,a=actor.id,
           o=anchor['id'],t=tid,d=digest,n=name)
        db().rollback()
        if old and old['state']=='active':
            return None,None,old
        raise Problem('This upload was already submitted or the slot is occupied. Refresh Attachments.')
    if code=='shelf':
        one(db(),'INSERT INTO shelf_proof_files(proof_id,file_id) VALUES(:pk,:fid) RETURNING id',
            pk=pk,fid=row['id'])
        row.update(document_group=code,record_id=pk,field=t['field'],choice=t['code'])
    if code=='delivery_notes':
        one(db(),'INSERT INTO delivery_note_proofs(note_id,file_id) VALUES(:pk,:fid) RETURNING id',
            pk=pk,fid=row['id'])
        row.update(document_group=code,record_id=pk,field=t['field'],choice=t['code'])
    if life_invoice(actor,code):
        one(db(),'INSERT INTO life_invoice_files(invoice_id,file_id) VALUES(:pk,:fid) RETURNING id',
            pk=pk,fid=row['id'])
        row.update(document_group=code,record_id=pk,field=t['field'],choice=t['code'])
    row['kind']=module.table
    record(db(),actor,row,'reserved')
    db().commit()
    return service,t,row


def stage(row):
    return 'APEX-'+row['lease']+'.'+row['stored'].rsplit('.',1)[1]


def same_file(service,row,obj,*,allow_stage=False):
    parent=obj.get('parentReference') or {}
    required(obj.get('id') and (not row.get('item') or obj['id']==row['item'])
             and isinstance(obj.get('file'),dict) and not any(k in obj for k in ('remoteItem','deleted','folder','error')),
             'OneDrive returned a different identity. Review the original ID.')
    required(parent.get('driveId')==service.drive==row['drive'], 'The original drive does not match.')
    required(parent.get('id')==row['folder'], 'The document moved from its approved folder.')
    required(obj.get('name')==row['stored'] or allow_stage and obj.get('name')==stage(row),
             'The registered filename changed. Check the original document.')
    required(obj.get('size')==row['bytes'], 'The document size changed. Review the original file.')
    tag=obj.get('eTag')
    required(isinstance(tag,str) and tag.strip() and not any(c in tag for c in '*\r\n'),
             'OneDrive returned no usable version. Retry verification.',503)
    row['item']=identifier(obj['id'])
    return tag


def stable_version(service,row,obj,*,pending=False):
    required(row.get('item') and row['provider']=='OneDrive' and 0<row['bytes']<=LIMIT,
             'The original file identity or byte count is unavailable.')
    required(re.fullmatch('[0-9a-f]{64}',row.get('digest') or ''),'The original SHA-256 digest is missing or invalid.')
    tag=same_file(service,row,obj,allow_stage=pending)
    verify(service,row)
    service.cache.clear()
    service.anchor(service.top)
    service.path(row['folder'])
    latest=service.removal_item(row['item'])
    required(latest and same_file(service,row,latest,allow_stage=pending)==tag,
             'The document version changed during verification. Review and retry.')
    return tag


def verify(service,row,output=None):
    h=hashlib.sha256()
    count=0
    def sink(chunk):
        nonlocal count
        count+=len(chunk)
        required(count<=row['bytes'],'The document size changed. Administrator review required.')
        h.update(chunk)
        if output:
            output.write(chunk)
    service.content(row['item'],sink)
    required(count==row['bytes'],'Incomplete OneDrive transfer. Verify access and retry.',503)
    required(h.hexdigest()==row['digest'],
             'The file contents differ from the original. Administrator review required.',409)


def finish_upload(service,row,obj):
    discovered = not row.get('item')
    tag=same_file(service,row,obj,allow_stage=True)
    verify(service,row)
    if discovered and row['kind']=='task_attachments':
        # Recovery may find a staged file after the final chunk response
        # was lost. Bind its verified ID before any remote rename, so even
        # a second interruption resumes by ID rather than sending bytes again.
        required(one(db(),"""UPDATE apex_doc_files SET item=:item
            WHERE id=:fid AND live=1 AND item IS NULL AND state='uploading'
            AND lease=:lease AND modified=:claim RETURNING id""",
            fid=row['id'],lease=row['lease'],claim=row['claim'],item=row['item']),
            'This upload changed. Reopen the task.',409)
        db().commit()
    if obj['name']==stage(row):
        if row['kind']=='task_attachments':
            task_files.choose_available(service,row)
        else:
            required(not service.named(row['folder'],row['stored']),'A file already has this name. Administrator review required.')
        service.rename(row['item'],tag,row['stored'])
    final=service.get(row['item'])
    row['etag']=same_file(service,row,final)
    service.cache.clear()
    service.anchor(service.top)
    service.path(row['folder'])


def upload(actor,code,pk,tid):
    required(not request.args and not request.mimetype.startswith('multipart/'),
             'Send one raw document without a destination.',400)
    name=unquote(request.headers.get('X-Document-Name',''))
    media=request.mimetype
    size=request.content_length or 0
    try:
        key=str(uuid.UUID(request.headers.get('X-Document-Request','')))
    except (TypeError, ValueError):
        raise Problem('A unique document request is required.',400) from None
    _,_,t=slot(actor,code,pk,tid)
    validate_name(name,media,size,t['policy'])
    if code=='products' and t['field']=='photo':
        required(media in ('image/jpeg','image/png'),'Choose a JPG or PNG product photo.',400)
    db().rollback()
    digest=hashlib.sha256()
    with tempfile.SpooledTemporaryFile(max_size=262144,mode='w+b') as stream:
        while data:=request.stream.read(65536):
            required(stream.tell()+len(data)<=size,'Unexpected content length.',400)
            digest.update(data)
            stream.write(data)
        required(stream.tell()==size,'Upload incomplete.',400)
        validate_contents(stream,media)
        if code=='transfer_verification' and media=='application/pdf':
            from SIERRA_HEALTHCARE.app.modules.transfer_out.verification_pdf import is_blank, matches_review
            required(not is_blank(stream),'This is the blank verification PDF. Sign the sheet and upload a signed copy or scan.',400)
            required(matches_review(stream,pk),'This PDF identifies a different transfer. Select the signed copy for this review.',400)
        service,t,row=reservation(actor,code,pk,tid,name,media,size,digest.hexdigest(),key)
        if not service:
            return str(row['id'])
        url=None
        sent=bool(row.get('resuming'))
        cancel=request.environ.get('apex.document_cancel')
        try:
            service.anchor(service.top)
            service.path(row['folder'],t['base_id'])
            if sent:
                # A lost response may have left a verified item or a staged file.
                # Reuse its immutable identity and check the exact bytes again.
                existing = (service.get(row['item']) if row['item'] else
                            service.named(row['folder'],stage(row)))
                if existing:
                    finish_upload(service,row,existing)
                    transition(actor,row,'active',action='upload_recovered')
                    return str(row['id'])
                service.confirm_absence(row['folder'],None,[stage(row)])
                sent=False
            if code!='tasks':
                required(not service.named(row['folder'],row['stored']),
                         'A different file already uses this name. Choose a different naming rule.')
            # A server-generated staging name distinguishes a lost response from an
            # unrelated, pre-existing document. The capability is never persisted.
            required(not cancel or not cancel.is_set(),'Upload cancelled.',409)
            url=service.start(row['folder'],stage(row))
            sent=True
            reply=service.transfer(url,stream,size,cancel)
            same_file(service,row,reply,allow_stage=True)
            saved = one(db(),"""UPDATE apex_doc_files SET item=:item WHERE id=:id AND state='uploading'
                AND lease=:lease""" + (' AND modified=:claim' if row.get('claim') else '') + ' RETURNING id',
                id=row['id'],lease=row['lease'],item=row['item'],claim=row.get('claim'))
            required(saved,'The upload changed. Reopen the record.',409)
            db().commit()
            finish_upload(service,row,service.get(row['item']))
            transition(actor,row,'active')
            return str(row['id'])
        except Exception as exc:
            db().rollback()
            if isinstance(exc,TransferStopped):
                sent=False
                url=None
            if url and not row.get('item'):
                service.discard(url)
            msg='Upload outcome is pending. Ask an administrator to verify the document.' if sent else 'Upload stopped before transfer.'
            transition(actor,row,'upload_pending' if sent else 'failed',detail=msg,release=not sent)
            if isinstance(exc,Problem):
                raise
            raise Problem(msg,503) from None


def download(actor,code,pk,fid,action):
    owner,row=file_for(actor,code,pk,fid)
    access(action,actor,owner,row['policy'])
    required(row['state']=='active','Document operation in progress.')
    service=provider(actor,anchor=False)
    required(service.drive==row['drive'],'The original drive must be available.')
    db().rollback()
    output=tempfile.SpooledTemporaryFile(max_size=262144,mode='w+b')
    try:
        # Explicit download only: ensure the registered folder is still within
        # the active workspace, and the file has not moved before reading content.
        # Never do these remote checks during register or attachment-list loading.
        service.anchor(service.top)
        service.path(row['folder'])
        same_file(service,row,service.get(row['item']))
        verify(service,row,output)
        output.seek(0)
        record(db(),actor,row,action)
        db().commit()
        row['download_name']=row['stored'] if owner.filename_rule(row['field'],row['choice']) else row['original']
        return output,row
    except Exception:
        output.close()
        raise


def file_operation(actor,code,pk,fid,op,confirmation):
    required(op in ('remove','recover','missing','restore'), 'Invalid document action.',400)
    required(op=='remove' or actor.admin,'Only a workspace administrator may recover documents.')
    required(isinstance(confirmation,str) and 0<len(confirmation)<=2048,
             'Reopen the document and confirm this action again.',403)
    owner,row=file_for(actor,code,pk,fid,lock=True)
    if op=='remove':
        required(can_remove(actor,code,row,owner,row['policy']),
                 'Removal requires Edit access to this record and document.')
        verifier, expected=removal_signer(), removal_proof(actor,code,pk,row)
    else:
        verifier, expected=signer(), token_for(actor,row,code,pk)
    try:
        proof=verifier.loads(confirmation,max_age=600)
    except BadData:
        raise Problem('Reopen the document and confirm this action again.') from None
    required(proof==expected,'The document changed. Confirm again.',409)
    required(not row['expires'] or row['expires']<=now(),'This document has a transfer in progress.')
    if op=='restore':
        from .recovery import restore
        return restore(actor,row)
    pending=row['state'].startswith('upload')
    required(op!='recover' or pending,'Select a valid recovery operation.',400)
    service=provider(actor,anchor=False)
    required(row['drive']==service.drive,'Restore access to the original drive before recovery.')
    working='uploading' if pending else 'deleting'
    prior=row['state']
    from .recovery import intent as prior_intent, recheck, bound, IDENTITY
    if not pending:
        linked=bound(actor,fid)
        required(all(linked.get(k)==row.get(k) for k in IDENTITY),'The original document link changed.')
    verified_prior=prior!='active' and prior_intent(row)
    if prior.startswith('delet') and op=='missing':
        required(verified_prior,'No verified removal intent. Use Verify & Restore for administrator review.')
    # Serialize decisions without holding a database transaction across network I/O.
    claim=one(db(),"""UPDATE apex_doc_files SET state=:s,modified=clock_timestamp(),
        expires=now()+interval '10 minutes' WHERE id=:id RETURNING modified""",s=working,id=fid)
    row['claim']=row['modified']=claim['modified']
    retry=op=='remove' and prior!='active' and verified_prior
    row['state']=working
    record(db(),actor,row,op+'_requested',prior=prior)
    db().commit()
    try:
        service.anchor(service.top)
        service.path(row['folder'])
        names=[row['stored'],stage(row)] if pending else [row['stored']]
        if op=='missing':
            # Exceptional, explicitly confirmed reconciliation. Never issue a DELETE here.
            service.confirm_absence(row['folder'],row['item'],names)
            recheck(actor,row,service)
            transition(actor,row,'missing_verified',release=True,action='administrator_verified_missing')
            return
        if row['item']:
            obj=service.removal_item(row['item'])
        elif op=='recover':
            obj=service.named(row['folder'],stage(row))
        else:
            raise Problem('No verified file ID. Recover the upload or investigate the original location before verifying absence.')
        if obj is None and retry:
            # A prior attempt verified the exact ID and contents before issuing
            # DELETE. Reconcile a lost response without deleting a second time.
            service.confirm_absence(row['folder'],row['item'],names)
            recheck(actor,row,service,remove=True)
            transition(actor,row,'removed',release=True,action='removal_reconciled')
            return
        required(obj,'OneDrive did not return the document. Use Verify missing only after investigating the original location.')
        if op=='recover':
            finish_upload(service,row,obj)
            transition(actor,row,'active',action='upload_recovered')
            return
        tag=stable_version(service,row,obj,pending=pending)
        recheck(actor,row,service,remove=True)
        # Store the verified target before contacting Graph for deletion. An
        # exception after DELETE must leave enough evidence for a read-only retry.
        intent=one(db(),"""UPDATE apex_doc_files SET etag=:tag WHERE id=:id AND live=1
            AND item=:item AND state=:state AND modified=:claim AND expires>clock_timestamp()
            RETURNING id""",id=fid,item=row['item'],tag=tag,state=working,claim=row['claim'])
        required(intent,'The operation changed. Reopen the document before retrying.',409)
        record(db(),actor,row,'removal_verified_identity',etag=tag,bytes=row['bytes'])
        db().commit()
        row['etag']=tag
        # stable_version already rechecked the chain and exact item after streaming.
        service.remove(row['item'],tag)
        service.confirm_absence(row['folder'],row['item'],names)
        transition(actor,row,'removed',release=True)
    except Exception as exc:
        db().rollback()
        state='upload_pending' if pending else ('active' if op=='missing' and prior=='active' else 'delete_pending')
        message=('Operation unconfirmed. The slot remains reserved. Review the original folder and retry.'
                 if op!='recover' else 'Upload unconfirmed. Review the original file and retry recovery.')
        if isinstance(exc,(PermissionError,)):
            message='Record access changed. The file remains reserved for review.'
        elif isinstance(exc,Problem):
            message=str(exc)[:380]
        transition(actor,row,state,detail=message,action=op+'_failed')
        if isinstance(exc,Problem):
            raise
        raise Problem('Operation unconfirmed. The slot remains occupied.',503) from None

