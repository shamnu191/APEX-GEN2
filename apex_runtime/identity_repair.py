"""Reviewed retirement of provably stale Life login projections (0307).

Never infer historical ownership from matching email. Retire the login binding,
not its business actor; keep grants, business FKs, audit, and signed events.
New current projections receive only explicitly reviewed grants. The tool is
intentionally limited to accounts without an acknowledged Life access revision.
More complex historical ownership needs a separate reconciliation.
"""
from datetime import datetime, timezone, timedelta
from importlib import import_module
from uuid import uuid4, UUID
import hmac
from sqlalchemy import text, select, literal, union_all
from apex_runtime.identity_binding import stamp, IdentityConflict
from apex_runtime.pairing import (_parts, _digest, _sign, _active_admin, require_local_pair, diagnose)

PROTOCOL = 'life-identity-retirement-v2'
# A v1 plan was reviewed under different historical-reference rules. Require a
# new v2 plan rather than silently broadening an earlier approval.


def ids(values):
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 25:
        raise IdentityConflict('Select 1–25 explicit permanent User IDs.')
    result = []
    for v in values:
        if type(v) not in (int, str) or not str(v).isascii() or not str(v).isdecimal() or not 0 < int(v) <= 2**63-1:
            raise IdentityConflict('Invalid permanent BIGINT User ID.')
        result.append(int(v))
    return sorted(set(result))


def _remote(package, operation, payload):
    return import_module(package + '.federation.transport').remote_call(operation, payload)


def _json_rows(rows):
    return [{k: stamp(v) if isinstance(v, datetime) else v for k, v in r.items()} for r in rows]


def generation(store, identity_id):
    return store.scalar(text('SELECT o.operation_key FROM life_identity_repair_fences f JOIN life_identity_repair_operations o ON o.id=f.operation_id WHERE f.healthcare_identity_id=:uid'), {'uid': int(identity_id)})


def lock_identity(store, identity_id):
    store.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key': 'life-identity:' + str(int(identity_id))})


def pending_business_events(store, source_instance, selected, local_ids=()):
    # Explicit review only. The outbox's pending index bounds the candidate
    # set. Never rewrite/retarget an existing signed business envelope.
    return [dict(r) for r in store.execute(text("""SELECT o.id,o.event_id,o.stream
      FROM intercompany_outbox o WHERE o.acknowledged_at IS NULL
        AND coalesce(o.payload->>'protocol','') <> 'access-v1'
        AND ((o.payload->'payload'->>'actor_id')=ANY(:ids) OR EXISTS(
          SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(o.payload->'records')='array'
            THEN o.payload->'records' ELSE '[]'::jsonb END) AS r(value)
          WHERE r.value->>'table'='users' AND ((r.value->>'origin'=:instance
            AND (r.value->>'external_id')=ANY(:ids)) OR (r.value->>'source_local_id')=ANY(:local_ids))))
      ORDER BY o.id LIMIT 20"""), {'instance':source_instance,'ids':[str(i) for i in selected],'local_ids':[str(i) for i in local_ids]}).mappings()]


def linked_order_actors(store, metadata, allowed, local_ids):
    # Inventory only the existence of actor references; never rewrite them.
    branches=[]
    if not local_ids: return []
    selected=union_all(*(select(literal(uid).label('life_id')) for uid in sorted(set(local_ids)))).cte('review_actors')
    for name in sorted(set(allowed)-{'users'}):
        table=metadata.tables.get(name)
        if table is None: continue
        for column in table.c:
            if any(fk.column.table.name=='users' and fk.column.name=='id' for fk in column.foreign_keys):
                exists=select(literal(1)).select_from(table).where(column==selected.c.life_id).correlate(selected).exists()
                branches.append(select(literal(name).label('table'),literal(column.name).label('column'),selected.c.life_id).where(exists))
    if not branches: return []
    query=union_all(*branches) if len(branches)>1 else branches[0]
    return sorted((dict(r) for r in store.execute(query).mappings()), key=lambda r:(r['table'],r['column'],r['life_id']))


def source_response(payload):
    """Healthcare-owned, bounded, authenticated read. No writes to Life."""
    here, package, db, _, _ = _parts()
    if here != 'healthcare':
        raise IdentityConflict('Identity source must be Healthcare.')
    _, _, instance, peer = require_local_pair(db.session)
    if payload.get('source_instance') != instance or payload.get('destination_instance') != peer:
        raise IdentityConflict('The reviewed database pairing changed.')
    _active_admin(str(payload.get('admin_id')))
    selected = ids(payload.get('user_ids'))
    db.session.execute(text("SET LOCAL statement_timeout='15s'"))
    if int(payload['admin_id']) in selected:
        raise IdentityConflict('The reviewing Administrator cannot be retired.')
    rows = _json_rows(db.session.execute(text('''SELECT u.id, u.username, u.email, u.created_at, u.is_active, u.is_admin,
        u.access_status, coalesce(s.revision,0) AS revision, coalesce(s.applied_revision,0) AS applied_revision,
        coalesce(s.status,'UNVERIFIED') AS state, s.pending_outbox_id,
        EXISTS(SELECT 1 FROM intercompany_outbox o WHERE o.stream=:prefix||u.id::text AND o.acknowledged_at IS NULL) AS pending
        FROM users u LEFT JOIN user_workspace_access_states s ON s.user_id=u.id AND s.workspace='life'
        WHERE u.id=ANY(:ids) ORDER BY u.id'''), {'ids':selected, 'prefix':instance+':access:'}).mappings())
    if [row['id'] for row in rows] != selected:
        raise IdentityConflict('One of the selected shared users does not exist.')
    related=payload.get('related_emails',[])
    if not isinstance(related,list) or len(related)>100 or any(not isinstance(v,str) or len(v)>255 for v in related):
        raise IdentityConflict('Invalid related account ownership review.')
    owners=db.session.execute(text('SELECT id,email FROM users WHERE email=ANY(:emails) ORDER BY id'),{'emails':related}).mappings().all() if related else []
    if any(row['id'] not in selected for row in owners):
        raise IdentityConflict('The conflict group omits a current Healthcare email owner. Run status --all and include the complete group.')
    admin_birth=db.session.scalar(text('SELECT created_at FROM users WHERE id=:uid'),{'uid':int(payload['admin_id'])})
    return {'source_instance':instance,'destination_instance':peer,'users':rows,
        'reviewing_admin_created_at':stamp(admin_birth), 'related_emails':sorted(set(related)),
        'pending_business_events':pending_business_events(db.session,instance,selected)}


def _source(payload, package, db, *, related_emails=()):
    here, _, instance, peer = require_local_pair(db.session)
    if here != 'life' or payload.get('source_instance') != peer or payload.get('destination_instance') != instance:
        raise IdentityConflict('The reviewed database pairing changed.')
    db.session.rollback()  # never hold a Life connection while Healthcare answers
    response = _remote(package, 'identity/repair/source', {**{k:payload[k] for k in ('admin_id','user_ids','source_instance','destination_instance')},'related_emails':list(related_emails)})
    if response.get('source_instance') != peer or response.get('destination_instance') != instance:
        raise IdentityConflict('The authenticated identity source changed.')
    return response


def local_snapshot(store, source, *, contacts_only=False):
    """Only explicit identities and their exact email owners. No business scan."""
    users = source['users']; selected = [r['id'] for r in users]
    emails = [r['email'] for r in users if r['email']]
    rows = _json_rows(store.execute(text('''SELECT u.id AS life_id,u.username,u.email,u.created_at,u.is_active,u.is_admin,
      u.staff_access,u.access_status,u.last_login_at,i.id AS mapping_id,i.healthcare_identity_id AS mapped_to,i.central_created_at,
      coalesce(s.revision,0) AS revision,coalesce(s.applied_revision,0) AS applied_revision,
      coalesce(s.status,'UNVERIFIED') AS state
      FROM users u LEFT JOIN life_identities i ON i.user_id=u.id
      LEFT JOIN user_workspace_access_states s ON s.user_id=u.id AND s.workspace='life'
      WHERE i.healthcare_identity_id=ANY(:ids) OR u.email=ANY(:emails) OR u.username=ANY(:names)
      ORDER BY u.id'''), {'ids':selected,'emails':emails,'names':['identity:'+str(i) for i in selected]}).mappings())
    local_ids = [r['life_id'] for r in rows]
    if len(local_ids)>50:
        raise IdentityConflict('Too many related Life actors for one review. Select a smaller complete conflict group.')
    if contacts_only:
        return {'life_accounts':rows}
    if local_ids:
        # One batched query per evidence family, rather than a query per actor.
        evidence = {}
        for name, statement in (
            ('grants', 'SELECT id,user_id,submodule_id,mode,legacy_capabilities FROM user_submodule_grants WHERE user_id=ANY(:ids) ORDER BY id'),
            ('permissions', 'SELECT id,user_id,permission_key,can_view,can_edit FROM user_module_permissions WHERE user_id=ANY(:ids) ORDER BY id'),
            ('supplier_scopes', 'SELECT id,user_id,external_supplier_id,active FROM life_factory_scopes WHERE user_id=ANY(:ids) ORDER BY id'),
            ('factory_supplier_access', 'SELECT id,user_id,supplier_id,is_active FROM factory_supplier_access WHERE user_id=ANY(:ids) ORDER BY id'),
            ('factory_policies', 'SELECT user_id,restricted FROM life_factory_access_policies WHERE user_id=ANY(:ids) ORDER BY user_id'),
            ('roles', 'SELECT id,user_id,sales_role,supervisor_user_id,active,enabled FROM sales_profiles WHERE user_id=ANY(:ids) ORDER BY id')):
            values = store.execute(text(statement), {'ids':local_ids}).mappings().all()
            evidence[name] = [dict(r) for r in values]
        for row in rows:
            row['evidence'] = {key:[v for v in values if v['user_id']==row['life_id']] for key,values in evidence.items()}
    return {'source':source,'life_accounts':rows, 'pending_business_events':pending_business_events(store,source['source_instance'],selected,local_ids)}


def reviewed_snapshot(db, source, package):
    value=local_snapshot(db.session,source)
    local_ids=[r['life_id'] for r in value['life_accounts']]
    if {r['email'] for r in value['life_accounts'] if r['email']} - set(source.get('related_emails',[])):
        raise IdentityConflict('The reviewed Life contact evidence changed. Run status again.')
    integration=import_module(package+'.independent.integration')
    value['linked_order_actors']=linked_order_actors(db.session,db.metadata,integration.ALLOWED,local_ids) if local_ids else []
    from apex_runtime.historical_actors import classify_references
    retained, blocked = classify_references(value['linked_order_actors'], integration.ORDER_TABLES, integration.MASTERS)
    value['retained_historical_references']=retained
    value['unresolved_order_actors']=blocked
    value['existing_user_integration_mappings']=[dict(r) for r in db.session.execute(text("""SELECT id,external_id,local_id
      FROM intercompany_mappings WHERE table_name='users' AND
      (local_id=ANY(:local_ids) OR (origin_instance=:source AND external_id=ANY(:shared_ids))) ORDER BY id LIMIT 20"""),
      {'local_ids':local_ids,'source':source['source_instance'],'shared_ids':[r['id'] for r in source['users']]}).mappings()]
    return value


def stale_binding(row, mapped):
    """Same rule as the live identity boundary, independent of email ownership."""
    if not mapped or row.get('mapping_id') is None:
        return False
    birth = stamp(mapped['created_at'])
    anchor = row.get('central_created_at')
    return stamp(anchor) != birth if anchor else stamp(row['created_at']) < birth


def candidates(snapshot):
    owners = {r['email']:r for r in snapshot['source']['users'] if r['email']}
    central = {r['id']:r for r in snapshot['source']['users']}
    result = []
    for row in snapshot['life_accounts']:
        mapped = central.get(row['mapped_to']); owner = owners.get(row['email'])
        if not stale_binding(row,mapped):
            continue
        result.append({'life_id':row['life_id'],'mapping_id':row['mapping_id'], 'mapped_to':mapped['id'],
            'mapped_username':mapped['username'],'current_email_owner':owner['id'] if owner else None,
            'email_owner_username':owner['username'] if owner else None,
            'action':'retire_stale_binding_keep_historical_actor',
            'reason':'account_incarnation_mismatch' if row.get('central_created_at') else 'life_predates_shared_account',
            'active_legacy_permissions':sum(bool(v['can_view'] or v['can_edit']) for v in row.get('evidence',{}).get('permissions',[]))})
    return result


def affected_ids(changes):
    return {v for r in changes for v in (r['mapped_to'],r['current_email_owner']) if v is not None}


def validate_retirement(snapshot, retire_ids):
    if ('unresolved_order_actors' not in snapshot or snapshot['unresolved_order_actors'] or snapshot.get('existing_user_integration_mappings')
            or snapshot.get('pending_business_events') or snapshot['source'].get('pending_business_events')):
        raise IdentityConflict('Unresolved writable intercompany actor references, integration mappings or pending business events require separate reconciliation. Historical local/mirrored references are retained; no record was retargeted.')
    selected = set(ids(retire_ids)); available = candidates(snapshot)
    if selected != {r['life_id'] for r in available} or not available:
        raise IdentityConflict('Retire only the complete, explicitly reviewed group of stale conflicting mappings. No identity was changed.')
    affected = affected_ids(available)
    if affected != {r['id'] for r in snapshot['source']['users']}:
        raise IdentityConflict('The selected shared users must be exactly the complete conflict group.')
    for row in snapshot['source']['users']:
        if row['is_admin'] or not row['is_active'] or row['access_status'] != 'ACTIVE' or row['pending'] or row['state']=='PENDING' or row['applied_revision'] != 0:
            raise IdentityConflict('An affected shared account is protected, inactive, pending or has an acknowledged Life revision. This limited repair cannot reconcile that account.')
    for row in snapshot['life_accounts']:
        if row['life_id'] not in selected:
            raise IdentityConflict('Another mapped actor or reserved username/email exists in the conflict group. Historical ownership review is required.')
        if row['is_admin'] or row['revision'] != 0 or row['applied_revision'] != 0 or row['state']=='PENDING':
            raise IdentityConflict('An affected Life account is protected or has a nonlegacy access revision. No automatic retirement is allowed.')
    return available


def _validate_plan(bundle, confirm):
    plan = bundle.get('plan') if isinstance(bundle,dict) else None
    if not isinstance(plan,dict) or plan.get('protocol') != PROTOCOL:
        raise IdentityConflict('Invalid identity repair review file.')
    digest = _digest(plan)
    if not isinstance(confirm,str) or not hmac.compare_digest(digest,confirm) or bundle.get('sha256') != digest or not hmac.compare_digest(str(bundle.get('signature','')), _sign(plan)):
        raise IdentityConflict('The review digest or signature does not match. No identity was changed.')
    if str(UUID(plan['operation_key'])) != plan['operation_key']:
        raise IdentityConflict('Invalid repair operation UUID.')
    return plan,digest


def life_response(operation, payload):
    here, package, db, _, _ = _parts()
    if here != 'life':
        raise IdentityConflict('Identity retirement belongs only to Sierra Life.')
    if operation == 'identity/repair/discover':
        return discovery_page(payload,package,db)
    if operation == 'identity/repair/status':
        source = _source(payload,package,db)
        # Check the current owner of every contact found in this group, including
        # a Life email not present on the initially selected shared accounts.
        db.session.execute(text("SET LOCAL statement_timeout='15s'"))
        related=sorted({r['email'] for r in local_snapshot(db.session,source,contacts_only=True)['life_accounts'] if r['email']})
        source=_source(payload,package,db,related_emails=related)
        _,_,instance,peer = require_local_pair(db.session)
        if source['destination_instance'] != instance or source['source_instance'] != peer:
            raise IdentityConflict('Pairing changed during identity inspection.')
        db.session.execute(text("SET LOCAL statement_timeout='15s'"))
        result = reviewed_snapshot(db,source,package)
        return {'snapshot':result,'candidates':candidates(result)}
    if payload.get('approve_retirement') is not True:
        raise IdentityConflict('Explicit approval of historical actor retirement is required.')
    plan,digest = _validate_plan(payload.get('bundle'),payload.get('confirm'))
    source = _source(plan,package,db,related_emails=plan['snapshot']['source']['related_emails'])
    _,_,instance,peer = require_local_pair(db.session)
    if plan['destination_instance'] != instance or plan['source_instance'] != peer:
        raise IdentityConflict('The reviewed database pairing changed.')
    db.session.execute(text("SET LOCAL lock_timeout='5s'"))
    db.session.execute(text("SET LOCAL statement_timeout='15s'"))
    db.session.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key':'life-repair:'+plan['operation_key']})
    prior = db.session.execute(text('SELECT id,plan_sha256 FROM life_identity_repair_operations WHERE operation_key=:key'), {'key':plan['operation_key']}).mappings().first()
    if prior:
        if prior['plan_sha256'] != digest:
            raise IdentityConflict('The operation UUID already belongs to a different review.')
        return {'ok':True,'status':'already_applied','operation_id':str(prior['id']),'operation_key':plan['operation_key']}
    if datetime.now(timezone.utc)-datetime.fromisoformat(plan['created_at']) > timedelta(hours=24):
        raise IdentityConflict('This unapplied identity review is more than 24 hours old. Create a fresh review.')
    for uid in ids(plan['user_ids']):
        lock_identity(db.session,uid)
    retire = ids(plan['retire_ids'])
    # Serialize against account/permission updates; no account deletion.
    db.session.execute(text('SELECT id FROM users WHERE id=ANY(:ids) ORDER BY id FOR UPDATE'), {'ids':retire})
    db.session.execute(text('SELECT id FROM life_identities WHERE user_id=ANY(:ids) ORDER BY id FOR UPDATE'), {'ids':retire})
    fresh=reviewed_snapshot(db,source,package)
    if _digest(fresh) != _digest(plan['snapshot']):
        raise IdentityConflict('Identity, permission or revision evidence changed since review. Generate a new plan; nothing was changed.')
    changes=validate_retirement(fresh,retire)
    if changes != plan['changes']:
        raise IdentityConflict('The approved retirement list differs from the current evidence.')
    # Keep the entire original mapping/contact/permission evidence in a durable receipt.
    import json
    receipt = db.session.scalar(text('''INSERT INTO life_identity_repair_operations(operation_key,plan_sha256,admin_identity_id,plan)
        VALUES(:key,:digest,:admin,CAST(:plan AS jsonb)) RETURNING id'''), {'key':plan['operation_key'],'digest':digest,'admin':int(plan['admin_id']),'plan':json.dumps(plan,sort_keys=True)})
    for row in changes:
        # No historical FK, grant, role, scope, or event is moved or erased.
        changed = db.session.execute(text('''UPDATE users SET username=:name,email=NULL,is_active=false,
            is_factory_account=false,access_status='BLOCKED',auth_version=auth_version+1,updated_at=now()
            WHERE id=:uid AND is_admin=false'''), {'name':'retired-identity:'+str(row['life_id']),'uid':row['life_id']}).rowcount
        if changed != 1:
            raise IdentityConflict('A reviewed Life actor changed before retirement.')
        deleted=db.session.execute(text('DELETE FROM life_identities WHERE id=:mid AND user_id=:uid AND healthcare_identity_id=:central'),
            {'mid':row['mapping_id'],'uid':row['life_id'],'central':row['mapped_to']}).rowcount
        if deleted != 1:
            raise IdentityConflict('A reviewed identity mapping changed before retirement.')
        db.session.execute(text('''INSERT INTO life_retired_actors(user_id,former_shared_id,former_mapping_id,operation_id)
            VALUES(:uid,:central,:mid,:operation)'''), {'uid':row['life_id'],'central':row['mapped_to'],'mid':row['mapping_id'],'operation':receipt})
    for uid in ids(plan['user_ids']):
        db.session.execute(text('''INSERT INTO life_identity_repair_fences(healthcare_identity_id,operation_id) VALUES(:uid,:receipt)
            ON CONFLICT(healthcare_identity_id) DO UPDATE SET operation_id=excluded.operation_id'''), {'uid':uid,'receipt':receipt})
    core=import_module(package+'.core.models')
    db.session.add(core.AuditEvent(module='admin',action='reviewed_identity_retirement',summary='Retired reviewed stale Life login bindings; original actors, grants and business history retained.',
        event_metadata={'operation_id':str(receipt),'operation_key':plan['operation_key'],'central_admin_id':plan['admin_id'],'changes':changes,'reason':plan['reason']}))
    db.session.commit()
    return {'ok':True,'status':'applied','operation_id':str(receipt),'operation_key':plan['operation_key'],'retired_life_ids':retire,'affected_shared_ids':ids(plan['user_ids'])}


def discovery_page(payload, package, db):
    """Bounded, authenticated inventory of actual Life actors. No grant scans."""
    here, _, instance, peer = require_local_pair(db.session)
    if here != 'life' or payload.get('source_instance') != peer or payload.get('destination_instance') != instance:
        raise IdentityConflict('The reviewed database pairing changed.')
    db.session.rollback()
    _active_admin(str(payload.get('admin_id')), expected_instance=peer)
    _,_,current_instance,current_peer=require_local_pair(db.session)
    if (current_instance,current_peer)!=(instance,peer):
        raise IdentityConflict('Pairing changed during identity discovery.')
    after=payload.get('after',0)
    if type(after) is not int or not 0 <= after <= 2**63-1:
        raise IdentityConflict('Invalid discovery cursor.')
    db.session.execute(text("SET LOCAL statement_timeout='15s'"))
    records=_json_rows(db.session.execute(text('''SELECT u.id AS life_id,u.username,u.email,u.created_at,u.is_active,u.is_admin,
        i.id AS mapping_id,i.healthcare_identity_id AS mapped_to,i.central_created_at,
        coalesce(s.revision,0) AS revision,coalesce(s.applied_revision,0) AS applied_revision,
        coalesce(s.status,'UNVERIFIED') AS state
        FROM users u LEFT JOIN life_identities i ON i.user_id=u.id
        LEFT JOIN user_workspace_access_states s ON s.user_id=u.id AND s.workspace='life'
        WHERE u.id>:after AND NOT EXISTS(SELECT 1 FROM life_retired_actors r WHERE r.user_id=u.id)
        ORDER BY u.id LIMIT 201'''),{'after':after}).mappings())
    return {'source_instance':peer,'destination_instance':instance,'rows':records[:200],
        'next_after':records[199]['life_id'] if len(records)>200 else None}


def discovery_conflicts(life_rows, central_rows):
    """Classify a bounded page without joining by names or assuming email ownership."""
    central={r['id']:r for r in central_rows}
    owners={r['email']:r for r in central_rows if r['email']}
    found=[]; manual=[]
    for row in life_rows:
        mapped=central.get(row['mapped_to']); owner=owners.get(row['email'])
        common={'life_id':row['life_id'],'mapping_id':row['mapping_id'],'mapped_to':row['mapped_to'],
            'mapped_username':mapped['username'] if mapped else None,
            'current_email_owner':owner['id'] if owner else None,'email_owner_username':owner['username'] if owner else None}
        if stale_binding(row,mapped):
            item={**common,'reason':'account_incarnation_mismatch' if row.get('central_created_at') else 'life_predates_shared_account'}
            if (row['is_admin'] or row['revision'] or row['applied_revision'] or row['state']=='PENDING' or
                    any(u['is_admin'] or not u['is_active'] or u['access_status']!='ACTIVE' for u in (mapped,owner) if u)):
                manual.append({**item,'reason':'protected_or_nonlegacy_access_requires_review'})
            else: found.append(item)
        elif row['mapped_to'] is not None and not mapped:
            manual.append({**common,'reason':'shared_id_missing'})
        elif mapped and not row.get('central_created_at') and row['email'] and row['email']!=mapped['email']:
            manual.append({**common,'reason':'unverified_legacy_email_mismatch'})
        elif owner and (not mapped or owner['id']!=mapped['id']):
            manual.append({**common,'reason':'email_conflict_without_proven_stale_binding'})
        elif row['mapped_to'] is None and row['username'].startswith('identity:'):
            manual.append({**common,'reason':'reserved_name_without_mapping'})
    return found,manual


def review_groups(changes):
    """Group connected shared IDs without joining separate employees by name."""
    groups=[]
    for row in changes:
        users=affected_ids([row]); actors={row['life_id']}
        matching=[g for g in groups if g[0] & users]
        for group in matching:
            users.update(group[0]); actors.update(group[1]); groups.remove(group)
        groups.append((users,actors))
    return [{'shared_ids':sorted(users),'life_ids':sorted(actors)}
            for users,actors in sorted(groups,key=lambda g:min(g[0]))]


def discover_all(admin_id):
    here,package,db,_,_=_parts()
    if here!='healthcare': raise IdentityConflict('Run this command from Healthcare.')
    _active_admin(str(admin_id)); db.session.rollback()
    pair=diagnose()
    if not pair['reciprocal']: raise IdentityConflict('Verify reciprocal database pairing first.')
    request={'admin_id':str(admin_id),'source_instance':pair['snapshots']['healthcare']['instance'],
        'destination_instance':pair['snapshots']['life']['instance']}
    candidates_found=[]; manual=[]; after=0; scanned=0
    for _ in range(100):
        db.session.rollback()
        page=_remote(package,'identity/repair/discover',{**request,'after':after})
        if (page.get('source_instance'),page.get('destination_instance')) != (request['source_instance'],request['destination_instance']):
            raise IdentityConflict('Discovery returned a different database pairing.')
        life_rows=page['rows']; scanned+=len(life_rows)
        shared=[r['mapped_to'] for r in life_rows if r['mapped_to'] is not None]
        emails=[r['email'] for r in life_rows if r['email']]
        central_rows=_json_rows(db.session.execute(text('''SELECT id,username,email,created_at,is_active,is_admin,access_status
            FROM users WHERE id=ANY(:ids) OR email=ANY(:emails) ORDER BY id'''),{'ids':shared,'emails':emails}).mappings())
        db.session.rollback()
        found,issues=discovery_conflicts(life_rows,central_rows)
        candidates_found.extend(found); manual.extend(issues)
        cursor=page.get('next_after')
        if cursor is None: break
        if type(cursor) is not int or cursor<=after: raise IdentityConflict('Invalid identity discovery pagination.')
        after=cursor
    else:
        raise IdentityConflict('Discovery exceeded 20,000 actors; use a reviewed bounded group.')
    return {'scanned_life_accounts':scanned,'candidates':candidates_found,'manual_review':manual,
        'candidate_shared_ids':sorted(affected_ids(candidates_found)),
        'candidate_life_ids':sorted(r['life_id'] for r in candidates_found),
        'review_groups':review_groups(candidates_found),
        'message':'Read-only global candidate scan. A fresh detailed plan is required; no grants or identities changed.'}


def inspect_status(admin_id,user_ids):
    here,package,db,_,_ = _parts()
    if here != 'healthcare':
        raise IdentityConflict('Run this command from the central Healthcare application.')
    _active_admin(str(admin_id)); db.session.rollback()
    pair = diagnose()
    if not pair['reciprocal']:
        raise IdentityConflict('Repair reciprocal database pairing before reviewing user identities.')
    request={'admin_id':str(admin_id),'user_ids':ids(user_ids), 'source_instance':pair['snapshots']['healthcare']['instance'],
        'destination_instance':pair['snapshots']['life']['instance']}
    result=_remote(package,'identity/repair/status',request)
    return request,result


def create_plan(admin_id,user_ids,retire_ids,reason):
    if not isinstance(reason,str) or not 10<=len(reason.strip())<=1000:
        raise IdentityConflict('Enter a review reason of 10–1,000 characters.')
    request,result=inspect_status(admin_id,user_ids)
    changes=validate_retirement(result['snapshot'],retire_ids)
    plan={**request,'protocol':PROTOCOL,'operation_key':str(uuid4()),'created_at':datetime.now(timezone.utc).isoformat(),
        'reason':reason.strip(),'retire_ids':ids(retire_ids),'snapshot':result['snapshot'],'changes':changes}
    return {'plan':plan,'sha256':_digest(plan),'signature':_sign(plan)}


def apply_plan(bundle,confirm,*,approve_retirement=False):
    if approve_retirement is not True:
        raise IdentityConflict('Explicit approval of historical actor retirement is required.')
    plan,_=_validate_plan(bundle,confirm)
    here,package,db,_,_=_parts()
    if here!='healthcare':
        raise IdentityConflict('Apply the approved plan from the central Healthcare application.')
    _active_admin(plan['admin_id']); db.session.rollback()
    pair=diagnose()
    if not pair['reciprocal'] or pair['snapshots']['healthcare']['instance']!=plan['source_instance'] or pair['snapshots']['life']['instance']!=plan['destination_instance']:
        raise IdentityConflict('The reviewed pairing no longer matches the configured databases.')
    return _remote(package,'identity/repair/apply',{'bundle':bundle,'confirm':confirm,'approve_retirement':True})
