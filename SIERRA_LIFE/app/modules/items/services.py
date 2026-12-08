from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from openpyxl import load_workbook
from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_LIFE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.item_types.models import ItemType
from SIERRA_LIFE.app.modules.items.errors import ItemDuplicateError, ItemValidationError
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.items.units import clean_name, identity_key, match_values, resolve_text, selected_unit
from SIERRA_LIFE.app.modules.suppliers.models import Supplier

REQUIRED_HEADERS = ["Item Code", "Item Name", "Unit of Measurement", "Supplier Name"]
LEGACY_REQUIRED_HEADERS = ["Item Code", "NUPCO Code", "Item Name", "Item Type", "Supplier Name"]
_IMAGE_UNCHANGED = object()
_UNCHANGED = object()


@dataclass(frozen=True)
class ImportRow:
    excel_row: int
    item_code: str
    item_name: str
    supplier_name: str
    uom: str = ""
    nupco_code: str = ""
    item_type: str = ""
    errors: tuple[str, ...] = ()
    operation: str = "Create"
    present_fields: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {"excel_row": self.excel_row, "item_code": self.item_code,
                "item_name": self.item_name, "supplier_name": self.supplier_name,
                "uom": self.uom, "nupco_code": self.nupco_code, "item_type": self.item_type,
                "operation": self.operation, "present_fields": list(self.present_fields),
                "errors": list(self.errors)}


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


def normalize_item_values(*, item_code, item_name, nupco_code=None) -> dict:
    values = {"item_code": str(item_code or "").strip(),
              "item_name": str(item_name or "").strip(),
              "nupco_code": str(nupco_code).strip() if nupco_code is not None else None}
    values["nupco_code"] = values["nupco_code"] or None
    for key, label, maximum in (("item_code", "Item Code", 100), ("item_name", "Item Name", 300)):
        if not values[key]:
            raise ItemValidationError(f"{label} is required.")
        if len(values[key]) > maximum:
            raise ItemValidationError(f"{label} is too long.")
    if values["nupco_code"] is not None:
        if not values["nupco_code"].isdigit():
            raise ItemValidationError("NUPCO Code must contain digits only.")
        if len(values["nupco_code"]) > 64:
            raise ItemValidationError("NUPCO Code is too long.")
    return values


def _supplier(supplier_id, *, current_id: int | None = None) -> Supplier:
    raw = str(supplier_id or "").strip()
    if not raw.isascii() or not raw.isdigit():
        raise ItemValidationError("Select a Supplier from Supplier Master.")
    try:
        pk = int(raw)
    except (TypeError, ValueError):
        raise ItemValidationError("Select a Supplier from Supplier Master.") from None
    if pk < 1 or pk > 9223372036854775807:
        raise ItemValidationError("Select a Supplier from Supplier Master.")
    row = db.session.get(Supplier, pk)
    if row is None:
        raise ItemValidationError("Selected Supplier no longer exists.")
    if not row.is_active and row.id != current_id:
        raise ItemValidationError("Selected Supplier is inactive. Choose an active Supplier.")
    return row


def _item_type(item_type_id, *, current_id: int | None = None) -> ItemType | None:
    # Legacy classifications are retained. New four-field Life items need no
    # invented Healthcare NUPCO code or Item Type.
    if item_type_id in (None, ""):
        if current_id is not None:
            raise ItemValidationError("An existing legacy Item Type cannot be cleared by a partial Item edit.")
        return None
    try:
        pk = int(item_type_id)
    except (TypeError, ValueError):
        raise ItemValidationError("Select an Item Type from Item Type Master.") from None
    row = db.session.get(ItemType, pk)
    if row is None or (not row.is_active and row.id != current_id):
        raise ItemValidationError("Selected Item Type is missing or inactive.")
    return row


def _assert_unique(item_code, nupco_code=None, *, exclude_item_id=None):
    checks = [Item.item_code == item_code]
    if nupco_code:
        checks.append(Item.nupco_code == nupco_code)
    stmt = select(Item.item_code, Item.nupco_code).where(or_(*checks))
    if exclude_item_id is not None:
        stmt = stmt.where(Item.id != exclude_item_id)
    duplicate = db.session.execute(stmt.limit(1)).first()
    if duplicate:
        raise ItemDuplicateError("Item Code already exists." if duplicate.item_code == item_code else "NUPCO Code already exists.")


def _friendly_integrity_error(exc):
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    name = getattr(diag, "constraint_name", "") if diag else ""
    if name == "uq_items_item_code": return ItemDuplicateError("Item Code already exists.")
    if name == "uq_items_nupco_code": return ItemDuplicateError("NUPCO Code already exists.")
    if name == "ck_items_nupco_digits": return ItemValidationError("NUPCO Code must contain digits only.")
    return ItemDuplicateError("The Item could not be saved because a value conflicts with an existing record. Refresh the item and try again.")


def _require_cost_item_editor(actor_id, *labels):
    from SIERRA_LIFE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_label
    if any(is_delivery_cost_label(value) for value in labels):
        from SIERRA_LIFE.app.core.models import User
        actor = db.session.get(User, actor_id) if actor_id is not None else None
        if not delivery_cost_allowed(actor):
            raise ItemValidationError("The selected Item is not available to your account.")


def _has_quantity_history(item_id):
    # One bounded EXISTS statement over permanent transaction relationships.
    # Reference/configuration tables do not freeze an unused item's unit.
    names = {"purchase_order_lines", "purchase_order_dispatch_lines", "inbound_receipt_lines",
             "inventory_receipts", "stock_activities", "operations_order_lines", "invoice_lines",
             "transfer_out_lines", "warehouse_stock_holding_lines", "shipment_lines",
             "delivery_request_lines", "production_material_lines", "bom_lines"}
    checks = []
    for name in sorted(names):
        table = db.metadata.tables.get(name)
        if table is None:
            continue
        for column in table.c:
            if any(fk.target_fullname == "items.id" for fk in column.foreign_keys):
                checks.append(exists(select(1).select_from(table).where(column == item_id)))
    return bool(db.session.scalar(select(or_(*checks)))) if checks else False


def _validate_unit_change(item, unit):
    if item.uom_id is not None and unit.id != item.uom_id and _has_quantity_history(item.id):
        raise ItemValidationError(
            "This Item already has inventory or transaction history. Its Unit of Measurement cannot be changed through Item Master because that would reinterpret existing quantities. Use the authorized inventory/transaction correction process first."
        )


def create_item(*, actor_id, supplier_id, uom_id=None, custom_unit_name=None,
                item_type_id=None, product_image_path=None, **raw_values):
    values = normalize_item_values(**raw_values)
    _require_cost_item_editor(actor_id, values["item_name"])
    try:
        _assert_unique(values["item_code"], values["nupco_code"])
        supplier = _supplier(supplier_id)
        item_type = _item_type(item_type_id)
        unit = selected_unit(uom_id, custom_name=custom_unit_name, actor_id=actor_id)
        item = Item(item_ref=next_serial_reference("ITM", pad=6), supplier_id=supplier.id,
                    item_type_id=item_type.id if item_type else None,
                    item_type=item_type.code if item_type else None,
                    manufacturer=supplier.name, email=None, created_by=actor_id,
                    updated_by=actor_id, product_image_path=product_image_path,
                    uom_id=unit.id, uom_correction_required=False, **values)
        db.session.add(item); db.session.flush()
        add_audit_event(module="items", action="item_created", summary=f"Item {item.item_ref} ({item.item_code}) was created.",
                        entity_type="item", entity_id=item.id, reference=item.item_ref,
                        metadata={"item_code": item.item_code, "nupco_code": item.nupco_code,
                                  "supplier_id": supplier.id, "item_type_id": item.item_type_id,
                                  "uom_id": unit.id, "uom_name": unit.name,
                                  "has_product_image": bool(item.product_image_path)}, actor_id=actor_id)
        db.session.commit(); return item
    except IntegrityError as exc:
        db.session.rollback(); raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback(); raise


def update_item(item, *, actor_id, supplier_id, item_type_id=_UNCHANGED,
                uom_id=_UNCHANGED, custom_unit_name=None, edit_reason=None,
                is_active=None, product_image_path=_IMAGE_UNCHANGED, **raw_values):
    raw_values.setdefault("nupco_code", item.nupco_code)
    if item.nupco_code and not str(raw_values.get("nupco_code") or "").strip():
        raise ItemValidationError("An existing NUPCO Code cannot be cleared by a partial Item edit.")
    values = normalize_item_values(**raw_values)
    _require_cost_item_editor(actor_id, item.item_name, values["item_name"])
    try:
        # Serialize edits of the same permanent item and retain unrelated metadata.
        db.session.execute(select(Item.id).where(Item.id == item.id).with_for_update()).scalar_one()
        supplier = _supplier(supplier_id, current_id=item.supplier_id)
        item_type = _item_type(item.item_type_id if item_type_id is _UNCHANGED else item_type_id, current_id=item.item_type_id)
        _assert_unique(values["item_code"], values["nupco_code"], exclude_item_id=item.id)
        unit = item.uom
        if uom_id is not _UNCHANGED and not (uom_id in (None, "") and item.uom_id is None):
            unit = selected_unit(uom_id, custom_name=custom_unit_name, actor_id=actor_id, current_id=item.uom_id)
            _validate_unit_change(item, unit)
        desired = {**values, "supplier_id": supplier.id,
                   "item_type_id": item_type.id if item_type else None,
                   "uom_id": unit.id if unit else None}
        if product_image_path is not _IMAGE_UNCHANGED:
            desired["product_image_path"] = product_image_path
        changes = {key: {"old": getattr(item, key), "new": value} for key, value in desired.items() if getattr(item, key) != value}
        desired_active = item.is_active if is_active is None else bool(is_active)
        status_changed = bool(item.is_active) != desired_active
        if not changes and not status_changed:
            raise ItemValidationError("No changes to save.")
        try:
            reason = normalize_reason(edit_reason, label="Reason for Edit")
        except ChangeReasonError as exc:
            raise ItemValidationError(str(exc)) from None
        for key, value in desired.items():
            setattr(item, key, value)
        item.manufacturer = supplier.name
        if item_type is not None:
            item.item_type = item_type.code
        if unit is not None:
            item.uom_correction_required = False
        item.is_active = desired_active
        item.updated_by = actor_id; item.updated_at = utcnow()
        add_audit_event(module="items", action="item_edited", summary=f"Item {item.item_ref} was updated.",
                        entity_type="item", entity_id=item.id, reference=item.item_ref,
                        metadata={"changes": changes, "changed_fields": list(changes), "edit_reason": reason,
                                  "previous_uom_id": changes.get("uom_id", {}).get("old", item.uom_id),
                                  "new_uom_id": item.uom_id}, actor_id=actor_id)
        if status_changed:
            add_audit_event(module="items", action="item_status_changed", summary=f"Item {item.item_ref} status changed.",
                            entity_type="item", entity_id=item.id, reference=item.item_ref,
                            metadata={"old_status": "Active" if not desired_active else "Inactive",
                                      "new_status": "Active" if desired_active else "Inactive", "edit_reason": reason}, actor_id=actor_id)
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
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _in_batches(values, size=400):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _import_plan(rows, *, edit_reason=None):
    """Resolve the complete import in bounded sets, then apply in one transaction."""
    from sqlalchemy import union_all
    rows = list(rows)
    codes = [str(row.get("item_code") or "").strip() for row in rows]
    existing = {}
    for batch in _in_batches(set(codes)):
        existing.update({item.item_code: item for item in db.session.scalars(select(Item).where(Item.item_code.in_(batch)))})
    code_counts = Counter(codes)
    supplier_keys = {identity_key(row.get("supplier_name")) for row in rows if row.get("supplier_name")}
    suppliers = {}
    for batch in _in_batches(supplier_keys):
        suppliers.update({supplier.identity_key: supplier for supplier in db.session.scalars(select(Supplier).where(Supplier.identity_key.in_(batch)))})
    unit_matches = match_values(row.get("uom") for row in rows)
    type_inputs = {str(row.get("item_type") or "").strip() for row in rows if row.get("item_type")}
    types = {}
    if type_inputs:
        for item_type in db.session.scalars(select(ItemType)):
            for alias in (item_type.code, f"{item_type.code} — {item_type.name}", f"{item_type.code} - {item_type.name}"):
                types[identity_key(alias)] = item_type
    plans = []
    nupcos = []
    for index, raw in enumerate(rows, start=2):
        code = str(raw.get("item_code") or "").strip()
        item = existing.get(code)
        errors = []
        if code_counts[code] > 1:
            errors.append(f"Item Code {code} is duplicated in this file.")
        try:
            values = normalize_item_values(
                item_code=code,
                item_name=raw.get("item_name") or (item.item_name if item else ""),
                nupco_code=raw.get("nupco_code") or (item.nupco_code if item else None),
            )
        except ItemValidationError as exc:
            errors.append(str(exc)); values = {"item_code": code, "item_name": raw.get("item_name") or "", "nupco_code": raw.get("nupco_code") or None}
        supplier = suppliers.get(identity_key(raw.get("supplier_name"))) if raw.get("supplier_name") else None
        supplier_id = supplier.id if supplier else (item.supplier_id if item and not raw.get("supplier_name") else None)
        if supplier_id is None:
            errors.append("Select an existing Supplier Name." if not raw.get("supplier_name") else f"Supplier {raw['supplier_name']} is not a Supplier Master record.")
        elif supplier and not supplier.is_active and (not item or supplier.id != item.supplier_id):
            errors.append(f"Supplier {supplier.name} is inactive.")
        unit_id = item.uom_id if item else None
        unit = None
        if raw.get("uom"):
            try:
                unit = resolve_text(raw["uom"], matches=unit_matches, current_id=item.uom_id if item else None)
                unit_id = unit.id
            except ItemValidationError as exc:
                errors.append(str(exc))
        elif item is None:
            errors.append("Unit of Measurement is required for a new Item.")
        type_id = item.item_type_id if item else None
        type_code = item.item_type if item else None
        if raw.get("item_type"):
            item_type = types.get(identity_key(raw["item_type"]))
            if item_type is None or (not item_type.is_active and (not item or item.item_type_id != item_type.id)):
                errors.append(f"Item Type {raw['item_type']} is missing or inactive.")
            else:
                type_id, type_code = item_type.id, item_type.code
        desired = {**values, "supplier_id": supplier_id, "uom_id": unit_id, "item_type_id": type_id}
        changes = {key: {"old": getattr(item, key), "new": value} for key, value in desired.items() if item and getattr(item, key) != value}
        if item and changes:
            try:
                normalize_reason(edit_reason, label="Reason for Edit")
            except ChangeReasonError as exc:
                errors.append(str(exc))
        plans.append({"raw": raw, "item": item, "desired": desired, "supplier": supplier,
                      "unit": unit, "type_code": type_code, "changes": changes,
                      "errors": errors, "excel_row": raw.get("excel_row", index)})
        if values.get("nupco_code"):
            nupcos.append(values["nupco_code"])
    nupco_counts = Counter(nupcos)
    nupco_owners = {}
    for batch in _in_batches(set(nupcos)):
        nupco_owners.update(dict(db.session.execute(select(Item.nupco_code, Item.id).where(Item.nupco_code.in_(batch))).all()))
    change_ids = {plan["item"].id for plan in plans if plan["item"] and plan["item"].uom_id is not None and "uom_id" in plan["changes"]}
    history_ids = set()
    if change_ids:
        names = {"purchase_order_lines", "purchase_order_dispatch_lines", "inbound_receipt_lines", "inventory_receipts",
                 "stock_activities", "operations_order_lines", "invoice_lines", "transfer_out_lines",
                 "warehouse_stock_holding_lines", "shipment_lines", "delivery_request_lines", "production_material_lines", "bom_lines"}
        for batch in _in_batches(change_ids):
            parts = []
            for name in sorted(names):
                table = db.metadata.tables.get(name)
                if table is not None:
                    for column in table.c:
                        if any(fk.target_fullname == "items.id" for fk in column.foreign_keys):
                            parts.append(select(column.label("item_id")).where(column.in_(batch)).distinct())
            if parts:
                history_ids.update(db.session.scalars(union_all(*parts)))
    for plan in plans:
        nupco = plan["desired"].get("nupco_code")
        item = plan["item"]
        if nupco and nupco_counts[nupco] > 1:
            plan["errors"].append(f"NUPCO Code {nupco} is duplicated in this file.")
        if nupco and nupco in nupco_owners and (item is None or nupco_owners[nupco] != item.id):
            plan["errors"].append(f"NUPCO Code {nupco} already belongs to another Item.")
        if item and item.id in history_ids:
            plan["errors"].append("Unit of Measurement cannot change for an Item with inventory or transaction history; use the authorized correction process.")
    return plans


def validate_import_file(path: Path, *, edit_reason=None) -> ImportPreview:
    aliases = {"Item Code": "item_code", "Item Name": "item_name", "Unit of Measurement": "uom",
               "Supplier Name": "supplier_name", "Supplier": "supplier_name", "NUPCO Code": "nupco_code", "Item Type": "item_type"}
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = wb.active
        iterator = sheet.iter_rows(values_only=True)
        headers = [_cell_text(value) for value in (next(iterator, ()) or ())]
        while headers and not headers[-1]: headers.pop()
        if "Item Code" not in headers or any(header not in aliases for header in headers):
            raise ItemValidationError("Excel headers must use: " + ", ".join(REQUIRED_HEADERS) + ". Item Code is required; omitted optional fields preserve existing Items.")
        fields = [aliases[header] for header in headers]
        if len(fields) != len(set(fields)):
            raise ItemValidationError("The Excel file contains duplicate field columns.")
        raw_rows = []
        for number, row in enumerate(iterator, start=2):
            values = [_cell_text(value) for value in row[:len(fields)]]
            values.extend([""] * (len(fields) - len(values)))
            if not any(values): continue
            raw_rows.append({**dict(zip(fields, values, strict=True)), "excel_row": number, "present_fields": tuple(fields)})
    finally:
        wb.close()
    plans = _import_plan(raw_rows, edit_reason=edit_reason)
    preview = []
    for plan in plans:
        raw = plan["raw"]
        preview.append(ImportRow(
            excel_row=plan["excel_row"], item_code=raw.get("item_code", ""), item_name=raw.get("item_name", ""),
            supplier_name=raw.get("supplier_name", ""), uom=raw.get("uom", ""), nupco_code=raw.get("nupco_code", ""),
            item_type=raw.get("item_type", ""), errors=tuple(dict.fromkeys(plan["errors"])),
            operation=("Update" if plan["changes"] else "Unchanged") if plan["item"] else "Create",
            present_fields=tuple(raw.get("present_fields", ())),
        ))
    return ImportPreview(tuple(preview))


def import_valid_rows(rows: Iterable[dict], *, actor_id, edit_reason=None) -> list[Item]:
    rows = list(rows)
    if not rows:
        raise ItemValidationError("There are no valid rows to import.")
    try:
        # Revalidate against current data. The preview is not an authorization or
        # stock/UOM validation token and never creates custom unit records.
        codes = {str(row.get("item_code") or "").strip() for row in rows}
        for batch in _in_batches(sorted(codes)):
            list(db.session.scalars(select(Item.id).where(Item.item_code.in_(batch)).order_by(Item.id).with_for_update()))
        plans = _import_plan(rows, edit_reason=edit_reason)
        for plan in plans:
            if plan["errors"]:
                raise ItemValidationError(f"Excel row {plan['excel_row']}: " + " ".join(plan["errors"]))
        _require_cost_item_editor(actor_id, *(plan["desired"]["item_name"] for plan in plans))
        refs = iter(reserve_serial_references("ITM", sum(plan["item"] is None for plan in plans), pad=6))
        processed = []
        pending_audits = []
        for plan in plans:
            item = plan["item"]
            is_new = item is None
            if is_new:
                item = Item(item_ref=next(refs), manufacturer=plan["supplier"].name, email=None,
                            item_type=plan["type_code"], created_by=actor_id, updated_by=actor_id,
                            uom_correction_required=False, **plan["desired"])
                db.session.add(item)
            elif plan["changes"]:
                for key, value in plan["desired"].items(): setattr(item, key, value)
                if plan["supplier"] is not None: item.manufacturer = plan["supplier"].name
                item.item_type = plan["type_code"]
                if item.uom_id is not None: item.uom_correction_required = False
                item.updated_by = actor_id; item.updated_at = utcnow()
            processed.append(item)
            if is_new or plan["changes"]:
                pending_audits.append((item, plan, is_new))
            if len(pending_audits) >= 250:
                _flush_import_audits(pending_audits, actor_id=actor_id, edit_reason=edit_reason)
        _flush_import_audits(pending_audits, actor_id=actor_id, edit_reason=edit_reason)
        add_audit_event(module="items", action="item_import_batch", summary=f"Excel Item import completed with {len(processed)} row(s).",
                        entity_type="item_import", metadata={"imported_count": len(processed),
                        "created_count": sum(plan["item"] is None for plan in plans),
                        "updated_count": sum(bool(plan["changes"]) for plan in plans), "edit_reason": edit_reason or None}, actor_id=actor_id)
        db.session.commit(); return processed
    except IntegrityError as exc:
        db.session.rollback(); raise _friendly_integrity_error(exc) from None
    except Exception:
        db.session.rollback(); raise


def _flush_import_audits(pending, *, actor_id, edit_reason):
    if not pending: return
    db.session.flush()
    for item, plan, is_new in pending:
        add_audit_event(module="items", action="item_imported" if is_new else "item_import_updated",
                        summary=f"Item {item.item_ref} ({item.item_code}) was {'created' if is_new else 'updated'} from Excel.",
                        entity_type="item", entity_id=item.id, reference=item.item_ref,
                        metadata={"item_code": item.item_code, "supplier_id": item.supplier_id, "uom_id": item.uom_id,
                                  "changes": plan["changes"], "edit_reason": edit_reason or None,
                                  "excel_row": plan["excel_row"]}, actor_id=actor_id)
    pending.clear()
