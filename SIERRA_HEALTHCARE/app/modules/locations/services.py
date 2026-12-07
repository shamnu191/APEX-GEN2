from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from openpyxl import load_workbook
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_UNALLOCATED, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse

REQUIRED_HEADERS = ["Warehouse", "Rack", "Level"]


class LocationValidationError(ValueError):
    pass


class LocationDuplicateError(LocationValidationError):
    pass


@dataclass(frozen=True)
class ImportRow:
    excel_row: int
    warehouse: str
    rack: str
    level: str
    errors: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {"excel_row": self.excel_row, "warehouse": self.warehouse, "rack": self.rack, "level": self.level, "errors": list(self.errors)}


@dataclass(frozen=True)
class ImportPreview:
    rows: tuple[ImportRow, ...]
    @property
    def total(self) -> int: return len(self.rows)
    @property
    def valid_count(self) -> int: return sum(1 for row in self.rows if row.valid)
    @property
    def invalid_count(self) -> int: return self.total - self.valid_count


def _warehouse_by_id(warehouse_id, *, active_required: bool = True) -> Warehouse:
    try:
        warehouse_id = int(warehouse_id)
    except (TypeError, ValueError):
        raise LocationValidationError("Warehouse is required.") from None
    warehouse = db.session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise LocationValidationError("Warehouse does not exist.")
    if active_required and not warehouse.is_active:
        raise LocationValidationError("Select an active Warehouse.")
    return warehouse


def _warehouse_by_code(code: str, *, active_required: bool = True) -> Warehouse | None:
    normalized = str(code or "").strip().upper()
    if not normalized:
        return None
    stmt = select(Warehouse).where(Warehouse.warehouse_code == normalized)
    if active_required:
        stmt = stmt.where(Warehouse.is_active.is_(True))
    return db.session.execute(stmt.limit(1)).scalar_one_or_none()


def normalize_location_values(*, warehouse: Warehouse, rack, level) -> dict[str, str | int | None]:
    rack_value = str(rack or "").strip().upper() or None
    level_value = str(level or "").strip().upper() or None
    if warehouse.is_rack_based:
        if not rack_value:
            raise LocationValidationError("Rack is required for this Warehouse.")
        if not level_value:
            raise LocationValidationError("Level is required for this Warehouse.")
    else:
        if rack_value or level_value:
            raise LocationValidationError("Rack and Level must be blank for a rackless Warehouse.")
        rack_value = None
        level_value = None
    if rack_value and len(rack_value) > 120:
        raise LocationValidationError("Rack is too long.")
    if level_value and len(level_value) > 80:
        raise LocationValidationError("Level is too long.")
    return {"warehouse_id": warehouse.id, "main_location": warehouse.warehouse_code, "rack": rack_value, "level": level_value}


def _display_parts(warehouse_code: str, rack: str | None, level: str | None) -> str:
    return format_location_display(warehouse_code, rack, level)


def _assert_unique_location(warehouse: Warehouse, rack: str | None, level: str | None, *, exclude_location_id: int | None = None) -> None:
    stmt = select(Location.id).where(Location.warehouse_id == warehouse.id, Location.location_kind == LOCATION_KIND_PHYSICAL)
    if warehouse.is_rack_based:
        stmt = stmt.where(func.upper(func.btrim(Location.rack)) == rack, func.upper(func.btrim(Location.level)) == level)
    else:
        stmt = stmt.where(Location.rack.is_(None), Location.level.is_(None))
    if exclude_location_id is not None:
        stmt = stmt.where(Location.id != exclude_location_id)
    if db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None:
        if warehouse.is_rack_based:
            raise LocationDuplicateError(f"Location {_display_parts(warehouse.warehouse_code, rack, level)} already exists.")
        raise LocationDuplicateError(f"Warehouse {warehouse.warehouse_code} already has its rackless operational Location.")


def _existing_import_locations(keys):
    """Match only uploaded identities, including inactive physical Locations."""
    requested=list({(warehouse_id,rack or '',level or '',rack is None,level is None) for warehouse_id,rack,level in keys})
    existing=set()
    columns=(Location.warehouse_id,func.coalesce(func.upper(func.btrim(Location.rack)),''),func.coalesce(func.upper(func.btrim(Location.level)),''),Location.rack.is_(None),Location.level.is_(None))
    for start in range(0,len(requested),1000):
        existing.update(db.session.execute(select(*columns[:3]).where(Location.location_kind==LOCATION_KIND_PHYSICAL,
            tuple_(*columns).in_(requested[start:start+1000]))).all())
    return existing


def _import_duplicate_message(warehouse,rack,level):
    if warehouse.is_rack_based:return f"Location {_display_parts(warehouse.warehouse_code,rack,level)} already exists."
    return f"Warehouse {warehouse.warehouse_code} already has its rackless operational Location."


def _friendly_integrity_error(exc: IntegrityError) -> LocationValidationError:
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    constraint = getattr(diag, "constraint_name", "") if diag else ""
    if constraint in {"uq_locations_warehouse_rack_level", "uq_locations_rackless_warehouse_root"}:
        return LocationDuplicateError("This Warehouse Location already exists.")
    if constraint == "uq_locations_location_ref":
        return LocationDuplicateError("Location ID already exists. Please retry.")
    return LocationValidationError("The Location could not be saved because a unique value already exists.")


def _location_display(location: Location) -> str:
    return location.display_name



def ensure_unallocated_location(*, warehouse_id: int, actor_id: int | None = None, lock: bool = False) -> Location:
    """Return the single protected non-physical stock position for a Warehouse.

    Migration 0079 seeds existing Warehouses. This helper also covers Warehouses
    created later, while preserving Location BIGINT identity as the canonical
    Inventory stock-position relationship.
    """
    warehouse = _warehouse_by_id(warehouse_id, active_required=True)
    stmt = select(Location).where(
        Location.warehouse_id == warehouse.id,
        Location.location_kind == LOCATION_KIND_UNALLOCATED,
    )
    if lock:
        stmt = stmt.with_for_update()
    existing = db.session.execute(stmt.limit(1)).scalar_one_or_none()
    if existing is not None:
        return existing
    row = Location(
        location_ref=next_serial_reference("LOC", pad=6),
        warehouse_id=warehouse.id,
        main_location=warehouse.warehouse_code,
        rack=None, level=None,
        location_kind=LOCATION_KIND_UNALLOCATED,
        is_system=True, is_active=True,
        created_by=actor_id, updated_by=actor_id,
    )
    db.session.add(row)
    db.session.flush()
    return row

def create_location(*, actor_id: int | None, warehouse_id, rack=None, level=None,
                    location_kind=LOCATION_KIND_PHYSICAL, holding_name=None) -> Location:
    if location_kind == LOCATION_KIND_HOLDING:
        return create_holding_area(actor_id=actor_id, warehouse_id=warehouse_id, name=holding_name)
    if location_kind != LOCATION_KIND_PHYSICAL:
        raise LocationValidationError('Choose Storage Location or Holding Area.')
    warehouse = _warehouse_by_id(warehouse_id)
    values = normalize_location_values(warehouse=warehouse, rack=rack, level=level)
    try:
        _assert_unique_location(warehouse, values["rack"], values["level"])
        location = Location(location_ref=next_serial_reference("LOC", pad=6), created_by=actor_id, updated_by=actor_id, location_kind=LOCATION_KIND_PHYSICAL, is_system=False, **values)
        db.session.add(location); db.session.flush()
        add_audit_event(module="locations", action="location_created", summary=f"Location {location.location_ref} ({_location_display(location)}) was created.", entity_type="location", entity_id=location.id, reference=location.location_ref, metadata={"warehouse_id": location.warehouse_id, "warehouse_code": warehouse.warehouse_code, "rack": location.rack, "level": location.level}, actor_id=actor_id)
        db.session.commit(); return location
    except IntegrityError as exc:
        db.session.rollback(); raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback(); raise


def create_holding_area(*, actor_id, warehouse_id, name):
    """Explicit Location Master configuration; staging never creates locations."""
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != 'healthcare':
        raise LocationValidationError('Booked Holding Areas belong to Sierra Healthcare.')
    warehouse = _warehouse_by_id(warehouse_id)
    name = str(name or '').strip()
    if not name or len(name) > 120:
        raise LocationValidationError('Enter a Holding Area name of at most 120 characters, such as HA-01.')
    try:
        db.session.execute(select(func.pg_advisory_xact_lock(740021, int(warehouse.id) % 2147483647)))
        if db.session.scalar(select(Location.id).where(Location.warehouse_id == warehouse.id,
                Location.location_kind == LOCATION_KIND_HOLDING,
                func.lower(func.btrim(Location.holding_name)) == name.casefold())):
            raise LocationDuplicateError('This Warehouse already has a Holding Area with that name.')
        location = Location(location_ref=next_serial_reference('LOC', pad=6), warehouse_id=warehouse.id,
            main_location=warehouse.warehouse_code, rack=None, level=None, location_kind=LOCATION_KIND_HOLDING,
            holding_name=name, is_system=True, allocation_eligible=False, is_active=True,
            created_by=actor_id, updated_by=actor_id)
        db.session.add(location); db.session.flush()
        add_audit_event(module='locations', action='holding_area_created', entity_type='location',
            entity_id=location.id, reference=location.location_ref, actor_id=actor_id,
            summary=f'Holding Area {location.display_name} was configured.',
            metadata={'warehouse_id': warehouse.id, 'location_id': location.id, 'holding_name': name})
        db.session.commit()
        return location
    except IntegrityError as exc:
        db.session.rollback()
        raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback()
        raise


def update_location(location: Location, *, actor_id: int | None, warehouse_id, rack=None, level=None, edit_reason=None, is_active: bool | None = None) -> Location:
    if location.is_system or location.location_kind == LOCATION_KIND_UNALLOCATED:
        raise LocationValidationError("System-managed Locations (including Aisles) must be edited through their authorized module.")
    warehouse = _warehouse_by_id(warehouse_id)
    values = normalize_location_values(warehouse=warehouse, rack=rack, level=level)
    desired_active = bool(location.is_active) if is_active is None else bool(is_active)
    try:
        _assert_unique_location(warehouse, values["rack"], values["level"], exclude_location_id=location.id)
        changes: dict[str, dict[str, object]] = {}
        for key, value in values.items():
            old = getattr(location, key)
            if old != value: changes[key] = {"old": old, "new": value}
        if bool(location.is_active) != desired_active:
            changes["is_active"] = {"old": bool(location.is_active), "new": desired_active}
        if not changes: raise LocationValidationError("No changes to save.")
        try: reason = normalize_reason(edit_reason, label="Reason for Edit")
        except ChangeReasonError as exc: raise LocationValidationError(str(exc)) from None
        db.session.execute(select(Location.id).where(Location.id == location.id).with_for_update()).scalar_one()
        for key, value in values.items(): setattr(location, key, value)
        location.is_active = desired_active; location.updated_by = actor_id; location.updated_at = utcnow()
        add_audit_event(module="locations", action="location_edited", summary=f"Location {location.location_ref} was updated.", entity_type="location", entity_id=location.id, reference=location.location_ref, metadata={"changes": changes, "edit_reason": reason}, actor_id=actor_id)
        db.session.commit(); return location
    except IntegrityError as exc:
        db.session.rollback(); raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback(); raise


def remove_location(location: Location, *, actor_id: int | None, removal_reason) -> Location:
    if location.is_system or location.location_kind == LOCATION_KIND_UNALLOCATED:
        raise LocationValidationError("System-managed Locations (including Aisles) must be removed through their authorized module.")
    if not location.is_active: raise LocationValidationError("Location is already inactive.")
    try:
        try: reason = normalize_reason(removal_reason, label="Reason for Removal")
        except ChangeReasonError as exc: raise LocationValidationError(str(exc)) from None
        location.is_active = False; location.updated_by = actor_id; location.updated_at = utcnow()
        add_audit_event(module="locations", action="location_removed", summary=f"Location {location.location_ref} was removed from future use.", entity_type="location", entity_id=location.id, reference=location.location_ref, metadata={"removal_reason": reason, "warehouse_id": location.warehouse_id, "warehouse_code": location.warehouse_code, "rack": location.rack, "level": location.level, "old_status": "Active", "new_status": "Inactive"}, actor_id=actor_id)
        db.session.commit(); return location
    except Exception:
        db.session.rollback(); raise


def _cell_text(value) -> str:
    if value is None: return ""
    if isinstance(value, float) and value.is_integer(): return str(int(value))
    return str(value).strip()


def validate_import_file(path: Path) -> ImportPreview:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active; rows_iter = ws.iter_rows(values_only=True); first = next(rows_iter, None)
        headers = [_cell_text(v) for v in (first or [])]
        if headers[:3] != REQUIRED_HEADERS or len(headers) < 3:
            raise LocationValidationError("Excel headers must be exactly: Warehouse, Rack, Level")
        raw_rows = []
        for excel_row, row in enumerate(rows_iter, start=2):
            values = list(row[:3]) + [None] * max(0, 3-len(row))
            if all(_cell_text(v) == "" for v in values[:3]): continue
            raw_rows.append({"excel_row": excel_row, "warehouse": _cell_text(values[0]).upper(), "rack": _cell_text(values[1]).upper(), "level": _cell_text(values[2]).upper()})
    finally: wb.close()

    codes={row['warehouse'] for row in raw_rows if row['warehouse']}
    active = {row.warehouse_code: row for row in db.session.execute(select(Warehouse).where(Warehouse.is_active.is_(True),Warehouse.warehouse_code.in_(codes))).scalars()}
    keys = []
    for row in raw_rows:
        wh = active.get(row["warehouse"])
        if wh:
            keys.append((wh.id, row["rack"] or None, row["level"] or None))
    counts = Counter(keys)
    existing = _existing_import_locations(keys)
    preview = []
    for raw in raw_rows:
        errors = []; wh = active.get(raw["warehouse"])
        if not raw["warehouse"]: errors.append("Warehouse is required.")
        elif wh is None: errors.append("Warehouse must match a current active Warehouse Master code.")
        if wh is not None:
            if wh.is_rack_based:
                if not raw["rack"]: errors.append("Rack is required for this Warehouse.")
                if not raw["level"]: errors.append("Level is required for this Warehouse.")
            elif raw["rack"] or raw["level"]:
                errors.append("Rack and Level must be blank for a rackless Warehouse.")
            key=(wh.id, raw["rack"] or None, raw["level"] or None)
            if counts[key] > 1: errors.append("This Warehouse / Rack / Level is duplicated in this file.")
            if not errors:
                if (wh.id,key[1] or '',key[2] or '') in existing:errors.append(_import_duplicate_message(wh,key[1],key[2]))
        if len(raw["rack"]) > 120: errors.append("Rack is too long.")
        if len(raw["level"]) > 80: errors.append("Level is too long.")
        preview.append(ImportRow(errors=tuple(errors), **raw))
    return ImportPreview(tuple(preview))


def import_valid_rows(rows: Iterable[dict], *, actor_id: int | None) -> list[Location]:
    rows=list(rows)
    codes={str(row.get('warehouse') or '').strip().upper() for row in rows}
    active={row.warehouse_code:row for row in db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True),Warehouse.warehouse_code.in_(codes)))}
    prepared=[]
    for row in rows:
        wh=active.get(str(row.get('warehouse') or '').strip().upper())
        if wh is None: raise LocationValidationError("A selected Warehouse is no longer active. Download a fresh template and retry.")
        values=normalize_location_values(warehouse=wh, rack=row.get("rack"), level=row.get("level")); prepared.append((wh,values))
    if not prepared: raise LocationValidationError("There are no valid rows to import.")
    keys=[(wh.id, values["rack"], values["level"]) for wh,values in prepared]
    if len(keys)!=len(set(keys)): raise LocationValidationError("The confirmed import contains duplicate Warehouse + Rack + Level combinations.")
    existing=_existing_import_locations(keys)
    for wh,values in prepared:
        if (wh.id,values['rack'] or '',values['level'] or '') in existing:raise LocationDuplicateError(_import_duplicate_message(wh,values['rack'],values['level']))
    refs=reserve_serial_references("LOC",len(prepared),pad=6); created=[]
    try:
        for (wh,values),ref in zip(prepared,refs,strict=True):
            location=Location(location_ref=ref,created_by=actor_id,updated_by=actor_id,location_kind=LOCATION_KIND_PHYSICAL,is_system=False,**values); db.session.add(location); db.session.flush()
            add_audit_event(module="locations",action="location_imported",summary=f"Location {location.location_ref} ({_location_display(location)}) was imported from Excel.",entity_type="location",entity_id=location.id,reference=location.location_ref,metadata={"warehouse_id":wh.id,"warehouse_code":wh.warehouse_code,"rack":location.rack,"level":location.level},actor_id=actor_id); created.append(location)
        add_audit_event(module="locations",action="location_import_batch",summary=f"Excel Location import completed with {len(created)} valid row(s).",entity_type="location_import",metadata={"imported_count":len(created)},actor_id=actor_id)
        db.session.commit(); return created
    except IntegrityError as exc:
        db.session.rollback(); raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback(); raise
