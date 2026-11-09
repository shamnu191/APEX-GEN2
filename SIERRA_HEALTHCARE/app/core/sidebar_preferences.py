"""PostgreSQL is authoritative; a short-lived cookie delivers an in-flight toggle.

The cookie contains only a harmless UI preference for the authenticated user,
not authorization. It is consumed before rendering so immediate navigation does
not outrun a keepalive POST. Versioned updates reject delayed older requests.
"""
from sqlalchemy import update
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.extensions import db


def parse_sidebar_preference(value):
    if not isinstance(value, str) or len(value) > 32:
        raise ValueError("Invalid sidebar preference.")
    parts = value.split(":")
    if len(parts) != 2 or not parts[0].isascii() or not parts[0].isdigit() or parts[1] not in {"0", "1"}:
        raise ValueError("Invalid sidebar preference.")
    version = int(parts[0])
    if not 0 < version < 9007199254740991:
        raise ValueError("Invalid sidebar preference version.")
    return version, parts[1] == "1"


def save_sidebar_preference(user, version, collapsed):
    """Only this preference is updated; never navigation mode or permissions."""
    if type(collapsed) is not bool or type(version) is not int or not 0 < version < 9007199254740991:
        raise ValueError("Invalid sidebar preference.")
    db.session.execute(update(User).where(User.id == int(user.id), User.sidebar_preference_version < version)
                       .values(sidebar_collapsed=collapsed, sidebar_preference_version=version)
                       .execution_options(synchronize_session=False))
    db.session.commit()
    db.session.refresh(user, attribute_names=["sidebar_collapsed", "sidebar_preference_version"])
    return {"collapsed": bool(user.sidebar_collapsed), "version": int(user.sidebar_preference_version)}
