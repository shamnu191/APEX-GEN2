"""Central login: one-use authorization code + state/PKCE; independent cookies."""
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlencode
from flask import jsonify, Blueprint,abort,g,redirect,request,session,url_for,current_app
from flask_login import current_user,login_required,login_user,logout_user
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.federation import WORKSPACE
from .transport import origin,remote_call,RemoteError
from .models import FederationAuthCode
from .api import digest
from .identity import principal,state

bp=Blueprint('federation',__name__)

def local_next(value):
    return value if isinstance(value,str) and value.startswith('/') and not value.startswith('//') and '\\' not in value and '\r' not in value and '\n' not in value else '/home/'

def _entry_ready(shared_id):
    """Only after signed introspection/exchange and local access checks."""
    from SIERRA_LIFE.app.independent.models import LifeFactoryCutover
    if db.session.get(LifeFactoryCutover, 1) is None:
        return jsonify(ok=False, message="Sierra Life is not ready. Contact your administrator."), 503
    response = jsonify(ok=True, workspace="life", user_id=str(shared_id),
                       destination_url=url_for("home.dashboard"))
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@bp.get('/auth/start')
def start():
    if WORKSPACE!='life':abort(404)
    expected = request.headers.get("X-APEX-Entry-User")
    if expected is not None:
        if not expected.isascii() or not expected.isdecimal() or len(expected) > 19:
            abort(400)
        # Flask-Login validates the server-side credential against Healthcare
        # and verifies the Life actor, binding, grants and revision on this GET.
        if current_user.is_authenticated:
            principal_id = getattr(getattr(g, "shared_identity", None), "id", None)
            if str(principal_id) != expected:
                return jsonify(ok=False, message="Your signed-in account changed. Sign in again.",
                               login_url=origin("healthcare") + "/login"), 401
            if not g.shared_identity_access.get("life"):
                return jsonify(ok=False, message="Sierra Life access is no longer available."), 403
            return _entry_ready(principal_id)
        session["sso_entry_user"] = expected
    else:
        session.pop("sso_entry_user", None)
    verifier=secrets.token_urlsafe(48);nonce=secrets.token_urlsafe(32)
    session['sso_verifier']=verifier;session['sso_state']=nonce;session['sso_next']=local_next(request.args.get('next'))
    return redirect(origin('healthcare')+'/auth/authorize?'+urlencode({'state':nonce,'challenge':digest(verifier)}))

@bp.get('/auth/authorize')
def authorize():
    if WORKSPACE!='healthcare':abort(404)
    state_arg=request.args.get('state','');challenge=request.args.get('challenge','')
    if len(state_arg)<32 or len(state_arg)>100 or len(challenge)!=64 or any(c not in '0123456789abcdef' for c in challenge):abort(400)
    if not current_user.is_authenticated:
        session['federation_after_login']=request.full_path
        return redirect(url_for('auth.login'))
    if current_user.must_change_password:
        session['federation_after_login']=request.full_path
        return redirect(url_for('auth.change_password'))
    if session.get('workspace_choice_pending'):
        return redirect(url_for('auth.choose_workspace'))
    from SIERRA_LIFE.app.core.workspaces import access_state
    if not access_state(current_user)['life']:abort(403)
    code=str(int(current_user.auth_version or 1))+'.'+secrets.token_urlsafe(48)
    db.session.add(FederationAuthCode(code_hash=digest(code),user_id=current_user.id,challenge=challenge,expires_at=utcnow()+timedelta(seconds=90)))
    db.session.commit()
    response=redirect(origin('life')+'/auth/callback?'+urlencode({'code':code,'state':state_arg}))
    response.headers['Referrer-Policy']='no-referrer';response.headers['Cache-Control']='no-store'
    return response

@bp.get('/auth/callback')
def callback():
    if WORKSPACE!='life':abort(404)
    expected=session.pop('sso_state',None);verifier=session.pop('sso_verifier',None)
    if not expected or not verifier or not secrets.compare_digest(expected,request.args.get('state','')):abort(400)
    entry_user = session.pop("sso_entry_user", None)
    if entry_user != request.headers.get("X-APEX-Entry-User"):
        abort(400)
    value=remote_call('identity/session/exchange',{'code':request.args.get('code',''),
        'verifier':verifier,'token':session.get('federation_token')})
    p=principal(value['user'])
    if entry_user is not None and entry_user != str(p.id):
        return jsonify(ok=False, message="Your signed-in account changed. Sign in again.",
                       login_url=origin("healthcare") + "/login"), 401
    from SIERRA_LIFE.app.independent.identity import local_actor
    from apex_runtime.identity_binding import IdentityConflict
    try:
        actor=local_actor(db.session,p,remember_legacy=False)
        from apex_runtime.user_access import local_life_authorized
        if not local_life_authorized(actor,p,record_legacy=True):
            db.session.rollback()
            abort(403, description="Current Life business access is not authorized.")
        db.session.commit()
    except IdentityConflict:
        db.session.rollback()
        abort(403, description='The Life identity requires administrator review before login.')
    destination=local_next(session.pop('sso_next',None));session.clear()
    login_user(actor,remember=False,fresh=True);session['auth_version']=p.auth_version;session['federation_token']=value['token']
    from .sessions import persist_browser_session
    persist_browser_session();session['active_workspace']='life'
    if entry_user is not None:
        return _entry_ready(p.id)
    if current_app.config.get('APEX_COMBINED') and not (destination == '/life' or destination.startswith('/life/')):
        destination='/life'+destination
    response=redirect(destination);response.headers['Referrer-Policy']='no-referrer';response.headers['Cache-Control']='no-store'
    return response

@bp.get('/auth/signout')
def signout():
    if WORKSPACE!='healthcare':abort(404)
    row=db.session.scalar(db.select(FederationAuthCode).where(FederationAuthCode.code_hash==digest(request.args.get('code',''))).with_for_update())
    if not row or row.challenge!='logout' or row.consumed_at or row.expires_at<utcnow():abort(400)
    row.consumed_at=utcnow();identity=row.user_id;db.session.commit()
    if current_user.is_authenticated and current_user.id!=identity:abort(403)
    logout_user();session.clear()
    from .sessions import clear_cookie_response
    return clear_cookie_response(redirect(url_for('auth.login')))

def init_sso(app):
    app.register_blueprint(bp)
    if WORKSPACE!='life':return
    def life_login():
        return redirect(url_for('federation.start',next=local_next(request.args.get('next'))))
    def central_password():
        return redirect(origin('healthcare')+'/my-profile/change-password')
    def life_logout():
        from .sessions import clear_cookie_response
        token=session.get('federation_token')
        code=None
        try:
            if token:code=remote_call('identity/session/signout',{'token':token})['code']
        except RemoteError as exc:
            if exc.status not in {401,403}:
                # Do not report a completed logout or discard its retry token
                # while the central revocation transaction is unavailable.
                raise RemoteError('Sign out could not be completed. Retry when the authentication service is available.',503) from exc
        logout_user();session.clear()
        return clear_cookie_response(redirect(origin('healthcare')+('/auth/signout?'+urlencode({'code':code}) if code else '/login')))
    app.view_functions['auth.login']=life_login
    app.view_functions['auth.logout']=life_logout
    for endpoint in ('auth.change_password','auth.self_password','auth.forgot_password'):
        app.view_functions[endpoint]=central_password
    app.view_functions['auth.forgot_password']=lambda:redirect(origin('healthcare')+'/forgot-password')
