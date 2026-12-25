"""Atomic, permission-scoped Celiac master edits and immutable revisions."""
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import reserve_serial_references
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.po_types.services import celiac_po_type_ids_statement
from .models import CeliacItemConfiguration, CeliacItemDenomination, CeliacDenominationRevision, ITEM_CATEGORIES
from .rules import BOX_TYPES, CANONICAL_UOM, MAX_QUANTITY, box_type, denomination_value


class DenominationConflict(ValueError):
    pass


def require_healthcare():
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        raise PermissionError("Item Celiac Denomination belongs to Sierra Healthcare.")


def authorize(actor_user, capability="edit"):
    require_healthcare()
    actor = db.session.get(User, int(actor_user.id), populate_existing=True)
    if (actor is None or not actor.is_active or actor.access_status != "ACTIVE"
            or not getattr(module_permissions(actor, "celiac_denominations"), capability)):
        raise PermissionError("Item Celiac Denomination permission is required.")
    return actor


def celiac_items_statement(*, actor_user=None, search=""):
    # EXISTS produces one Item even when it occurs in multiple canonical Tender
    # or reconciled legacy-alias lines. Stock/status do not hide master values.
    celiac = select(OperationsOrderLine.id).where(
        OperationsOrderLine.item_id == Item.id,
        OperationsOrderLine.po_type_id.in_(celiac_po_type_ids_statement()))
    stmt = select(Item).where(exists(celiac.correlate(Item)))
    if actor_user is not None:
        stmt = stmt.where(item_cost_visibility_predicate(actor_user))
    if str(search or "").strip():
        pattern = "%" + str(search).strip()[:180] + "%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))
    return stmt.order_by(Item.item_code, Item.id)


def configurations_by_item(item_ids, *, lock=False, include_actor=False):
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    stmt = select(CeliacItemConfiguration).where(CeliacItemConfiguration.item_id.in_(ids))\
        .order_by(CeliacItemConfiguration.item_id).execution_options(populate_existing=True)
    if include_actor:
        stmt = stmt.options(selectinload(CeliacItemConfiguration.updated_by))
    if lock:
        stmt = stmt.with_for_update(read=True)
    return {row.item_id: row for row in db.session.scalars(stmt)}


def denominations_by_item(item_ids, selected_box, *, lock=False):
    box_type(selected_box)
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    stmt = select(CeliacItemDenomination).where(
        CeliacItemDenomination.item_id.in_(ids), CeliacItemDenomination.box_type == selected_box
    ).order_by(CeliacItemDenomination.item_id).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update(read=True)
    return {row.item_id: row for row in db.session.scalars(stmt)}


def combined_denominations_by_item(item_ids, *, lock=False):
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    stmt = select(CeliacItemDenomination).where(CeliacItemDenomination.item_id.in_(ids))\
        .order_by(CeliacItemDenomination.item_id, CeliacItemDenomination.box_type).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update()
    values = {}
    for row in db.session.scalars(stmt):
        values.setdefault(row.item_id, {})[row.box_type] = row
    return values


def _version(value):
    if isinstance(value, bool) or not str(value).isdigit() or not 0 <= int(value) <= 2147483647:
        raise ValueError("Reload the denomination page before saving.")
    return int(value)


def _combined_value(value):
    # Zero itself is the explicit choice that the item is absent from this box;
    # blank preserves the existing unconfigured state instead of inventing zero.
    parsed = denomination_value(value, is_required=False) if str(value).strip() in {"0", "0.0", "0.00"} else None
    if parsed is not None:
        return parsed, False
    try:
        parsed = denomination_value(value, is_required=True)
    except ValueError:
        # Other exact representations of zero still follow canonical Decimal
        # validation, including its UOM and range checks.
        parsed = denomination_value(value, is_required=False)
    return parsed, parsed != 0


def _snapshot(item_id, configuration, values):
    boxes = {}
    for key in BOX_TYPES:
        row = values.get(key)
        boxes[key] = {"denomination_id": str(row.id) if row else None,
                      "denomination_ref": row.denomination_ref if row else None,
                      "denomination": str(row.denomination) if row and row.denomination is not None else None,
                      "is_required": row.is_required if row else True,
                      "version": row.version if row else 0, "unit_of_measure": CANONICAL_UOM}
    return {"item_id": str(item_id), "configuration_id": str(configuration.id) if configuration else None,
            "configuration_ref": configuration.configuration_ref if configuration else None,
            "category": configuration.category if configuration else None,
            "version": configuration.version if configuration else 0, "boxes": boxes}


def serialize_combined_item(item_id, configuration, values):
    data = _snapshot(item_id, configuration, values)
    data.update(expected_version=configuration.version if configuration else 0,
        expected_small_version=values["SMALL_BOX"].version if values.get("SMALL_BOX") else 0,
        expected_big_version=values["BIG_BOX"].version if values.get("BIG_BOX") else 0,
        updated_at=configuration.updated_at.isoformat() if configuration else None)
    return data


def save_combined_denominations(*, rows, actor_user):
    """Validate the whole displayed batch, then save both boxes in one transaction.

    The caller commits. All Item locks precede category and box locks; request
    snapshot creation uses the same Item order, preventing torn master reads.
    """
    actor = authorize(actor_user)
    if not isinstance(rows, list) or not rows or len(rows) > 500:
        raise ValueError("Save between 1 and 500 displayed item rows at a time.")
    wanted = {}
    for source in rows:
        if not isinstance(source, dict):
            raise ValueError("Invalid denomination row.")
        if not {"item_id", "category", "small_box", "big_box", "expected_version",
                "expected_small_version", "expected_big_version"}.issubset(source):
            raise ValueError("Submit both box values and their saved versions for each displayed item.")
        raw_id = source.get("item_id")
        if isinstance(raw_id, bool) or not str(raw_id).isdigit() or not 0 < int(raw_id) <= MAX_QUANTITY:
            raise ValueError("Every denomination row requires its canonical Item identity.")
        item_id = int(raw_id)
        if item_id in wanted:
            raise ValueError("Each Item must appear only once in the denomination table.")
        category = source.get("category")
        if category == "":
            category = None
        if category is not None and (not isinstance(category, str) or category not in ITEM_CATEGORIES):
            raise ValueError("Select Bread or Meals for Item Category.")
        small, small_required = _combined_value(source.get("small_box"))
        big, big_required = _combined_value(source.get("big_box"))
        wanted[item_id] = {"category": category, "version": _version(source.get("expected_version")),
            "boxes": {"SMALL_BOX": (small, small_required, _version(source.get("expected_small_version"))),
                      "BIG_BOX": (big, big_required, _version(source.get("expected_big_version")))}}
    items = list(db.session.scalars(celiac_items_statement(actor_user=actor).where(
        Item.id.in_(sorted(wanted))).order_by(None).order_by(Item.id).with_for_update(of=Item)
        .execution_options(populate_existing=True)))
    if {item.id for item in items} != set(wanted):
        raise ValueError("Every row must be an authorized Item appearing in a Celiac Tender Sales PO.")
    configs = {row.item_id: row for row in db.session.scalars(select(CeliacItemConfiguration).where(
        CeliacItemConfiguration.item_id.in_(sorted(wanted))).order_by(CeliacItemConfiguration.item_id)
        .with_for_update().execution_options(populate_existing=True))}
    current = combined_denominations_by_item(wanted, lock=True)
    changed = []
    # No mutation occurs before every row/version is valid.
    for item in items:
        config = configs.get(item.id)
        values = current.get(item.id, {})
        target = wanted[item.id]
        versions_match = target["version"] == (config.version if config else 0)
        for key in BOX_TYPES:
            versions_match = versions_match and target["boxes"][key][2] == (values[key].version if key in values else 0)
        if not versions_match:
            raise DenominationConflict(f"{item.item_code}: another user changed this denomination. Reload before saving; no changes were applied.")
        different = target["category"] != (config.category if config else None)
        for key in BOX_TYPES:
            row = values.get(key)
            different = different or target["boxes"][key][:2] != (row.denomination if row else None, row.is_required if row else True)
        if different:
            if (config and config.version >= 2147483647) or any(row.version >= 2147483647 for row in values.values()):
                raise ValueError("This denomination revision reached its supported limit. Contact the administrator.")
            changed.append(item)
    config_refs = iter(reserve_serial_references("CDN", sum(item.id not in configs for item in changed)))
    new_line_count = sum(1 for item in changed for key in BOX_TYPES
        if key not in current.get(item.id, {}) and wanted[item.id]["boxes"][key][0] is not None)
    line_refs = iter(reserve_serial_references("CDL", new_line_count))
    revision_refs = iter(reserve_serial_references("CDR", len(changed)))
    for item in changed:
        config = configs.get(item.id)
        values = current.setdefault(item.id, {})
        target = wanted[item.id]
        previous = _snapshot(item.id, config, values)
        if config is None:
            config = CeliacItemConfiguration(item_id=item.id, configuration_ref=next(config_refs),
                created_by_user_id=actor.id, version=1)
            db.session.add(config)
            configs[item.id] = config
        else:
            config.version += 1
        config.category = target["category"]
        config.updated_by_user_id, config.updated_at = actor.id, utcnow()
        for key in BOX_TYPES:
            row = values.get(key)
            value, required, _expected = target["boxes"][key]
            if (row.denomination if row else None, row.is_required if row else True) == (value, required):
                continue
            if row is None:
                row = CeliacItemDenomination(item_id=item.id, box_type=key, denomination_ref=next(line_refs),
                    created_by_user_id=actor.id, version=1)
                db.session.add(row)
                values[key] = row
            else:
                row.version += 1
            row.denomination, row.is_required, row.unit_of_measure = value, required, CANONICAL_UOM
            row.updated_by_user_id, row.updated_at = actor.id, config.updated_at
        db.session.flush()
        current_values = _snapshot(item.id, config, values)
        revision = CeliacDenominationRevision(configuration_id=config.id, revision_ref=next(revision_refs),
            version=config.version, previous_values=previous, current_values=current_values, actor_id=actor.id)
        db.session.add(revision)
        db.session.flush()
        add_audit_event(module="celiac_denominations", action="celiac_denomination_updated",
            summary=f"{item.item_code}: category and box denominations updated.",
            entity_type="celiac_denomination_revision", entity_id=revision.id, reference=revision.revision_ref,
            actor_id=actor.id, metadata={"item_id": str(item.id), "configuration_id": str(config.id),
                "configuration_ref": config.configuration_ref, "revision_id": str(revision.id),
                "revision_ref": revision.revision_ref, "previous": previous, "current": current_values})
    db.session.flush()
    return {"changed": len(changed), "rows": [serialize_combined_item(item.id, configs.get(item.id), current.get(item.id, {})) for item in items]}


def save_denominations(*, selected_box, rows, actor_user):
    """Old clients must refresh to review both independently versioned columns."""
    authorize(actor_user)
    box_type(selected_box)
    raise DenominationConflict("The denomination table now contains both box sizes. Reload Item Celiac Denomination before saving.")
