from __future__ import annotations

import re
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.items.models import Item


class ItemTypeValidationError(ValueError):
    pass


def normalize_item_type_values(*, code, name) -> dict[str, str]:
    clean_code = re.sub(r"\s+", "", str(code or "").strip()).upper()
    clean_name = re.sub(r"\s+", " ", str(name or "").strip())
    if not clean_code:
        raise ItemTypeValidationError("Item Type Code is required.")
    if not clean_name:
        raise ItemTypeValidationError("Item Type Name is required.")
    if len(clean_code) > 32:
        raise ItemTypeValidationError("Item Type Code is too long.")
    if not re.fullmatch(r"[A-Z0-9_-]+", clean_code):
        raise ItemTypeValidationError("Item Type Code may contain uppercase letters, numbers, underscore or hyphen only.")
    if len(clean_name) > 120:
        raise ItemTypeValidationError("Item Type Name is too long.")
    return {"code": clean_code, "name": clean_name}


def _unique_code(code: str, *, exclude_id: int | None = None) -> None:
    stmt = select(ItemType.id).where(ItemType.code == code)
    if exclude_id is not None:
        stmt = stmt.where(ItemType.id != exclude_id)
    if db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None:
        raise ItemTypeValidationError("Item Type Code already exists.")


def create_item_type(*, actor_id: int | None, code, name) -> ItemType:
    values = normalize_item_type_values(code=code, name=name)
    try:
        _unique_code(values["code"])
        row = ItemType(is_active=True, created_by=actor_id, updated_by=actor_id, **values)
        db.session.add(row); db.session.flush()
        add_audit_event(
            module="item_types", action="item_type_created", summary=f"Item Type {row.code} was created.",
            entity_type="item_type", entity_id=row.id, reference=row.code,
            metadata={"code": row.code, "name": row.name}, actor_id=actor_id,
        )
        db.session.commit(); return row
    except IntegrityError:
        db.session.rollback(); raise ItemTypeValidationError("Item Type Code already exists.") from None
    except Exception:
        db.session.rollback(); raise


def update_item_type(row: ItemType, *, actor_id: int | None, code, name, is_active: bool, edit_reason) -> ItemType:
    values = normalize_item_type_values(code=code, name=name)
    try:
        _unique_code(values["code"], exclude_id=row.id)
        changes = {}
        for key, value in values.items():
            old = getattr(row, key)
            if old != value:
                changes[key] = {"old": old, "new": value}
        desired_active = bool(is_active)
        if bool(row.is_active) != desired_active:
            changes["is_active"] = {"old": bool(row.is_active), "new": desired_active}
        if not changes:
            raise ItemTypeValidationError("No changes to save.")
        try:
            reason = normalize_reason(edit_reason, label="Reason for Edit")
        except ChangeReasonError as exc:
            raise ItemTypeValidationError(str(exc)) from None
        db.session.execute(select(ItemType.id).where(ItemType.id == row.id).with_for_update()).scalar_one()
        old_code = row.code
        row.code = values["code"]; row.name = values["name"]; row.is_active = desired_active
        row.updated_by = actor_id; row.updated_at = utcnow()
        if old_code != row.code:
            items = list(db.session.execute(select(Item).where(Item.item_type_id == row.id).with_for_update()).scalars())
            for item in items:
                item.item_type = row.code
                item.updated_by = actor_id; item.updated_at = utcnow()
        add_audit_event(
            module="item_types", action="item_type_edited", summary=f"Item Type {row.code} was updated.",
            entity_type="item_type", entity_id=row.id, reference=row.code,
            metadata={"changes": changes, "edit_reason": reason}, actor_id=actor_id,
        )
        db.session.commit(); return row
    except IntegrityError:
        db.session.rollback(); raise ItemTypeValidationError("Item Type Code already exists.") from None
    except Exception:
        db.session.rollback(); raise
