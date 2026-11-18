"""Atomic, permission-scoped master edits with version checks and audit history."""
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from .models import CeliacItemDenomination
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
    # EXISTS gives one row per canonical Item across every Celiac Sales PO.
    # Stock, invoice, balance and active-line filters must not hide master items.
    celiac = select(OperationsOrderLine.id).join(POType, POType.id == OperationsOrderLine.po_type_id).where(
        OperationsOrderLine.item_id == Item.id, func.lower(func.btrim(POType.name)) == "celiac")
    stmt = select(Item).where(exists(celiac.correlate(Item)))
    if actor_user is not None:
        stmt = stmt.where(item_cost_visibility_predicate(actor_user))
    if str(search or "").strip():
        pattern = "%" + str(search).strip()[:180] + "%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern), Item.item_name.ilike(pattern)))
    return stmt.order_by(Item.item_code, Item.id)


def denominations_by_item(item_ids, selected_box, *, lock=False):
    box_type(selected_box)
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    stmt = select(CeliacItemDenomination).where(
        CeliacItemDenomination.item_id.in_(ids), CeliacItemDenomination.box_type == selected_box
    ).options(selectinload(CeliacItemDenomination.updated_by)).order_by(CeliacItemDenomination.item_id).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update(read=True)
    return {row.item_id: row for row in db.session.scalars(stmt)}


def save_denominations(*, selected_box, rows, actor_user):
    """Validate all displayed changes and flush atomically; caller commits.

    Lock Items in ascending canonical order so simultaneous creation of a
    previously missing Item/Box value cannot overwrite another actor's result.
    """
    actor = authorize(actor_user)
    box_type(selected_box)
    if not isinstance(rows, list) or not rows or len(rows) > 500:
        raise ValueError("Save between 1 and 500 displayed item rows at a time.")
    wanted = {}
    for source in rows:
        if not isinstance(source, dict):
            raise ValueError("Invalid denomination row.")
        try:
            if not str(source["item_id"]).isdigit() or not str(source["expected_version"]).isdigit():
                raise ValueError
            item_id = int(source["item_id"])
            version = int(source["expected_version"])
        except (KeyError, ValueError, TypeError):
            raise ValueError("Reload the denomination page before saving.") from None
        if not 0 < item_id <= MAX_QUANTITY or version < 0 or item_id in wanted:
            raise ValueError("Each denomination row must have a unique canonical Item identity.")
        required = source.get("is_required", True)
        value = denomination_value(source.get("denomination"), is_required=required,
                                   unit_of_measure=source.get("unit_of_measure", CANONICAL_UOM))
        wanted[item_id] = {"version": version, "value": value, "required": required}
    items = list(db.session.scalars(celiac_items_statement(actor_user=actor).where(
        Item.id.in_(sorted(wanted))).order_by(None).order_by(Item.id).with_for_update(of=Item)
        .execution_options(populate_existing=True)))
    if {item.id for item in items} != set(wanted):
        raise ValueError("Every row must be an authorized canonical Item appearing in a Celiac Sales PO.")
    current = denominations_by_item(wanted, selected_box)
    # Validate the entire batch before producing any row or audit mutation.
    for item in items:
        target = current.get(item.id)
        if wanted[item.id]["version"] != (target.version if target else 0):
            raise DenominationConflict(f"{item.item_code}: another user changed this denomination. Reload before saving; no changes were applied.")
    changed = 0
    for item in items:
        target = current.get(item.id)
        wanted_row = wanted[item.id]
        previous = {"denomination": str(target.denomination) if target and target.denomination is not None else None,
                    "is_required": target.is_required if target else True, "version": target.version if target else 0}
        if (target.denomination if target else None, target.is_required if target else True) == (wanted_row["value"], wanted_row["required"]):
            continue
        if target is None:
            target = CeliacItemDenomination(item_id=item.id, box_type=selected_box,
                created_by_user_id=actor.id, version=1)
            db.session.add(target)
        else:
            target.version += 1
        target.denomination = wanted_row["value"]
        target.is_required = wanted_row["required"]
        target.unit_of_measure = CANONICAL_UOM
        target.updated_by_user_id = actor.id
        target.updated_at = utcnow()
        db.session.flush()
        add_audit_event(module="celiac_denominations", action="celiac_denomination_updated",
            summary=f"{item.item_code}: {BOX_TYPES[selected_box]} denomination updated.",
            entity_type="celiac_item_denomination", entity_id=target.id, reference=item.item_code,
            actor_id=actor.id, metadata={"item_id": str(item.id), "box_type": selected_box,
                "unit_of_measure": CANONICAL_UOM, "previous": previous,
                "current": {"denomination": str(target.denomination) if target.denomination is not None else None,
                    "is_required": target.is_required, "version": target.version}})
        changed += 1
    db.session.flush()
    return changed
