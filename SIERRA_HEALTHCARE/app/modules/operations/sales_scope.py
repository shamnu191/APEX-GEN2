from __future__ import annotations

from dataclasses import dataclass

from flask import abort, g, has_request_context, request
from sqlalchemy import and_, exists, false, func, or_, select
from sqlalchemy.orm import aliased, selectinload

from SIERRA_HEALTHCARE.app.core.models import SalesProfile, User
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import (
    MEDREP_ROLES, assignment_ids_for_scope, assignment_supervisor_id,
    scope_allows_operations_line, validate_assignment_scope, validate_profile_pair,
)


@dataclass(frozen=True)
class SalesScope:
    account_type: str
    sales_role: str | None = None
    user_id: int | None = None
    direct_report_ids: tuple[int, ...] = ()

    @property
    def restricted(self) -> bool:
        return self.account_type in {"SALES", "SALES_DISABLED"}


def sales_profile_for_user(user) -> SalesProfile | None:
    if not getattr(user, "is_authenticated", False):
        return None
    cache_name = f"sales_profile_{getattr(user, 'id', 'none')}"
    if has_request_context() and hasattr(g, cache_name):
        return getattr(g, cache_name)
    profile = db.session.execute(
        select(SalesProfile).options(selectinload(SalesProfile.supervisor_user).lazyload('*')).where(
            SalesProfile.user_id == int(user.id), SalesProfile.active.is_(True), SalesProfile.enabled.is_(True)
        ).limit(1)
    ).scalar_one_or_none()
    if has_request_context():
        setattr(g, cache_name, profile)
    return profile


def scope_for_user(user) -> SalesScope:
    # A Sales profile is an additional business assignment, not a restriction on
    # an existing Staff identity. Page/action permissions are still checked by
    # the caller; this resolver never grants View or Edit by itself.
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return SalesScope("SALES_DISABLED")
    if getattr(user, "is_admin", False) or getattr(user, "staff_access", False):
        return SalesScope("STAFF")
    profile = sales_profile_for_user(user)
    if profile is None:
        historical = getattr(user, "sales_profile", None)
        if historical is not None:
            return SalesScope("SALES_DISABLED", None, int(user.id), ())
        return SalesScope("SALES_DISABLED", None, int(user.id), ())
    if profile.sales_role == "SALESMAN":
        return SalesScope("SALES", "SALESMAN", int(user.id), ())
    reports = request.environ.get("apex.quick_jump.sales_reports") if has_request_context() else None
    if reports is not None and int(user.id) in reports:
        return SalesScope("SALES", "SUPERVISOR", int(user.id), reports[int(user.id)])
    ids = tuple(int(value) for value in db.session.execute(
        select(SalesProfile.user_id).where(
            SalesProfile.sales_role == "SALESMAN",
            SalesProfile.supervisor_user_id == int(user.id),
        ).order_by(SalesProfile.user_id)
    ).scalars())
    if reports is not None:
        reports[int(user.id)] = ids
    return SalesScope("SALES", "SUPERVISOR", int(user.id), ids)


def operations_line_scope_predicate(user):
    scope = scope_for_user(user)
    if not scope.restricted:
        return None
    if scope.account_type == "SALES_DISABLED":
        return false()
    visible_cost = operations_cost_visibility_predicate(user)
    active_po = OperationsOrderLine.operations_order_id.in_(
        select(OperationsOrder.id).where(OperationsOrder.po_status == 'Active'))
    if scope.sales_role == "SALESMAN":
        return and_(active_po, OperationsOrderLine.salesman_user_id == scope.user_id, visible_cost)
    report_clause = OperationsOrderLine.salesman_user_id.in_(assignment_ids_for_scope(scope))
    own_supervisor_clause = and_(
        OperationsOrderLine.salesman_user_id.is_(None),
        OperationsOrderLine.supervisor_user_id == scope.user_id,
    )
    return and_(active_po, or_(report_clause, own_supervisor_clause), visible_cost)


def apply_operations_scope(stmt, user):
    predicate = operations_line_scope_predicate(user)
    return stmt.where(predicate) if predicate is not None else stmt


def can_access_operations_line(user, line: OperationsOrderLine) -> bool:
    scope = scope_for_user(user)
    if scope.restricted and getattr(line.order, 'po_status', 'Active') != 'Active':
        return False
    return scope_allows_operations_line(scope, line)


def require_operations_line_access(user, line: OperationsOrderLine) -> None:
    if not can_access_operations_line(user, line):
        abort(403)


def active_sales_profiles(*, role: str | None = None):
    stmt = select(SalesProfile).join(User, User.id == SalesProfile.user_id).options(
        selectinload(SalesProfile.user), selectinload(SalesProfile.supervisor_user)
    ).where(SalesProfile.active.is_(True), SalesProfile.enabled.is_(True), User.is_active.is_(True), User.access_status == "ACTIVE")
    if role:
        stmt = stmt.where(SalesProfile.sales_role == role)
    return list(db.session.execute(stmt.order_by(SalesProfile.display_name.asc(), SalesProfile.user_id.asc())).scalars())


def _active_profiles_by_ids(user_ids, *, lock=False) -> dict[int, SalesProfile]:
    """Small bounded canonical lookup; callers retain the surrounding transaction."""
    ids = sorted({int(value) for value in user_ids if value is not None})
    if not ids:
        return {}
    stmt = (select(SalesProfile).join(User, User.id == SalesProfile.user_id)
            .where(SalesProfile.user_id.in_(ids), SalesProfile.active.is_(True), SalesProfile.enabled.is_(True),
                   User.is_active.is_(True), User.access_status == "ACTIVE")
            .order_by(SalesProfile.user_id))
    if lock:
        stmt = stmt.with_for_update(read=True, of=(SalesProfile, User)).execution_options(populate_existing=True)
    return {int(p.user_id): p for p in db.session.execute(stmt).scalars()}


def assignment_options_for_user(user) -> dict:
    """Initial selected values only. Full Sales lists are searched/paged server-side."""
    scope = scope_for_user(user)
    supervisors, salesmen = [], []
    if scope.restricted:
        own = _active_profiles_by_ids([scope.user_id]).get(int(scope.user_id or 0))
        if own is not None:
            sid = assignment_supervisor_id(own)
            parent = own if sid == own.user_id else _active_profiles_by_ids([sid]).get(sid)
            if parent is not None and parent.sales_role == "SUPERVISOR":
                supervisors = [parent]
                salesmen = [own]
    return {"scope": scope, "supervisors": supervisors, "salesmen": salesmen}


def assignment_candidates_statement(user, *, field: str, search: str = "", supervisor_id=None):
    """Committed, warehouse-independent Sales selector with canonical scope/roles.

    The route applies offset/limit. There is no per-row hierarchy query and no
    all-Sales-user preload. Existing Ops page permissions are enforced by route.
    """
    if field not in {"supervisor", "medrep"}:
        raise ValueError("Choose Supervisor or MedRep.")
    scope = scope_for_user(user)
    stmt = (select(SalesProfile).join(User, User.id == SalesProfile.user_id)
            .options(selectinload(SalesProfile.user))
            .where(SalesProfile.active.is_(True), SalesProfile.enabled.is_(True), User.is_active.is_(True), User.access_status == "ACTIVE",
                   SalesProfile.sales_role.in_(("SUPERVISOR",) if field == "supervisor" else MEDREP_ROLES)))
    if field == "medrep":
        parent = aliased(SalesProfile, name="assignment_parent")
        parent_user = aliased(User, name="assignment_parent_user")
        valid_parent = exists(select(parent.id).join(parent_user, parent_user.id == parent.user_id).where(
            parent.user_id == SalesProfile.supervisor_user_id, parent.sales_role == "SUPERVISOR",
            parent.active.is_(True), parent.enabled.is_(True), parent_user.is_active.is_(True), parent_user.access_status == "ACTIVE",
            parent.user_id != SalesProfile.user_id,
        ))
        stmt = stmt.where(or_(SalesProfile.sales_role == "SUPERVISOR", valid_parent))
    if scope.restricted:
        if field == "medrep":
            stmt = stmt.where(SalesProfile.user_id.in_(assignment_ids_for_scope(scope)))
        else:
            own = sales_profile_for_user(user)
            sid = assignment_supervisor_id(own)
            stmt = stmt.where(SalesProfile.user_id == sid) if sid else stmt.where(false())
    if field == "medrep" and supervisor_id is not None:
        stmt = stmt.where(or_(
            and_(SalesProfile.sales_role == "SUPERVISOR", SalesProfile.user_id == int(supervisor_id)),
            and_(SalesProfile.sales_role == "SALESMAN", SalesProfile.supervisor_user_id == int(supervisor_id)),
        ))
    committed = str(search or "").strip()[:200]
    if committed:
        # Literal contains search, not client-supplied wildcard expansion.
        pattern = "%" + committed.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(SalesProfile.display_name.ilike(pattern, escape="\\"),
                              User.username.ilike(pattern, escape="\\"),
                              User.email.ilike(pattern, escape="\\")))
    return stmt.order_by(func.lower(SalesProfile.display_name).asc(), SalesProfile.user_id.asc())


def _optional_user_id(value, label: str) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    if not text.isascii() or not text.isdigit() or not 0 < int(text) <= 9223372036854775807:
        raise ValueError(f"Select a valid {label} account.")
    return int(text)


def resolve_assignment(payload: dict, *, actor_user) -> tuple[int | None, int | None, str | None, str | None]:
    """Normalize business assignment; never updates User or SalesProfile hierarchy."""
    scope = scope_for_user(actor_user)
    salesman_id = _optional_user_id(payload.get("salesman_user_id"), "MedRep")
    supervisor_id = _optional_user_id(payload.get("supervisor_user_id"), "Supervisor")
    if scope.restricted and scope.sales_role == "SALESMAN":
        if salesman_id is not None and salesman_id != int(scope.user_id):
            raise ValueError("You can assign Operations records only to your own Sales account.")
        salesman_id = int(scope.user_id)
    elif scope.restricted and scope.sales_role == "SUPERVISOR":
        if supervisor_id is not None and supervisor_id != int(scope.user_id):
            raise ValueError("You can assign Operations records only within your own Sales team.")
        supervisor_id = int(scope.user_id)
    profiles = _active_profiles_by_ids([supervisor_id, salesman_id], lock=True)
    medrep = profiles.get(salesman_id)
    if salesman_id is not None and medrep is None:
        raise ValueError("Select an active MedRep or Supervisor from Sales Logins.")
    if medrep is not None:
        expected = assignment_supervisor_id(medrep)
        if not expected or (supervisor_id is not None and supervisor_id != expected):
            raise ValueError("MedRep and Supervisor do not match the canonical Sales hierarchy.")
        supervisor_id = expected
        if expected not in profiles:
            profiles.update(_active_profiles_by_ids([expected], lock=True))
    supervisor = profiles.get(supervisor_id)
    if supervisor_id is not None and supervisor is None:
        raise ValueError("Select an active Supervisor from Sales Logins.")
    validate_assignment_scope(scope, supervisor_id, salesman_id)
    return validate_profile_pair(supervisor, medrep)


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
            SalesProfile.sales_role.in_(MEDREP_ROLES),
            SalesProfile.active.is_(True), SalesProfile.enabled.is_(True),
            User.is_active.is_(True),
            User.access_status == "ACTIVE",
        )
    )
    if line.salesman_user_id is not None:
        stmt = stmt.where(SalesProfile.user_id != int(line.salesman_user_id))
    # Business rule: an authorized Sales actor may transfer a Line they can
    # already see to any other active MedRep-eligible Sales account. This does not widen source-row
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
    # Two distinct active targets suffice to determine whether a different
    # destination exists for every visible source line on this bounded page.
    target_ids = {int(value) for value in db.session.execute(
        select(SalesProfile.user_id).join(User, User.id == SalesProfile.user_id).where(
            SalesProfile.sales_role.in_(MEDREP_ROLES), SalesProfile.active.is_(True), SalesProfile.enabled.is_(True),
            User.is_active.is_(True), User.access_status == "ACTIVE",
        ).order_by(SalesProfile.user_id).limit(2)
    ).scalars()}
    return frozenset(int(line.id) for line in rows
                     if line.is_active and scope_allows_operations_line(scope, line)
                     and target_ids - ({int(line.salesman_user_id)} if line.salesman_user_id else set()))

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
