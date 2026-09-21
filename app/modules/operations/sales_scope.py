from __future__ import annotations

from dataclasses import dataclass

from flask import abort, g, has_request_context
from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import selectinload

from app.core.models import SalesProfile, User
from app.extensions import db
from app.modules.operations.models import OperationsOrderLine


@dataclass(frozen=True)
class SalesScope:
    account_type: str
    sales_role: str | None = None
    user_id: int | None = None
    direct_report_ids: tuple[int, ...] = ()

    @property
    def restricted(self) -> bool:
        return self.account_type == "SALES"


def sales_profile_for_user(user) -> SalesProfile | None:
    if not getattr(user, "is_authenticated", False):
        return None
    cache_name = f"sales_profile_{getattr(user, 'id', 'none')}"
    if has_request_context() and hasattr(g, cache_name):
        return getattr(g, cache_name)
    profile = db.session.execute(
        select(SalesProfile).options(selectinload(SalesProfile.supervisor_user)).where(
            SalesProfile.user_id == int(user.id), SalesProfile.active.is_(True)
        ).limit(1)
    ).scalar_one_or_none()
    if has_request_context():
        setattr(g, cache_name, profile)
    return profile


def scope_for_user(user) -> SalesScope:
    profile = sales_profile_for_user(user)
    if profile is None:
        return SalesScope("STAFF")
    if profile.sales_role == "SALESMAN":
        return SalesScope("SALES", "SALESMAN", int(user.id), ())
    ids = tuple(int(value) for value in db.session.execute(
        select(SalesProfile.user_id).where(
            SalesProfile.sales_role == "SALESMAN",
            SalesProfile.supervisor_user_id == int(user.id),
        ).order_by(SalesProfile.user_id)
    ).scalars())
    return SalesScope("SALES", "SUPERVISOR", int(user.id), ids)


def operations_line_scope_predicate(user):
    scope = scope_for_user(user)
    if not scope.restricted:
        return None
    if scope.sales_role == "SALESMAN":
        return OperationsOrderLine.salesman_user_id == scope.user_id
    report_clause = OperationsOrderLine.salesman_user_id.in_(scope.direct_report_ids) if scope.direct_report_ids else false()
    own_supervisor_clause = and_(
        OperationsOrderLine.salesman_user_id.is_(None),
        OperationsOrderLine.supervisor_user_id == scope.user_id,
    )
    return or_(report_clause, own_supervisor_clause)


def apply_operations_scope(stmt, user):
    predicate = operations_line_scope_predicate(user)
    return stmt.where(predicate) if predicate is not None else stmt


def can_access_operations_line(user, line: OperationsOrderLine) -> bool:
    scope = scope_for_user(user)
    if not scope.restricted:
        return True
    if scope.sales_role == "SALESMAN":
        return int(line.salesman_user_id or 0) == int(scope.user_id or 0)
    if line.salesman_user_id is not None:
        return int(line.salesman_user_id) in set(scope.direct_report_ids)
    return int(line.supervisor_user_id or 0) == int(scope.user_id or 0)


def require_operations_line_access(user, line: OperationsOrderLine) -> None:
    if not can_access_operations_line(user, line):
        abort(403)


def active_sales_profiles(*, role: str | None = None):
    stmt = select(SalesProfile).join(User, User.id == SalesProfile.user_id).options(
        selectinload(SalesProfile.user), selectinload(SalesProfile.supervisor_user)
    ).where(SalesProfile.active.is_(True), User.is_active.is_(True), User.access_status == "ACTIVE")
    if role:
        stmt = stmt.where(SalesProfile.sales_role == role)
    return list(db.session.execute(stmt.order_by(SalesProfile.display_name.asc(), SalesProfile.user_id.asc())).scalars())


def assignment_options_for_user(user) -> dict:
    scope = scope_for_user(user)
    if not scope.restricted:
        supervisors = active_sales_profiles(role="SUPERVISOR")
        salesmen = active_sales_profiles(role="SALESMAN")
    elif scope.sales_role == "SALESMAN":
        profile = sales_profile_for_user(user)
        if profile and profile.supervisor_user_id:
            current_supervisor = db.session.execute(
                select(SalesProfile).options(selectinload(SalesProfile.user)).where(
                    SalesProfile.user_id == int(profile.supervisor_user_id),
                    SalesProfile.sales_role == "SUPERVISOR",
                )
            ).scalar_one_or_none()
            supervisors = [current_supervisor] if current_supervisor is not None else []
        else:
            supervisors = []
        salesmen = [profile] if profile else []
    else:
        supervisors = [sales_profile_for_user(user)]
        allowed = set(scope.direct_report_ids)
        salesmen = [p for p in active_sales_profiles(role="SALESMAN") if p.user_id in allowed]
    return {
        "scope": scope,
        "supervisors": [p for p in supervisors if p is not None],
        "salesmen": [p for p in salesmen if p is not None],
    }


def resolve_assignment(payload: dict, *, actor_user) -> tuple[int | None, int | None, str | None, str | None]:
    """Validate and normalize one Operations sales assignment using BIGINT User IDs."""
    scope = scope_for_user(actor_user)
    raw_salesman = payload.get("salesman_user_id")
    raw_supervisor = payload.get("supervisor_user_id")
    salesman_id = int(raw_salesman) if str(raw_salesman or "").strip().isdigit() else None
    supervisor_id = int(raw_supervisor) if str(raw_supervisor or "").strip().isdigit() else None

    if scope.restricted and scope.sales_role == "SALESMAN":
        salesman_id = int(actor_user.id)
    elif scope.restricted and scope.sales_role == "SUPERVISOR":
        if salesman_id is not None and salesman_id not in set(scope.direct_report_ids):
            raise ValueError("You can assign Operations records only to your direct Salesmen.")
        supervisor_id = int(actor_user.id)

    salesman_profile = None
    if salesman_id is not None:
        salesman_profile = db.session.execute(select(SalesProfile).join(User, User.id == SalesProfile.user_id).where(
            SalesProfile.user_id == salesman_id, SalesProfile.sales_role == "SALESMAN", SalesProfile.active.is_(True),
            User.is_active.is_(True), User.access_status == "ACTIVE",
        )).scalar_one_or_none()
        if salesman_profile is None:
            raise ValueError("Select an active Salesman from Sales Logins.")
        supervisor_id = int(salesman_profile.supervisor_user_id)

    supervisor_profile = None
    if supervisor_id is not None:
        supervisor_stmt = select(SalesProfile).join(User, User.id == SalesProfile.user_id).where(
            SalesProfile.user_id == supervisor_id, SalesProfile.sales_role == "SUPERVISOR"
        )
        # A selected active Salesman carries his current hierarchy even if that
        # Supervisor account is temporarily blocked. Staff cannot explicitly
        # choose a blocked Supervisor for a new supervisor-only assignment.
        if salesman_profile is None:
            supervisor_stmt = supervisor_stmt.where(
                SalesProfile.active.is_(True), User.is_active.is_(True), User.access_status == "ACTIVE"
            )
        supervisor_profile = db.session.execute(supervisor_stmt).scalar_one_or_none()
        if supervisor_profile is None:
            raise ValueError("Select an active Supervisor from Sales Logins." if salesman_profile is None else "The selected Salesman's Reporting Supervisor is not valid.")
    if salesman_profile and int(salesman_profile.supervisor_user_id or 0) != int(supervisor_id or 0):
        raise ValueError("The selected Salesman does not report to the selected Supervisor.")

    return (
        int(supervisor_id) if supervisor_id else None,
        int(salesman_id) if salesman_id else None,
        supervisor_profile.display_name if supervisor_profile else None,
        salesman_profile.display_name if salesman_profile else None,
    )


def sales_transfer_targets_statement(user, line: OperationsOrderLine, *, search: str | None = None):
    """Build the bounded Sales Team transfer-target query for one Operations Line.

    The selector is intentionally server-side and Sales-scope aware.  It never
    loads the full Sales user list into the browser.
    """
    if not can_access_operations_line(user, line):
        return None
    scope = scope_for_user(user)
    if not scope.restricted or scope.sales_role not in {"SALESMAN", "SUPERVISOR"}:
        return None

    stmt = (
        select(SalesProfile)
        .join(User, User.id == SalesProfile.user_id)
        .options(selectinload(SalesProfile.user), selectinload(SalesProfile.supervisor_user))
        .where(
            SalesProfile.sales_role == "SALESMAN",
            SalesProfile.active.is_(True),
            User.is_active.is_(True),
            User.access_status == "ACTIVE",
        )
    )
    if line.salesman_user_id is not None:
        stmt = stmt.where(SalesProfile.user_id != int(line.salesman_user_id))
    # Business rule: an authorized Sales actor may transfer a Line they can
    # already see to any other active Salesman. This does not widen source-row
    # visibility; can_access_operations_line() above remains authoritative.

    committed = str(search or "").strip()
    if committed:
        pattern = f"%{committed}%"
        stmt = stmt.where(or_(
            SalesProfile.display_name.ilike(pattern),
            User.username.ilike(pattern),
            User.email.ilike(pattern),
        ))
    return stmt.order_by(func.lower(SalesProfile.display_name).asc(), SalesProfile.user_id.asc())


def sales_transfer_has_targets(user, line: OperationsOrderLine) -> bool:
    stmt = sales_transfer_targets_statement(user, line)
    if stmt is None:
        return False
    return db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None


def sales_transfer_targets_for_user(user, line: OperationsOrderLine, *, search: str | None = None, limit: int | None = None) -> list[SalesProfile]:
    """Return eligible transfer targets, optionally filtered and bounded."""
    stmt = sales_transfer_targets_statement(user, line, search=search)
    if stmt is None:
        return []
    if limit is not None:
        stmt = stmt.limit(max(1, min(int(limit), 50)))
    return list(db.session.execute(stmt).scalars())


def sales_transfer_target_for_user(user, line: OperationsOrderLine, target_user_id: int) -> SalesProfile | None:
    stmt = sales_transfer_targets_statement(user, line)
    if stmt is None:
        return None
    return db.session.execute(stmt.where(SalesProfile.user_id == int(target_user_id)).limit(1)).scalar_one_or_none()



def transferable_operations_line_ids_for_user(user, lines) -> frozenset[int]:
    """Return eligible main-table Sales transfer Line IDs without per-row queries."""
    rows = tuple(lines or ())
    if not rows:
        return frozenset()
    scope = scope_for_user(user)
    if not scope.restricted or scope.sales_role not in {"SALESMAN", "SUPERVISOR"}:
        return frozenset()
    salesmen = active_sales_profiles(role="SALESMAN")
    target_ids = {int(profile.user_id) for profile in salesmen}
    if not target_ids:
        return frozenset()
    eligible: set[int] = set()
    for line in rows:
        current_id = int(line.salesman_user_id or 0)
        if not line.is_active or not (target_ids - ({current_id} if current_id else set())):
            continue
        if not can_access_operations_line(user, line):
            continue
        eligible.add(int(line.id))
    return frozenset(eligible)

def backfill_unambiguous_sales_assignments() -> dict[str, int]:
    """Link legacy readable names only where exactly one active profile matches."""
    profiles = active_sales_profiles()
    by_role_name: dict[tuple[str, str], list[SalesProfile]] = {}
    for p in profiles:
        by_role_name.setdefault((p.sales_role, p.display_name.strip().casefold()), []).append(p)
    supervisor_updates = salesman_updates = 0
    lines = db.session.execute(select(OperationsOrderLine).where(or_(
        OperationsOrderLine.supervisor_user_id.is_(None), OperationsOrderLine.salesman_user_id.is_(None)
    ))).scalars().yield_per(1000)
    for line in lines:
        if line.supervisor_user_id is None and str(line.supervisor or "").strip():
            matches = by_role_name.get(("SUPERVISOR", str(line.supervisor).strip().casefold()), [])
            if len(matches) == 1:
                line.supervisor_user_id = int(matches[0].user_id); supervisor_updates += 1
        if line.salesman_user_id is None and str(line.med_rep or "").strip():
            matches = by_role_name.get(("SALESMAN", str(line.med_rep).strip().casefold()), [])
            if len(matches) == 1:
                line.salesman_user_id = int(matches[0].user_id); salesman_updates += 1
                # Current hierarchy is authoritative when a salesman match is exact.
                line.supervisor_user_id = int(matches[0].supervisor_user_id)
                supervisor_match = by_role_name.get(("SUPERVISOR", next((p.display_name.strip().casefold() for p in profiles if p.user_id == matches[0].supervisor_user_id), "")), [])
                if supervisor_match:
                    line.supervisor = supervisor_match[0].display_name
    return {"supervisor_links": supervisor_updates, "salesman_links": salesman_updates}
