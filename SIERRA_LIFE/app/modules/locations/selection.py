"""One read-only Location Master eligibility policy for queries and validators.

Location names are presentation/search text, never location types or foreign
keys. No call here creates, enables, renames or synchronizes a Location.
"""
from __future__ import annotations

import re
from sqlalchemy import and_, or_, func, case, false
from SIERRA_LIFE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE

PURPOSE_STORAGE = "TEMPORARY_STORAGE_DESIGNATION"


def aisle_ineligibility_reason(location) -> str:
    """An existing explicit approval survives missing legacy purpose metadata.

    A NULL/blank purpose is NOT an approval: allocation_eligible must still be
    TRUE. Explicit NORMAL, EMERGENCY_ACCESS or any unknown nonblank purpose is
    denied, even when a conflicting eligibility flag happens to be TRUE.
    """
    if location.location_kind != LOCATION_KIND_AISLE:
        return "This Location is not an aisle."
    if not location.is_active:
        return "This aisle Location is inactive."
    purpose = str(location.aisle_purpose or "").strip().upper()
    if purpose not in ("", PURPOSE_STORAGE):
        return "This aisle is designated for access or an unapproved purpose, not stock storage."
    if location.allocation_eligible is not True:
        return "This aisle exists in Location Master but Use for stock allocation is not approved."
    return ""


def storage_eligible(location) -> bool:
    return not aisle_ineligibility_reason(location)


def require_eligible_aisle(location, error_type=ValueError) -> None:
    reason = aisle_ineligibility_reason(location)
    if reason:
        raise error_type(reason)


def approved_aisle_clause():
    """SQL equivalent of storage_eligible; no name/rack/level requirement."""
    purpose = func.upper(func.btrim(func.coalesce(Location.aisle_purpose, "")))
    return and_(Location.location_kind == LOCATION_KIND_AISLE,
                Location.is_active.is_(True), Location.allocation_eligible.is_(True),
                purpose.in_(("", PURPOSE_STORAGE)))


def destination_location_clause(warehouse, *, relocation: bool = False, receipt: bool = False):
    """Keep the prior rack/rackless scopes and add eligible saved aisle IDs."""
    from ..warehouses.destinations import protected_quarantine
    if protected_quarantine(warehouse):
        return false()
    scope = and_(Location.warehouse_id == warehouse.id, Location.is_active.is_(True))
    rack_position = and_(Location.location_kind == LOCATION_KIND_PHYSICAL,
                         Location.rack.is_not(None), Location.level.is_not(None))
    if warehouse.is_rack_based:
        legacy = (and_(rack_position, Location.is_system.is_(False)) if receipt
                  else rack_position if relocation
                  else Location.location_kind == LOCATION_KIND_PHYSICAL)
        return and_(scope, or_(legacy, approved_aisle_clause()))
    # Preserve the established single PHYSICAL root for rackless Warehouses.
    if receipt:
        return and_(scope, Location.location_kind == LOCATION_KIND_PHYSICAL,
                    Location.rack.is_(None), Location.level.is_(None))
    if relocation:
        return and_(scope, rack_position)
    return and_(scope, Location.location_kind == LOCATION_KIND_PHYSICAL)


def search_tokens(value: str, warehouse_code: str = "") -> list[str]:
    tokens = [t.lower() for t in re.findall(r"[^\W_]+", str(value or ""), flags=re.UNICODE)]
    if tokens and tokens[0] == str(warehouse_code or "").strip().lower():
        tokens = tokens[1:]
    return tokens


def normalized_location_key(*parts) -> str:
    """Legacy rack abbreviation matcher only; never identifies custom aisles."""
    return "".join(ch for p in parts for ch in str(p or "").lower() if ch.isalnum())


def _display_sql(warehouse_code):
    return func.concat(warehouse_code, " - ", func.coalesce(Location.aisle_name, ""))


def exact_location_clause(value, warehouse_code):
    q = str(value or "").strip().lower()
    if not q:
        return false()
    reference = func.lower(Location.location_ref) == q
    aisle = and_(Location.location_kind == LOCATION_KIND_AISLE,
                 or_(func.lower(func.btrim(Location.aisle_name)) == q,
                     func.lower(_display_sql(warehouse_code)) == q))
    # Keep A01-L1 / MW-A01-L1 shortcuts for rack records only.
    key = normalized_location_key(q)
    rack = and_(Location.location_kind == LOCATION_KIND_PHYSICAL,
                or_(func.regexp_replace(func.lower(func.concat(Location.rack, Location.level)),
                                        "[^[:alnum:]]", "", "g") == key,
                    func.regexp_replace(func.lower(func.concat(warehouse_code, Location.rack, Location.level)),
                                        "[^[:alnum:]]", "", "g") == key)) if key else false()
    return or_(reference, aisle, rack)


def location_search_clause(value, warehouse_code):
    q = str(value or "").strip()
    if not q:
        return None
    searchable = func.lower(func.concat_ws(" ", func.coalesce(Location.location_ref, ""),
        func.coalesce(Location.main_location, ""), func.coalesce(Location.rack, ""),
        func.coalesce(Location.level, ""), func.coalesce(Location.aisle_name, "")))
    tokens = search_tokens(q, warehouse_code)
    partial = and_(*(searchable.contains(t, autoescape=True) for t in tokens)) if tokens else searchable.contains(q.lower(), autoescape=True)
    return or_(exact_location_clause(q, warehouse_code), partial)


def location_search_order(value, warehouse_code):
    """Exact labels first, then a stable name/rack order and canonical ID."""
    return (case((exact_location_clause(value, warehouse_code), 0), else_=1),
            func.lower(func.coalesce(Location.aisle_name, Location.rack, "")).asc(),
            Location.level.asc(), Location.id.asc())


def is_exact_location_match(row, value, warehouse_code):
    q = str(value or "").strip().lower()
    if not q:
        return False
    if q == str(row.location_ref or "").strip().lower():
        return True
    if row.location_kind == LOCATION_KIND_AISLE:
        name = str(row.aisle_name or "").strip().lower()
        return q in (name, f"{str(warehouse_code).strip().lower()} - {name}")
    if row.location_kind == LOCATION_KIND_PHYSICAL:
        key = normalized_location_key(q)
        return bool(key and key in (normalized_location_key(row.rack, row.level),
                                   normalized_location_key(warehouse_code, row.rack, row.level)))
    return False
