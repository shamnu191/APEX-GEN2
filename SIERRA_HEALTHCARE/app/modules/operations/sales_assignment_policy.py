"""Shared Sales assignment rules; never changes organizational reporting lines.

A Supervisor is eligible for direct MedRep work under the SAME User identity.
Business-record Supervisor == MedRep is distinct from a SalesProfile reporting
edge. This module performs no writes and introduces no alternate user registry.
"""
from __future__ import annotations

MEDREP_ROLES = ("SALESMAN", "SUPERVISOR")


def assignment_supervisor_id(profile) -> int | None:
    """Authoritative supervisor for a direct business assignment, not a hierarchy edit."""
    if profile is None:
        return None
    if profile.sales_role == "SUPERVISOR":
        return int(profile.user_id)
    if profile.sales_role == "SALESMAN" and profile.supervisor_user_id:
        parent = int(profile.supervisor_user_id)
        # Never legitimize a corrupt Salesman self-reporting edge.
        return parent if parent != int(profile.user_id) else None
    return None


def assignment_ids_for_scope(scope) -> tuple[int, ...]:
    """Deduplicated OWN + direct-report MedRep IDs. Does not widen source permissions."""
    if not scope.restricted or not scope.user_id:
        return ()
    if scope.sales_role == "SALESMAN":
        return (int(scope.user_id),)
    if scope.sales_role == "SUPERVISOR":
        return tuple(sorted({int(scope.user_id), *(int(x) for x in scope.direct_report_ids)}))
    return ()


def scope_allows_operations_line(scope, line) -> bool:
    """Same row-level rule for manual reads, Invoice commit and Delivery details."""
    if not scope.restricted:
        return True
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import is_delivery_cost_operations_line
    if is_delivery_cost_operations_line(line):
        return False
    rep_id = getattr(line, "salesman_user_id", None)
    if rep_id is not None:
        return int(rep_id) in assignment_ids_for_scope(scope)
    return (scope.sales_role == "SUPERVISOR" and
            int(getattr(line, "supervisor_user_id", None) or 0) == int(scope.user_id or 0))


def validate_profile_pair(supervisor, medrep) -> tuple[int | None, int | None, str | None, str | None]:
    """Validate already-authorized active profiles shared by manual and batch imports.

    Callers load profiles through active User + SalesProfile predicates. A missing
    or inactive explicitly supplied profile must be rejected before this function.
    """
    if supervisor is not None and (supervisor.sales_role != "SUPERVISOR" or not supervisor.active):
        raise ValueError("Select an active Supervisor from Sales Logins.")
    if medrep is not None:
        if medrep.sales_role not in MEDREP_ROLES or not medrep.active:
            raise ValueError("Select an active MedRep or Supervisor from Sales Logins.")
        expected = assignment_supervisor_id(medrep)
        if not expected or supervisor is None or expected != int(supervisor.user_id):
            raise ValueError("MedRep and Supervisor do not match the canonical Sales hierarchy. "
                             "A Supervisor managing own sales uses the same account in both fields.")
    return (int(supervisor.user_id) if supervisor is not None else None,
            int(medrep.user_id) if medrep is not None else None,
            supervisor.display_name if supervisor is not None else None,
            medrep.display_name if medrep is not None else None)


def validate_assignment_scope(scope, supervisor_id, medrep_id) -> None:
    """Reject forged cross-team field assignments; no silent reassignment of people."""
    if not scope.restricted:
        return
    if scope.sales_role == "SALESMAN":
        if medrep_id is None or int(medrep_id) != int(scope.user_id or 0):
            raise ValueError("You can assign Operations records only to your own Sales account.")
    elif scope.sales_role == "SUPERVISOR":
        if supervisor_id is None or int(supervisor_id) != int(scope.user_id or 0):
            raise ValueError("You can assign Operations records only within your own Sales team.")
        if medrep_id is not None and int(medrep_id) not in assignment_ids_for_scope(scope):
            raise ValueError("You can assign Operations records only to yourself or your direct MedReps.")
    else:
        raise ValueError("This Sales account is not eligible for Operations assignment.")
