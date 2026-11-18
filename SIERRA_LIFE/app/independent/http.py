"""Independent app routing. No business function imports across applications."""
from functools import wraps
from urllib.parse import urlencode,urlsplit,urlunsplit
from flask import abort,g,request,has_request_context,redirect,current_app,url_for,jsonify
from flask_login import current_user
from SIERRA_LIFE.app.federation import WORKSPACE
from SIERRA_LIFE.app.federation.transport import origin,remote_call
from .database import engine,database_identity

ADMIN_FAMILIES=('admin.','admin_reversals.','factory_access.','independent.')
ADMIN_ENDPOINTS=frozenset(('table_layouts.manager','table_layouts.update',
 'notifications.email_delivery_admin','notifications.set_email_notification_sender','notifications.retry_email_delivery',
 'notifications.dispatch_email_delivery_queue','notifications.verify_erp_sender','notifications.erp_email_details',
 'notifications.retry_erp_email','notifications.erp_email_attachment','auth.admin_self_password'))

def forbidden_life_endpoint(endpoint):
    return endpoint.startswith(ADMIN_FAMILIES) or endpoint in ADMIN_ENDPOINTS or (endpoint=='auth.module_hub' and (request.view_args or {}).get('module_key')=='admin')

def shared_endpoint(endpoint):return endpoint.startswith(('federation.','federation_api.'))
def is_life_request():return WORKSPACE=='life'

class LifeMount:
    def __init__(self,app):self.app=app
    def __call__(self,environ,start_response):
        if environ.get('PATH_INFO','').startswith('/life/'):
            environ['PATH_INFO']=environ['PATH_INFO'][5:];environ['apex.life_mount']=True
        return self.app(environ,start_response)

def healthcare_life_redirect():
    endpoint=request.endpoint or ''
    move=(request.environ.get('apex.life_mount') or request.args.get('workspace')=='life'
        or endpoint.startswith(('factory.','factory_dispatch.'))
        or endpoint in {'factory_documents.current_document','factory_documents.document_history','factory_documents.factory_reference_document'})
    if not move:return
    from SIERRA_LIFE.app.core.workspaces import workspace_entitled
    if not workspace_entitled(current_user,'life'):abort(403)
    if request.method!='GET':abort(409,description='Open this action in the independent Sierra Life application before submitting.')
    path=request.path
    if not request.environ.get('apex.life_mount') and request.view_args and endpoint.startswith(('factory.','factory_dispatch.','factory_documents.')):
        values=dict(request.view_args)
        for name,table in (('po_id','purchase_orders'),('dispatch_id','purchase_order_dispatches')):
            if name in values:values[name]=remote_call('mappings/resolve',{'table':table,'id':values[name]})['local_id']
        path=current_app.url_for(endpoint,**values)
    query=urlencode([(k,v) for k in request.args for v in request.args.getlist(k) if k!='workspace'])
    return redirect(origin('life')+path+('?' +query if query else ''))

def bind_life_request():
    if WORKSPACE!='life':return
    if not current_user.is_authenticated:return
    if (request.endpoint or '').startswith('email_connections.'):
        if request.method=='GET' and request.endpoint!='email_connections.oauth_callback':return redirect(origin('healthcare')+'/my-profile')
        abort(404)
    if not getattr(g,'database_owner_verified',False):
        with engine('life').connect() as c:database_identity(c,'life')
    endpoint=request.endpoint or ''
    if not (endpoint.startswith(('auth.', 'federation.', 'federation_api.', 'workspaces.', 'browser_cache.')) or endpoint in {'static','versioned_static','index'}):
        from SIERRA_LIFE.app.extensions import db
        from .models import LifeFactoryCutover
        from .errors import FactoryTransitionRequired
        if db.session.get(LifeFactoryCutover,1) is None:raise FactoryTransitionRequired()
    # Full business registry is installed in code. User permissions are still enforced.
    if endpoint.startswith('browser_cache.'):
        if endpoint=='browser_cache.session_context':return jsonify(ok=True,enabled=False,user_id=str(current_user.id),workspace='life',deployment='APEX-LIFE-0151',scope='life-live-only',schema='0151',dataset_version=3,allowed_datasets=[])
        return jsonify(ok=False,error='Live authorized lookup endpoints are used.',purge=True),503

def init_http(app):
    if not app.config.get("APEX_COMBINED"):
        app.wsgi_app=LifeMount(app.wsgi_app)
    original=app.url_for
    @wraps(original)
    def application_url_for(endpoint,**values):
        from SIERRA_LIFE.app.core.delivery_workspace import origin_bound_endpoint
        resolved_endpoint = endpoint
        if endpoint.startswith('.') and has_request_context():
            resolved_endpoint = (request.blueprint or '') + endpoint
        if origin_bound_endpoint(resolved_endpoint):
            values.setdefault('origin_workspace', WORKSPACE)
        if endpoint in {'workspaces.life_home','workspaces.healthcare_home'}:
            destination='life' if endpoint.endswith('life_home') else 'healthcare'
            if destination!=WORKSPACE:return origin(destination)+('/auth/start' if destination=='life' else '/sierra-healthcare/')
        return original(endpoint,**values)
    app.url_for=application_url_for;app.jinja_env.globals['url_for']=application_url_for
    @app.context_processor
    def identity_context():
        from SIERRA_LIFE.app.core.identity_presentation import login_presentation
        # Resolve Flask-Login before reading request-bound shared identity metadata.
        actor = current_user._get_current_object()
        return {'federation_healthcare_origin': origin('healthcare'),
                'federation_life_origin': origin('life'), **login_presentation(actor)}
