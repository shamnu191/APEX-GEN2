"""Healthcare-only administration of independent Life access over its API."""
from flask import Blueprint,abort,current_app,flash,redirect,render_template,request,url_for
from flask_login import current_user,login_required
from itsdangerous import URLSafeTimedSerializer,BadSignature
from sqlalchemy import or_,select
from SIERRA_LIFE.app.core.models import User,AuditEvent
from SIERRA_LIFE.app.core.security import admin_required
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.federation import WORKSPACE
from SIERRA_LIFE.app.federation.transport import remote_call,RemoteError

bp=Blueprint('independent',__name__,url_prefix='/admin/workspace-access')

def permission_signer():return URLSafeTimedSerializer(current_app.config['SECRET_KEY'],salt='central-life-permissions-0151')

def central():
    if WORKSPACE!='healthcare':abort(404)

@bp.get('')
@login_required
@admin_required
def copy_modules():
    central();return redirect(url_for('independent.life_permissions'))

@bp.get('/permissions')
@login_required
@admin_required
def life_permissions():
    central()
    if request.args.get('manage')=='healthcare':return redirect(url_for('admin.users'))
    q=request.args.get('actor_q','').strip()[:100]
    query=select(User).where(User.is_active.is_(True),User.access_status=='ACTIVE',or_(User.is_factory_account.is_(True),User.is_admin.is_(True)))
    if q:query=query.where(User.username.ilike('%'+q.replace('%','\\%').replace('_','\\_')+'%'))
    actors=list(db.session.scalars(query.order_by(User.username).limit(200)))
    selected=db.session.get(User,request.args.get('identity_id',type=int)) if request.args.get('identity_id') else None
    if selected and (not selected.is_active or selected.access_status!='ACTIVE' or not (selected.is_factory_account or selected.is_admin)):selected=None
    if selected is None and actors:selected=actors[0]
    if selected and selected.id not in [u.id for u in actors]:actors.insert(0,selected)
    snapshot={};token=None;error=None;scopes={}
    try:
        if selected:
            snapshot=remote_call('control/permissions/read',{'admin_id':current_user.id,'identity_id':selected.id})
            scopes=remote_call('control/scopes/read',{'admin_id':current_user.id,'identity_id':selected.id,'q':request.args.get('supplier_q','')})
            token=permission_signer().dumps({'admin':current_user.id,'identity':selected.id,'instance':snapshot['instance'],'expected':snapshot['grants'],'keys':snapshot['keys'],'scope':{'mode':scopes['mode'],'selected':scopes['selected']}})
    except RemoteError as exc:error=str(exc)
    return render_template('independent/life_permissions.html',config={'ready':not error,'error':error},
        actors=actors,actor_q=q,selected_actor=selected,grants=snapshot.get('grants',{}),permission_token=token,
        permission_keys=snapshot.get('keys',[]),permission_labels=snapshot.get('labels',{}),
        scopes=scopes,current_role=snapshot.get('role','MODULE_ONLY'),supervisor_identity=snapshot.get('supervisor_identity'))

@bp.post('/permissions/save')
@login_required
@admin_required
def save_life_permissions():
    central()
    try:
        reviewed=permission_signer().loads(request.form.get('permission_token',''),max_age=1800)
        if reviewed['admin']!=current_user.id:abort(403)
        view=set(request.form.getlist('view'));edit=set(request.form.getlist('edit'))
        if (view|edit)-set(reviewed['keys']):abort(400)
        result=remote_call('control/permissions/write',{'admin_id':current_user.id,'identity_id':reviewed['identity'],
            'instance':reviewed['instance'],'expected':reviewed['expected'],
            'grants':{k:[k in view or k in edit,k in edit] for k in reviewed['keys']}})
        db.session.add(AuditEvent(module='admin',action='remote_life_permissions',actor_id=current_user.id,
            summary='Sierra Life acknowledged the reviewed permission update.',event_metadata={'identity_id':reviewed['identity'],'destination_instance':reviewed['instance']}));db.session.commit()
        flash('Sierra Life permissions saved. Healthcare permissions were not changed.','success')
        return redirect(url_for('independent.life_permissions',identity_id=reviewed['identity']))
    except (BadSignature,KeyError,TypeError):abort(400,description='This permission form expired or is invalid. Reload it.')
    except RemoteError as exc:abort(exc.status,description=str(exc))

@bp.post('/roles')
@login_required
@admin_required
def life_roles():
    central()
    try:
        identity=int(request.form.get('identity_id','0'))
        remote_call('control/roles',{'admin_id':current_user.id,'identity_id':identity,'role':request.form.get('role'),
            'supervisor_identity':request.form.get('supervisor_identity')})
        db.session.add(AuditEvent(module='admin',action='remote_life_role',actor_id=current_user.id,
            summary='Sierra Life acknowledged the business-role update.',event_metadata={'identity_id':identity}));db.session.commit()
        flash('Sierra Life business role saved. Module grants remain separate.','success')
        return redirect(url_for('independent.life_permissions',identity_id=identity))
    except ValueError:abort(400)
    except RemoteError as exc:abort(exc.status,description=str(exc))

@bp.get('/integration')
@login_required
@admin_required
def integration_status():
    central()
    from apex_runtime.pairing import PairingError, diagnose
    from SIERRA_LIFE.app.independent.models import IntercompanyOutbox
    remote=[];error=None;pair={};pairing=None
    try:
        pairing=diagnose()
        pair=pairing['snapshots']
        if pairing['issues']:
            error=' '.join(issue['message'] for issue in pairing['issues'])
        remote=remote_call('queue/status',{})['events']
    except (RemoteError,PairingError) as exc:
        error=str(exc)
        db.session.rollback()
    # Load the bounded local queue after the signed probe releases its source
    # transaction; rendering cannot trigger one reload per expired queue row.
    rows=list(db.session.scalars(select(IntercompanyOutbox).where(IntercompanyOutbox.acknowledged_at.is_(None)).order_by(IntercompanyOutbox.id).limit(100)))
    return render_template('independent/central_integration.html',rows=rows,remote=remote,pair=pair,error=error,pairing=pairing)

@bp.post('/integration/retry')
@login_required
@admin_required
def integration_retry():
    central()
    from SIERRA_LIFE.app.independent.integration import dispatch_pending
    local=dispatch_pending(50, manual=True)
    try:peer=remote_call('queue/retry',{'limit':50});flash(f'Healthcare delivery: {local}. Sierra Life delivery: {peer}.','success')
    except RemoteError as exc:flash(str(exc),'error')
    return redirect(url_for('independent.integration_status'))

@bp.post('/factory-scope')
@login_required
@admin_required
def life_factory_scope():
    central()
    try:
        review=permission_signer().loads(request.form.get('permission_token',''),max_age=1800)
        if review['admin']!=current_user.id:abort(403)
        remote_call('control/scopes/write',{'admin_id':current_user.id,'identity_id':review['identity'],'instance':review['instance'],'mode':request.form.get('scope_mode'),'supplier_ids':[int(v) for v in request.form.getlist('supplier_ids')],'expected':review['scope']})
        db.session.add(AuditEvent(module='admin',action='remote_factory_scope',actor_id=current_user.id,summary='Life acknowledged Factory supplier scope update.',event_metadata={'identity_id':review['identity']}));db.session.commit()
        flash('Sierra Life Factory scope saved.','success')
        return redirect(url_for('independent.life_permissions',identity_id=review['identity']))
    except (BadSignature,KeyError,ValueError):abort(400,description='Reload the Factory scope form before saving.')
    except RemoteError as exc:abort(exc.status,description=str(exc))

@bp.get('/modules')
@login_required
@admin_required
def life_modules():
    central()
    from SIERRA_LIFE.app.core.workspaces import workspace_url_for
    try:
        value=remote_call('control/navigation/read',{'admin_id':current_user.id})
        nav=value['modules'];selected=request.args.get('module','inventory')
        current=next((m for m in nav if m['key']==selected),nav[0] if nav else None)
        def central_url(endpoint,**kwargs):
            if endpoint=='admin.modify_modules':return url_for('independent.life_modules',**kwargs)
            if endpoint=='admin.update_modules':return url_for('independent.life_modules_save',**kwargs)
            return workspace_url_for(endpoint,**kwargs)
        modules=[{'key':m['key'],'name':m['name'],'children':len(m['links']),'customized':m['key'] in value['main_overrides']} for m in nav]
        return render_template('admin/modify_modules.html',modules=modules,selected_key=current['key'] if current else '',selected_module=current,sub_overrides=value['sub_overrides'],settings_workspace='Sierra Life',workspace_url_for=central_url)
    except RemoteError as exc:abort(exc.status,description=str(exc))

@bp.post('/modules')
@login_required
@admin_required
def life_modules_save():
    central()
    try:
        result=remote_call('control/navigation/write',{'admin_id':current_user.id,'form':{k:request.form.getlist(k) for k in request.form if k!='csrf_token'}})
        db.session.add(AuditEvent(module='admin',action='remote_life_navigation',actor_id=current_user.id,summary='Sierra Life acknowledged a navigation presentation change.',event_metadata={'action':request.form.get('action'),'key':request.form.get('key')}));db.session.commit()
        flash('Sierra Life navigation saved. Healthcare navigation is unchanged.','success')
        return redirect(url_for('independent.life_modules',module=result.get('selected','inventory')))
    except RemoteError as exc:abort(exc.status,description=str(exc))

@bp.get('/tables/')
@login_required
@admin_required
def life_tables():
    central()
    try:
        result=remote_call('control/tables/catalog',{'admin_id':current_user.id})
        return render_template('table_layouts/manager.html',catalog=result['catalog'],catalog_status=result.get('catalog_status'),settings_workspace='Sierra Life',central_table_config_url=url_for('independent.life_tables_read'),central_table_save_base=url_for('independent.life_tables'))
    except RemoteError as exc:abort(exc.status,description=str(exc))

@bp.get('/tables/config')
@login_required
@admin_required
def life_tables_read():
    central()
    from flask import jsonify
    try:return jsonify(remote_call('control/tables/read',{'admin_id':current_user.id,'keys':request.args.getlist('key')}))
    except RemoteError as exc:return jsonify(ok=False,error=str(exc)),exc.status

@bp.post('/tables/<path:table_key>')
@login_required
@admin_required
def life_tables_save(table_key):
    central()
    from flask import jsonify
    try:
        result=remote_call('control/tables/write',{'admin_id':current_user.id,'key':table_key,'layout':request.get_json(silent=True)})
        db.session.add(AuditEvent(module='admin',action='remote_life_table_layout',actor_id=current_user.id,summary='Sierra Life acknowledged a global table presentation change.',event_metadata={'table_key':table_key,'version':result['layout']['version']}));db.session.commit()
        return jsonify(result)
    except RemoteError as exc:return jsonify(ok=False,error=str(exc)),exc.status
