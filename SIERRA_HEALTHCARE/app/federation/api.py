"""Explicit intercompany and central administration protocol v1."""
import hashlib
import secrets
from datetime import timedelta
from flask import Blueprint, Response, current_app, request
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload, lazyload, selectinload
from SIERRA_HEALTHCARE.app.core.models import User, UserModulePermission, AuditEvent, SalesProfile
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import csrf, db
from SIERRA_HEALTHCARE.app.independent.database import target, local_status, new_session, database_identity
from .models import FederationAuthCode, FederationLoginSession
from .transport import authenticate_request, response_mac, encoded, RemoteError

bp=Blueprint('federation_api',__name__,url_prefix='/_integration/v1')

def digest(value):return hashlib.sha256(value.encode()).hexdigest()

def identity_data(user, access=None):
    from apex_runtime.user_access import central_access_state
    from sqlalchemy.orm import object_session
    access = access or central_access_state(user, bootstrap=False, session=object_session(user))
    profile=user.sales_profile
    from apex_runtime.identity_binding import stamp
    return {'id':user.id,'identity_created_at':stamp(user.created_at),'username':user.username,
        'display_name':str(profile.display_name if profile and profile.display_name else user.username),
        'email':user.email,'is_active':bool(user.is_active),
        'access_status':user.access_status,'is_admin':bool(user.is_admin),'staff_access':bool(user.staff_access),
        'is_factory_account':bool(access['life']),'auth_version':int(user.auth_version or 1),
        'life_access':bool(access['life']),'life_access_revision':access['life_access_revision'],
        'life_access_initialized':access['life_access_initialized'],'life_legacy_entitled':access['life_legacy_entitled'],
        'life_access_status':access['life_access_status'],
        'must_change_password':bool(user.must_change_password),'appearance_theme':user.appearance_theme,
        'healthcare_access':bool(access['healthcare'])}

def require_central_admin(payload):
    if target()!='life':raise RemoteError('Administrative target must be Sierra Life.',400)
    from .identity import remote_identities
    actors=remote_identities([int(payload.get('admin_id',0)),int(payload.get('identity_id',0))])
    admin=actors.get(int(payload.get('admin_id',0)));user=actors.get(int(payload.get('identity_id',0)))
    if not admin or not admin.is_active or admin.access_status!='ACTIVE' or not admin.is_admin:
        raise RemoteError('Active Healthcare Administrator authorization is required.',403)
    if not user:raise RemoteError('The selected central identity does not exist.',400)
    return admin,user

def grants_snapshot(identity, principal=None):
    """Compatibility read for record-scope tools, using current row grants."""
    from SIERRA_HEALTHCARE.app.independent.models import LifeIdentity
    from apex_runtime.user_access import local_grants
    from apex_runtime.submodule_access import rows, effective_capabilities
    local_id=db.session.scalar(select(LifeIdentity.user_id).where(LifeIdentity.healthcare_identity_id==identity))
    actor=db.session.get(User,local_id) if local_id else None
    if actor is None:return {}
    grants=local_grants(actor,principal=principal); result={}
    for definition in rows('life'):
        for key,capability in effective_capabilities(definition,grants.get(definition['key'])).items():
            value=result.setdefault(key,[False,False])
            value[0]=bool(value[0] or capability.get('view') or capability.get('edit'))
            value[1]=bool(value[1] or capability.get('edit'))
    return result

def permissions_read(payload):
    admin,user=require_central_admin(payload)
    from SIERRA_HEALTHCARE.app.independent.identity import local_actor
    from SIERRA_HEALTHCARE.app.independent.registry import permission_keys
    from SIERRA_HEALTHCARE.app.core.permissions import PERMISSION_REGISTRY
    from SIERRA_HEALTHCARE.app.independent.models import LifeIdentity
    mapping=db.session.scalar(select(LifeIdentity).where(LifeIdentity.healthcare_identity_id==user.id))
    actor=db.session.get(User,mapping.user_id) if mapping else None
    profile=actor.sales_profile if actor else None
    role='ADMIN' if actor and actor.is_admin else 'STAFF' if actor and actor.staff_access else profile.sales_role if profile and profile.enabled and profile.active else 'MODULE_ONLY'
    supervisor=db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(LifeIdentity.user_id==profile.supervisor_user_id)) if profile and profile.supervisor_user_id else None
    return {'instance':local_status()['instance'],'keys':permission_keys(), 'grants':grants_snapshot(user.id,user),
        'labels':{p.key:p.group.title()+' · '+p.label for p in PERMISSION_REGISTRY if p.key in permission_keys()},
        'role':role,'supervisor_identity':supervisor,'shared_admin':bool(user.is_admin)}

def permissions_write(payload):
    require_central_admin(payload)
    raise RemoteError('Use the unified User Access matrix to save workspace submodule permissions.',409)


def roles_write(payload):
    admin,user=require_central_admin(payload)
    from SIERRA_HEALTHCARE.app.independent.identity import local_actor
    from SIERRA_HEALTHCARE.app.independent.models import LifeIdentity
    role=payload.get('role');sup=int(payload.get('supervisor_identity') or 0)
    if role not in {'MODULE_ONLY','STAFF','ADMIN','SUPERVISOR','SALESMAN'}:raise RemoteError('Invalid Life business role.',400)
    if user.is_admin:raise RemoteError('The shared Administrator role is protected.',400)
    actor=local_actor(db.session,user);db.session.flush()
    db.session.scalar(select(User).where(User.id==actor.id).with_for_update())
    profile=actor.sales_profile;supervisor_id=None
    if role=='SALESMAN':
        mapping=db.session.scalar(select(LifeIdentity).where(LifeIdentity.healthcare_identity_id==sup))
        supervisor=db.session.scalar(select(SalesProfile).where(SalesProfile.user_id==getattr(mapping,'user_id',None),SalesProfile.sales_role=='SUPERVISOR',SalesProfile.active.is_(True),SalesProfile.enabled.is_(True)))
        if not supervisor or supervisor.user_id==actor.id:raise RemoteError('Choose an active Life Supervisor first.',400)
        supervisor_id=supervisor.user_id
    if profile and profile.sales_role=='SUPERVISOR' and role!='SUPERVISOR':
        if db.session.scalar(select(SalesProfile.id).where(SalesProfile.supervisor_user_id==actor.id,SalesProfile.active.is_(True),SalesProfile.enabled.is_(True)).limit(1)):
            raise RemoteError('Reassign the Life Supervisor’s active sales users first.',409)
    actor.is_admin=role=='ADMIN';actor.staff_access=role in {'ADMIN','STAFF'}
    if role in {'SUPERVISOR','SALESMAN'}:
        if not profile:profile=SalesProfile(user_id=actor.id,display_name=user.username,sales_role=role);db.session.add(profile)
        profile.sales_role=role;profile.supervisor_user_id=supervisor_id;profile.enabled=profile.active=True
    elif profile:profile.enabled=profile.active=False
    audit=local_actor(db.session,admin)
    db.session.add(AuditEvent(module='admin',action='central_life_role',actor_id=audit.id,
        summary='Healthcare Admin changed a Life business role.',event_metadata={'identity_id':user.id,'role':role}))
    db.session.commit();return {'ok':True}


def scopes_read(payload):
    admin,user=require_central_admin(payload)
    from SIERRA_HEALTHCARE.app.independent.models import LifeIdentity,LifeFactoryScope,IntercompanyMapping
    from SIERRA_HEALTHCARE.app.modules.factory.models import FactorySupplierAccess
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from .models import LifeFactoryAccessPolicy
    mapping=db.session.scalar(select(LifeIdentity).where(LifeIdentity.healthcare_identity_id==user.id))
    actor_id=mapping.user_id if mapping else None
    policy=db.session.get(LifeFactoryAccessPolicy,actor_id) if actor_id else None
    grants=list(db.session.scalars(select(FactorySupplierAccess.supplier_id).where(FactorySupplierAccess.user_id==actor_id,FactorySupplierAccess.is_active.is_(True))))
    if not policy and actor_id:
        grants+=list(db.session.scalars(select(IntercompanyMapping.local_id).join(LifeFactoryScope,(IntercompanyMapping.origin_instance==LifeFactoryScope.source_instance)&(IntercompanyMapping.external_id==LifeFactoryScope.external_supplier_id)&(IntercompanyMapping.table_name=='suppliers')).where(LifeFactoryScope.user_id==actor_id,LifeFactoryScope.active.is_(True))))
    q=str(payload.get('q') or '').strip()[:100]
    stmt=select(Supplier).where(Supplier.is_active.is_(True),Supplier.name.ilike('%sierra%'))
    if q:stmt=stmt.where(Supplier.name.ilike('%'+q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%',escape='\\'))
    options=list(db.session.scalars(stmt.order_by(Supplier.name).limit(200)))
    unseen=set(grants)-{v.id for v in options}
    if unseen:options+=list(db.session.scalars(select(Supplier).where(Supplier.id.in_(unseen)).limit(500)))
    return {'mode':('RESTRICTED' if policy.restricted else 'ALL') if policy else 'LEGACY','selected':sorted(set(grants)),
        'suppliers':[{'id':v.id,'name':v.name,'active':v.is_active} for v in options]}

def scopes_write(payload):
    admin,user=require_central_admin(payload)
    from SIERRA_HEALTHCARE.app.independent.identity import local_actor
    from SIERRA_HEALTHCARE.app.modules.factory.models import FactorySupplierAccess
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from .models import LifeFactoryAccessPolicy
    if user.is_admin:raise RemoteError('The shared Administrator role is protected.',400)
    if payload.get('instance')!=local_status()['instance']:raise RemoteError('Destination changed. Reload the page.',409)
    mode=payload.get('mode');ids=payload.get('supplier_ids',[])
    if mode not in {'RESTRICTED','ALL'} or not isinstance(ids,list) or len(ids)>500 or any(type(x) is not int for x in ids):raise RemoteError('Invalid Factory scope.',400)
    actor=local_actor(db.session,user);db.session.flush()
    db.session.scalar(select(User).where(User.id==actor.id).with_for_update())
    before=scopes_read(payload)
    if {'mode':before['mode'],'selected':before['selected']}!=payload.get('expected'):raise RemoteError('Factory scope changed. Reload before saving.',409)
    valid=set(db.session.scalars(select(Supplier.id).where(Supplier.id.in_(ids),Supplier.is_active.is_(True),Supplier.name.ilike('%sierra%'))))
    if valid!=set(ids):raise RemoteError('Choose active Sierra suppliers from Life.',400)
    audit=local_actor(db.session,admin)
    policy=db.session.get(LifeFactoryAccessPolicy,actor.id)
    if not policy:policy=LifeFactoryAccessPolicy(user_id=actor.id,restricted=mode=='RESTRICTED');db.session.add(policy)
    else:policy.restricted=mode=='RESTRICTED'
    rows={r.supplier_id:r for r in db.session.scalars(select(FactorySupplierAccess).where(FactorySupplierAccess.user_id==actor.id))}
    for sid,row in rows.items():row.is_active=sid in valid
    for sid in valid-set(rows):db.session.add(FactorySupplierAccess(user_id=actor.id,supplier_id=sid,is_active=True,created_by=audit.id))
    db.session.add(AuditEvent(module='admin',action='central_factory_scope',actor_id=audit.id,summary='Healthcare Admin updated independent Life Factory scope.',event_metadata={'identity_id':user.id,'before':{'mode':before['mode'],'suppliers':before['selected']},'after':{'mode':mode,'suppliers':sorted(valid)}}))
    db.session.commit();return {'ok':True}

def operate(operation,payload):
    here=target()
    if operation=='status':
        from SIERRA_HEALTHCARE.app.independent.models import IntercompanyPeer
        result=local_status();result['peers']={r.workspace:r.instance_id for r in db.session.scalars(select(IntercompanyPeer))}
        result['revision']=db.session.scalar(text('select version_num from '+('alembic_version' if here=='healthcare' else 'alembic_version_life')))
        return result
    if operation=='pair':
        raise RemoteError('Use the reviewed pairing-only plan/apply tool. Legacy unreviewed pairing is disabled; no peer was changed.',409)
    if operation=='pairing/status':
        from apex_runtime.pairing import status_response
        return status_response(payload)
    if operation=='pairing/apply':
        from apex_runtime.pairing import apply_response
        return apply_response(payload)
    if operation in ('raw/available', 'raw/mapping'):
        from apex_runtime.raw_transfer.stock import read_service
        return read_service(here, operation, payload)
    if operation=='events':
        if payload.get('envelope', {}).get('protocol') == 'raw-v1':
            from apex_runtime.raw_transfer.exchange import receive
            return receive(here, payload['envelope'], payload['signature'])
        if payload.get('envelope', {}).get('protocol') == 'flow-v1':
            from apex_runtime.flow_exchange import receive
            from SIERRA_HEALTHCARE.app.independent import integration
            from SIERRA_HEALTHCARE.app.modules.procurement.factory_progress import incoming
            return receive(integration, payload['envelope'], payload['signature'], incoming)
        if payload.get('envelope', {}).get('protocol') == 'access-v1':
            from apex_runtime.access_exchange import apply
            return apply(payload['envelope'],payload['signature'])
        if payload.get('envelope', {}).get('protocol') == 'shipment-v1':
            from apex_runtime.shipment_exchange import apply
            return apply(payload['envelope'], payload['signature'])
        from SIERRA_HEALTHCARE.app.independent.integration import _apply
        result=_apply(payload['envelope'],payload['signature'])
        return {'status':result,'event_id':payload['envelope']['event_id']}
    if operation=='shipment/read':
        from apex_runtime.shipment_exchange import apply_read
        try:
            return apply_read(payload)
        except PermissionError as exc:
            raise RemoteError(str(exc), 403) from exc
    if operation=='queue/status':
        from SIERRA_HEALTHCARE.app.independent.models import IntercompanyOutbox
        rows=db.session.scalars(select(IntercompanyOutbox).where(IntercompanyOutbox.acknowledged_at.is_(None)).order_by(IntercompanyOutbox.id).limit(100))
        return {'events':[{'event_id':r.event_id,'attempts':r.attempts,'error':r.last_error,'destination':r.destination} for r in rows]}
    if operation=='queue/retry':
        from SIERRA_HEALTHCARE.app.independent.integration import dispatch_pending
        return dispatch_pending(min(100,max(1,int(payload.get('limit',20)))), manual=True)
    if here=='healthcare':
        if operation=='identity/admin-repair/source':
            from apex_runtime.admin_identity_repair import source_response as admin_identity_source
            return admin_identity_source(payload)
        if operation=='identity/repair/source':
            from apex_runtime.identity_repair import source_response
            return source_response(payload)
        if operation=='factory/destinations':
            from .factory_destinations import lookup
            return lookup(payload)
        if operation=='identity/life-staff':
            from .line_staff import staff_page
            return staff_page(payload)
        if operation=='identity/users':
            ids=payload.get('ids',[])
            if not isinstance(ids,list) or len(ids)>1000 or any(type(x) is not int or x<=0 for x in ids):raise RemoteError('Invalid bounded identity lookup.',400)
            users=list(db.session.scalars(select(User).options(selectinload(User.sales_profile)).where(User.id.in_(ids))))
            from apex_runtime.user_access import central_access_states
            access=central_access_states(users)
            return {'instance':database_identity(db.session.connection(),'healthcare'),'users':[identity_data(u,access.get(u.id)) for u in users]}
        if operation=='identity/admins':
            ids=list(db.session.scalars(select(User.id).where(User.is_admin.is_(True),User.is_active.is_(True),User.access_status=='ACTIVE').order_by(User.id).limit(10001)))
            if len(ids)>10000:raise RemoteError('Administrator lookup limit exceeded.',409)
            return {'ids':ids}
        if operation=='identity/session/exchange':
            from .sessions import issue_credential, lock_identity
            raw_code=payload.get('code','');verifier=payload.get('verifier','')
            if (not isinstance(raw_code,str) or len(raw_code)>200 or '.' not in raw_code
                    or not raw_code.split('.',1)[0].isdigit()
                    or not isinstance(verifier,str) or not 32<=len(verifier)<=128):
                raise RemoteError('The login code is invalid or expired. Sign in again.',401)
            code=db.session.get(FederationAuthCode,digest(raw_code))
            if not code:raise RemoteError('The login code is invalid or expired. Sign in again.',401)
            # User-before-code locking matches global logout/password rotation.
            user=lock_identity(db.session,code.user_id)
            code=db.session.scalar(select(FederationAuthCode).where(
                FederationAuthCode.code_hash==digest(raw_code)).with_for_update()
                .execution_options(populate_existing=True))
            if (not code or code.consumed_at or code.expires_at<=utcnow()
                    or not secrets.compare_digest(code.challenge,digest(verifier))
                    or not user or int(raw_code.split('.',1)[0])!=int(user.auth_version or 1)):
                raise RemoteError('The login code is invalid or expired. Sign in again.',401)
            from apex_runtime.user_access import central_access_state
            access = central_access_state(user, bootstrap=False)
            if not user.is_active or user.access_status!='ACTIVE' or not access['life'] or user.must_change_password:
                raise RemoteError('Sierra Life access is unavailable.',403)
            code.consumed_at=utcnow()
            token=issue_credential(db.session,user,reuse_token=payload.get('token'))
            # Build from this locked account and its verified grant revision,
            # before commit expires the ORM object and its relationships.
            identity = identity_data(user, access)
            db.session.commit()
            return {'token':token,'user':identity}
        if operation=='identity/session/signout':
            from .sessions import credential_valid, lock_identity, revoke_user_credentials, token_digest
            hashed=token_digest(payload.get('token'))
            row=db.session.get(FederationLoginSession,hashed) if hashed else None
            user=lock_identity(db.session,row.user_id) if row else None
            if not credential_valid(row,user):raise RemoteError('Session is unavailable.',401)
            revoke_user_credentials(db.session,user)
            from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
            add_audit_event(module='auth',action='logout',actor_id=user.id,
                summary=f'User {user.username} signed out of all ERP sessions.')
            code=secrets.token_urlsafe(48)
            db.session.add(FederationAuthCode(code_hash=digest(code),user_id=user.id,challenge='logout',expires_at=utcnow()+timedelta(seconds=90)))
            db.session.commit();return {'code':code}
        if operation in {'identity/session/introspect','identity/session/revoke'}:
            from .sessions import credential_valid, renew_credential, RENEW_BELOW, token_digest
            token=payload.get('token');hashed=token_digest(token)
            # This operation owns its short authentication transaction. Do not
            # hold a business-session connection while borrowing another one.
            with new_session('healthcare') as store:
                row=store.get(FederationLoginSession,hashed) if hashed else None
                if operation.endswith('revoke'):
                    if row:row.revoked_at=utcnow();store.commit()
                    return {'ok':True}
                user=store.get(User, row.user_id, options=[
                    lazyload('*'), joinedload(User.sales_profile)]) if row else None
                active=bool(credential_valid(row,user) and not user.must_change_password)
                if active and row.expires_at<utcnow()+RENEW_BELOW:
                    renew_credential(token,user,store=store)
                return {'active':active,'user':identity_data(user) if active else None}
        if operation=='identity/password':
            from .sessions import credential_valid, token_digest
            hashed=token_digest(payload.get('token'))
            record=db.session.get(FederationLoginSession,hashed) if hashed else None
            user=db.session.get(User,record.user_id) if record else None
            from apex_runtime.user_access import central_access_state
            valid=bool(credential_valid(record,user) and central_access_state(user,bootstrap=False)['life'] and not user.must_change_password)
            value=payload.get('password','')
            return {'valid':bool(valid and isinstance(value,str) and 0<len(value)<=256 and user.check_password(value))}
        if operation=='settings/sender':
            from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailSender
            row=db.session.get(ERPEmailSender,1)
            return {'sender':{k:getattr(row,k) for k in ('enabled','provider','sender_email','display_name','verification_note')}|{'verified_at':row.verified_at.isoformat() if row.verified_at else None} if row else None}
    if here=='life':
        if operation in {'control/access/read','control/access/catalog'}:
            from apex_runtime.user_access import read_life_access
            return read_life_access(payload,catalog_only=operation.endswith('/catalog'))
        if operation=='control/access/entitlements':
            from apex_runtime.user_access import life_entitlements
            return life_entitlements(payload)
        if operation in {'control/navigation/read','control/navigation/write','control/tables/catalog','control/tables/read','control/tables/write'}:
            from .settings import operate_settings
            return operate_settings(operation,payload)
        if operation=='control/permissions/read':return permissions_read(payload)
        if operation=='control/permissions/write':return permissions_write(payload)
        if operation=='control/roles':return roles_write(payload)
        if operation=='control/scopes/read':return scopes_read(payload)
        if operation=='control/scopes/write':return scopes_write(payload)
        if operation=='registry':
            from SIERRA_HEALTHCARE.app.independent.registry import entries,permission_keys
            return {'entries':list(entries()),'permission_keys':permission_keys()}
        if operation=='mappings/resolve':
            from SIERRA_HEALTHCARE.app.independent.models import IntercompanyMapping,IntercompanyPeer
            if payload.get('table') not in {'purchase_orders','purchase_order_dispatches'}:raise RemoteError('Unsupported reference mapping.',400)
            source=db.session.get(IntercompanyPeer,'healthcare')
            local=db.session.scalar(select(IntercompanyMapping.local_id).where(IntercompanyMapping.origin_instance==getattr(source,'instance_id',None),IntercompanyMapping.table_name==payload['table'],IntercompanyMapping.external_id==int(payload['id'])))
            if local is None:raise RemoteError('This historical Factory record has no verified Life mapping.',404)
            return {'local_id':local}
    raise RemoteError('Unsupported integration operation.',404)

@bp.post('/<path:operation>')
@csrf.exempt
def service(operation):
    nonce=request.headers.get('X-APEX-Nonce','');status=200
    try:
        nonce,payload=authenticate_request();result=operate(operation,payload)
    except RemoteError as exc:
        db.session.rollback();result={'error':str(exc)};status=exc.status
    except PermissionError as exc:
        db.session.rollback();result={'error':str(exc)[:400]};status=403
    except (ValueError,KeyError,TypeError) as exc:
        db.session.rollback();result={'error':str(exc)[:400]};status=getattr(exc,'status_code',400)
    except Exception:
        db.session.rollback();current_app.logger.exception('Integration operation failed: %s',operation)
        result={'error':'The integration operation failed; inspect the destination application log and retry.'};status=503
    raw=encoded(result);response=Response(raw,status=status,mimetype='application/json')
    response.headers['Cache-Control']='no-store';response.headers['X-APEX-Response']=response_mac(nonce,raw)
    return response
