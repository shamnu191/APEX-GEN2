"""0308: explicitly reviewed same-person confirmation of unanchored Admin actors.

This is not an exception to the incarnation check. It records a verified
creation anchor on an existing, unambiguous binding. Only a trusted deployment
operator who has independently established same-person ownership may approve
it. No account, role, grant, business FK, retirement fence or event is moved.
"""
from datetime import datetime, timezone, timedelta
from importlib import import_module
from uuid import UUID, uuid4
import hmac
import json
from sqlalchemy import text
from apex_runtime.identity_binding import IdentityConflict, stamp
from apex_runtime.identity_repair import ids, lock_identity, _json_rows, _remote
from apex_runtime.pairing import _parts, _digest, _sign, _active_admin, require_local_pair, diagnose

PROTOCOL = 'life-admin-anchor-v1'


def _one(value):
    return ids([value])[0]


def _active(row):
    return bool(row and row['is_admin'] and row['is_active'] and row['access_status'] == 'ACTIVE')


def source_response(payload):
    """One indexed Healthcare read of the current reviewer and target admins."""
    here, _, db, _, _ = _parts()
    if here != 'healthcare':
        raise IdentityConflict('Administrator review source must be Healthcare.')
    _, _, instance, peer = require_local_pair(db.session)
    if (payload.get('source_instance'), payload.get('destination_instance')) != (instance, peer):
        raise IdentityConflict('Administrator review does not match the current database pairing.')
    selected = ids(payload.get('user_ids'))
    reviewer_id = _one(payload.get('admin_id'))
    db.session.execute(text("SET LOCAL statement_timeout='10s'"))
    rows = _json_rows(db.session.execute(text('''SELECT id,username,email,created_at,is_active,is_admin,
        access_status,auth_version FROM users WHERE id=ANY(:ids) ORDER BY id'''),
        {'ids': sorted(set(selected + [reviewer_id]))}).mappings())
    by_id = {row['id']: row for row in rows}
    if not _active(by_id.get(reviewer_id)):
        raise IdentityConflict('An active shared Administrator must review this operation.')
    if any(not _active(by_id.get(uid)) for uid in selected):
        raise IdentityConflict('Every selected account must be an existing active shared Administrator.')
    return {'source_instance': instance, 'destination_instance': peer,
        'reviewer': by_id[reviewer_id], 'users': [by_id[uid] for uid in selected]}


def _source(payload, package, db):
    here, _, instance, peer = require_local_pair(db.session)
    if here != 'life' or (payload.get('source_instance'), payload.get('destination_instance')) != (peer, instance):
        raise IdentityConflict('Administrator review does not match the current Life database pairing.')
    db.session.rollback()  # No destination connection is held during the callback.
    value = _remote(package, 'identity/admin-repair/source',
        {k: payload[k] for k in ('admin_id', 'user_ids', 'source_instance', 'destination_instance')})
    if (value.get('source_instance'), value.get('destination_instance')) != (peer, instance):
        raise IdentityConflict('The authenticated Administrator source changed.')
    if not _active(value.get('reviewer')) or value['reviewer']['id'] != _one(payload['admin_id']):
        raise IdentityConflict('The reviewing Administrator is no longer authorized.')
    if [row['id'] for row in value.get('users', [])] != ids(payload['user_ids']) or any(not _active(row) for row in value['users']):
        raise IdentityConflict('The reviewed shared Administrator accounts changed.')
    _, _, fresh_instance, fresh_peer = require_local_pair(db.session)
    if (fresh_instance, fresh_peer) != (instance, peer):
        raise IdentityConflict('The database pairing changed during Administrator review.')
    return value


def snapshot(store, source):
    selected = [row['id'] for row in source['users']]
    # The mapping, email and reserved username have existing unique indexes.
    # Fetch all exact owners in a single bounded query; no historical business scan.
    rows = _json_rows(store.execute(text('''SELECT u.id AS life_id,u.username,u.email,u.created_at,u.is_active,
      u.is_admin,u.staff_access,u.access_status,u.auth_version,i.id AS mapping_id,
      i.healthcare_identity_id AS mapped_to,i.central_created_at,
      coalesce(s.revision,0) AS revision,coalesce(s.applied_revision,0) AS applied_revision,
      coalesce(s.status,'UNVERIFIED') AS state,
      EXISTS(SELECT 1 FROM life_retired_actors r WHERE r.user_id=u.id) AS retired
      FROM users u LEFT JOIN life_identities i ON i.user_id=u.id
      LEFT JOIN user_workspace_access_states s ON s.user_id=u.id AND s.workspace='life'
      WHERE i.healthcare_identity_id=ANY(:ids) OR u.email=ANY(:emails) OR u.username=ANY(:names)
      ORDER BY u.id LIMIT 76'''), {'ids':selected,'emails':[u['email'] for u in source['users'] if u['email']],
        'names':['identity:'+str(uid) for uid in selected]}).mappings())
    if len(rows)>75:
        raise IdentityConflict('Too many related actors. Review a smaller Administrator group.')
    return {'source':source, 'life_accounts':rows}


def classify(value):
    """Eligibility is NOT proof of ownership; explicit same-person review is required."""
    output=[]
    rows=value['life_accounts']
    for shared in value['source']['users']:
        uid=shared['id']; name=f'identity:{uid}'
        related=[r for r in rows if r['mapped_to']==uid or r['username']==name or
            (shared['email'] and r['email']==shared['email'])]
        mapped=[r for r in related if r['mapped_to']==uid]
        actor=mapped[0] if len(mapped)==1 else None
        entry={'shared_id':uid,'shared_username':shared['username'],'shared_created_at':shared['created_at'],
            'life_id':actor['life_id'] if actor else None,'mapping_id':actor['mapping_id'] if actor else None,
            'life_created_at':actor['created_at'] if actor else None,
            'central_created_at':actor['central_created_at'] if actor else None,
            'life_username':actor['username'] if actor else None,
            'life_revision':actor['revision'] if actor else None,
            'life_is_admin':actor['is_admin'] if actor else None,
            'life_staff_access':actor['staff_access'] if actor else None,
            'life_applied_revision':actor['applied_revision'] if actor else None}
        if not related:
            status='no_existing_binding'; reason='No conflicting local account; normal authorized creation remains available.'
        elif not actor or len(related)!=1 or not actor['mapping_id'] or actor['username']!=name or actor['retired']:
            status='blocked'; reason='Ambiguous, retired or noncanonical Life mapping. No automatic adoption is permitted.'
        elif not _active(shared) or not actor['is_active'] or actor['access_status']!='ACTIVE' or actor['state']=='PENDING':
            status='blocked'; reason='An account is inactive, blocked, or has a pending Life permission revision.'
        else:
            try:
                birth=stamp(shared['created_at']); anchor=actor['central_created_at']
                if anchor:
                    if stamp(anchor)==birth:
                        status='already_verified'; reason='Existing account creation anchor matches; no repair is necessary.'
                    else:
                        status='blocked'; reason='An existing creation anchor disagrees. Never replace an established identity anchor.'
                elif not shared['email'] or actor['email']!=shared['email']:
                    status='blocked'; reason='The original binding has no exact shared contact match. Separate ownership reconciliation is required.'
                elif stamp(actor['created_at']) >= birth:
                    status='normal_legacy_binding'; reason='The existing normal identity verification can anchor this mapping.'
                else:
                    status='review_required'; reason='Unanchored older Administrator mapping. Independently verify that both records belong to the same person before approval.'
            except (TypeError,ValueError,AttributeError,OverflowError):
                status='blocked'; reason='Creation identity could not be verified.'
        output.append({**entry,'status':status,'reason':reason})
    return output


def pairs(values):
    if not isinstance(values,(list,tuple)) or not 1<=len(values)<=25:
        raise IdentityConflict('Choose 1–25 exact shared:Life Administrator ID pairs.')
    result=[]
    for value in values:
        if isinstance(value,str): value=value.split(':')
        if not isinstance(value,(list,tuple)) or len(value)!=2:
            raise IdentityConflict('Use --binding SHARED_ID:LIFE_ID, with exact permanent IDs.')
        result.append([_one(value[0]),_one(value[1])])
    if len({r[0] for r in result})!=len(result) or len({r[1] for r in result})!=len(result):
        raise IdentityConflict('Each reviewed shared and Life actor ID must be unique.')
    return sorted(result)


def validate_bindings(value, selected):
    selected=pairs(selected)
    candidates={r['shared_id']:r for r in classify(value)}
    if set(candidates)!={r[0] for r in selected}:
        raise IdentityConflict('The review must cover exactly the selected Administrator accounts.')
    changes=[]
    for shared_id,life_id in selected:
        row=candidates[shared_id]
        if row['status']!='review_required' or row['life_id']!=life_id:
            raise IdentityConflict(f'Administrator {shared_id}: {row["reason"]} No binding was changed.')
        changes.append({'shared_id':shared_id,'life_id':life_id,'mapping_id':row['mapping_id'],
            'before':None,'after':stamp(row['shared_created_at']),
            'action':'confirm_existing_same_person_administrator_binding'})
    return changes


def _validate_plan(bundle, confirm):
    plan=bundle.get('plan') if isinstance(bundle,dict) else None
    if not isinstance(plan,dict) or plan.get('protocol')!=PROTOCOL:
        raise IdentityConflict('Invalid Administrator identity review file.')
    digest=_digest(plan)
    if (not isinstance(confirm,str) or not hmac.compare_digest(digest,confirm) or bundle.get('sha256')!=digest
            or not hmac.compare_digest(str(bundle.get('signature','')),_sign(plan))):
        raise IdentityConflict('The review digest or signature does not match. No identity was changed.')
    if str(UUID(plan['operation_key']))!=plan['operation_key']:
        raise IdentityConflict('Invalid Administrator repair operation UUID.')
    if ids(plan['user_ids'])!=[r[0] for r in pairs(plan['bindings'])]:
        raise IdentityConflict('Invalid Administrator review scope.')
    return plan,digest


def life_response(operation,payload):
    here, package, db, _, _ = _parts()
    if here!='life':
        raise IdentityConflict('Administrator binding confirmation belongs only to Sierra Life.')
    if operation=='identity/admin-repair/status':
        source=_source(payload,package,db)
        db.session.execute(text("SET LOCAL statement_timeout='10s'"))
        value=snapshot(db.session,source)
        return {'snapshot':value,'accounts':classify(value)}
    if operation!='identity/admin-repair/apply' or payload.get('approve_same_person') is not True:
        raise IdentityConflict('Explicit same-person Administrator confirmation is required.')
    plan,digest=_validate_plan(payload.get('bundle'),payload.get('confirm'))
    source=_source(plan,package,db)
    db.session.execute(text("SET LOCAL lock_timeout='5s'"))
    db.session.execute(text("SET LOCAL statement_timeout='15s'"))
    db.session.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'),{'key':'life-repair:'+plan['operation_key']})
    prior=db.session.execute(text('SELECT id,plan_sha256 FROM life_identity_repair_operations WHERE operation_key=:key'),
        {'key':plan['operation_key']}).mappings().first()
    if prior:
        if prior['plan_sha256']!=digest:
            raise IdentityConflict('The operation UUID belongs to a different review.')
        return {'ok':True,'status':'already_applied','operation_id':str(prior['id']),'operation_key':plan['operation_key']}
    age=datetime.now(timezone.utc)-datetime.fromisoformat(plan['created_at'])
    if age>timedelta(hours=24) or age<timedelta(minutes=-5):
        raise IdentityConflict('This unapplied review is expired or has an invalid date. Create a fresh review.')
    for uid in ids(plan['user_ids']):
        lock_identity(db.session,uid)
    actors=sorted(r[1] for r in pairs(plan['bindings']))
    db.session.execute(text('SELECT id FROM users WHERE id=ANY(:ids) ORDER BY id FOR UPDATE'),{'ids':actors})
    db.session.execute(text('SELECT id FROM life_identities WHERE user_id=ANY(:ids) ORDER BY id FOR UPDATE'),{'ids':actors})
    fresh=snapshot(db.session,source)
    if _digest(fresh)!=_digest(plan['snapshot']):
        raise IdentityConflict('Administrator account or mapping evidence changed since review. Generate a fresh plan; no identity was changed.')
    changes=validate_bindings(fresh,plan['bindings'])
    if changes!=plan['changes']:
        raise IdentityConflict('The approved binding list differs from current evidence.')
    receipt=db.session.scalar(text('''INSERT INTO life_identity_repair_operations(operation_key,plan_sha256,admin_identity_id,plan)
        VALUES(:key,:digest,:admin,CAST(:plan AS jsonb)) RETURNING id'''),{'key':plan['operation_key'],'digest':digest,
        'admin':_one(plan['admin_id']),'plan':json.dumps(plan,sort_keys=True)})
    for row in changes:
        # Exactly one field on the existing mapping. Never alter the actor,
        # identity IDs, grants, revisions, passwords, or historical ownership.
        count=db.session.execute(text('''UPDATE life_identities SET central_created_at=:birth
            WHERE id=:mid AND user_id=:actor AND healthcare_identity_id=:shared AND central_created_at IS NULL'''),
            {'birth':row['after'],'mid':row['mapping_id'],'actor':row['life_id'],'shared':row['shared_id']}).rowcount
        if count!=1:
            raise IdentityConflict('The reviewed mapping changed. No Administrator binding was confirmed.')
    core=import_module(package+'.core.models')
    db.session.add(core.AuditEvent(module='admin',action='reviewed_administrator_identity_anchor',
        summary='Confirmed existing Administrator bindings after explicit same-person review; account IDs, grants and historical records retained.',
        event_metadata={'operation_id':str(receipt),'operation_key':plan['operation_key'],
            'central_admin_id':_one(plan['admin_id']),'reason':plan['reason'],'changes':changes}))
    db.session.commit()
    return {'ok':True,'status':'applied','operation_id':str(receipt),'operation_key':plan['operation_key'],
        'verified_bindings':changes,'message':'Existing Administrator creation anchors confirmed; no actor, role or grant was transferred.'}


def _request(admin_id,user_ids):
    here,package,db,_,_=_parts()
    if here!='healthcare':
        raise IdentityConflict('Run Administrator review from the central Healthcare application.')
    _active_admin(str(_one(admin_id)))
    db.session.rollback()
    pair=diagnose()
    if not pair['reciprocal']:
        raise IdentityConflict('Verify reciprocal database pairing before reviewing Administrator identities.')
    return package,db,{'admin_id':str(_one(admin_id)),'user_ids':ids(user_ids),
        'source_instance':pair['snapshots']['healthcare']['instance'],'destination_instance':pair['snapshots']['life']['instance']}


def active_admin_ids(admin_id):
    here,_,db,_,_=_parts()
    if here!='healthcare':
        raise IdentityConflict('Run Administrator discovery from Healthcare.')
    _active_admin(str(_one(admin_id)))
    found=list(db.session.scalars(text("SELECT id FROM users WHERE is_admin AND is_active AND access_status='ACTIVE' ORDER BY id LIMIT 26")))
    db.session.rollback()
    if len(found)>25:
        raise IdentityConflict('More than 25 active Administrators; select explicit --user-id values.')
    return ids(found)


def inspect_status(admin_id,user_ids):
    package,db,request=_request(admin_id,user_ids)
    db.session.rollback()
    return request,_remote(package,'identity/admin-repair/status',request)


def create_plan(admin_id,selected,reason):
    selected=pairs(selected)
    if not isinstance(reason,str) or not 10<=len(reason.strip())<=1000:
        raise IdentityConflict('Enter a same-person review reason of 10–1,000 characters.')
    request,result=inspect_status(admin_id,[r[0] for r in selected])
    changes=validate_bindings(result['snapshot'],selected)
    plan={**request,'protocol':PROTOCOL,'operation_key':str(uuid4()),'created_at':datetime.now(timezone.utc).isoformat(),
        'reason':reason.strip(),'bindings':selected,'snapshot':result['snapshot'],'changes':changes}
    return {'plan':plan,'sha256':_digest(plan),'signature':_sign(plan)}


def apply_plan(bundle,confirm,*,approve_same_person=False):
    if approve_same_person is not True:
        raise IdentityConflict('Explicit same-person Administrator confirmation is required.')
    plan,_=_validate_plan(bundle,confirm)
    package,db,request=_request(plan['admin_id'],plan['user_ids'])
    if any(request[key]!=plan[key] for key in ('source_instance','destination_instance')):
        raise IdentityConflict('The reviewed database pairing has changed.')
    db.session.rollback()
    return _remote(package,'identity/admin-repair/apply',{'bundle':bundle,'confirm':confirm,'approve_same_person':True})
