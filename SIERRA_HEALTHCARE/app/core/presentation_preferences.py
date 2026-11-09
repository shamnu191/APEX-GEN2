"""Versioned UI-only settings in the existing canonical PostgreSQL user owner.

No business snapshots, CSS, HTML, quantities or permission decisions are cached.
All writers serialize on the same User row as Home's display/layout services.
"""
from flask import g
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
from SIERRA_HEALTHCARE.app.modules.home.models import UserDashboardLayout
from SIERRA_HEALTHCARE.app.modules.home.ui_preferences import read_preferences

class PreferenceConflict(ValueError):
    pass

def preference_key(kind, identity):
    return f"{kind}.{current_workspace()}.{identity}"

def read(user, kind, identity):
    cache_key = f"presentation_preferences_{user.id}"
    if not hasattr(g,cache_key):
        setattr(g,cache_key,read_preferences(user))
    value = getattr(g,cache_key).get(preference_key(kind, identity), {})
    return value if isinstance(value, dict) else {}

def save(user, kind, identity, value, expected_version):
    if type(expected_version) is not int or expected_version < 0:
        raise ValueError("A valid preference version is required. Reload this page.")
    db.session.execute(select(User.id).where(User.id == user.id).with_for_update())
    owner = db.session.execute(select(UserDashboardLayout).where(UserDashboardLayout.user_id == user.id).with_for_update()).scalar_one_or_none()
    if owner is None:
        owner = UserDashboardLayout(user_id=user.id)
        db.session.add(owner)
    prefs = dict(owner.ui_preferences or {})
    key = preference_key(kind, identity)
    previous = prefs.get(key) or {}
    if int(previous.get("version", 0)) != expected_version:
        raise PreferenceConflict("These preferences changed in another tab or device. Reload to use the latest settings.")
    stored = dict(value, schema_version=1, version=expected_version + 1)
    prefs[key] = stored
    owner.ui_preferences = prefs
    add_audit_event(module="profile", action="presentation_preferences", summary=f"Updated {kind} preferences for {identity} ({current_workspace()}).", actor_id=user.id)
    db.session.flush()
    setattr(g,f"presentation_preferences_{user.id}",prefs)
    return stored
