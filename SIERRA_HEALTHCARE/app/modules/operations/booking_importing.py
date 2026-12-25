from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
from typing import Iterable
from datetime import date, datetime
import math
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from sqlalchemy import select, tuple_

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.quantity_labels import quantity_header_key
from SIERRA_HEALTHCARE.app.core.references import reserve_references
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.booking_quantities import OperationsQuantityError, apply_booking, canonical_quantities
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.items.models import Item

MAX_BOOKING_UPLOAD_BYTES = 8 * 1024 * 1024
BOOKING_TEMPLATE_HEADERS = ["PO Number", "Line Number", "NUPCO Code", "Area", "Type", "Booked Quantity", "Delivery Date", "Remarks"]


class BookingImportError(ValueError):
    pass


@dataclass(frozen=True)
class RowError:
    row: int
    column: str
    value: str
    reason: str

    def as_dict(self):
        return {"row": self.row, "column": self.column, "value": self.value, "reason": self.reason}


@dataclass
class BookingImportValidation:
    rows_found: int
    rows: list[dict]
    errors: list[RowError]

    @property
    def valid(self):
        return self.rows_found > 0 and not self.errors and len(self.rows) == self.rows_found

    def payload(self):
        return {
            "ok": True,
            "valid": self.valid,
            "rows_found": self.rows_found,
            "valid_rows": len(self.rows) if not self.errors else max(0, self.rows_found - len({e.row for e in self.errors})),
            "error_count": len(self.errors),
            "errors": [e.as_dict() for e in self.errors[:200]],
            "errors_truncated": len(self.errors) > 200,
        }


def _key(value) -> str:
    return quantity_header_key(value)


def _text(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _identifier(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        number = int(value)
    else:
        return str(value).strip()
    fmt = str(cell.number_format or "").split(";", 1)[0].strip().replace('"', "").replace("\\", "")
    if re.fullmatch(r"0+", fmt):
        return f"{number:0{len(fmt)}d}"
    return str(number)


def _optional_date(cell) -> tuple[date | None, str | None]:
    from SIERRA_HEALTHCARE.app.core.upload_contracts import excel_date
    try:
        return excel_date(cell, "Delivery Date"), None
    except ValueError as exc:
        return None, str(exc)


def _qty(cell) -> int | None:
    raw = _text(cell).replace(",", "")
    if not raw:
        return None
    if not re.fullmatch(r"\d+", raw):
        return None
    number = int(raw)
    return number if number > 0 else None


def _read_workbook(file_bytes: bytes):
    try:
        wb = load_workbook(BytesIO(file_bytes), data_only=True, read_only=False)
    except Exception as exc:
        raise BookingImportError("Unable to read this .xlsx workbook.") from exc
    ws = wb.active
    header_row = None
    mapping = None
    aliases = {
        "po number": "po_number",
        "line number": "line_number",
        "nupco code": "nupco_code",
        "nupco trade code": "nupco_code",
        "item": "nupco_code",
        "item code": "item_code",
        "area": "area",
        "type": "type",
        "booked qty": "booked_qty",
        "book qty": "booked_qty",
        "qty": "booked_qty",
        "delivery date": "delivery_date",
        "remarks": "remarks",
    }
    aliases = {_key(label): key for label, key in aliases.items()}
    for idx in range(1, min(ws.max_row, 15) + 1):
        row_map = {}
        for col in range(1, ws.max_column + 1):
            alias = aliases.get(_key(ws.cell(idx, col).value))
            if alias and alias not in row_map:
                row_map[alias] = col
        if {"po_number", "line_number", "area", "type", "booked_qty", "remarks"}.issubset(row_map) and ("nupco_code" in row_map or "item_code" in row_map):
            header_row, mapping = idx, row_map
            break
    if not header_row or not mapping:
        raise BookingImportError("Workbook headers do not match the Delivery Schedule template.")
    return wb, ws, header_row, mapping


def booking_template_bytes() -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Delivery Schedule"
    ws.append(BOOKING_TEMPLATE_HEADERS)
    from openpyxl.comments import Comment
    from apex_runtime.date_formats import EXCEL_DATE_FORMAT, DATE_INPUT_HELP
    ws['G1'].comment = Comment('Optional. ' + DATE_INPUT_HELP, 'APEX')
    ws.column_dimensions['G'].number_format = EXCEL_DATE_FORMAT
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = "A2"
    widths = [20, 16, 20, 22, 18, 16, 18, 40]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(1, idx).column_letter].width = width
    for row in range(2, 1002):
        ws.cell(row=row, column=1).number_format = "@"
        ws.cell(row=row, column=2).number_format = "@"
        ws.cell(row=row, column=3).number_format = "@"
        ws.cell(row=row, column=7).number_format = EXCEL_DATE_FORMAT
    out = BytesIO(); wb.save(out); out.seek(0); return out


def _load_operations_for_keys(keys: set[tuple[str, str]]) -> dict[tuple[str, str], OperationsOrderLine]:
    if not keys:
        return {}
    conditions = tuple_(OperationsOrder.external_po_number, OperationsOrderLine.line_number).in_(list(keys))
    rows = db.session.execute(
        select(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .where(conditions)
    ).scalars().all()
    # Load relationships in bounded batches through identity map.
    item_ids = {int(row.item_id) for row in rows if row.item_id}
    if item_ids:
        db.session.execute(select(Item).where(Item.id.in_(item_ids))).scalars().all()
    for row in rows:
        _ = row.order
        _ = row.item
    return {(row.order.external_po_number, row.line_number): row for row in rows}


def validate_booking_workbook(file_bytes: bytes) -> BookingImportValidation:
    _wb, ws, header_row, mapping = _read_workbook(file_bytes)
    raw_rows = []
    errors: list[RowError] = []
    for r in range(header_row + 1, ws.max_row + 1):
        vals = {key: ws.cell(r, col) for key, col in mapping.items()}
        if not any(_text(cell) for cell in vals.values()):
            continue
        po = _identifier(vals["po_number"])
        line = _identifier(vals["line_number"])
        item_key_name = "nupco_code" if "nupco_code" in vals else "item_code"
        item_value = _identifier(vals[item_key_name])
        area = _text(vals["area"])
        type_value = _text(vals["type"])
        qty = _qty(vals["booked_qty"])
        delivery_date, delivery_date_error = _optional_date(vals["delivery_date"]) if "delivery_date" in vals else (None, None)
        remarks = _text(vals["remarks"])
        for col, val in (("PO Number", po), ("Line Number", line), ("Item", item_value), ("Area", area), ("Type", type_value), ("Remarks", remarks)):
            if not val:
                errors.append(RowError(r, col, "", f"{col} is required."))
        if qty is None:
            errors.append(RowError(r, "Booked Quantity", _text(vals["booked_qty"]), "Booked Quantity must be a positive whole number."))
        if delivery_date_error:
            errors.append(RowError(r, "Delivery Date", _text(vals["delivery_date"]), delivery_date_error))
        raw_rows.append({
            "excel_row": r, "po_number": po, "line_number": line,
            "item_key": item_key_name, "item_value": item_value,
            "area": area, "type": type_value, "booked_qty": qty, "delivery_date": delivery_date, "remarks": remarks,
        })
    if not raw_rows:
        errors.append(RowError(header_row + 1, "Workbook", "", "No booking rows were found."))
        return BookingImportValidation(0, [], errors)

    keys = {(row["po_number"], row["line_number"]) for row in raw_rows if row["po_number"] and row["line_number"]}
    operations = _load_operations_for_keys(keys)
    tracking_map = tracking_quantity_snapshots_by_line_ids(op.id for op in operations.values())
    cumulative: dict[int, int] = defaultdict(int)
    valid_rows: list[dict] = []
    for row in raw_rows:
        if any(e.row == row["excel_row"] for e in errors):
            continue
        op = operations.get((row["po_number"], row["line_number"]))
        if op is None or not op.is_active:
            errors.append(RowError(row["excel_row"], "PO / Line", f"{row['po_number']} / {row['line_number']}", "Operations PO + Line was not found or is inactive.")); continue
        if op.item_id is None or op.item is None:
            errors.append(RowError(row["excel_row"], "Item", row["item_value"], "Operations line is not linked to Item Master.")); continue
        expected_item = op.item.nupco_code if row["item_key"] == "nupco_code" else op.item.item_code
        if (str(expected_item or "").casefold() != str(row["item_value"] or "").casefold()
                and not (row["item_key"] == "nupco_code" and op.item.nupco_shared_code and
                         op.item.nupco_shared_code == row["item_value"])):
            errors.append(RowError(row["excel_row"], "Item", row["item_value"], "Item does not match the resolved Operations line.")); continue
        if str(op.area or "").strip().casefold() != row["area"].strip().casefold():
            errors.append(RowError(row["excel_row"], "Area", row["area"], "Area does not match the Operations line.")); continue
        if str(op.type or "").strip().casefold() != row["type"].strip().casefold():
            errors.append(RowError(row["excel_row"], "Type", row["type"], "Type does not match the Operations line.")); continue
        tracking = tracking_map.get(int(op.id))
        available = int(tracking.bookable_qty if tracking is not None else 0)
        cumulative[int(op.id)] += int(row["booked_qty"])
        if cumulative[int(op.id)] > available:
            errors.append(RowError(row["excel_row"], "Booked Quantity", str(row["booked_qty"]), f"Cumulative workbook booking exceeds current Available to Book Quantity ({available:,}).")); continue
        row["operations_entry_id"] = int(op.id)
        row["item_id"] = int(op.item_id)
        valid_rows.append(row)
    return BookingImportValidation(len(raw_rows), valid_rows, errors)


def import_booking_rows(rows: list[dict], *, actor_id: int, filename: str) -> dict:
    if not rows:
        raise BookingImportError("No valid booking rows are available to import.")
    entry_ids = sorted({int(row["operations_entry_id"]) for row in rows})
    locked = db.session.execute(
        select(OperationsOrderLine).where(OperationsOrderLine.id.in_(entry_ids)).order_by(OperationsOrderLine.id).with_for_update()
    ).scalars().all()
    by_id = {int(line.id): line for line in locked}
    if set(by_id) != set(entry_ids):
        raise BookingImportError("One or more Operations lines changed after validation. Validate the workbook again.")
    for line in locked:
        _ = line.order; _ = line.item
    # Final confirmation revalidates the same business identity fields against
    # the locked/current Operations records. Validation preview is never trusted
    # as authoritative because another user may edit a line before Confirm Import.
    for row in rows:
        line = by_id[int(row["operations_entry_id"])]
        if line.order.external_po_number != row["po_number"] or line.line_number != row["line_number"]:
            raise BookingImportError("One or more Operations PO/Line identities changed after validation. Validate the workbook again.")
        if int(line.item_id or 0) != int(row["item_id"]):
            raise BookingImportError(f"Operations ID {line.id} Item changed after validation. Validate the workbook again.")
        if str(line.area or "").strip().casefold() != str(row["area"] or "").strip().casefold():
            raise BookingImportError(f"Operations ID {line.id} Area changed after validation. Validate the workbook again.")
        if str(line.type or "").strip().casefold() != str(row["type"] or "").strip().casefold():
            raise BookingImportError(f"Operations ID {line.id} Type changed after validation. Validate the workbook again.")

    requested_by_entry: dict[int, int] = defaultdict(int)
    for row in rows:
        requested_by_entry[int(row["operations_entry_id"])] += int(row["booked_qty"])
    tracking_map = tracking_quantity_snapshots_by_line_ids(entry_ids)
    pre_remaining_by_id = {entry_id: int(snapshot.bookable_qty) for entry_id, snapshot in tracking_map.items()}
    for entry_id, requested in requested_by_entry.items():
        line = by_id[entry_id]
        if not line.is_active or line.item_id is None:
            raise BookingImportError("One or more Operations lines are no longer bookable.")
        tracking = tracking_map.get(entry_id)
        available = int(tracking.bookable_qty if tracking is not None else 0)
        if requested > available:
            raise BookingImportError(f"Operations ID {entry_id} now has only {available:,} quantity available to book.")

    refs = reserve_references("BK", len(rows), date_format="%y%m%d")
    now = utcnow()
    bookings = []
    booked_so_far_by_id: dict[int, int] = defaultdict(int)
    for ref, row in zip(refs, rows):
        line = by_id[int(row["operations_entry_id"])]
        preserved_update = line.updated_at
        try:
            snap = apply_booking(line, int(row["booked_qty"]))
        except OperationsQuantityError as exc:
            raise BookingImportError(str(exc)) from None
        line.updated_at = preserved_update
        header = OperationsBookingHeader(
            booking_ref=ref,
            operations_order_id=line.operations_order_id,
            remarks=str(row["remarks"]).strip(),
            created_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(header); db.session.flush()
        booked_so_far_by_id[int(line.id)] += int(row["booked_qty"])
        booking = OperationsBooking(
            booking_ref=ref,
            booking_header_id=header.id,
            operations_entry_id=line.id,
            item_id=line.item_id,
            booked_qty=int(row["booked_qty"]),
            actual_fulfillment_qty=int(row["booked_qty"]),
            delivery_date=row.get("delivery_date"),
            remarks=str(row["remarks"]).strip(),
            status="AWAITING_DELIVERY",
            created_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(booking); db.session.flush()
        add_audit_event(
            module="operations",
            action="operations_qty_booked",
            summary=f"{ref} booked {booking.booked_qty:,} quantity against Operations ID {line.id} by Excel import.",
            entity_type="operations_booking",
            entity_id=booking.id,
            reference=ref,
            metadata={
                "booking_header_id": int(header.id), "booking_line_id": int(booking.id),
                "operations_id": int(line.id), "po_number": line.order.external_po_number,
                "line_number": line.line_number, "item_id": int(line.item_id),
                "booked_qty": int(booking.booked_qty), "delivery_date": booking.delivery_date.isoformat() if booking.delivery_date else None, "remarks": booking.remarks,
                "remaining_after": int(pre_remaining_by_id[int(line.id)] - booked_so_far_by_id[int(line.id)]), "import_file": filename,
            },
            actor_id=actor_id,
        )
        bookings.append(booking)
    add_audit_event(
        module="operations",
        action="operations_booking_excel_import",
        summary=f"Delivery Schedule Excel import created {len(bookings)} booking(s).",
        entity_type="operations_booking_import",
        metadata={"file_name": filename, "rows_imported": len(bookings)},
        actor_id=actor_id,
    )
    return {"rows_imported": len(bookings), "booking_refs": [b.booking_ref for b in bookings]}
