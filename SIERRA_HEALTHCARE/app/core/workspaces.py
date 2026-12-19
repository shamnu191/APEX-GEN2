"""One fixed workspace per independent application; central entitlements via API."""
from flask import abort,g,has_request_context,jsonify,redirect,request,session,url_for
from flask_login import current_user
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.federation import WORKSPACE
HEALTHCARE='healthcare';LIFE='life';WORKSPACES=(HEALTHCARE,LIFE)
WORKSPACE_NAMES={HEALTHCARE:'Sierra Healthcare',LIFE:'Sierra Life'}
FACTORY_PERMISSION_KEYS=frozenset(('factory_order_requests','factory_confirmed_orders'))
SHARED_PERMISSION_KEYS=frozenset(('tasks_team','__authenticated_self_service__'))
SHARED_ADMIN_ENDPOINTS=frozenset()
PROPOSAL_READ_ENDPOINTS=frozenset(('factory_proposals.order_proposals','factory_proposals.proposal_details'))
PERSONAL_ENDPOINTS=frozenset(('auth.my_profile','auth.quick_appearance','auth.update_preferences','auth.update_navigation_preference',
    'auth.update_launcher_customization','auth.notification_preferences_page','auth.update_notification_preferences',
    'auth.update_delivery_request_alert','auth.quick_modules_state','auth.save_quick_module_shortcuts',
    'auth.save_quick_module_position','auth.quick_modules_page','auth.update_quick_modules','auth.sidebar_preference',
    'auth.side_card_customization','auth.save_side_card_customization'))


def personal_endpoint(endpoint):
    return endpoint in PERSONAL_ENDPOINTS or endpoint.startswith(('tasks.','notifications.','email_connections.'))



def access_state(user):
    if not user or not getattr(user,'is_authenticated',False):return {'active':False,'admin':False,HEALTHCARE:False,LIFE:False}
    if WORKSPACE==LIFE:
        from SIERRA_HEALTHCARE.app.federation.identity import canonical_access_state
        return canonical_access_state(user)
    from apex_runtime.notification_projection import permission_cache
    projection_cache = permission_cache(user)
    if projection_cache is not None and 'workspace_access' in projection_cache:
        return projection_cache['workspace_access']
    key='workspace_access_'+str(user.id)
    if has_request_context() and hasattr(g,key):return getattr(g,key)
    from apex_runtime.user_access import central_access_state
    result=central_access_state(user)
    if has_request_context():setattr(g,key,result)
    if projection_cache is not None:projection_cache['workspace_access']=result
    return result

def invalidate_access_state(user_id):
    from apex_runtime.user_access import invalidate_user
    invalidate_user(user_id)

def workspace_entitled(user,key):return key in WORKSPACES and bool(access_state(user).get(key))
can_access_workspace=workspace_entitled

def permission_workspace(key):
    if key in SHARED_PERMISSION_KEYS:return None
    return LIFE if key in FACTORY_PERMISSION_KEYS else WORKSPACE

def default_workspace(user):
    state=access_state(user)
    return WORKSPACE if state[WORKSPACE] else LIFE if state[LIFE] else HEALTHCARE

def endpoint_workspace(endpoint,values=None):
    if endpoint.startswith(('federation.','federation_api.')):return None
    if endpoint in {'workspaces.life_home','workspaces.healthcare_home'}:return LIFE if endpoint.endswith('life_home') else HEALTHCARE
    if WORKSPACE==LIFE:return LIFE
    if endpoint.startswith(('factory.','factory_dispatch.')) or endpoint in {'factory_documents.current_document','factory_documents.document_history','factory_documents.factory_reference_document'}:return LIFE
    if endpoint=='auth.module_hub' and (values or (request.view_args or {} if has_request_context() else {})).get('module_key')=='factory':return LIFE
    return HEALTHCARE

def current_workspace():return WORKSPACE

def workspace_url_for(endpoint,**values):return url_for(endpoint,**values)

def workspace_context(user):
    state=access_state(user);other=LIFE if WORKSPACE==HEALTHCARE else HEALTHCARE
    switch={'key':other,'label':WORKSPACE_NAMES[other],'url':url_for('workspaces.life_home' if other==LIFE else 'workspaces.healthcare_home')} if state[WORKSPACE] and state[other] else None
    return {'workspace_key':WORKSPACE,'workspace_name':WORKSPACE_NAMES[WORKSPACE],
        'drq_workspace_key':WORKSPACE,
        'drq_workspace_label':'Sierra Healthcare' if WORKSPACE==HEALTHCARE else 'Sierra Life (Factory)',
        'workspace_home_url':url_for('home.dashboard'),'workspace_switch':switch,
        'workspace_permissions':{HEALTHCARE:bool(state[HEALTHCARE]),LIFE:bool(state[LIFE])},'workspace_url_for':workspace_url_for}

def enforce_workspace_access():
    endpoint=request.endpoint or ''
    if endpoint.startswith(('federation.','federation_api.')) or endpoint in {'static','versioned_static','auth.back_to_login'}:return
    from SIERRA_HEALTHCARE.app.independent.http import bind_life_request,forbidden_life_endpoint
    if WORKSPACE==LIFE and forbidden_life_endpoint(endpoint):abort(404)
    if not current_user.is_authenticated:return
    if personal_endpoint(endpoint):
        if not access_state(current_user).get('active'):abort(403)
        g.workspace=WORKSPACE
        return bind_life_request()
    if WORKSPACE == HEALTHCARE and session.get('workspace_choice_pending') and endpoint not in {
            'auth.login', 'auth.logout', 'auth.back_to_login', 'auth.choose_workspace', 'auth.enter_workspace',
            'auth.change_password', 'auth.self_password', 'auth.admin_self_password',
            'workspaces.prepare_switch', 'workspaces.no_access'}:
        if request.is_json or request.headers.get('Accept', '').startswith('application/json'):
            return jsonify(ok=False, message='Choose your workspace to continue.',
                           choose_workspace_url=url_for('auth.choose_workspace')), 409
        return redirect(url_for('auth.choose_workspace'))
    if endpoint in {'auth.choose_workspace','auth.enter_workspace','auth.login','auth.logout','auth.back_to_login','auth.forgot_password','auth.change_password','auth.self_password','auth.admin_self_password','workspaces.prepare_switch','workspaces.no_access','index',''}:return
    from SIERRA_HEALTHCARE.app.core.delivery_workspace import enforce_record_origin
    origin_response = enforce_record_origin()
    if origin_response is not None:return origin_response
    if WORKSPACE==HEALTHCARE:
        from SIERRA_HEALTHCARE.app.independent.http import healthcare_life_redirect
        response=healthcare_life_redirect()
        if response is not None:return response
    if not workspace_entitled(current_user,WORKSPACE):abort(403)
    g.workspace=WORKSPACE
    return bind_life_request()
