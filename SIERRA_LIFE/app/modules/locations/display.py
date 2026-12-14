from __future__ import annotations


def format_location_display(warehouse_code: object, rack: object = None, level: object = None, *, location_kind: object = None, aisle_name: object = None) -> str:
    """Return the canonical APEX physical Location display without changing identity.

    Rack-based Locations render as ``WAREHOUSE - RACK - LEVEL``. Rackless
    Locations render as the Warehouse code only. Missing legacy components are
    never fabricated; only non-blank canonical values are displayed.
    """
    code = str(warehouse_code or "").strip()
    if str(location_kind or "").strip().upper() == "AISLE":
        return " - ".join(part for part in (code, str(aisle_name or "").strip()) if part)
    if str(location_kind or "").strip().upper() == "WAREHOUSE_HOLDING":
        return f"{code} - Holding Area" if code else "Holding Area"
    if str(location_kind or "").strip().upper() == "UNALLOCATED":
        # The Factory Quality release's staging position belongs to the
        # protected Quarantine namespace internally, but is NOT a warehouse
        # storage location. Keep immutable IDs and quantities unchanged.
        if code.upper() == "SL-QUARANTINE":
            return "Pending Allocation (Quality Released)"
        return f"{code} - Unallocated" if code else "Unallocated"
    rack_value = str(rack or "").strip()
    level_value = str(level or "").strip()
    return " - ".join(part for part in (code, rack_value, level_value) if part)


def location_display_name(location: object | None) -> str:
    if location is None:
        return ""
    warehouse = getattr(location, "warehouse", None)
    warehouse_code = getattr(warehouse, "warehouse_code", None) or getattr(location, "main_location", None)
    return format_location_display(warehouse_code, getattr(location, "rack", None), getattr(location, "level", None), location_kind=getattr(location, "location_kind", None), aisle_name=getattr(location, "aisle_name", None))
