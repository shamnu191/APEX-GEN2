"""Canonical Life units, accessed only through existing Item Master permissions.

The catalog is installed by a Life migration. Normal application requests never
seed or download it. All writes participate in the enclosing item transaction.
"""
from __future__ import annotations

import re
import json
import unicodedata
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from sqlalchemy import and_, case, exists, or_, select
from sqlalchemy.dialects.postgresql import insert

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.items.errors import ItemValidationError
from SIERRA_LIFE.app.modules.items.models import MeasurementUnit, MeasurementUnitAlias

MAX_CUSTOM_NAME = 120
LOOKUP_LIMIT = 40


def clean_name(value) -> str:
    return " ".join(unicodedata.normalize("NFC", str(value or "")).split())


def identity_key(value) -> str:
    return clean_name(value).casefold()


@lru_cache(maxsize=1)
def _retired_keys():
    """Small immutable exclusion index; read locally once, never downloaded."""
    catalog_path = Path(__file__).resolve().parents[2] / "data" / "uom_catalog_0292.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    values = set()
    for row in catalog.get("excluded_source_entries", []):
        if row.get("reason") not in {"withdrawn", "deprecated"}:
            continue
        values.update(identity_key(row.get(field)) for field in ("code", "name") if row.get(field))
        if row.get("source") == "UNECE_REC21" and row.get("code"):
            values.add(identity_key("X" + row["code"]))
    return frozenset(values)


def option(unit: MeasurementUnit) -> dict:
    label = (f"{unit.name} — Custom" if unit.kind == "CUSTOM" else
             f"{unit.display} — {unit.name} [{unit.code}]" if unit.display != unit.name else
             f"{unit.name} [{unit.code}]")
    return {
        "id": str(unit.id), "code": unit.code, "name": unit.name,
        "symbol": unit.symbol or "", "display": unit.display,
        "label": label, "text": label, "kind": unit.kind,
        "is_custom": unit.kind == "CUSTOM",
        "source_standard": unit.source_standard, "source_revision": unit.source_revision,
    }


def _like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_units(query: str = "", *, limit: int = LOOKUP_LIMIT):
    """One bounded query; common units lead a blank search, aliases remain searchable."""
    query = clean_name(query)[:160]
    stmt = select(MeasurementUnit).where(MeasurementUnit.is_active.is_(True))
    if query:
        key = identity_key(query)
        alias_match = exists(select(1).where(
            MeasurementUnitAlias.uom_id == MeasurementUnit.id,
            MeasurementUnitAlias.lookup_key.like("%" + _like(key) + "%", escape="\\"),
        ))
        exact_alias = exists(select(1).where(
            MeasurementUnitAlias.uom_id == MeasurementUnit.id,
            or_(and_(MeasurementUnitAlias.case_sensitive.is_(True), MeasurementUnitAlias.value == query),
                and_(MeasurementUnitAlias.case_sensitive.is_(False), MeasurementUnitAlias.lookup_key == key)),
        ))
        stmt = stmt.where(alias_match).order_by(case((exact_alias, 0), else_=1))
    stmt = stmt.order_by(MeasurementUnit.priority, MeasurementUnit.name, MeasurementUnit.id).limit(limit + 1)
    rows = list(db.session.scalars(stmt))
    return [option(row) for row in rows[:limit]], len(rows) > limit


def match_values(values) -> dict[str, list[MeasurementUnit]]:
    """Batch identity resolution for Excel; no query per item or unit cell.

    Exact international symbols retain their case. Names, official codes and
    explicitly verified business aliases are insensitive to case. A symbol
    that is also another official code returns all candidates. Qualified Excel
    values (official name [CODE]) preserve identity despite such collisions.
    """
    raw_values = {clean_name(value) for value in values if clean_name(value)}
    matches = {value: [] for value in raw_values}
    keys = {identity_key(value) for value in raw_values}
    by_key, exact = {}, {}
    qualified = {}
    for raw in raw_values:
        parsed = re.fullmatch(r"(.+?)\s*\[([A-Za-z0-9]{1,16})\]", raw)
        if parsed:
            qualified[raw] = (clean_name(parsed[1]), parsed[2].upper())
    qualified_units = {}
    for start in range(0, len(qualified), 400):
        batch = list(qualified.values())[start:start + 400]
        for unit in db.session.scalars(select(MeasurementUnit).where(MeasurementUnit.code.in_({code for _, code in batch}), MeasurementUnit.kind == "STANDARD")):
            qualified_units[unit.code] = unit
    key_list = sorted(keys)
    for start in range(0, len(key_list), 400):
        rows = db.session.execute(select(MeasurementUnitAlias, MeasurementUnit).join(
            MeasurementUnit, MeasurementUnit.id == MeasurementUnitAlias.uom_id,
        ).where(MeasurementUnitAlias.lookup_key.in_(key_list[start:start + 400])))
        for alias, unit in rows:
            if alias.case_sensitive:
                exact.setdefault(alias.value, {})[unit.id] = unit
            else:
                by_key.setdefault(alias.lookup_key, {})[unit.id] = unit
    for value in raw_values:
        if value in qualified:
            name, code = qualified[value]
            unit = qualified_units.get(code)
            if unit is not None:
                matches[value] = [unit] if identity_key(name) == identity_key(unit.name) else []
                continue
        candidates = {**by_key.get(identity_key(value), {}), **exact.get(value, {})}
        matches[value] = sorted(candidates.values(), key=lambda unit: (unit.priority, unit.name, unit.id))
    return matches


def resolve_text(value, *, matches=None, current_id=None) -> MeasurementUnit:
    raw = clean_name(value)
    if not raw:
        raise ItemValidationError("Select a Unit of Measurement.")
    choices = (matches if matches is not None else match_values([raw])).get(raw, [])
    if len(choices) > 1:
        raise ItemValidationError(
            f'Unit of Measurement “{raw}” is ambiguous. Select the intended existing unit.',
            choices=[option(unit) for unit in choices if unit.is_active or unit.id == current_id],
        )
    if not choices:
        raise ItemValidationError(
            f'Unknown Unit of Measurement “{raw}”. Select a standard or existing custom unit; create a custom unit in Add/Edit Item first.'
        )
    unit = choices[0]
    if not unit.is_active and unit.id != current_id:
        raise ItemValidationError(f'Unit of Measurement “{raw}” is withdrawn or inactive and cannot be newly assigned.')
    return unit


def _editor(actor_id):
    from SIERRA_LIFE.app.core.models import User
    from SIERRA_LIFE.app.core.security import module_permissions
    actor = db.session.get(User, actor_id) if actor_id is not None else None
    # Both Sierra Life classification editors use the same canonical catalog.
    from flask import has_request_context, request
    if has_request_context() and request.endpoint == 'flow.master_save':
        from flask_login import current_user
        from ..flow.masters import _can_edit
        if actor and actor.id == current_user.id and _can_edit(request.view_args['kind']):
            return
    if actor is None or not module_permissions(actor, "items").edit:
        raise ItemValidationError("Item Master Edit permission is required to create a Custom Unit.")


def custom_unit(name, *, actor_id) -> MeasurementUnit:
    """Create once under a unique normalized identity, without committing the item."""
    _editor(actor_id)
    raw = clean_name(name)
    if not raw or len(raw) > MAX_CUSTOM_NAME:
        raise ItemValidationError(f"Custom Unit Name is required and must contain at most {MAX_CUSTOM_NAME} characters.")
    if not any(character.isalnum() for character in raw) or any(unicodedata.category(character).startswith("C") for character in raw):
        raise ItemValidationError("Enter a descriptive Custom Unit Name using readable characters.")
    known = match_values([raw]).get(raw, [])
    if known:
        return resolve_text(raw, matches={raw: known})
    qualified = re.fullmatch(r"(.+?)\s*\[([A-Za-z0-9]{1,16})\]", raw)
    if qualified and db.session.scalar(select(MeasurementUnit.id).where(MeasurementUnit.code == qualified[2].upper(), MeasurementUnit.kind == "STANDARD")) is not None:
        raise ItemValidationError("The unit name does not match the official code in brackets. Select the intended standard unit from the dropdown.")
    if identity_key(raw) in _retired_keys():
        raise ItemValidationError("This name or code belongs to a withdrawn or deprecated standard unit. Select an active standard unit; it cannot be recreated as a Custom Unit.")
    key = identity_key(raw)
    row_id = db.session.scalar(insert(MeasurementUnit).values(
        code="CUS-" + uuid4().hex.upper(), name=raw, symbol=None,
        display_label=f"{raw} — Custom", kind="CUSTOM", custom_identity_key=key,
        priority=500, is_active=True, created_by=actor_id, updated_by=actor_id,
    ).on_conflict_do_nothing(index_elements=[MeasurementUnit.custom_identity_key]).returning(MeasurementUnit.id))
    created = row_id is not None
    unit = db.session.get(MeasurementUnit, row_id) if created else db.session.scalar(
        select(MeasurementUnit).where(MeasurementUnit.custom_identity_key == key)
    )
    if unit is None:
        raise ItemValidationError("The Custom Unit could not be saved. Please retry.")
    if not unit.is_active:
        raise ItemValidationError("An inactive Custom Unit with this name already exists. Select an active unit.")
    if created:
        aliases = [(raw, False), (unit.code, False), (unit.display_label, False)]
        db.session.execute(insert(MeasurementUnitAlias).values([
            {"uom_id": unit.id, "value": value, "lookup_key": identity_key(value), "case_sensitive": sensitive}
            for value, sensitive in aliases
        ]).on_conflict_do_nothing(constraint="uq_item_measurement_unit_alias_value"))
        add_audit_event(
            module="items", action="custom_unit_created", summary=f"Custom Unit {raw} was created in Item Master.",
            entity_type="measurement_unit", entity_id=unit.id, reference=unit.code,
            metadata={"uom_id": unit.id, "name": raw, "kind": "CUSTOM"}, actor_id=actor_id,
        )
    return unit


def selected_unit(value, *, custom_name=None, actor_id=None, current_id=None) -> MeasurementUnit:
    raw = str(value or "").strip()
    if raw == "custom":
        return custom_unit(custom_name, actor_id=actor_id)
    if not re.fullmatch(r"[1-9][0-9]{0,18}", raw) or int(raw) > 9223372036854775807:
        raise ItemValidationError("Select a Unit of Measurement from the dropdown.")
    unit = db.session.get(MeasurementUnit, int(raw))
    if unit is None:
        raise ItemValidationError("The selected Unit of Measurement no longer exists.")
    if not unit.is_active and unit.id != current_id:
        raise ItemValidationError("The selected Unit of Measurement is withdrawn or inactive.")
    return unit
