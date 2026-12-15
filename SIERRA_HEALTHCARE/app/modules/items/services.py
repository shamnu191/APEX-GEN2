from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from apex_runtime.product_supplier import matches_catalog
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier

REQUIRED_HEADERS = ["Item Code", "NUPCO Code", "Item Name", "Supplier", "Item Type"]
LEGACY_REQUIRED_HEADERS = ["Item Code", "NUPCO Code", "Item Name", "Item Type", "Supplier Name"]
_FACTORY_HEADER = "Factory Order UOM"
_FACTORY_UOMS = {"PCS": "H87", "CARTON": "XCT", "PACK": "XPK", "BOX": "XBX"}
_IMAGE_UNCHANGED = object()


class ItemValidationError(ValueError):
    pass


def stock_fields(value,kind,current=None,actor=None):
    from sqlalchemy import text
    from uuid import uuid4
    if str(value or '').startswith('CUSTOM:'):
        _require_factory_editor(actor)
        name=' '.join(value[7:].split())
        from apex_runtime.stock_units import catalog
        if not name or len(name)>100 or not any(c.isalnum() for c in name) or name.casefold() in catalog()[1]:
            raise ItemValidationError('Use a distinct Custom unit name or choose the standard unit.')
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
    if current and current.stock_uom and code and code!=current.stock_uom and not kind.raw_material:
        if db.session.scalar(text("SELECT EXISTS(SELECT FROM inventory_receipts WHERE item_id=:id)"),dict(id=current.id)):
            raise ItemValidationError('This item already has inventory history. Review the conversion before changing units.')
    if current and current.stock_confirmed:
        if code and code!=current.stock_uom:
            raise ItemValidationError('Changing a confirmed stock unit requires a reviewed inventory conversion.')
        return {}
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

    @property
    def valid(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "excel_row": self.excel_row,
            "item_code": self.item_code,
            "nupco_code": self.nupco_code,
            "item_name": self.item_name,
            "item_type": self.item_type,
            "supplier_name": self.supplier_name,
            "stock_uom": self.stock_uom,
            **({"factory_order_uom": self.factory_order_uom} if self.factory_order_uom else {}),
            "errors": list(self.errors),
        }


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
        return self.total - self.valid_count


def normalize_item_values(*, item_code, nupco_code, item_name) -> dict[str, str]:
    values = {
        "item_code": str(item_code or "").strip(),
        "nupco_code": str(nupco_code or "").strip(),
        "item_name": str(item_name or "").strip(),
    }
    for key, label in (("item_code", "Item Code"), ("nupco_code", "NUPCO Code"), ("item_name", "Item Name")):
        if not values[key]:
            raise ItemValidationError(f"{label} is required.")
    if not values["nupco_code"].isdigit():
        raise ItemValidationError("NUPCO Code must contain digits only.")
    if len(values["item_code"]) > 100:
        raise ItemValidationError("Item Code is too long.")
    if len(values["nupco_code"]) > 64:
        raise ItemValidationError("NUPCO Code is too long.")
    if len(values["item_name"]) > 300:
        raise ItemValidationError("Item Name is too long.")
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
    if db.session.execute(nupco_stmt.limit(1)).scalar_one_or_none() is not None:
        raise ItemDuplicateError("NUPCO Code already exists.")


def _friendly_integrity_error(exc: IntegrityError) -> ItemDuplicateError:
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    name = getattr(diag, "constraint_name", "") if diag else ""
    if name == "uq_items_item_code": return ItemDuplicateError("Item Code already exists.")
    if name == "uq_items_nupco_code": return ItemDuplicateError("NUPCO Code already exists.")
    if name == "ck_items_nupco_digits": return ItemDuplicateError("NUPCO Code must contain digits only.")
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
        raise ItemValidationError("Item Master Edit access is required to specify a factory order unit.")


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


def create_item(*, actor_id: int | None, supplier_id, item_type_id, product_image_path: str | None = None, commit: bool = True, factory_order_uom=None, stock_uom=None, **raw_values) -> Item:
    values = normalize_item_values(**raw_values)
    _require_cost_item_editor(actor_id, values["item_name"])
    try:
        _assert_unique(values["item_code"], values["nupco_code"])
        supplier = _supplier(supplier_id)
        if _cell_text(factory_order_uom):
            _require_factory_editor(actor_id)
            supplier = db.session.get(Supplier, supplier.id, populate_existing=True, with_for_update={"read": True})
            values["factory_order_uom"] = _factory_unit(factory_order_uom, supplier, values["item_name"])
        item_type = _item_type(item_type_id)
        values.update(stock_fields(stock_uom,item_type,actor=actor_id))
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
            metadata={"item_code": item.item_code, "nupco_code": item.nupco_code, "supplier_id": supplier.id, "item_type_id": item_type.id, "item_type": item_type.code, "has_product_image": bool(item.product_image_path), "factory_order_uom": item.factory_order_uom,"stock_uom":item.stock_uom},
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


def update_item(item: Item, *, actor_id: int | None, supplier_id, item_type_id, edit_reason=None, is_active: bool | None = None, product_image_path=_IMAGE_UNCHANGED, **raw_values) -> Item:
    stock = raw_values.pop("stock_uom",None)
    unit = raw_values.pop("factory_order_uom", None)
    values = normalize_item_values(**raw_values)
    _require_cost_item_editor(actor_id, item.item_name, values["item_name"])
    desired_active = item.is_active if is_active is None else bool(is_active)
    try:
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
        item_type = _item_type(item_type_id, current_id=item.item_type_id)
        values.update(stock_fields(stock,item_type,item,actor_id))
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
        if not field_changes and not status_changed:
            raise ItemValidationError("No changes to save.")
        try:
            reason = normalize_reason(edit_reason, label="Reason for Edit")
        except ChangeReasonError as exc:
            raise ItemValidationError(str(exc)) from None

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
        add_audit_event(
            module="items", action="item_edited", summary=f"Item {item.item_ref} was updated.",
            entity_type="item", entity_id=item.id, reference=item.item_ref,
            metadata={"changes": field_changes, "changed_fields": list(field_changes), "edit_reason": reason}, actor_id=actor_id,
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


def validate_import_file(path: Path) -> ImportPreview:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        first = next(it, None)
        headers = [_cell_text(v) for v in (first or [])]
        new_format = headers[:len(REQUIRED_HEADERS)] == REQUIRED_HEADERS
        legacy_format = headers[:len(LEGACY_REQUIRED_HEADERS)] == LEGACY_REQUIRED_HEADERS
        if not new_format and not legacy_format:
            raise ItemValidationError(
                "Excel headers must be exactly: " + ", ".join(REQUIRED_HEADERS)
            )

        has_unit = _FACTORY_HEADER in headers
        if len(set(headers[5:]) - {"", "Stock UOM", _FACTORY_HEADER}) or any(headers.count(k)>1 for k in ("Stock UOM",_FACTORY_HEADER)):
            raise ItemValidationError("Use optional Stock UOM and Factory Order UOM columns once each.")
        raw_rows = []
        for excel_row, row in enumerate(it, start=2):
            values = list(row[:5]) + [None] * max(0, 5 - len(row))
            if all(_cell_text(v) == "" for v in values[:5]):
                continue
            if new_format:
                supplier_value = _cell_text(values[3])
                item_type_value = _cell_text(values[4])
            else:
                item_type_value = _cell_text(values[3])
                supplier_value = _cell_text(values[4])
            raw_rows.append({
                "excel_row": excel_row,
                "item_code": _cell_text(values[0]),
                "nupco_code": _cell_text(values[1]),
                "item_name": _cell_text(values[2]),
                "item_type_input": item_type_value,
                "supplier_name": supplier_value,
                "stock_uom": _cell_text(row[headers.index("Stock UOM")]) if "Stock UOM" in headers and len(row)>headers.index("Stock UOM") else "",
                "factory_order_uom": _cell_text(row[headers.index(_FACTORY_HEADER)]) if has_unit and len(row)>headers.index(_FACTORY_HEADER) else "",
            })
    finally:
        wb.close()

    code_counts = Counter(r["item_code"] for r in raw_rows if r["item_code"])
    nupco_counts = Counter(r["nupco_code"] for r in raw_rows if r["nupco_code"])
    existing_codes = set(db.session.execute(select(Item.item_code).where(Item.item_code.in_(list(code_counts)))).scalars()) if code_counts else set()
    existing_nupcos = set(db.session.execute(select(Item.nupco_code).where(Item.nupco_code.in_(list(nupco_counts)))).scalars()) if nupco_counts else set()

    type_rows = list(db.session.execute(select(ItemType).where(ItemType.is_active.is_(True))).scalars())
    type_by_code = {row.code.casefold(): row for row in type_rows}
    type_by_display = {f"{row.code} — {row.name}".casefold(): row for row in type_rows}
    # Also accept a plain hyphen from manually edited workbooks while the generated template uses an em dash.
    type_by_display.update({f"{row.code} - {row.name}".casefold(): row for row in type_rows})

    supplier_keys = {" ".join(row["supplier_name"].split()).casefold() for row in raw_rows if row["supplier_name"]}
    supplier_rows = list(db.session.scalars(select(Supplier).where(Supplier.is_active.is_(True), Supplier.identity_key.in_(supplier_keys)))) if supplier_keys else []
    supplier_map = {s.identity_key: s for s in supplier_rows}

    preview = []
    for raw in raw_rows:
        errors = []
        item_type_input = raw["item_type_input"].strip()
        item_type = type_by_code.get(item_type_input.casefold()) or type_by_display.get(item_type_input.casefold())
        canonical_type = item_type.code if item_type is not None else item_type_input.upper()
        supplier_key = " ".join(raw["supplier_name"].split()).casefold()

        for key, label in (("item_code", "Item Code"), ("nupco_code", "NUPCO Code"), ("item_name", "Item Name"), ("supplier_name", "Supplier")):
            if not raw[key]:
                errors.append(f"{label} is required.")
        if not item_type_input:
            errors.append("Item Type is required.")
        if raw["nupco_code"] and not raw["nupco_code"].isdigit():
            errors.append("NUPCO Code must contain digits only.")
        if item_type_input and item_type is None:
            errors.append(f"Item Type {item_type_input} is not an active Item Type Master value.")
        if raw["supplier_name"] and supplier_key not in supplier_map:
            errors.append(f"Supplier {raw['supplier_name']} is not an active Supplier Master record.")
        unit = stock = ""
        try:
            if raw['stock_uom'].startswith('CUSTOM:'):
                raise ItemValidationError('Register a custom unit in Item Master first.')
            if item_type and raw['stock_uom']:
                stock=stock_fields(raw['stock_uom'],item_type)['stock_uom']
            unit = _factory_unit(raw["factory_order_uom"], supplier_map.get(supplier_key), raw["item_name"])
        except ItemValidationError as exc:
            errors.append(str(exc))
        if raw["item_code"] and code_counts[raw["item_code"]] > 1:
            errors.append(f"Item Code {raw['item_code']} is duplicated in this file.")
        if raw["nupco_code"] and nupco_counts[raw["nupco_code"]] > 1:
            errors.append(f"NUPCO Code {raw['nupco_code']} is duplicated in this file.")
        if raw["item_code"] in existing_codes:
            errors.append(f"Item Code {raw['item_code']} already exists.")
        if raw["nupco_code"] in existing_nupcos:
            errors.append(f"NUPCO Code {raw['nupco_code']} already exists.")

        preview.append(ImportRow(
            excel_row=raw["excel_row"], item_code=raw["item_code"], nupco_code=raw["nupco_code"],
            item_name=raw["item_name"], item_type=canonical_type, supplier_name=raw["supplier_name"],
            errors=tuple(dict.fromkeys(errors)), stock_uom=stock, factory_order_uom=unit,
        ))
    return ImportPreview(tuple(preview))


def import_valid_rows(rows: Iterable[dict], *, actor_id: int | None) -> list[Item]:
    rows=list(rows)
    if not rows: raise ItemValidationError("There are no valid rows to import.")
    normalized=[]
    for row in rows:
        core=normalize_item_values(item_code=row.get("item_code"),nupco_code=row.get("nupco_code"),item_name=row.get("item_name"))
        normalized.append({**core,"item_type":str(row.get("item_type") or "").strip().upper(),"supplier_name":str(row.get("supplier_name") or "").strip(),
                           "stock_uom": _cell_text(row.get("stock_uom")),
                           "factory_order_uom": _cell_text(row.get("factory_order_uom"))})
    _require_cost_item_editor(actor_id, *(row["item_name"] for row in normalized))
    codes=[r["item_code"] for r in normalized]; nupcos=[r["nupco_code"] for r in normalized]
    if len(codes)!=len(set(codes)): raise ItemValidationError("The confirmed import contains duplicate Item Codes.")
    if len(nupcos)!=len(set(nupcos)): raise ItemValidationError("The confirmed import contains duplicate NUPCO Codes.")
    if db.session.execute(select(Item.item_code).where(Item.item_code.in_(codes)).limit(1)).scalar_one_or_none(): raise ItemDuplicateError("One confirmed Item Code already exists.")
    if db.session.execute(select(Item.nupco_code).where(Item.nupco_code.in_(nupcos)).limit(1)).scalar_one_or_none(): raise ItemDuplicateError("One confirmed NUPCO Code already exists.")
    type_codes = {row["item_type"] for row in normalized}
    supplier_keys = {" ".join(row["supplier_name"].split()).casefold() for row in normalized}
    type_map={r.code:r for r in db.session.scalars(select(ItemType).where(ItemType.is_active.is_(True), ItemType.code.in_(type_codes)))}
    suppliers = select(Supplier).where(Supplier.is_active.is_(True), Supplier.identity_key.in_(supplier_keys))
    if any(row["factory_order_uom"] for row in normalized):
        _require_factory_editor(actor_id)
        suppliers = suppliers.order_by(Supplier.id).with_for_update(read=True).execution_options(populate_existing=True)
    supplier_map={s.identity_key:s for s in db.session.scalars(suppliers)}
    created=[]
    try:
        refs=reserve_serial_references("ITM",len(normalized),pad=6)
        pending = []
        def flush_batch():
            # SQLAlchemy batches INSERT ... RETURNING while retaining each BIGINT
            # identity, its canonical relationships and its individual audit row.
            db.session.add_all(pending)
            db.session.flush()
            for item in pending:
                add_audit_event(module="items",action="item_imported",summary=f"Item {item.item_ref} ({item.item_code}) was imported from Excel.",entity_type="item",entity_id=item.id,reference=item.item_ref,metadata={"item_code":item.item_code,"nupco_code":item.nupco_code,"item_type_id":item.item_type_id,"supplier_id":item.supplier_id,"factory_order_uom":item.factory_order_uom},actor_id=actor_id)
            created.extend(pending)
            pending.clear()
        for values,ref in zip(normalized,refs,strict=True):
            item_type=type_map.get(values["item_type"]); supplier=supplier_map.get(" ".join(values["supplier_name"].split()).casefold())
            if item_type is None: raise ItemValidationError(f"Item Type {values['item_type']} is no longer active.")
            if supplier is None: raise ItemValidationError(f"Supplier {values['supplier_name']} is no longer active.")
            unit = _factory_unit(values["factory_order_uom"], supplier, values["item_name"])
            pending.append(Item(**stock_fields(values["stock_uom"],item_type),item_ref=ref,item_code=values["item_code"],nupco_code=values["nupco_code"],item_name=values["item_name"],item_type=item_type.code,item_type_id=item_type.id,manufacturer=supplier.name,email=None,supplier_id=supplier.id,created_by=actor_id,updated_by=actor_id,factory_order_uom=unit or "H87"))
            if len(pending) >= 250:
                flush_batch()
        if pending:
            flush_batch()
        add_audit_event(module="items",action="item_import_batch",summary=f"Excel Item import completed with {len(created)} valid row(s).",entity_type="item_import",metadata={"imported_count":len(created)},actor_id=actor_id)
        db.session.commit();return created
    except IntegrityError as exc:
        db.session.rollback();raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback();raise
