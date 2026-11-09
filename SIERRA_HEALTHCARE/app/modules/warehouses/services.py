from __future__ import annotations

import re
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse


class WarehouseValidationError(ValueError):
    pass


def normalize_warehouse_values(*, warehouse_code, warehouse_name, is_rack_based, is_3d_enabled, description=None, address=None) -> dict:
    code = re.sub(r"\s+", "", str(warehouse_code or "").strip()).upper()
    name = re.sub(r"\s+", " ", str(warehouse_name or "").strip())
    desc = str(description or "").strip() or None
    addr = str(address or "").strip() or None
    rack_based = bool(is_rack_based)
    enabled_3d = bool(is_3d_enabled)
    if not code:
        raise WarehouseValidationError("Warehouse Code is required.")
    if not name:
        raise WarehouseValidationError("Warehouse Name is required.")
    if len(code) > 32:
        raise WarehouseValidationError("Warehouse Code is too long.")
    if not re.fullmatch(r"[A-Z0-9_-]+", code):
        raise WarehouseValidationError("Warehouse Code may contain uppercase letters, numbers, underscore or hyphen only.")
    if len(name) > 160:
        raise WarehouseValidationError("Warehouse Name is too long.")
    if not rack_based and enabled_3d:
        raise WarehouseValidationError("3D cannot be enabled for a rackless Warehouse in this phase.")
    return {
        "warehouse_code": code,
        "warehouse_name": name,
        "is_rack_based": rack_based,
        "is_3d_enabled": enabled_3d,
        "description": desc,
        "address": addr,
    }


def active_warehouses_statement():
    return select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code.asc(), Warehouse.id.asc())


def active_warehouses() -> list[Warehouse]:
    return list(db.session.execute(active_warehouses_statement()).scalars())


def _unique_code(code: str, *, exclude_id: int | None = None) -> None:
    stmt = select(Warehouse.id).where(Warehouse.warehouse_code == code)
    if exclude_id is not None:
        stmt = stmt.where(Warehouse.id != exclude_id)
    if db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None:
        raise WarehouseValidationError("Warehouse Code already exists.")


def create_warehouse(*, actor_id: int | None, warehouse_code, warehouse_name, is_rack_based=True, is_3d_enabled=False, is_active=True, description=None, address=None) -> Warehouse:
    values = normalize_warehouse_values(
        warehouse_code=warehouse_code, warehouse_name=warehouse_name,
        is_rack_based=is_rack_based, is_3d_enabled=is_3d_enabled,
        description=description, address=address,
    )
    try:
        _unique_code(values["warehouse_code"])
        row = Warehouse(is_active=bool(is_active), created_by=actor_id, updated_by=actor_id, **values)
        db.session.add(row)
        db.session.flush()
        from SIERRA_HEALTHCARE.app.modules.locations.services import ensure_unallocated_location
        ensure_unallocated_location(warehouse_id=row.id, actor_id=actor_id)
        add_audit_event(
            module="warehouses", action="warehouse_created",
            summary=f"Warehouse {row.warehouse_code} — {row.warehouse_name} was created.",
            entity_type="warehouse", entity_id=row.id, reference=row.warehouse_code,
            metadata={
                "warehouse_code": row.warehouse_code, "warehouse_name": row.warehouse_name,
                "is_rack_based": row.is_rack_based, "is_3d_enabled": row.is_3d_enabled,
                "is_active": row.is_active,
            }, actor_id=actor_id,
        )
        db.session.commit()
        return row
    except IntegrityError:
        db.session.rollback()
        raise WarehouseValidationError("Warehouse Code already exists.") from None
    except Exception:
        db.session.rollback()
        raise


def update_warehouse(row: Warehouse, *, actor_id: int | None, warehouse_code, warehouse_name, is_rack_based, is_3d_enabled, is_active, description=None, address=None, edit_reason=None) -> Warehouse:
    values = normalize_warehouse_values(
        warehouse_code=warehouse_code, warehouse_name=warehouse_name,
        is_rack_based=is_rack_based, is_3d_enabled=is_3d_enabled,
        description=description, address=address,
    )
    try:
        db.session.execute(select(Warehouse.id).where(Warehouse.id == row.id).with_for_update()).scalar_one()
        _unique_code(values["warehouse_code"], exclude_id=row.id)
        changes: dict[str, dict[str, object]] = {}
        for key, value in values.items():
            old = getattr(row, key)
            if old != value:
                changes[key] = {"old": old, "new": value}
        desired_active = bool(is_active)
        if bool(row.is_active) != desired_active:
            changes["is_active"] = {"old": bool(row.is_active), "new": desired_active}
        if not changes:
            raise WarehouseValidationError("No changes to save.")
        try:
            reason = normalize_reason(edit_reason, label="Reason for Edit")
        except ChangeReasonError as exc:
            raise WarehouseValidationError(str(exc)) from None

        # Do not silently make an established rack warehouse rackless while it owns rack/level locations.
        if row.is_rack_based and not values["is_rack_based"]:
            from SIERRA_HEALTHCARE.app.modules.locations.models import Location
            rack_location_exists = db.session.execute(
                select(Location.id).where(
                    Location.warehouse_id == row.id,
                    Location.rack.is_not(None),
                    Location.level.is_not(None),
                ).limit(1)
            ).scalar_one_or_none()
            if rack_location_exists is not None:
                raise WarehouseValidationError("Rack Based cannot be disabled while this Warehouse has rack/level Locations.")

        old_code = row.warehouse_code
        for key, value in values.items():
            setattr(row, key, value)
        # Keep the legacy main_location text as a compatibility projection only.
        # warehouse_id remains authoritative; this bulk sync avoids stale labels in
        # older screens while preserving every Location/Layout identity.
        if old_code != row.warehouse_code:
            from SIERRA_HEALTHCARE.app.modules.locations.models import Location
            from SIERRA_HEALTHCARE.app.modules.warehouse_map.models import WarehouseLayout
            now = utcnow()
            db.session.execute(
                update(Location).where(Location.warehouse_id == row.id).values(
                    main_location=row.warehouse_code, updated_by=actor_id, updated_at=now
                )
            )
            db.session.execute(
                update(WarehouseLayout).where(WarehouseLayout.warehouse_id == row.id).values(
                    main_location=row.warehouse_code, updated_by=actor_id, updated_at=now
                )
            )
        row.is_active = desired_active
        row.updated_by = actor_id
        row.updated_at = utcnow()
        add_audit_event(
            module="warehouses", action="warehouse_edited",
            summary=f"Warehouse {row.warehouse_code} was updated.",
            entity_type="warehouse", entity_id=row.id, reference=row.warehouse_code,
            metadata={"changes": changes, "edit_reason": reason}, actor_id=actor_id,
        )
        db.session.commit()
        return row
    except IntegrityError:
        db.session.rollback()
        raise WarehouseValidationError("Warehouse Code already exists.") from None
    except Exception:
        db.session.rollback()
        raise
