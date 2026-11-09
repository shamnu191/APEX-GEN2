from __future__ import annotations

import re
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class SupplierValidationError(ValueError):
    pass


def _clean_space(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def supplier_identity_key(value) -> str:
    return _clean_space(value).casefold()


def normalize_supplier_values(*, company_name, email, rep_name, contact_number, address) -> dict[str, str]:
    values = {
        "name": _clean_space(company_name),
        "email": str(email or "").strip().lower(),
        "rep_name": _clean_space(rep_name),
        "contact_number": str(contact_number or "").strip(),
        "address": str(address or "").strip(),
    }
    labels = {"name": "Company Name", "email": "Email", "rep_name": "Rep Name", "contact_number": "Contact Number", "address": "Address"}
    for key, label in labels.items():
        if not values[key]:
            raise SupplierValidationError(f"{label} is required.")
    if len(values["name"]) > 300:
        raise SupplierValidationError("Company Name is too long.")
    if len(values["email"]) > 255 or not _EMAIL_RE.fullmatch(values["email"]):
        raise SupplierValidationError("Enter a valid Supplier Email address.")
    if len(values["rep_name"]) > 255:
        raise SupplierValidationError("Rep Name is too long.")
    if len(values["contact_number"]) > 100:
        raise SupplierValidationError("Contact Number is too long.")
    return values


def _ensure_unique_name(name: str, *, exclude_id: int | None = None) -> None:
    key = supplier_identity_key(name)
    stmt = select(Supplier.id).where(Supplier.identity_key == key)
    if exclude_id is not None:
        stmt = stmt.where(Supplier.id != exclude_id)
    if db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None:
        raise SupplierValidationError("A Supplier with this Company Name already exists.")


def create_supplier(*, actor_id: int | None, **raw_values) -> Supplier:
    values = normalize_supplier_values(**raw_values)
    try:
        _ensure_unique_name(values["name"])
        row = Supplier(
            supplier_ref=next_serial_reference("SPR", pad=6),
            identity_key=supplier_identity_key(values["name"]),
            is_active=True,
            created_by=actor_id,
            updated_by=actor_id,
            **values,
        )
        db.session.add(row)
        db.session.flush()
        add_audit_event(
            module="suppliers", action="supplier_created", summary=f"Supplier {row.supplier_ref} ({row.name}) was created.",
            entity_type="supplier", entity_id=row.id, reference=row.supplier_ref,
            metadata={"company_name": row.name, "email": row.email}, actor_id=actor_id,
        )
        db.session.commit()
        return row
    except IntegrityError:
        db.session.rollback()
        raise SupplierValidationError("Supplier Company Name or reference already exists.") from None
    except Exception:
        db.session.rollback(); raise


def update_supplier(row: Supplier, *, actor_id: int | None, edit_reason, is_active: bool, **raw_values) -> Supplier:
    values = normalize_supplier_values(**raw_values)
    try:
        _ensure_unique_name(values["name"], exclude_id=row.id)
        changes = {}
        for key, value in values.items():
            old = getattr(row, key)
            if old != value:
                changes[key] = {"old": old, "new": value}
        desired_active = bool(is_active)
        if bool(row.is_active) != desired_active:
            changes["is_active"] = {"old": bool(row.is_active), "new": desired_active}
        if not changes:
            raise SupplierValidationError("No changes to save.")
        try:
            reason = normalize_reason(edit_reason, label="Reason for Edit")
        except ChangeReasonError as exc:
            raise SupplierValidationError(str(exc)) from None

        # Lock the canonical Supplier and all compatibility Item projections in
        # one transaction. Supplier.id remains the relationship identity.
        db.session.execute(select(Supplier.id).where(Supplier.id == row.id).with_for_update()).scalar_one()
        for key, value in values.items():
            setattr(row, key, value)
        row.identity_key = supplier_identity_key(values["name"])
        row.is_active = desired_active
        row.updated_by = actor_id
        row.updated_at = utcnow()

        if "name" in changes:
            # Legacy manufacturer text remains a compatibility display projection.
            # Supplier contact fields are never copied into Item rows.
            items = list(db.session.execute(select(Item).where(Item.supplier_id == row.id).with_for_update()).scalars())
            for item in items:
                item.manufacturer = row.name
                item.updated_by = actor_id
                item.updated_at = utcnow()

        add_audit_event(
            module="suppliers", action="supplier_edited", summary=f"Supplier {row.supplier_ref} was updated.",
            entity_type="supplier", entity_id=row.id, reference=row.supplier_ref,
            metadata={"changes": changes, "edit_reason": reason}, actor_id=actor_id,
        )
        db.session.commit()
        return row
    except IntegrityError:
        db.session.rollback()
        raise SupplierValidationError("Supplier update conflicts with an existing Company Name or reference.") from None
    except Exception:
        db.session.rollback(); raise
