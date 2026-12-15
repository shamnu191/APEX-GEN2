"""Resolve one canonical account; never guess across username/email collisions."""
from sqlalchemy import func, or_, select
from sqlalchemy.orm import lazyload
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.extensions import db


def resolve_login_identifier(identifier: str):
    normalized = str(identifier or "").strip().lower()
    if not normalized or len(normalized) > 255:
        return None
    matches = list(db.session.execute(
        select(User).options(lazyload('*')).where(or_(
            func.lower(func.btrim(User.email)) == normalized,
            func.lower(func.btrim(User.username)) == normalized,
        )).limit(2)
    ).scalars())
    return matches[0] if len(matches) == 1 else None
