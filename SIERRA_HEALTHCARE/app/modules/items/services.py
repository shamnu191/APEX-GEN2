from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from apex_runtime.product_supplier import matches_catalog
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from . import attributes
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier

REQUIRED_HEADERS = ["Item Code", "NUPCO Trade Code", "Item Name", "Supplier", "Item Type"]
LEGACY_REQUIRED_HEADERS = ["Item Code", "NUPCO Trade Code", "Item Name", "Item Type", "Supplier Name"]
_FACTORY_HEADER = "Factory Order UOM"
_FACTORY_UOMS = {"PCS": "H87", "CARTON": "XCT", "PACK": "XPK", "BOX": "XBX"}
_IMAGE_UNCHANGED = object()


class ItemValidationError(ValueError):
    pass


def validate_custom_name(value):
    from apex_runtime.stock_units import catalog
    name = ' '.join(value[7:].split())
    if (not name or len(name) > 100 or not any(c.isalnum() for c in name)
            or name.casefold() in catalog()[1] or ('symbol', name) in catalog()[1]):
        raise ItemValidationError('Use a distinct Custom unit name or choose the standard unit.')
    return name


def stock_fields(value,kind,current=None,actor=None,*,reviewed=None):
    # Missing cells and unrelated item edits never recalculate the stock default.
    if current and not str(value or '').strip():
        return {}
    if current and not reviewed:
        from .unit_review import resolve
        code, _ = resolve(value)
        if code == current.stock_uom:
            return {}
        raise ItemValidationError('Review and confirm the Stock UOM correction first.')
    if current and value != reviewed:
        raise ItemValidationError('The reviewed Stock UOM changed. Please review again.')
    from sqlalchemy import text
    from uuid import uuid4
    if str(value or '').startswith('CUSTOM:'):
        _require_factory_editor(actor)
        name = validate_custom_name(value)
        value=db.session.scalar(text("""INSERT INTO stock_custom_units(code,name,identity_key,created_by)
          VALUES(:code,:name,:key,:actor) ON CONFLICT(identity_key) DO UPDATE SET identity_key=excluded.identity_key
          RETURNING code"""),dict(name=name,key=name.casefold(),code='CUS-'+uuid4().hex.upper(),actor=actor))
    from apex_runtime.stock_units import resolve
    try:
        if str(value or '').startswith('CUS-'):
            code=db.session.scalar(text("SELECT code FROM stock_custom_units WHERE code=:v"),dict(v=value))
            if not code:
                raise ValueError('Select a registered custom unit.')
        else:
            code=resolve(value)
    except ValueError as exc:
        raise ItemValidationError(str(exc)) from None
    if current and (not code or code == current.stock_uom):
        raise ItemValidationError('This Stock UOM is already current. Reopen the item.')
    return dict(stock_uom=code or (None if kind.raw_material else 'H87'),stock_confirmed=bool(code))


class ItemDuplicateError(ItemValidationError):
    pass


@dataclass(frozen=True)
class ImportRow:
    excel_row: int
    item_code: str
    nupco_code: str
    item_name: str
    item_type: str
    supplier_name: str
    errors: tuple[str, ...] = ()
    stock_uom: str = ""
    factory_order_uom: str = ""

    item_ref: str = ""
    status: str = "error"
    changes: list = field(default_factory=list)
    notice: str = ""
    review: bool = False
    submitted: dict = field(default_factory=dict)
    snapshot: str = ""
    stock_display: str = ""
    active_display: str = ""
    extra: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.status in ("new", "updated") and not self.errors

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ImportPreview:
    rows: tuple[ImportRow, ...]

    @property
    def total(self) -> int:
        return len(self.rows)

    @property
    def valid_count(self) -> int:
        return sum(1 for row in self.rows if row.valid)

    @property
    def invalid_count(self) -> int:
        return self.count("error")


    def count(self, status):
        return sum(r.status == status for r in self.rows)

    @property
    def requires_reason(self):
        return any(r.valid and r.status == 'updated' and any(
            change['field'] != 'Stock UOM' for change in r.changes) for r in self.rows)

    @property
    def unit_reviews(self):
        return [r for r in self.rows if r.valid and r.review]


def normalize_item_values(*, item_code, nupco_code=None, item_name, current=None, allow_blank=False, **details):
    values = {
        "item_code": str(item_code or "").strip(),
        "nupco_code": str(nupco_code or "").strip(),
        "item_name": str(item_name or "").strip(),
    }
    for key, label in (("item_code", "Item Code"), ("nupco_code", "NUPCO Trade Code"), ("item_name", "Item Name")):
        if not values[key] and not (key=="nupco_code" and allow_blank) and (not current or getattr(current,key)):
            raise ItemValidationError(f"{label} is required.")
    if values["nupco_code"] and not (values["nupco_code"].isascii() and values["nupco_code"].isdigit()):
        raise ItemValidationError("NUPCO Trade Code must contain digits only.")
    if len(values["item_code"]) > 100:
        raise ItemValidationError("Item Code is too long.")
    if len(values["nupco_code"]) > 64:
        raise ItemValidationError("NUPCO Trade Code is too long.")
    if len(values["item_name"]) > 300:
        raise ItemValidationError("Item Name is too long.")
    values["nupco_code"]=values["nupco_code"] or None
    values.update(attributes.normalize(details))
    return values


def _supplier(supplier_id, *, current_id: int | None = None) -> Supplier:
    try:
        pk = int(supplier_id)
    except (TypeError, ValueError):
        raise ItemValidationError("Select a Supplier from Supplier Master.") from None
    row = db.session.get(Supplier, pk)
    if row is None:
        raise ItemValidationError("Selected Supplier no longer exists.")
    if not row.is_active and row.id != current_id:
        raise ItemValidationError("Selected Supplier is inactive. Choose an active Supplier.")
    return row


def _item_type(item_type_id, *, current_id: int | None = None) -> ItemType:
    try:
        pk = int(item_type_id)
    except (TypeError, ValueError):
        raise ItemValidationError("Select an Item Type from Item Type Master.") from None
    row = db.session.get(ItemType, pk)
    if row is None:
        raise ItemValidationError("Selected Item Type no longer exists.")
    if not row.is_active and row.id != current_id:
        raise ItemValidationError("Selected Item Type is inactive. Choose an active Item Type.")
    return row


def _assert_unique(item_code: str, nupco_code: str, *, exclude_item_id: int | None = None) -> None:
    code_stmt = select(Item.id).where(Item.item_code == item_code)
    nupco_stmt = select(Item.id).where(Item.nupco_code == nupco_code)
    if exclude_item_id is not None:
        code_stmt = code_stmt.where(Item.id != exclude_item_id)
        nupco_stmt = nupco_stmt.where(Item.id != exclude_item_id)
    if db.session.execute(code_stmt.limit(1)).scalar_one_or_none() is not None:
        raise ItemDuplicateError("Item Code already exists.")
    if nupco_code and db.session.execute(nupco_stmt.limit(1)).scalar_one_or_none() is not None:
        raise ItemDuplicateError("NUPCO Trade Code already exists.")


def _friendly_integrity_error(exc: IntegrityError) -> ItemDuplicateError:
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    name = getattr(diag, "constraint_name", "") if diag else ""
    if name in ("uq_flavour_code", "uq_flavour_code_folded"):
        return ItemDuplicateError("Item or Flavour Code already exists.")
    if name == "uq_flavour_name_folded":
        return ItemDuplicateError("Flavour Name already exists for this item.")
    if name == "uq_items_item_code": return ItemDuplicateError("Item Code already exists.")
    if name == "uq_items_nupco_code": return ItemDuplicateError("NUPCO Trade Code already exists.")
    if name == "ck_items_nupco_digits": return ItemDuplicateError("NUPCO Trade Code must contain digits only.")
    return ItemDuplicateError("The Item could not be saved because one of its database values conflicts with an existing record.")


def _require_cost_item_editor(actor_id, *labels):
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_label
    if any(is_delivery_cost_label(value) for value in labels):
        from SIERRA_HEALTHCARE.app.core.models import User
        actor = db.session.get(User, actor_id) if actor_id is not None else None
        if not delivery_cost_allowed(actor):
            raise ItemValidationError("The selected Item is not available to your account.")


def _require_factory_editor(actor_id):
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    actor = db.session.get(User, actor_id, populate_existing=True) if actor_id else None
    if not module_permissions(actor, "items").edit:
        raise ItemValidationError("Item Master Edit access is required.")


def _factory_unit(value, supplier, item_name):
    """Validate explicit factory units. Empty import cells use the piece default."""
    code = _cell_text(value).upper()
    if not code:
        return ""
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import is_delivery_cost_label
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    code = _FACTORY_UOMS.get(code, code)
    if code not in _FACTORY_UOMS.values():
        raise ItemValidationError("Factory Order UOM must be PCS (H87), CARTON (XCT), PACK (XPK) or BOX (XBX).")
    if supplier and matches_catalog(supplier.name):
        return code
    if not supplier or not supplier.is_active or not is_sierra_supplier(supplier) or is_delivery_cost_label(item_name):
        raise ItemValidationError("Factory Order UOM requires a product assigned to an active Sierra supplier.")
    return code


def create_item(*, actor_id: int | None, supplier_id, item_type_id=None, product_image_path: str | None = None, commit: bool = True, factory_order_uom=None, stock_uom=None, **raw_values) -> Item:
    values = normalize_item_values(allow_blank=True,**raw_values)
    _require_cost_item_editor(actor_id, values["item_name"])
    try:
        _assert_unique(values["item_code"], values["nupco_code"])
        supplier = _supplier(supplier_id)
        if _cell_text(factory_order_uom):
            _require_factory_editor(actor_id)
            supplier = db.session.get(Supplier, supplier.id, populate_existing=True, with_for_update={"read": True})
            values["factory_order_uom"] = _factory_unit(factory_order_uom, supplier, values["item_name"])
        item_type = _item_type(item_type_id) if str(item_type_id or '').strip() not in ('','0') else attributes.neutral(actor_id)
        values.update(stock_fields(stock_uom,item_type,actor=actor_id))
        attributes.validate(dict(values,supplier_id=supplier.id),item_type)
        item = Item(
            item_ref=next_serial_reference("ITM", pad=6),
            supplier_id=supplier.id,
            item_type_id=item_type.id,
            item_type=item_type.code,
            manufacturer=supplier.name,
            email=None,
            created_by=actor_id,
            updated_by=actor_id,
            product_image_path=product_image_path,
            **values,
        )
        db.session.add(item); db.session.flush()
        add_audit_event(
            module="items", action="item_created", summary=f"Item {item.item_ref} ({item.item_code}) was created.",
            entity_type="item", entity_id=item.id, reference=item.item_ref,
            metadata={**attributes.audit_json(attributes.read(values)),"item_code": item.item_code, "nupco_code": item.nupco_code, "supplier_id": supplier.id, "item_type_id": item_type.id, "item_type": item_type.code, "has_product_image": bool(item.product_image_path), "factory_order_uom": item.factory_order_uom,"stock_uom":item.stock_uom},
            actor_id=actor_id,
        )
        if commit:
            db.session.commit()
        return item
    except IntegrityError as exc:
        if commit:
            db.session.rollback()
        raise _friendly_integrity_error(exc) from None
    except Exception:
        if commit:
            db.session.rollback()
        raise


def update_item(item: Item, *, actor_id: int | None, supplier_id, item_type_id, edit_reason=None, is_active: bool | None = None, product_image_path=_IMAGE_UNCHANGED,
                item_version=None, stock_action=None, review_token=None, flavour_rows=None, **raw_values) -> Item:
    from . import excel_units as units, unit_review
    stock = raw_values.pop("stock_uom",None)
    unit = raw_values.pop("factory_order_uom", None)
    try:
        _require_factory_editor(actor_id)
        db.session.execute(text("SET LOCAL lock_timeout = '8s'"))
        item = db.session.scalar(select(Item).where(Item.id == item.id)
            .with_for_update().execution_options(populate_existing=True))
        if not item:
            raise ItemValidationError('The item no longer exists.')
        if item_version is not None or stock_action or flavour_rows is not None:
            unit_review.check_version(item, item_version)
        for name in ('item_code','nupco_code','item_name'):
            raw_values.setdefault(name,getattr(item,name))
        values = normalize_item_values(current=item,allow_blank=True,**raw_values)
        _require_cost_item_editor(actor_id, item.item_name, values["item_name"])
        desired_active = item.is_active if is_active is None else bool(is_active)
        usage, reviewed = None, None
        if stock_action:
            if stock_action != units.CONFIRM:
                raise ItemValidationError('Only a label correction can be confirmed here.')
            reviewed, usage = unit_review.review(item, actor_id, stock, item_version, token=review_token, commit=True)
            stock = reviewed
        _assert_unique(values["item_code"], values["nupco_code"], exclude_item_id=item.id)
        supplier = _supplier(supplier_id, current_id=item.supplier_id)
        if unit is not None:
            _require_factory_editor(actor_id)
            supplier = db.session.get(Supplier, supplier.id, populate_existing=True, with_for_update={"read": True})
            if not matches_catalog(supplier.name):
                raise ItemValidationError("Only Sierra Life catalog products support Order UOM amendments.")
            if not _cell_text(unit):
                raise ItemValidationError("Choose an Order UOM.")
            values["factory_order_uom"] = _factory_unit(unit, supplier, values["item_name"])
        item_type = _item_type(item_type_id or item.item_type_id, current_id=item.item_type_id)
        values.update(stock_fields(stock,item_type,item,actor_id,reviewed=reviewed))
        attributes.validate({'stock_uom':item.stock_uom,**values,'supplier_id':supplier.id},item_type,item)
        field_changes: dict[str, dict[str, object]] = {}
        for key, value in values.items():
            if getattr(item, key) != value:
                field_changes[key] = {"old": getattr(item, key), "new": value}
        if item.supplier_id != supplier.id:
            field_changes["supplier_id"] = {"old": item.supplier_id, "new": supplier.id}
        if item.item_type_id != item_type.id:
            field_changes["item_type_id"] = {"old": item.item_type_id, "new": item_type.id}
        if product_image_path is not _IMAGE_UNCHANGED and item.product_image_path != product_image_path:
            field_changes["product_image_path"] = {"old": item.product_image_path, "new": product_image_path}
        status_changed = bool(item.is_active) != desired_active
        from . import flavours
        try:
            flavour_changes = flavours.prepare(item, flavour_rows, values['item_code'])
        except ValueError as exc:
            raise ItemValidationError(str(exc)) from None
        if not field_changes and not status_changed and not flavour_changes:
            raise ItemValidationError("No changes to save.")
        only_label = reviewed and not flavour_changes and not status_changed and not (field_changes.keys() - {'stock_uom', 'stock_confirmed'})
        if only_label:
            reason = units.AUTO_REASON
        else:
            try:
                reason = normalize_reason(edit_reason, label="Reason for Edit")
            except ChangeReasonError as exc:
                raise ItemValidationError(str(exc)) from None

        pending = []
        if reviewed or ('item_type_id' in field_changes and not item.stock_confirmed):
            pending = units.record_reviews([units.review_record(item, values.get('stock_uom', item.stock_uom),
                actor_id, usage, reason=reason, preserve=not reviewed)])

        for key, change in field_changes.items():
            if key not in {"supplier_id", "item_type_id", "product_image_path"}:
                setattr(item, key, change["new"])
        item.supplier_id = supplier.id
        item.item_type_id = item_type.id
        # Compatibility projections retained until a deliberate cleanup phase.
        item.manufacturer = supplier.name
        item.item_type = item_type.code
        if product_image_path is not _IMAGE_UNCHANGED:
            item.product_image_path = product_image_path
        item.is_active = desired_active
        item.updated_by = actor_id; item.updated_at = utcnow()
        edited = flavours.apply(item, flavour_changes)
        db.session.flush()
        if edited:
            field_changes['flavours'] = [{'old':old,'new':flavours.serial(child)} for child,old in edited]
        units.verify_reviews(pending)
        audit = dict(changes=field_changes, changed_fields=list(field_changes), edit_reason=reason)
        if reviewed:
            audit.update(stock_reason=units.AUTO_REASON, quantities_unchanged=True, unit_review=True)
        add_audit_event(
            module="items", action="item_edited", summary=f"Item {item.item_ref} was updated.",
            entity_type="item", entity_id=item.id, reference=item.item_ref,
            metadata=attributes.audit_json(audit), actor_id=actor_id,
        )
        if status_changed:
            add_audit_event(
                module="items", action="item_status_changed", summary=f"Item {item.item_ref} status changed.",
                entity_type="item", entity_id=item.id, reference=item.item_ref,
                metadata={"old_status": "Active" if not desired_active else "Inactive", "new_status": "Active" if desired_active else "Inactive", "edit_reason": reason}, actor_id=actor_id,
            )
        db.session.commit(); return item
    except IntegrityError as exc:
        db.session.rollback(); raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback(); raise


def deactivate_item(item: Item, *, actor_id: int | None, edit_reason=None) -> None:
    _require_cost_item_editor(actor_id, item.item_name)
    if not item.is_active: raise ItemValidationError("No changes to save.")
    try:
        try: reason = normalize_reason(edit_reason, label="Reason for Edit")
        except ChangeReasonError as exc: raise ItemValidationError(str(exc)) from None
        item.is_active=False; item.updated_by=actor_id; item.updated_at=utcnow()
        metadata={"old_status":"Active","new_status":"Inactive","edit_reason":reason}
        add_audit_event(module="items",action="item_status_changed",summary=f"Item {item.item_ref} status changed from Active to Inactive.",entity_type="item",entity_id=item.id,reference=item.item_ref,metadata=metadata,actor_id=actor_id)
        add_audit_event(module="items",action="item_deactivated",summary=f"Item {item.item_ref} was deactivated.",entity_type="item",entity_id=item.id,reference=item.item_ref,metadata=metadata,actor_id=actor_id)
        db.session.commit()
    except Exception: db.session.rollback(); raise


def remove_item(item: Item, *, actor_id: int | None, removal_reason) -> Item:
    _require_cost_item_editor(actor_id, item.item_name)
    if not item.is_active: raise ItemValidationError("Item is already inactive.")
    try:
        try: reason=normalize_reason(removal_reason,label="Reason for Removal")
        except ChangeReasonError as exc: raise ItemValidationError(str(exc)) from None
        item.is_active=False; item.updated_by=actor_id; item.updated_at=utcnow()
        add_audit_event(module="items",action="item_removed",summary=f"Item {item.item_ref} was removed from future use.",entity_type="item",entity_id=item.id,reference=item.item_ref,metadata={"removal_reason":reason,"item_code":item.item_code,"old_status":"Active","new_status":"Inactive"},actor_id=actor_id)
        db.session.commit(); return item
    except Exception: db.session.rollback(); raise


def _cell_text(value) -> str:
    if value is None: return ""
    if isinstance(value,float) and value.is_integer(): return str(int(value))
    return str(value).strip()


def validate_import_file(path: Path, *, actor_id=None) -> ImportPreview:
    """Use the same comparison at initial review and under transaction locks."""
    from .excel_import import read_workbook, compare
    return compare(read_workbook(path), actor_id=actor_id)[0]


def import_valid_rows(rows: Iterable[dict], *, actor_id: int | None, edit_reason=None,
                      stock_action=None, preview_token=None) -> list[Item]:
    """Post exactly the identities and changes shown in this user's preview."""
    from .excel_import import apply_review
    return apply_review(list(rows), actor_id, edit_reason, stock_action, preview_token)
