"""Atomic Location Master sync for published 3D aisles.

Only invoked from authenticated/authorized layout-save/publish/rollback services.
Every visual aisle has a stable server-linked BIGINT Location.id; no Item or
Inventory rows are written. Layout and locations commit in one transaction.
"""
from __future__ import annotations

from sqlalchemy import func, or_, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.locations.models import LOCATION_KIND_AISLE, Location


PURPOSE_STORAGE = "TEMPORARY_STORAGE_DESIGNATION"


def storage_eligible(location: Location) -> bool:
    from SIERRA_HEALTHCARE.app.modules.locations.selection import storage_eligible as canonical_eligibility
    return canonical_eligibility(location)


def require_eligible_aisle(location: Location, error_type=ValueError) -> None:
    from SIERRA_HEALTHCARE.app.modules.locations.selection import require_eligible_aisle as canonical_validate
    canonical_validate(location, error_type)


def _occupied_or_reserved_ids(location_ids: list[int]) -> set[int]:
    """Use the canonical position balances; even a reserved zero-balance is blocked."""
    if not location_ids:
        return set()
    balances = inventory_location_balance_subquery("aisle_sync_occupied")
    rows = db.session.execute(select(balances.c.location_id).where(
        balances.c.location_id.in_(location_ids),
        or_(balances.c.remaining_qty > 0, balances.c.booking_allocated_qty > 0,
            balances.c.on_hold_qty > 0, balances.c.warehouse_held_qty > 0),
    ).distinct()).scalars()
    return {int(row) for row in rows}


def sync_aisle_locations(warehouse, objects, *, actor_id: int, expected_objects=()) -> None:
    """Idempotent, lock-serialized sync; caller owns commit/rollback.

    Warehouse lock is held by the caller, so concurrent first-time saves cannot
    allocate two Location IDs for the same aisle. Unique PostgreSQL indexes are
    a second layer of protection. Archived objects are not authoritative.
    """
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.services import LayoutValidationError

    aisle_objects = [obj for obj in objects if obj.object_type == "ZONE" and obj.is_active
                     and (obj.settings or {}).get("zone_kind") == "AISLE"]
    # A Location Master edit must not be undone by an already-open Designer.
    # The version is metadata only; Location.id remains the canonical relationship.
    expected_versions = {obj.object_key: (obj.settings or {}).get("storage_edit_version")
                         for obj in expected_objects
                         if obj.object_type == "ZONE" and (obj.settings or {}).get("zone_kind") == "AISLE"}
    for obj in aisle_objects:
        expected = expected_versions.get(obj.object_key)
        if expected and (obj.settings or {}).get("storage_edit_version") != expected:
            raise LayoutValidationError("Aisle storage use changed in another session. Reload Layout Designer and review it before saving.")
    incoming_keys = {obj.object_key for obj in aisle_objects}
    if len(incoming_keys) != len(aisle_objects):
        raise LayoutValidationError("Duplicate aisle identifiers in the saved layout.")
    existing = list(db.session.execute(select(Location).where(
        Location.warehouse_id == warehouse.id, Location.location_kind == LOCATION_KIND_AISLE,
    ).order_by(Location.id).with_for_update()).scalars())
    by_key = {row.aisle_key: row for row in existing}
    all_existing_ids = [int(row.id) for row in existing]
    occupied = _occupied_or_reserved_ids(all_existing_ids)
    wanted_names: set[str] = set()
    for obj in aisle_objects:
        name = str(obj.label or "").strip()
        if not name or len(name) > 200:
            raise LayoutValidationError("Each aisle name must contain 1–200 characters.")
        if name.casefold() in wanted_names:
            raise LayoutValidationError(f"Aisle name '{name}' is already used in this Warehouse.")
        wanted_names.add(name.casefold())
        # An inactive aisle is retained for Inventory/Movement history. A new
        # visual object may not silently reuse its canonical Location name.
        # Handle this before the unique PostgreSQL index would raise a 500.
        for other in existing:
            if other.aisle_key != obj.object_key and str(other.aisle_name or "").strip().casefold() == name.casefold():
                raise LayoutValidationError(f"Aisle name '{name}' belongs to another current or historical Location in this Warehouse.")
        settings = obj.settings or {}
        purpose = str(settings.get("category") or "").strip().upper()
        eligible = purpose == PURPOSE_STORAGE and settings.get("storage_enabled") is True
        if settings.get("storage_enabled") is True and not eligible:
            raise LayoutValidationError("Emergency exits and pedestrian aisles must remain non-allocatable.")
        row = by_key.get(obj.object_key)
        if row is not None and row.id in occupied and not eligible:
            raise LayoutValidationError(f"Aisle '{row.aisle_name}' contains Inventory or reservations. Relocate or clear stock before disabling storage.")
        # Refuse collisions with existing physical Rack/Level Location identity.
        # Aisles use their own type and have NO fabricated Rack or Level.
        if db.session.execute(select(Location.id).where(
            Location.warehouse_id == warehouse.id,
            Location.location_kind != LOCATION_KIND_AISLE,
            or_(func.lower(func.btrim(Location.rack)) == name.casefold(),
                func.lower(func.btrim(Location.location_ref)) == name.casefold()),
        ).limit(1)).scalar_one_or_none() is not None:
            raise LayoutValidationError(f"Aisle name '{name}' conflicts with an existing Location.")
        if row is None:
            row = Location(location_ref=next_serial_reference("LOC", pad=6),
                           warehouse_id=warehouse.id, main_location=warehouse.warehouse_code,
                           rack=None, level=None, aisle_key=obj.object_key, aisle_name=name,
                           aisle_purpose=purpose, allocation_eligible=eligible,
                           location_kind=LOCATION_KIND_AISLE, is_system=True, is_active=True,
                           created_by=actor_id, updated_by=actor_id)
            db.session.add(row)
            db.session.flush()
            by_key[obj.object_key] = row
            action = "aisle_location_created"
        else:
            if row.aisle_name != name or row.allocation_eligible != eligible or not row.is_active or row.aisle_purpose != purpose:
                action = "aisle_location_updated"
            else:
                action = None
            row.aisle_name = name
            row.aisle_purpose = purpose
            row.allocation_eligible = eligible
            row.is_active = True
            row.updated_by = actor_id
            row.updated_at = utcnow()
        obj.location_id = row.id
        from SIERRA_HEALTHCARE.app.modules.locations.aisle_storage import storage_edit_version
        obj.settings = {**settings, "storage_edit_version": storage_edit_version(row)}
        if action:
            add_audit_event(module="warehouse_map", action=action,
                            summary=f"Aisle {name} synced to Location Master for {warehouse.warehouse_code}.",
                            entity_type="location", entity_id=row.id, reference=row.location_ref,
                            metadata={"warehouse_id": warehouse.id, "aisle_key": obj.object_key,
                                      "location_id": row.id, "storage_eligible": eligible}, actor_id=actor_id)
    for row in existing:
        if row.aisle_key not in incoming_keys and row.is_active:
            if row.id in occupied:
                raise LayoutValidationError(f"Aisle '{row.aisle_name}' contains Inventory or reservations. Relocate or clear stock before deleting the aisle.")
            row.is_active = False
            row.allocation_eligible = False
            row.updated_by = actor_id
            row.updated_at = utcnow()
            add_audit_event(module="warehouse_map", action="aisle_location_deactivated",
                            summary=f"Aisle {row.aisle_name} removed from operational layout; Location history preserved.",
                            entity_type="location", entity_id=row.id, reference=row.location_ref,
                            metadata={"warehouse_id": warehouse.id, "aisle_key": row.aisle_key,
                                      "location_id": row.id}, actor_id=actor_id)
    db.session.flush()
