"""Authorized editing of EXISTING aisle storage approval.

Location Master remains authoritative. This service changes metadata only;
no stock/receipt/allocation/movement write is performed. Current layout copies
are synchronized in the same transaction, while archived geometry is retained.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_AISLE, LOCATION_KIND_UNALLOCATED, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.locations.selection import PURPOSE_STORAGE, storage_eligible
from SIERRA_HEALTHCARE.app.modules.locations.services import LocationValidationError
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouse_map.models import (
    WarehouseLayout, WarehouseLayoutObject, LAYOUT_STATUS_DRAFT, LAYOUT_STATUS_PUBLISHED,
)

STORAGE_ALLOWED = "STORAGE_ALLOWED"
ACCESS_ONLY = "ACCESS_ONLY"


def storage_edit_version(location) -> str:
    """Optimistic edit identity, not an authorization token or a business FK."""
    updated = getattr(location, "updated_at", None)
    values = [int(location.id), location.warehouse_id, location.location_kind,
              location.aisle_key, location.aisle_name, location.aisle_purpose,
              bool(location.is_active), bool(location.allocation_eligible),
              updated.isoformat() if updated is not None else None]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def location_presentation(location) -> dict:
    """No queries; shared table/popup semantics, separate from active status."""
    if location.location_kind == LOCATION_KIND_HOLDING:
        return {'location_type_label': 'Holding Area', 'storage_use': 'BOOKED_STAGING',
                'storage_use_label': 'Booked Stock Staging', 'storage_eligible': False}
    if location.location_kind == LOCATION_KIND_AISLE:
        purpose = str(location.aisle_purpose or "").strip().upper()
        approved = location.allocation_eligible is True and purpose in ("", PURPOSE_STORAGE)
        return {"location_type_label": "Aisle", "storage_use": STORAGE_ALLOWED if approved else ACCESS_ONLY,
                "storage_use_label": "Storage Allowed" if approved else "Access Only",
                "storage_eligible": storage_eligible(location)}
    if location.location_kind == LOCATION_KIND_UNALLOCATED:
        return {"location_type_label": "Unallocated", "storage_use": "SYSTEM",
                "storage_use_label": "System-managed", "storage_eligible": False}
    return {"location_type_label": "Rack" if location.rack or location.level else "Rackless Root",
            "storage_use": STORAGE_ALLOWED, "storage_use_label": "Storage Allowed",
            "storage_eligible": bool(location.is_active)}


def desired_storage_values(location, storage_use) -> tuple[str, bool]:
    """An explicit choice only; labels/names never confer storage permission."""
    if storage_use not in (STORAGE_ALLOWED, ACCESS_ONLY):
        raise LocationValidationError("Choose Storage Allowed or Access Only.")
    old_purpose = str(location.aisle_purpose or "").strip().upper()
    if storage_use == STORAGE_ALLOWED:
        if not location.is_active:
            raise LocationValidationError("Activate this aisle in Layout Designer before approving storage.")
        if old_purpose == "EMERGENCY_ACCESS":
            raise LocationValidationError("Emergency-access aisles must stay clear. Review and explicitly reclassify its purpose in Layout Designer first.")
        return PURPOSE_STORAGE, True
    # Do not turn a protected emergency-access purpose into an ordinary walkway.
    return ("EMERGENCY_ACCESS" if old_purpose == "EMERGENCY_ACCESS" else "NORMAL"), False


def update_aisle_storage(location: Location, *, actor_id: int, storage_use,
                         edit_reason, expected_version) -> Location:
    """Commit a single aisle approval + current layout metadata + audit atomically.

    Callers enforce locations.edit and CSRF. Warehouse -> layout -> Location lock
    order matches layout saves. Existing location_id, aisle_key, names, geometry,
    status and Inventory lineage are never replaced. No Location is inserted.
    """
    if location.location_kind != LOCATION_KIND_AISLE or not location.warehouse_id:
        raise LocationValidationError("This action requires an existing canonical aisle Location.")
    try:
        reason = normalize_reason(edit_reason, label="Reason for Edit")
    except ChangeReasonError as exc:
        raise LocationValidationError(str(exc)) from None
    if not isinstance(expected_version, str) or not expected_version:
        raise LocationValidationError("Reload Location Details before editing its storage use.")
    location_id, warehouse_id = int(location.id), int(location.warehouse_id)
    try:
        warehouse = db.session.execute(select(Warehouse).where(Warehouse.id == warehouse_id)
            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if warehouse is None or not warehouse.is_active:
            raise LocationValidationError("Select an active Warehouse.")
        layouts = list(db.session.execute(select(WarehouseLayout).where(
            WarehouseLayout.warehouse_id == warehouse_id,
            WarehouseLayout.status.in_((LAYOUT_STATUS_DRAFT, LAYOUT_STATUS_PUBLISHED)),
        ).order_by(WarehouseLayout.id).with_for_update()
            .execution_options(populate_existing=True)).scalars())
        row = db.session.execute(select(Location).where(
            Location.id == location_id, Location.warehouse_id == warehouse_id,
            Location.location_kind == LOCATION_KIND_AISLE,
        ).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if row is None:
            raise LocationValidationError("This aisle is no longer available. Reload Location Master.")
        if expected_version != storage_edit_version(row):
            raise LocationValidationError("This aisle changed while you were viewing it. Reload Location Details and review the latest storage use.")
        purpose, eligible = desired_storage_values(row, storage_use)
        if not eligible:
            from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import _occupied_or_reserved_ids
            if location_id in _occupied_or_reserved_ids([location_id]):
                raise LocationValidationError("This aisle contains Inventory or reservations. Relocate or clear the stock before changing it to Access Only.")
        layout_ids = [int(layout.id) for layout in layouts]
        objects = list(db.session.execute(select(WarehouseLayoutObject).where(
            WarehouseLayoutObject.layout_id.in_(layout_ids),
            WarehouseLayoutObject.object_key == row.aisle_key,
            WarehouseLayoutObject.object_type == "ZONE",
        ).order_by(WarehouseLayoutObject.id).with_for_update()
            .execution_options(populate_existing=True)).scalars()) if layout_ids else []
        published_ids = {int(layout.id) for layout in layouts if layout.status == LAYOUT_STATUS_PUBLISHED}
        # Removed historical aisles cannot be reactivated from an unrelated editor.
        if not any(obj.layout_id in published_ids and obj.is_active for obj in objects):
            raise LocationValidationError("This aisle is not in the current published layout. Restore it through Layout Designer before editing storage use.")
        for obj in objects:
            if (obj.location_id != location_id or (obj.settings or {}).get("zone_kind") != "AISLE"):
                raise LocationValidationError("The saved aisle/Location link is inconsistent. Use Sync Existing Aisles or review the mapping before editing.")
        if (row.aisle_purpose == purpose and bool(row.allocation_eligible) == eligible
                and all((obj.settings or {}).get("category") == purpose
                        and (obj.settings or {}).get("storage_enabled") is eligible for obj in objects)):
            raise LocationValidationError("No changes to save.")
        before = {"aisle_purpose": row.aisle_purpose, "allocation_eligible": bool(row.allocation_eligible)}
        now = utcnow()
        row.aisle_purpose, row.allocation_eligible = purpose, eligible
        row.updated_by, row.updated_at = actor_id, now
        version = storage_edit_version(row)
        touched = set()
        for obj in objects:
            # New dict assignment is required for SQLAlchemy JSONB change tracking.
            # Other keys and ALL geometry/identity fields stay intact.
            obj.settings = {**(obj.settings or {}), "category": purpose,
                            "storage_enabled": eligible, "storage_edit_version": version}
            obj.updated_at = now
            touched.add(obj.layout_id)
        for layout in layouts:
            if layout.id in touched:
                layout.updated_at, layout.updated_by = now, actor_id
        add_audit_event(module="locations", action="aisle_storage_use_edited",
            summary=f"Storage use updated for {row.display_name}.", entity_type="location",
            entity_id=row.id, reference=row.location_ref, actor_id=actor_id,
            metadata={"warehouse_id": warehouse_id, "location_id": location_id,
                      "aisle_key": row.aisle_key, "before": before,
                      "after": {"aisle_purpose": purpose, "allocation_eligible": eligible},
                      "layout_ids": sorted(touched), "edit_reason": reason})
        db.session.commit()
        return row
    except Exception:
        db.session.rollback()
        raise
