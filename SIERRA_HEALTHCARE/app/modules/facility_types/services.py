from __future__ import annotations
from datetime import datetime
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.change_control import normalize_reason, ChangeReasonError
from .models import FacilityType

DELIVERY_MODES = ("NUPCO WH", "HOSPITAL WH")


class FacilityTypeValidationError(ValueError):
    pass


def normalize_delivery_mode(value, *, current=None):
    value = str(value or "").strip() or None
    if value and value not in DELIVERY_MODES and value != current:
        from ..invoices.destination import destination
        place = destination(value, None)
        if place == 'nupco':return 'NUPCO WH'
        if place == 'hospital':return 'HOSPITAL WH'
    if value is not None and value not in DELIVERY_MODES and value != current:
        raise FacilityTypeValidationError("Delivery Mode must be NUPCO WH or HOSPITAL WH.")
    return value


def facility_options(*, active_only=True):
    stmt = select(FacilityType).order_by(func.lower(FacilityType.name), FacilityType.id)
    if active_only:
        stmt = stmt.where(FacilityType.is_active.is_(True))
    return list(db.session.scalars(stmt))


def resolve_assignment(value, *, current_id=None):
    if value is None or str(value).strip() == "":
        return None
    raw = str(value).strip()
    if isinstance(value, bool) or not raw.isdigit() or not 0 < int(raw) <= 9223372036854775807:
        raise FacilityTypeValidationError("Choose a valid Facility Type from Master Data.")
    type_id = int(raw)
    row = db.session.scalar(select(FacilityType).where(FacilityType.id == type_id).with_for_update(read=True))
    if row is None:
        raise FacilityTypeValidationError("Selected Facility Type no longer exists. Reload the choices.")
    if not row.is_active and type_id != current_id:
        raise FacilityTypeValidationError("Inactive Facility Types cannot be newly assigned. The existing historical assignment remains readable.")
    return row


def save_type(*, actor_id, payload, row_id=None, can_edit=False, can_status=False, commit=True):
    if not isinstance(payload, dict):
        raise FacilityTypeValidationError("Submit a valid Facility Type object.")
    name = " ".join(str(payload.get("name") or "").split())
    description = str(payload.get("description") or "").strip() or None
    if not name or len(name) > 120:
        raise FacilityTypeValidationError("Facility Type Name is required and must be 120 characters or fewer.")
    if description is not None and len(description) > 2000:
        raise FacilityTypeValidationError("Description must be 2,000 characters or fewer.")
    active = payload.get("is_active", True)
    if not isinstance(active, bool):
        raise FacilityTypeValidationError("Status must be Active or Inactive.")
    try:
        if row_id is None:
            if not active and not can_status:
                raise FacilityTypeValidationError("Activate/Deactivate permission is required to create an inactive Facility Type.")
            row = FacilityType(name=name, description=description, is_active=active,
                               created_by_user_id=actor_id, updated_by_user_id=actor_id)
            db.session.add(row)
            changes = {"name": name, "description": description, "is_active": active}
            reason = None
        else:
            row = db.session.scalar(select(FacilityType).where(FacilityType.id == row_id).with_for_update().execution_options(populate_existing=True))
            if row is None:
                raise FacilityTypeValidationError("Facility Type not found.")
            try:
                version = datetime.fromisoformat(str(payload.get("version") or ""))
            except ValueError:
                version = None
            if version != row.updated_at:
                raise FacilityTypeValidationError("This Facility Type changed after you opened it. Reload before saving.")
            if (name != row.name or description != row.description) and not can_edit:
                raise FacilityTypeValidationError("Facility Types Edit permission is required to change its name or description.")
            if active != row.is_active and not can_status:
                raise FacilityTypeValidationError("Facility Types Activate/Deactivate permission is required.")
            try:
                reason = normalize_reason(payload.get("reason"), label="Reason for Edit")
            except ChangeReasonError as exc:
                raise FacilityTypeValidationError(str(exc)) from None
            values = {"name": name, "description": description, "is_active": active}
            changes = {k: {"old": getattr(row, k), "new": v} for k, v in values.items() if getattr(row, k) != v}
            if not changes:
                raise FacilityTypeValidationError("No changes to save.")
            row.name, row.description, row.is_active = name, description, active
            row.updated_by_user_id, row.updated_at = actor_id, utcnow()
        db.session.flush()
        add_audit_event(module="facility_types", action="facility_type_created" if row_id is None else "facility_type_updated",
                        entity_type="facility_type", entity_id=row.id, reference=row.name,
                        summary=f"Facility Type {row.name} {'created' if row_id is None else 'updated'}.",
                        metadata={"changes": changes, "reason": reason}, actor_id=actor_id)
        db.session.commit() if commit else db.session.flush()
        return row
    except IntegrityError as exc:
        db.session.rollback()
        if getattr(getattr(exc, 'orig', None), 'sqlstate', None) == '23505':
            raise FacilityTypeValidationError("A Facility Type with this name already exists (case-insensitive).") from None
        raise
    except Exception:
        db.session.rollback()
        raise
