"""Current-browser password recovery, using the existing central credentials.

Password hashes, account versions and mandatory-reset flags are owned by the
normal locked user transaction. Leaving a form never clears that requirement.
"""
from flask import current_app, flash, g, redirect, session, url_for
from flask_login import login_user, logout_user
from sqlalchemy import update

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.federation.models import FederationLoginSession
from SIERRA_HEALTHCARE.app.federation.sessions import (
    bind_central_credential, clear_cookie_response, forget_authentication,
    lock_identity, token_digest,
)


from apex_runtime.auth_screens import install_auth_screen_handlers

def discard_browser_authentication():
    """Forget only browser authentication; never alter a user's reset flag."""
    forget_authentication()
    logout_user()
    session.pop('federation_after_login', None)


def close_browser_password_session():
    """Revoke this browser's credential, not the user's other valid sessions."""
    digest = token_digest(session.get('central_session_token'))
    raw_identity = str(session.get('_user_id') or '')
    if digest and raw_identity.isdecimal():
        user = lock_identity(db.session, int(raw_identity))
        if user is not None:
            result = db.session.execute(update(FederationLoginSession).where(
                FederationLoginSession.token_hash == digest,
                FederationLoginSession.user_id == user.id,
                FederationLoginSession.revoked_at.is_(None),
            ).values(revoked_at=utcnow()))
            if result.rowcount:
                add_audit_event(module='auth', action='password_change_session_closed',
                    summary='User returned from password recovery to login.',
                    actor_id=user.id, entity_type='user', entity_id=user.id,
                    metadata={'mandatory_password_change_preserved': bool(user.must_change_password)})
        db.session.commit()
    discard_browser_authentication()
    return clear_cookie_response(redirect(url_for('auth.login')))


def password_changed_response(user, token, *, forced):
    """Bind only the replacement credential after the transaction committed."""
    choice_pending = bool(forced or session.get('workspace_choice_pending'))
    workspace = session.get('active_workspace')
    discard_browser_authentication()
    # Old rendered password forms must not retain reset authorization. An
    # unrelated, user-bound mailbox OAuth handshake remains intact.
    csrf_key = current_app.config.get('WTF_CSRF_FIELD_NAME', 'csrf_token')
    session.pop(csrf_key, None)
    g.pop(csrf_key, None)
    login_user(user, remember=False, fresh=True)
    bind_central_credential(user, token)
    if workspace in {'healthcare', 'life'}:
        session['active_workspace'] = workspace
    if choice_pending:
        session['workspace_choice_pending'] = True
    flash('Password changed successfully.', 'success')
    try:
        from SIERRA_HEALTHCARE.app.core.workspaces import access_state
        from SIERRA_HEALTHCARE.app.modules.auth.routes import authenticated_landing_url
        access = access_state(user)
        if choice_pending and (access['healthcare'] or access['life']):
            destination = authenticated_landing_url(user)
        elif not access['healthcare'] and access['life']:
            from SIERRA_HEALTHCARE.app.federation.transport import origin
            destination = origin('life') + '/auth/start?next=/my-profile'
        else:
            session.pop('workspace_choice_pending', None)
            destination = url_for('auth.my_profile')
    except Exception:
        # A later navigation/service failure cannot roll back a saved password.
        current_app.logger.warning('Password saved; login navigation unavailable for user_id=%s', user.id)
        discard_browser_authentication()
        flash('Your password was saved. Sign in with your new password to continue.', 'success')
        return clear_cookie_response(redirect(url_for('auth.login')))
    response = redirect(destination)
    response.delete_cookie('apex_life_session', path='/life')
    response.delete_cookie('apex_life_remember', path='/life')
    response.headers['Clear-Site-Data'] = '"storage"'
    return response

