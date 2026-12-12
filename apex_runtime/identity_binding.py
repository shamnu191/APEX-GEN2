"""Account-incarnation checks for the shared login / Life actor boundary.

A BIGINT is permanent within its database. An older restored/reset database can
nevertheless contain a different account at the same numeric ID. An email is
not evidence that historical business permissions belong to the current person.
"""
from datetime import datetime, timezone


class IdentityConflict(ValueError):
    status_code = 409


def stamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        raise ValueError('Account creation identity is missing.')
    if value.tzinfo is None:
        raise ValueError('Account creation identity has no timezone.')
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


def principal_stamp(principal):
    return stamp(getattr(principal, 'identity_created_at', None) or getattr(principal, 'created_at', None))


def binding_problem(mapping, actor, principal):
    """Pure comparison; callers batch the records and authenticated principals."""
    if mapping is None or actor is None or principal is None:
        return 'Identity mapping or current shared account is unavailable.'
    if int(mapping.healthcare_identity_id) != int(principal.id) or int(mapping.user_id) != int(actor.id):
        return 'The Life actor and shared identity do not match.'
    try:
        birth = principal_stamp(principal)
        anchor = getattr(mapping, 'central_created_at', None)
        if anchor:
            if stamp(anchor) != birth:
                return 'The shared User ID now refers to a different account creation identity.'
        else:
            if stamp(actor.created_at) < birth:
                return 'The Life account predates the current shared account at this User ID.'
            if actor.email and actor.email != principal.email:
                return 'An unverified legacy Life email differs from the current shared account.'
    except (TypeError, ValueError, AttributeError, OverflowError):
        return 'The shared account creation identity could not be verified.'
    return None


def require_binding(mapping, actor, principal):
    problem = binding_problem(mapping, actor, principal)
    if problem:
        raise IdentityConflict(problem + ' Run tools.identity_repair status and review the identity mapping; no account was merged.')


def check_command_binding(payload, principal, admin, generation):
    """A pre-repair draft/event may never authorize a new incarnation."""
    if payload.get('identity_generation') != generation:
        raise IdentityConflict('The Life identity was repaired after this access review. Reload and submit a new reviewed permission change.')
    # An older unstamped command cannot prove which Administrator authorized it.
    # Reject it rather than replaying it against a newly reviewed Admin anchor.
    if payload.get('admin_created_at') is None:
        raise IdentityConflict('This access event has no Administrator creation identity. Reload and submit a fresh reviewed permission change.')
    for key, account in (('identity_created_at', principal), ('admin_created_at', admin)):
        value = payload.get(key)
        if value is None:
            if generation is not None:
                raise IdentityConflict('This older access event predates the identity repair. Review and submit a new change.')
        elif value != principal_stamp(account):
            raise IdentityConflict('The saved access event refers to a different shared account creation identity. Review and submit a new change.')
