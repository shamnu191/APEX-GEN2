from __future__ import annotations
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.change_control import normalize_reason, ChangeReasonError
from .models import POType
from .presentation import POTypeValidationError, normalize_name, normalize_color, parse_type_id

CELIAC_WORKFLOW_KEY = "CELIAC_TENDER"
_CELIAC_TYPE_NAMES = frozenset({"celiac", "celiac po", "celiac tender"})


def celiac_po_type_ids_statement():
    """Authoritative Celiac IDs, including explicitly reconciled legacy aliases.

    Only migration or an authorized PO Type master save establishes a binding.
    Business reads never infer it from a mutable label or invoice family.
    """
    canonical = select(POType.id).where(POType.workflow_key == CELIAC_WORKFLOW_KEY)
    return select(POType.id).where(or_(POType.workflow_key == CELIAC_WORKFLOW_KEY,
                                     POType.canonical_type_id.in_(canonical)))


def is_celiac_po_type(po_type):
    if po_type is None:
        return False
    if po_type.workflow_key == CELIAC_WORKFLOW_KEY:
        return True
    return bool(po_type.canonical_type_id is not None and po_type.canonical_type is not None
                and po_type.canonical_type.workflow_key == CELIAC_WORKFLOW_KEY)


def _bind_celiac_type(row):
    """Bind a newly designated master once, without rebinding historical IDs."""
    if row.workflow_key or row.canonical_type_id is not None:
        return
    if row.name.strip().casefold() not in _CELIAC_TYPE_NAMES:
        return
    # Concurrent first creation/legacy-alias edits use the same transaction
    # lock. The unique workflow key is the final database authority.
    db.session.execute(text("SELECT pg_advisory_xact_lock(256, 1)"))
    canonical = db.session.scalar(select(POType).where(
        POType.workflow_key == CELIAC_WORKFLOW_KEY).with_for_update(read=True))
    if canonical is None:
        row.workflow_key = CELIAC_WORKFLOW_KEY
    elif canonical.id != row.id:
        row.canonical_type_id = canonical.id


def type_options(*, active_only=True):
    stmt = select(POType).order_by(func.lower(POType.name), POType.id)
    if active_only:
        stmt = stmt.where(POType.is_active.is_(True))
    return list(db.session.execute(stmt).scalars())


def resolve_assignment(value, *, current_id=None):
    type_id = parse_type_id(value)
    if type_id is None:
        return None
    # Shared row lock prevents deactivation/rename between validation and commit.
    row = db.session.execute(select(POType).where(POType.id == type_id).with_for_update(read=True)).scalar_one_or_none()
    if row is None:
        raise POTypeValidationError("Selected PO Type no longer exists. Reload the choices.")
    if not row.is_active and type_id != current_id:
        raise POTypeValidationError("Inactive PO Types cannot be assigned to new records or newly selected.")
    return row


def resolve_upload_types(rows, *, lock=False):
    """One batched lookup, no PO-line/name inference and no automatic master creation."""
    names = {normalize_name(r["po_type"]).lower() for r in rows if r.get("po_type")}
    if not names:
        return {}, {}
    found = {}
    ambiguous = set()
    ordered_names = sorted(names)
    for start in range(0, len(ordered_names), 500):
        stmt = select(POType).where(func.lower(POType.name).in_(ordered_names[start:start + 500])).order_by(POType.id)
        if lock:
            stmt = stmt.with_for_update(read=True).execution_options(populate_existing=True)
        for row in db.session.execute(stmt).scalars():
            key = row.name.lower()
            if key in found:
                ambiguous.add(key)
            found[key] = row
    resolved, errors = {}, {}
    for key in names:
        row = found.get(key)
        if key in ambiguous:
            errors[key] = "Conflicting PO Type names. Resolve Master Data before importing."
        elif row is None:
            errors[key] = "Unknown PO Type. Create it in Master Data or select an existing active Type."
        elif not row.is_active:
            errors[key] = "PO Type is inactive. Select an active Type for a new line."
        else:
            resolved[key] = row
    return resolved, errors


def save_type(*, actor_id, payload, row_id=None, can_edit=False, can_status=False, commit=True):
    try:
        name = normalize_name(payload.get("name"))
        color = normalize_color(payload.get("background_color"))
        raw_active = payload.get("is_active", True)
        if not isinstance(raw_active, bool):
            raise POTypeValidationError("Status must be Active or Inactive.")
        if row_id is None:
            if not raw_active and not can_status:
                raise POTypeValidationError("Activate/Deactivate permission is required to create an inactive Type.")
            row = POType(name=name, background_color=color, is_active=raw_active,
                         created_by_user_id=actor_id, updated_by_user_id=actor_id)
            db.session.add(row)
            changes = {"name": name, "background_color": color, "is_active": raw_active}
            reason = None
        else:
            row = db.session.execute(select(POType).where(POType.id == row_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
            if row is None:
                raise POTypeValidationError("PO Type not found.")
            if str(payload.get("version") or "") != row.updated_at.isoformat():
                raise POTypeValidationError("This PO Type changed after you opened it. Reload before saving.")
            if (name != row.name or color != row.background_color) and not can_edit:
                raise POTypeValidationError("PO Type Edit permission is required to change its name or color.")
            if raw_active != row.is_active and not can_status:
                raise POTypeValidationError("PO Type Activate/Deactivate permission is required.")
            try:
                reason = normalize_reason(payload.get("reason"), label="Reason for Edit")
            except ChangeReasonError as exc:
                raise POTypeValidationError(str(exc)) from None
            changes = {k: {"old": getattr(row, k), "new": v} for k, v in
                       {"name": name, "background_color": color, "is_active": raw_active}.items() if getattr(row, k) != v}
            if not changes:
                raise POTypeValidationError("No changes to save.")
            row.name, row.background_color, row.is_active = name, color, raw_active
            row.updated_by_user_id, row.updated_at = actor_id, utcnow()
        _bind_celiac_type(row)
        db.session.flush()
        add_audit_event(module="po_types", action="po_type_created" if row_id is None else "po_type_updated",
                        entity_type="po_type", entity_id=row.id, reference=row.name,
                        summary=f"PO Type {row.name} {'created' if row_id is None else 'updated'}.",
                        metadata={"changes": changes, "reason": reason}, actor_id=actor_id)
        db.session.commit() if commit else db.session.flush()
        return row
    except IntegrityError:
        db.session.rollback()
        raise POTypeValidationError("A PO Type with this name already exists (case-insensitive).") from None
    except Exception:
        db.session.rollback()
        raise
