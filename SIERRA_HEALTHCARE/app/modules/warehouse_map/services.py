from __future__ import annotations

import json
import math

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouse_map.models import (
    LAYOUT_OBJECT_TYPES,
    LAYOUT_STATUS_ARCHIVED,
    LAYOUT_STATUS_DRAFT,
    LAYOUT_STATUS_PUBLISHED,
    WarehouseLayout,
    WarehouseLayoutObject,
)

MAX_LAYOUT_OBJECTS = 800
MAX_SETTINGS_BYTES = 4096


class LayoutValidationError(ValueError):
    pass


def _norm(value) -> str:
    return str(value or "").strip().upper()


def _number(value, *, name: str, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise LayoutValidationError(f"{name} must be a valid number.")
    if not math.isfinite(number) or number < minimum or number > maximum:
        raise LayoutValidationError(f"{name} must be between {minimum:g} and {maximum:g}.")
    return round(number, 4)


def _warehouse(warehouse_id: int, *, active_required: bool = False, for_update: bool = False) -> Warehouse:
    if for_update:
        # Serialize even the first save, when no draft/published row exists.
        warehouse = db.session.execute(
            select(Warehouse).where(Warehouse.id == int(warehouse_id))
            .with_for_update(of=Warehouse).execution_options(populate_existing=True)
        ).scalar_one_or_none()
    else:
        warehouse = db.session.get(Warehouse, int(warehouse_id))
    if warehouse is None:
        raise LayoutValidationError("Warehouse was not found.")
    if active_required and not warehouse.is_active:
        raise LayoutValidationError("Warehouse is inactive.")
    return warehouse


def active_rack_codes(warehouse_id: int) -> set[str]:
    rows = db.session.execute(
        select(Location.rack)
        .where(
            Location.warehouse_id == int(warehouse_id),
            Location.is_active.is_(True),
            Location.location_kind == LOCATION_KIND_PHYSICAL,
            Location.rack.is_not(None),
            Location.level.is_not(None),
        )
        .distinct()
    ).scalars()
    return {_norm(value) for value in rows if _norm(value)}


def get_layout(warehouse_id: int, status: str, *, for_update: bool = False) -> WarehouseLayout | None:
    stmt = (
        select(WarehouseLayout)
        .where(
            WarehouseLayout.warehouse_id == int(warehouse_id),
            WarehouseLayout.status == status,
        )
        .order_by(WarehouseLayout.updated_at.desc(), WarehouseLayout.id.desc())
        .limit(1)
    )
    if for_update:
        stmt = stmt.with_for_update(of=WarehouseLayout).execution_options(populate_existing=True)
    return db.session.execute(stmt).scalar_one_or_none()


def serialize_layout(layout: WarehouseLayout | None) -> dict | None:
    if layout is None:
        return None
    return {
        "id": int(layout.id),
        "warehouse_id": int(layout.warehouse_id) if layout.warehouse_id else None,
        "main_location": layout.main_location,
        "status": layout.status,
        "version_no": int(layout.version_no or 1),
        "source_layout_id": int(layout.source_layout_id) if layout.source_layout_id else None,
        "floor_width": float(layout.floor_width),
        "floor_depth": float(layout.floor_depth),
        "updated_at": layout.updated_at.isoformat() if layout.updated_at else None,
        "published_at": layout.published_at.isoformat() if layout.published_at else None,
        "objects": [
            {
                "id": int(obj.id), "type": obj.object_type, "key": obj.object_key,
                "location_id": int(getattr(obj, "location_id", None)) if getattr(obj, "location_id", None) is not None else None,
                "x": float(obj.x_position), "y": float(obj.y_position), "z": float(obj.z_position),
                "rotation_y": float(obj.rotation_y), "width": float(obj.width),
                "depth": float(obj.depth), "height": float(obj.height), "label": obj.label or "",
                "settings": obj.settings or {}, "active": bool(obj.is_active),
                "display_order": int(obj.display_order or 0),
            }
            for obj in layout.objects
        ],
    }


def _clean_object(row: dict, *, active_racks: set[str], seen_keys: set[str]) -> dict:
    if not isinstance(row, dict):
        raise LayoutValidationError("Every layout object must be an object.")
    object_type = _norm(row.get("type"))
    if object_type not in LAYOUT_OBJECT_TYPES:
        raise LayoutValidationError("Unsupported warehouse layout object type.")
    object_key = str(row.get("key") or "").strip()
    if not object_key or len(object_key) > 180:
        raise LayoutValidationError("Every layout object requires a valid key.")
    if object_type == "RACK":
        rack_code = _norm(row.get("rack_code") or object_key.removeprefix("RACK:"))
        if rack_code not in active_racks:
            raise LayoutValidationError(f"Rack {rack_code or object_key} is not an active operational Rack in this warehouse.")
        object_key = f"RACK:{rack_code}"
    if object_key in seen_keys:
        raise LayoutValidationError(f"Duplicate visual object key: {object_key}.")
    seen_keys.add(object_key)
    settings = dict(row.get("settings")) if isinstance(row.get("settings"), dict) else {}
    # Canonical association is server-owned; ignore any client-supplied Location ID.
    settings.pop("location_id", None)
    settings.pop("warehouse_location_id", None)
    try:
        settings_blob = json.dumps(settings, separators=(",", ":"), ensure_ascii=False)
    except TypeError as exc:
        raise LayoutValidationError("Layout object settings must be JSON-compatible.") from exc
    if len(settings_blob.encode("utf-8")) > MAX_SETTINGS_BYTES:
        raise LayoutValidationError("Layout object settings are too large.")
    if object_type == "ZONE" and settings.get("zone_kind") == "AISLE":
        label = str(row.get("label") or "").strip()
        if not label or len(label) > 200:
            raise LayoutValidationError("Aisle names must contain between 1 and 200 characters.")
        settings["category"] = str(settings.get("category") or "NORMAL").strip().upper()
        storage = settings.get("storage_enabled") is True
        if storage and settings.get("category") != "TEMPORARY_STORAGE_DESIGNATION":
            raise LayoutValidationError("Only approved temporary-storage aisles may hold physical stock; access and emergency aisles must stay clear.")
        settings["storage_enabled"] = storage
    return {
        "object_type": object_type,
        "object_key": object_key,
        "x_position": _number(row.get("x", 0), name="X position", minimum=-1000, maximum=1000),
        "y_position": _number(row.get("y", 0), name="Y position", minimum=-100, maximum=300),
        "z_position": _number(row.get("z", 0), name="Z position", minimum=-1000, maximum=1000),
        "rotation_y": _number(row.get("rotation_y", 0), name="Rotation", minimum=-36000, maximum=36000) % 360,
        "width": _number(row.get("width", 1), name="Width", minimum=.1, maximum=500),
        "depth": _number(row.get("depth", 1), name="Depth", minimum=.1, maximum=500),
        "height": _number(row.get("height", 1), name="Height", minimum=.1, maximum=100),
        "label": str(row.get("label") or "").strip()[:255] or None,
        "settings": settings,
        "is_active": True if object_type == "RACK" else bool(row.get("active", True)),
        "display_order": int(row.get("display_order") or 0),
    }


def validate_layout_payload(warehouse_id: int, payload: dict) -> tuple[float, float, list[dict]]:
    warehouse = _warehouse(warehouse_id, active_required=True)
    if not warehouse.is_rack_based or not warehouse.is_3d_enabled:
        raise LayoutValidationError("3D layout editing is not enabled for this warehouse.")
    if not isinstance(payload, dict):
        raise LayoutValidationError("Invalid warehouse layout payload.")
    if payload.get("warehouse_id") is not None and str(payload["warehouse_id"]) != str(warehouse.id):
        raise LayoutValidationError("Layout belongs to a different warehouse. Reload the selected warehouse before saving.")
    floor_width = _number(payload.get("floor_width", 40), name="Floor width", minimum=8, maximum=500)
    floor_depth = _number(payload.get("floor_depth", 70), name="Floor depth", minimum=8, maximum=800)
    rows = payload.get("objects")
    if not isinstance(rows, list):
        raise LayoutValidationError("Layout objects are required.")
    if len(rows) > MAX_LAYOUT_OBJECTS:
        raise LayoutValidationError(f"A warehouse layout may contain at most {MAX_LAYOUT_OBJECTS} visual objects.")
    racks = active_rack_codes(warehouse.id)
    seen_keys: set[str] = set()
    cleaned = [_clean_object(row, active_racks=racks, seen_keys=seen_keys) for row in rows]

    # Floor crop/resize is visual configuration only, but a saved layout must not
    # silently strand racks/structures outside its visual footprint.  Boundary
    # walls may sit on the floor edge, so retain a small thickness tolerance.
    half_floor_x, half_floor_z, tolerance = floor_width / 2.0, floor_depth / 2.0, 0.35
    outside = []
    for row in cleaned:
        if not row["is_active"]:
            continue
        angle = math.radians(float(row["rotation_y"] or 0.0))
        width, depth = float(row["width"]), float(row["depth"])
        half_x = (abs(math.cos(angle)) * width + abs(math.sin(angle)) * depth) / 2.0
        half_z = (abs(math.sin(angle)) * width + abs(math.cos(angle)) * depth) / 2.0
        x, z = float(row["x_position"]), float(row["z_position"])
        if (
            x - half_x < -half_floor_x - tolerance
            or x + half_x > half_floor_x + tolerance
            or z - half_z < -half_floor_z - tolerance
            or z + half_z > half_floor_z + tolerance
        ):
            outside.append(row.get("label") or row.get("object_key"))
    if outside:
        preview = ", ".join(str(value) for value in outside[:5])
        extra = f" +{len(outside) - 5} more" if len(outside) > 5 else ""
        raise LayoutValidationError(f"Move objects inside the resized floor before Save: {preview}{extra}.")
    # Only new named aisles receive additional visual validation. Existing
    # receipt/allocation/location services are not invoked by layout editing.
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisles import validate_aisle_objects
    visual_rows = [{"type": r["object_type"], "key": r["object_key"],
                    "x": r["x_position"], "z": r["z_position"],
                    "rotation_y": r["rotation_y"], "width": r["width"], "depth": r["depth"],
                    "label": r["label"], "settings": r["settings"], "active": r["is_active"]}
                   for r in cleaned]
    try:
        validate_aisle_objects(visual_rows, floor_width, floor_depth)
    except ValueError as exc:
        raise LayoutValidationError(str(exc)) from None
    return floor_width, floor_depth, cleaned


def _replace_objects(layout: WarehouseLayout, rows: list[dict]) -> None:
    # Match only within this WarehouseLayout relationship. Do not accept a
    # client-provided database ID or update another warehouse's objects.
    existing = {obj.object_key: obj for obj in layout.objects}
    incoming_keys = {row["object_key"] for row in rows}
    for obj in list(layout.objects):
        if obj.object_key not in incoming_keys:
            layout.objects.remove(obj)
    for row in rows:
        obj = existing.get(row["object_key"])
        if obj is None:
            layout.objects.append(WarehouseLayoutObject(**row))
        else:
            for key, value in row.items():
                # Reassign the settings dict so SQLAlchemy tracks JSONB edits.
                setattr(obj, key, dict(value) if key == "settings" else value)
    db.session.flush()


def _activate_layout(warehouse, draft, current, *, actor_id: int) -> None:
    """One canonical activation; no commit until the caller completes the save."""
    now = utcnow()
    if current is not None:
        current.status = LAYOUT_STATUS_ARCHIVED; current.updated_by = actor_id; current.updated_at = now
        db.session.flush()
    draft.status = LAYOUT_STATUS_PUBLISHED; draft.published_by = actor_id; draft.published_at = now
    draft.updated_by = actor_id; draft.updated_at = now; draft.main_location = warehouse.warehouse_code
    add_audit_event(module="warehouse_map", action="warehouse_layout_published",
        summary=f"Warehouse layout Version {draft.version_no} published for {warehouse.warehouse_code}.",
        entity_type="warehouse_layout", entity_id=draft.id,
        reference=f"{warehouse.warehouse_code}-LAYOUT-V{draft.version_no}",
        metadata={"warehouse_id": warehouse.id, "status": "PUBLISHED", "previous_layout_id": current.id if current else None, "object_count": len(draft.objects)}, actor_id=actor_id)


def _assert_layout_edit_snapshot(payload: dict, draft, published) -> None:
    """New Designer clients send a saved snapshot; legacy draft APIs remain valid.

    Storage revision checks below additionally prevent older clients from
    overwriting a Location Master approval with an outdated aisle copy.
    """
    if "expected_layout_id" not in payload:
        return
    expected_id = payload.get("expected_layout_id")
    if expected_id is None:
        if draft is not None or published is not None:
            raise LayoutValidationError("A layout was saved in another session. Reload Layout Designer before saving.")
        return
    current = next((row for row in (draft, published)
                    if row is not None and str(row.id) == str(expected_id)), None)
    expected_at = payload.get("expected_layout_updated_at")
    if current is None or not expected_at or not current.updated_at or current.updated_at.isoformat() != expected_at:
        raise LayoutValidationError("The layout or aisle storage use changed in another session. Reload Layout Designer before saving.")


def save_draft(warehouse_id: int, payload: dict, *, actor_id: int, activate: bool = False) -> WarehouseLayout:
    """Save visual objects; normal Save Layout also activates in this transaction.

    activate=False retains the legacy explicit draft API for backward compatibility.
    """
    warehouse = _warehouse(warehouse_id, active_required=True, for_update=True)
    floor_width, floor_depth, objects = validate_layout_payload(warehouse.id, payload)
    code = warehouse.warehouse_code
    try:
        draft = get_layout(warehouse.id, LAYOUT_STATUS_DRAFT, for_update=True)
        published = get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED, for_update=True)
        _assert_layout_edit_snapshot(payload, draft, published)
        if draft is None:
            draft = WarehouseLayout(
                warehouse_id=warehouse.id, main_location=code, status=LAYOUT_STATUS_DRAFT,
                version_no=(int(published.version_no) + 1) if published else 1,
                source_layout_id=published.id if published else None, created_by=actor_id,
                updated_by=actor_id, floor_width=floor_width, floor_depth=floor_depth,
            )
            db.session.add(draft)
            db.session.flush()
        else:
            draft.main_location = code
            draft.floor_width = floor_width
            draft.floor_depth = floor_depth
            draft.updated_by = actor_id
            draft.updated_at = utcnow()
        _replace_objects(draft, objects)
        add_audit_event(module="warehouse_map", action="warehouse_layout_draft_saved",
            summary=f"Warehouse layout Draft saved for {code}.", entity_type="warehouse_layout",
            entity_id=draft.id, reference=f"{code}-LAYOUT-V{draft.version_no}",
            metadata={"warehouse_id": warehouse.id, "status": "DRAFT", "object_count": len(objects), "floor_width": floor_width, "floor_depth": floor_depth}, actor_id=actor_id)
        if activate:
            from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import sync_aisle_locations
            sync_aisle_locations(warehouse, draft.objects, actor_id=actor_id, expected_objects=published.objects if published else ())
            _activate_layout(warehouse, draft, published, actor_id=actor_id)
        db.session.commit()
        return draft
    except Exception:
        db.session.rollback(); raise


def discard_draft(warehouse_id: int, *, actor_id: int) -> bool:
    warehouse = _warehouse(warehouse_id, for_update=True)
    try:
        draft = get_layout(warehouse.id, LAYOUT_STATUS_DRAFT, for_update=True)
        if draft is None:
            return False
        layout_id, version = draft.id, draft.version_no
        db.session.delete(draft)
        add_audit_event(module="warehouse_map", action="warehouse_layout_draft_discarded",
            summary=f"Warehouse layout Draft discarded for {warehouse.warehouse_code}.", entity_type="warehouse_layout",
            entity_id=layout_id, reference=f"{warehouse.warehouse_code}-LAYOUT-V{version}",
            metadata={"warehouse_id": warehouse.id, "status": "DRAFT"}, actor_id=actor_id)
        db.session.commit(); return True
    except Exception:
        db.session.rollback(); raise


def publish_draft(warehouse_id: int, *, actor_id: int) -> WarehouseLayout:
    warehouse = _warehouse(warehouse_id, active_required=True, for_update=True)
    try:
        draft = get_layout(warehouse.id, LAYOUT_STATUS_DRAFT, for_update=True)
        if draft is None:
            raise LayoutValidationError("Save a Draft before publishing.")
        if any((obj.settings or {}).get("zone_kind") == "AISLE" for obj in draft.objects):
            validate_layout_payload(warehouse.id, serialize_layout(draft))
        current = get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED, for_update=True)
        from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import sync_aisle_locations
        sync_aisle_locations(warehouse, draft.objects, actor_id=actor_id, expected_objects=current.objects if current else ())
        _activate_layout(warehouse, draft, current, actor_id=actor_id)
        db.session.commit(); return draft
    except Exception:
        db.session.rollback(); raise


def rollback_previous_published(warehouse_id: int, *, actor_id: int) -> WarehouseLayout:
    warehouse = _warehouse(warehouse_id, active_required=True, for_update=True)
    try:
        current = get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED, for_update=True)
        previous = db.session.execute(
            select(WarehouseLayout).where(
                WarehouseLayout.warehouse_id == warehouse.id,
                WarehouseLayout.status == LAYOUT_STATUS_ARCHIVED,
            ).order_by(WarehouseLayout.version_no.desc(), WarehouseLayout.id.desc()).limit(1).with_for_update()
        ).scalar_one_or_none()
        if previous is None:
            raise LayoutValidationError("No previous Published layout is available to restore.")
        if get_layout(warehouse.id, LAYOUT_STATUS_DRAFT, for_update=True) is not None:
            raise LayoutValidationError("Discard the current Draft before restoring a previous Published layout.")
        next_version = (int(current.version_no) + 1) if current else (int(previous.version_no) + 1)
        if current is not None:
            current.status = LAYOUT_STATUS_ARCHIVED; current.updated_by = actor_id; current.updated_at = utcnow(); db.session.flush()
        restored = WarehouseLayout(
            warehouse_id=warehouse.id, main_location=warehouse.warehouse_code, status=LAYOUT_STATUS_PUBLISHED,
            version_no=next_version, source_layout_id=previous.id, floor_width=previous.floor_width,
            floor_depth=previous.floor_depth, created_by=actor_id, updated_by=actor_id,
            published_by=actor_id, published_at=utcnow(),
        )
        db.session.add(restored); db.session.flush()
        for obj in previous.objects:
            restored.objects.append(WarehouseLayoutObject(
                object_type=obj.object_type, object_key=obj.object_key, location_id=obj.location_id, x_position=obj.x_position,
                y_position=obj.y_position, z_position=obj.z_position, rotation_y=obj.rotation_y,
                width=obj.width, depth=obj.depth, height=obj.height, label=obj.label,
                settings=dict(obj.settings or {}), is_active=obj.is_active, display_order=obj.display_order,
            ))
        add_audit_event(module="warehouse_map", action="warehouse_layout_previous_restored",
            summary=f"Previous warehouse layout restored as Version {next_version} for {warehouse.warehouse_code}.",
            entity_type="warehouse_layout", entity_id=restored.id,
            reference=f"{warehouse.warehouse_code}-LAYOUT-V{next_version}",
            metadata={"warehouse_id": warehouse.id, "restored_from_layout_id": previous.id, "replaced_layout_id": current.id if current else None}, actor_id=actor_id)
        db.session.flush()
        from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import sync_aisle_locations
        sync_aisle_locations(warehouse, restored.objects, actor_id=actor_id)
        db.session.commit(); return restored
    except Exception:
        db.session.rollback(); raise


def reconcile_saved_published_aisles(warehouse_id: int, *, actor_id: int) -> dict:
    """Explicit authorized repair of already-published aisle/Location links.

    Reuses the same warehouse lock, idempotent Location sync and transaction as
    Save Layout. Does not edit layout geometry, post stock, or guess eligibility.
    """
    warehouse = _warehouse(warehouse_id, active_required=True, for_update=True)
    try:
        published = get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED, for_update=True)
        if published is None:
            raise LayoutValidationError("Save an operational layout before syncing aisles.")
        aisles = [obj for obj in published.objects if obj.object_type == "ZONE" and obj.is_active
                  and (obj.settings or {}).get("zone_kind") == "AISLE"]
        from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import sync_aisle_locations
        sync_aisle_locations(warehouse, published.objects, actor_id=actor_id, expected_objects=published.objects)
        add_audit_event(module="warehouse_map", action="warehouse_aisle_location_reconciled",
            summary=f"Published 3D aisle Locations reconciled for {warehouse.warehouse_code}.",
            entity_type="warehouse_layout", entity_id=published.id,
            reference=f"{warehouse.warehouse_code}-LAYOUT-V{published.version_no}",
            metadata={"warehouse_id": warehouse.id, "layout_id": published.id,
                      "active_aisles": len(aisles)}, actor_id=actor_id)
        db.session.commit()
        return {"warehouse_id": int(warehouse.id), "layout_id": int(published.id),
                "active_aisles": len(aisles)}
    except Exception:
        db.session.rollback()
        raise
