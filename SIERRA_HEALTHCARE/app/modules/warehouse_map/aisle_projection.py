"""Read-only 3D projection of existing canonical aisle Locations.

Geometry is not storage approval. Bulk-load persisted Location flags and current
Inventory balances; never create/sync/enable a Location on a GET/scene render.
"""
from __future__ import annotations
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_AISLE
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.locations.selection import storage_eligible
from SIERRA_HEALTHCARE.app.modules.warehouse_map.queries import direct_location_stock_statement


def attach_aisle_location_state(layout: dict, warehouse) -> dict:
    objects = list(layout.get("objects") or [])
    aisles = [obj for obj in objects if obj.get("type") == "ZONE"
              and (obj.get("settings") or {}).get("zone_kind") == "AISLE"]
    ids = set()
    for obj in aisles:
        value = str(obj.get("location_id") or "")
        if value.isascii() and value.isdecimal() and 0 < int(value) <= 9223372036854775807:
            ids.add(int(value))
    locations = {}
    stock = {}
    if ids:
        locations = {int(row.id): row for row in db.session.execute(select(Location).where(
            Location.id.in_(ids), Location.warehouse_id == warehouse.id,
            Location.location_kind == LOCATION_KIND_AISLE)).scalars()}
        if locations:
            stock = {int(row.location_id): int(row.remaining_qty or 0)
                     for row in db.session.execute(direct_location_stock_statement(list(locations)))}
    result = dict(layout)
    result["objects"] = []
    for original in objects:
        if original.get("type") != "ZONE" or (original.get("settings") or {}).get("zone_kind") != "AISLE":
            result["objects"].append(original)
            continue
        row = dict(original)
        try:
            location = locations.get(int(row.get("location_id") or 0))
        except (TypeError, ValueError):
            location = None
        row["location_active"] = bool(location is not None and location.is_active)
        row["storage_eligible"] = bool(location is not None and storage_eligible(location))
        row["has_stock"] = bool(location is not None and stock.get(int(location.id), 0) > 0)
        if location is not None:
            row["location_ref"] = location.location_ref
            row["location_label"] = format_location_display(warehouse.warehouse_code,
                location.rack, location.level, location_kind=location.location_kind,
                aisle_name=location.aisle_name)
        result["objects"].append(row)
    return result
