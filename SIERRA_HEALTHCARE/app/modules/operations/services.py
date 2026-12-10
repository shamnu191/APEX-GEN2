from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import SalesProfile, User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsSalesTransfer
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line, resolve_assignment, sales_transfer_target_for_user
from SIERRA_HEALTHCARE.app.modules.operations.booking_quantities import OperationsQuantityError, sync_operations_quantities

MONEY_QUANTUM = Decimal("0.001")
CREATE_TEXT_FIELDS = (
    "area", "type", "hospital", "delivery_location", "moh_code", "hospital_code", "hospital_internal_po",
    "tender", "remarks", "supervisor", "med_rep",
)
UPDATE_TEXT_FIELDS = CREATE_TEXT_FIELDS
DYNAMIC_QUANTITY_FIELDS = ("on_hold", "booked", "delivered", "remaining")
DATE_FIELDS = ("schedule_date",)


class OperationsValidationError(ValueError):
    pass


class OperationsEditConflict(OperationsValidationError):
    """A reviewed PO/line changed; callers return HTTP 409, not generic failure."""
    pass


def clean_text(value, *, max_length: int | None = None) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if max_length and len(text) > max_length:
        raise OperationsValidationError(f"Value must be {max_length} characters or fewer.")
    return text


def required_text(value, label: str, *, max_length: int) -> str:
    text = clean_text(value, max_length=max_length)
    if not text:
        raise OperationsValidationError(f"{label} is required.")
    return text


def parse_po_currency(value) -> str | None:
    currency = str(value or "").strip().upper()
    if not currency:
        return None
    if re.fullmatch(r"[A-Z]{3}", currency) is None:
        raise OperationsValidationError("PO Currency must be a three-letter currency code.")
    return currency


def parse_quantity(value, label: str, *, required: bool = False, positive: bool = False) -> int | None:
    if value is None or str(value).strip() == "":
        if required:
            raise OperationsValidationError(f"{label} is required.")
        return None
    text = str(value).strip().replace(",", "")
    if not text.isdigit():
        raise OperationsValidationError(f"{label} must be a whole number.")
    number = int(text)
    if number < 0:
        raise OperationsValidationError(f"{label} cannot be negative.")
    if positive and number <= 0:
        raise OperationsValidationError(f"{label} must be greater than zero.")
    return number


def parse_price(value, label: str) -> Decimal | None:
    """Compatibility helper sharing the canonical signed Sales Orders rule."""
    from SIERRA_HEALTHCARE.app.modules.operations.entry_rules import money, EntryValidationError
    try:
        return money(value, label, signed=True)
    except EntryValidationError as exc:
        raise OperationsValidationError(str(exc)) from None


def parse_vat_rate(value, *, required: bool = True) -> int | None:
    if value is None or str(value).strip() == "":
        if required:
            raise OperationsValidationError("VAT selection is required.")
        return None
    text = str(value).strip().replace("%", "")
    if text not in {"0", "15"}:
        raise OperationsValidationError("VAT must be either 15% or 0%.")
    return int(text)


def calculate_price_w_vat(price_wo_vat: Decimal | None, vat_rate: int | None) -> Decimal | None:
    if price_wo_vat is None:
        return None
    if vat_rate not in {0, 15}:
        raise OperationsValidationError("VAT must be selected before calculating Price W VAT.")
    multiplier = Decimal("1.15") if vat_rate == 15 else Decimal("1")
    return (Decimal(price_wo_vat) * multiplier).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def parse_date(value, label: str) -> date | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise OperationsValidationError(f"{label} must be a valid date.") from None


def _item_id(value) -> int:
    try:
        item_id = int(str(value or "").strip())
    except (TypeError, ValueError):
        raise OperationsValidationError("Select a Product from Item Master.") from None
    if item_id <= 0:
        raise OperationsValidationError("Select a Product from Item Master.")
    return item_id


def resolve_active_item(value) -> Item:
    item_id = _item_id(value)
    item = db.session.execute(
        select(Item).where(Item.id == item_id, Item.is_active.is_(True)).limit(1)
    ).scalar_one_or_none()
    if item is None:
        raise OperationsValidationError("The selected Item is no longer active or does not exist.")
    return item


def _find_order(po_number: str, *, lock: bool = False) -> OperationsOrder | None:
    stmt = select(OperationsOrder).where(OperationsOrder.external_po_number == po_number)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return db.session.execute(stmt).scalar_one_or_none()


def _po_type_assignment(value, *, current_id=None):
    from SIERRA_HEALTHCARE.app.modules.po_types.services import resolve_assignment as resolve_po_type
    from SIERRA_HEALTHCARE.app.modules.po_types.presentation import POTypeValidationError
    try:
        return resolve_po_type(value, current_id=current_id)
    except POTypeValidationError as exc:
        raise OperationsValidationError(str(exc)) from None


def _classification_values(payload: dict, *, current=None) -> dict:
    from SIERRA_HEALTHCARE.app.modules.facility_types.services import (
        FacilityTypeValidationError, resolve_assignment, normalize_delivery_mode)
    values = {}
    try:
        if current is None or "delivery_mode" in payload:
            values["delivery_mode"] = normalize_delivery_mode(payload.get("delivery_mode"), current=getattr(current, "delivery_mode", None))
        if current is None or "facility_name" in payload:
            values["facility_name"] = clean_text(payload.get("facility_name"), max_length=200)
        if current is None or "facility_type_id" in payload:
            facility = resolve_assignment(payload.get("facility_type_id"), current_id=getattr(current, "facility_type_id", None))
            values["facility_type_id"] = facility.id if facility else None
    except FacilityTypeValidationError as exc:
        raise OperationsValidationError(str(exc)) from None
    return values


def _common_text_and_dates(payload: dict) -> dict:
    return {
        "area": clean_text(payload.get("area"), max_length=180),
        "type": clean_text(payload.get("type"), max_length=180),
        "hospital": clean_text(payload.get("hospital"), max_length=300),
        "delivery_location": clean_text(payload.get("delivery_location"), max_length=300),
        "schedule_date": parse_date(payload.get("schedule_date"), "Schedule Date"),
        "moh_code": clean_text(payload.get("moh_code"), max_length=160),
        "hospital_code": clean_text(payload.get("hospital_code"), max_length=160),
        "hospital_internal_po": clean_text(payload.get("hospital_internal_po"), max_length=180),
        "tender": clean_text(payload.get("tender"), max_length=180),
        "remarks": clean_text(payload.get("remarks")),
        "supervisor": clean_text(payload.get("supervisor"), max_length=200),
        "med_rep": clean_text(payload.get("med_rep"), max_length=200),
    }


def _sales_assignment_values(payload: dict, *, actor_id: int) -> dict:
    actor = db.session.get(User, int(actor_id))
    if actor is None:
        raise OperationsValidationError("The current ERP user could not be resolved.")
    try:
        supervisor_user_id, salesman_user_id, supervisor_name, salesman_name = resolve_assignment(payload, actor_user=actor)
    except ValueError as exc:
        raise OperationsValidationError(str(exc)) from None
    return {
        "supervisor_user_id": supervisor_user_id,
        "salesman_user_id": salesman_user_id,
        "supervisor": supervisor_name,
        "med_rep": salesman_name,
    }


def _entry_amounts(payload, *, current=None, require_price=False):
    """One backend entry rule for manual and XLSX contexts; never workflow stock rules."""
    from SIERRA_HEALTHCARE.app.modules.operations.entry_rules import validate_entry
    def value(key, default=None):
        return payload[key] if key in payload else getattr(current, key, default) if current is not None else default
    kind = value('line_type', 'NORMAL')
    if current is not None and kind != current.line_type:
        raise OperationsValidationError('Stored Line Type is immutable. Do not convert a quantity-bearing line into a penalty.')
    try:
        result = validate_entry(kind=kind, qty=value('quantity'), remaining=payload.get('imported_remaining_qty'),
            unit_price=value('price_wo_vat'), vat_rate=value('vat_rate'),
            value=payload.get('entry_value',value('adjustment_value')),
            vat_amount=payload.get('vat_amount'),description=value('adjustment_description'))
        if require_price and result.line_type == 'NORMAL' and result.quantity > 0 and result.unit_price is None:
            raise ValueError('Price W/O VAT is required.')
        return result
    except ValueError as exc:
        raise OperationsValidationError(str(exc)) from None


def _manual_opening(line, payload, *, actor_id, reason=None):
    from SIERRA_HEALTHCARE.app.modules.historical_openings.manual import apply_manual_opening
    try:
        return apply_manual_opening(line,payload,actor_id=actor_id,reason=reason or "Historical opening updated in PO editor.")
    except ValueError as exc:
        raise OperationsValidationError(str(exc)) from None


def create_operations_line(payload: dict, *, actor_id: int, _po_type_records=None) -> OperationsOrderLine:
    po_number = required_text(payload.get("po_number"), "PO Number", max_length=120)
    line_number = required_text(payload.get("line_number"), "Line Number", max_length=80)
    amounts = _entry_amounts(payload)
    item = resolve_active_item(payload.get('item_id')) if amounts.line_type == 'NORMAL' or payload.get('item_id') else None
    quantity, vat_rate, price_wo_vat = amounts.quantity, amounts.vat_rate, amounts.unit_price
    values = _common_text_and_dates(payload)
    values.update(_classification_values(payload))
    from .po_classification import assigned_type, entry_mode, flag_value, is_marketplace_type, type_records
    records = _po_type_records if _po_type_records is not None else type_records([payload.get("po_type_id")])
    po_type = assigned_type(payload.get("po_type_id"), records,
        required=entry_mode(payload) == "multiple" and amounts.line_type == "NORMAL", label=f"PO Line {line_number}")
    values["po_type_id"] = po_type.id if po_type else None
    # Compatibility snapshot only for NEW rows. Existing Booking code retains its
    # established Type semantics; the new FK controls current names/colors.
    if po_type is not None:
        values["type"] = po_type.name
    values.update(_sales_assignment_values(payload, actor_id=actor_id))
    values.update({
        "item_id": item.id if item else None,
        "item_code": item.item_code if item else None,
        "product_description": item.item_name if item else amounts.adjustment_description,
        "item_type": item.item_type if item else None,
        "quantity": quantity,
        "on_hold": 0,
        "booked": 0,
        "delivered": 0,
        # Initial state only. Future Operations workflows may update Remaining independently.
        "remaining": quantity,
        "price_wo_vat": price_wo_vat,
        "vat_rate": vat_rate,
        "price_w_vat": amounts.unit_price_with_vat,
        "line_type": amounts.line_type, "adjustment_value": amounts.adjustment_value, "adjustment_description": amounts.adjustment_description,
    })

    order = _find_order(po_number, lock=True)
    if order is not None and _po_type_records is None and amounts.line_type == "NORMAL" and po_type is None:
        # Older single-line callers do not submit an editor mode. Derive only
        # their missing assignment under the parent lock; a mixed PO must never
        # inherit an arbitrary first row. The unified batch path has already
        # validated every new row and deliberately skips this legacy lookup.
        parent_type_ids = list(db.session.scalars(select(OperationsOrderLine.po_type_id).where(
            OperationsOrderLine.operations_order_id == order.id,
            OperationsOrderLine.is_active.is_(True), OperationsOrderLine.line_type == "NORMAL",
            OperationsOrderLine.item_id.is_not(None), OperationsOrderLine.po_type_id.is_not(None))
            .distinct().limit(2)))
        if len(parent_type_ids) > 1:
            raise OperationsValidationError(f"PO Line {line_number}: select an explicit PO Type when adding a product to this Multiple PO.")
        if parent_type_ids:
            po_type = assigned_type(parent_type_ids[0], type_records(parent_type_ids),
                required=True, label=f"PO Line {line_number}")
            values["po_type_id"] = po_type.id
            values["type"] = po_type.name
    if order is not None and "marketplace_asn_po" in payload and flag_value(payload["marketplace_asn_po"]) != order.marketplace_asn_po:
        raise OperationsValidationError("Change ASN PO through Edit PO and review the affected invoices before saving.")
    if order is None and amounts.line_type == 'PENALTY':
        raise OperationsValidationError('A penalty must reference an existing PO. Create its genuine normal PO lines first.')
    if order is None:
        order = OperationsOrder(
            operations_ref=next_reference("OPS"),
            external_po_number=po_number,
            po_date=parse_date(payload.get("po_date"), "PO Date"),
            currency=parse_po_currency(payload.get("currency")),
            marketplace_asn_po=flag_value(payload.get("marketplace_asn_po", False)) and is_marketplace_type(po_type),
            created_by=actor_id,
            updated_by=actor_id,
        )
        db.session.add(order)
        db.session.flush()

    duplicate = db.session.execute(
        select(OperationsOrderLine.id).where(
            OperationsOrderLine.operations_order_id == order.id,
            OperationsOrderLine.line_number == line_number,
        ).limit(1)
    ).scalar_one_or_none()
    if duplicate is not None:
        raise OperationsValidationError("This PO Number + Line Number already exists.")

    line = OperationsOrderLine(operations_order_id=order.id, order=order, po_type=po_type,
        line_number=line_number, **values)
    order.updated_by = actor_id
    db.session.add(line)
    db.session.flush()
    add_audit_event(
        module="operations",
        action="operations_line_created",
        summary=f"Operations line {line_number} was added to PO {po_number}.",
        entity_type="operations_order_line",
        entity_id=line.id,
        reference=order.operations_ref,
        metadata={"po_number": po_number, "line_number": line_number, "item_id": item.id if item else None, "vat_rate": vat_rate, "currency": order.currency},
        actor_id=actor_id,
    )
    _manual_opening(line,payload,actor_id=actor_id)
    return line



def operations_po_exists(po_number) -> bool:
    """Return whether the exact business PO number already exists in Sales Orders."""
    po_clean = required_text(po_number, "PO Number", max_length=120)
    return db.session.execute(
        select(OperationsOrder.id).where(OperationsOrder.external_po_number == po_clean).limit(1)
    ).scalar_one_or_none() is not None


def create_operations_order_with_lines(payload: dict, *, actor_id: int) -> list[OperationsOrderLine]:
    """Create one new Operations PO and all draft lines in one transaction.

    The caller owns commit/rollback.  This service intentionally creates no
    intermediate/header-only record: a failure on any row leaves the whole draft
    uncommitted. Explicit customer PO line labels are validated for uniqueness;
    legacy callers without a label retain the 00010, 00020 default sequence.
    """
    po_number = required_text(payload.get("po_number"), "PO Number", max_length=120)
    raw_lines = payload.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise OperationsValidationError("Add at least one Product line before saving.")
    if _find_order(po_number) is not None:
        raise OperationsValidationError("PO Number already exists in Sales Orders.")

    # These values existed on the legacy single-line Add Entry form.  The new
    # dedicated page treats them as common draft context and writes them to each
    # normalized Operations line because the current schema remains line-scoped.
    common = {
        "area": clean_text(payload.get("area"), max_length=180),
        "type": clean_text(payload.get("type"), max_length=180),
        "hospital": clean_text(payload.get("hospital"), max_length=300),
        "delivery_location": clean_text(payload.get("delivery_location"), max_length=300),
        "moh_code": clean_text(payload.get("moh_code"), max_length=160),
        "hospital_code": clean_text(payload.get("hospital_code"), max_length=160),
        "hospital_internal_po": clean_text(payload.get("hospital_internal_po"), max_length=180),
        "tender": clean_text(payload.get("tender"), max_length=180),
        "remarks": clean_text(payload.get("remarks")),
    }
    common.update(_sales_assignment_values(payload, actor_id=actor_id))
    common.update(_classification_values(payload))
    from .po_classification import assigned_type, entry_mode, flag_value, is_marketplace_type, type_records
    mode = entry_mode(payload)
    records = type_records([payload.get("po_type_id"), *[
        row.get("po_type_id") for row in raw_lines if isinstance(row, dict) and mode == "multiple"]])
    if mode == "single":
        assigned_type(payload.get("po_type_id"), records)

    raw_prepared: list[dict] = []
    item_ids: set[int] = set()
    seen_line_numbers: set[str] = set()
    for index, row in enumerate(raw_lines, start=1):
        if not isinstance(row, dict):
            raise OperationsValidationError(f"Line {index}: invalid Product row.")
        line_number = required_text(row.get("line_number") or f"{index * 10:05d}", "PO Line Number", max_length=80)
        if line_number in seen_line_numbers:
            raise OperationsValidationError(f"PO Line {line_number} appears more than once.")
        seen_line_numbers.add(line_number)
        amounts = _entry_amounts(row, require_price=True)
        po_type = assigned_type(row.get("po_type_id") if mode == "multiple" else payload.get("po_type_id"), records,
            required=mode == "multiple" and amounts.line_type == "NORMAL", label=f"PO Line {line_number}")
        item_id = _item_id(row.get('item_id')) if amounts.line_type == 'NORMAL' or row.get('item_id') else None
        if item_id is not None:
            item_ids.add(item_id)
        schedule_date = parse_date(row.get("schedule_date"), f"Line {line_number} Schedule Date")
        quantity, vat_rate, price_wo_vat = amounts.quantity, amounts.vat_rate, amounts.unit_price
        raw_prepared.append({
            "line_number": line_number,
            "po_type_id": po_type.id if po_type else None,
            "type": po_type.name if po_type else None,
            **_classification_values({**common, **row}),
            "area": clean_text(row.get("area", common["area"]), max_length=180),
            "item_id": item_id,
            "schedule_date": schedule_date,
            "quantity": quantity,
            "vat_rate": vat_rate,
            "price_wo_vat": price_wo_vat,
            "price_w_vat": amounts.unit_price_with_vat,
            "line_type": amounts.line_type, "adjustment_value": amounts.adjustment_value,
            "adjustment_description": amounts.adjustment_description, "source_payload": row,
        })

    if not any(row['line_type'] == 'NORMAL' for row in raw_prepared):
        raise OperationsValidationError('A new PO requires a genuine normal line. PO-level penalties must link to an existing PO.')
    items = {
        int(item.id): item
        for item in db.session.execute(
            select(Item).where(Item.id.in_(sorted(item_ids)), Item.is_active.is_(True))
        ).scalars()
    }
    if set(items) != item_ids:
        raise OperationsValidationError("One or more selected Products are no longer active in Item Master.")
    prepared = [{**row, "item": items.get(row["item_id"])} for row in raw_prepared]

    now = utcnow()
    order = OperationsOrder(
        operations_ref=next_reference("OPS"),
        external_po_number=po_number,
        po_date=parse_date(payload.get("po_date"), "PO Date"),
        currency=parse_po_currency(payload.get("currency")),
        marketplace_asn_po=flag_value(payload.get("marketplace_asn_po", False)) and any(
            row["line_type"] == "NORMAL" and is_marketplace_type(records.get(row["po_type_id"])) for row in prepared),
        created_by=actor_id,
        updated_by=actor_id,
        created_at=now,
        updated_at=now,
    )
    db.session.add(order)
    db.session.flush()

    created: list[OperationsOrderLine] = []
    for row in prepared:
        item = row["item"]
        line = OperationsOrderLine(
            operations_order_id=order.id,
            order=order,
            line_number=row["line_number"],
            item_id=item.id if item else None,
            item_code=item.item_code if item else None,
            product_description=item.item_name if item else row["adjustment_description"],
            item_type=item.item_type if item else None,
            area=row["area"],
            type=row["type"],
            po_type_id=row["po_type_id"],
            po_type=records.get(row["po_type_id"]),
            facility_name=row["facility_name"],
            facility_type_id=row["facility_type_id"],
            delivery_mode=row["delivery_mode"],
            hospital=common["hospital"],
            delivery_location=common["delivery_location"],
            schedule_date=row["schedule_date"],
            price_wo_vat=row["price_wo_vat"],
            vat_rate=row["vat_rate"],
            price_w_vat=row["price_w_vat"],
            quantity=row["quantity"],
            line_type=row["line_type"], adjustment_value=row["adjustment_value"], adjustment_description=row["adjustment_description"],
            on_hold=0,
            booked=0,
            delivered=0,
            remaining=row["quantity"],
            moh_code=common["moh_code"],
            hospital_code=common["hospital_code"],
            hospital_internal_po=common["hospital_internal_po"],
            tender=common["tender"],
            remarks=common["remarks"],
            supervisor=common["supervisor"],
            med_rep=common["med_rep"],
            supervisor_user_id=common["supervisor_user_id"],
            salesman_user_id=common["salesman_user_id"],
            created_at=now,
            updated_at=now,
        )
        db.session.add(line)
        db.session.flush()
        _manual_opening(line,row["source_payload"],actor_id=actor_id)
        created.append(line)
        add_audit_event(
            module="operations",
            action="operations_line_created",
            summary=f"Operations line {line.line_number} was added to PO {po_number}.",
            entity_type="operations_order_line",
            entity_id=line.id,
            reference=order.operations_ref,
            metadata={
                "po_number": po_number,
                "line_number": line.line_number,
                "item_id": int(item.id) if item else None,
                "vat_rate": row["vat_rate"],
                "supervisor_user_id": common["supervisor_user_id"],
                "salesman_user_id": common["salesman_user_id"],
                "multi_line_submission": True,
                "currency": order.currency,
                "po_type_id": str(line.po_type_id) if line.po_type_id is not None else None,
                "marketplace_asn_po": order.marketplace_asn_po,
            },
            actor_id=actor_id,
        )
    return created



def save_operations_order_add_or_edit(
    payload: dict,
    *,
    actor_id: int,
    actor_user: User | None = None,
) -> dict:
    """Atomically create a new PO or edit/add lines on one existing PO.

    Existing ``operations_entry_id`` and saved Line Numbers are immutable in this
    workflow.  New line numbers are generated while holding the canonical
    OperationsOrder row lock; every existing writer already locks that same row,
    so concurrent Add/Edit sessions cannot both claim the same next sequence.
    The caller owns commit/rollback.
    """
    po_number = required_text(payload.get("po_number"), "PO Number", max_length=120)
    order = _find_order(po_number, lock=True)
    raw_existing = payload.get("existing_lines") or []
    raw_new = payload.get("new_lines") or payload.get("lines") or []
    if not isinstance(raw_existing, list) or not isinstance(raw_new, list):
        raise OperationsValidationError("Sales Orders line payload is invalid.")

    if order is None:
        if raw_existing:
            raise OperationsValidationError("The selected existing PO no longer exists. Refresh and try again.")
        new_payload = dict(payload)
        new_payload["lines"] = raw_new
        created = create_operations_order_with_lines(new_payload, actor_id=actor_id)
        return {"mode": "created", "created": created, "updated": [], "order": created[0].order if created else None,
            "classification_header_lines": created}

    proposed_po_date = parse_date(payload.get("po_date"), "PO Date")
    if proposed_po_date and order.po_date and proposed_po_date != order.po_date:
        raise OperationsValidationError("PO Date must match the existing PO.")

    type_change = payload.get("po_type_change")
    if type_change is not None and not isinstance(type_change, dict):
        raise OperationsValidationError("Invalid PO Type change.")
    closure_change = "po_closed" in payload and payload["po_closed"] != order.is_closed
    currency_change = payload.get("currency_change")
    if currency_change is not None and not isinstance(currency_change, dict):
        raise OperationsValidationError("Invalid PO Currency change.")
    currency_changed = False
    if currency_change is not None:
        from .line_change_services import can_review
        if actor_user is None or not can_review(actor_user):
            raise OperationsValidationError("PO Currency changes require authorized Staff access.")
        expected = str(currency_change.get("updated_at") or "")
        if not expected or expected != (order.updated_at.isoformat() if order.updated_at else ""):
            raise OperationsEditConflict("The PO changed after it was loaded. Reload before changing its currency.")
        proposed_currency = parse_po_currency(currency_change.get("value"))
        currency_changed = proposed_currency != order.currency
        if currency_changed and not str(currency_change.get("reason") or "").strip():
            raise OperationsValidationError("Enter an update remark explaining the PO Currency change.")
    if not raw_existing and not raw_new and not closure_change and type_change is None and currency_change is None and "marketplace_asn_po" not in payload:
        raise OperationsValidationError("No Sales Orders changes were submitted.")

    # Lock submitted stored lines before validating optimistic timestamps or edits.
    submitted_ids: list[int] = []
    for index, row in enumerate(raw_existing, start=1):
        if not isinstance(row, dict):
            raise OperationsValidationError(f"Existing Line {index}: invalid row payload.")
        try:
            line_id = int(row.get("operations_entry_id"))
        except (TypeError, ValueError):
            raise OperationsValidationError(f"Existing Line {index}: invalid Operations Line ID.") from None
        if line_id <= 0 or line_id in submitted_ids:
            raise OperationsValidationError("The same existing Operations Line cannot be submitted twice.")
        submitted_ids.append(line_id)

    # One canonical lock/read covers all types and header workflow intent. It
    # also prevents a concurrent line append changing a reviewed mixed header.
    from sqlalchemy.orm import joinedload
    header_lines = list(db.session.scalars(select(OperationsOrderLine).where(
        OperationsOrderLine.operations_order_id == order.id,
        OperationsOrderLine.is_active.is_(True))
        .options(joinedload(OperationsOrderLine.po_type))
        .order_by(OperationsOrderLine.id).with_for_update(of=OperationsOrderLine)
        .execution_options(populate_existing=True)).unique())
    if currency_changed:
        from .line_change_services import can_review
        if actor_user is None or not can_review(actor_user):
            raise OperationsValidationError("PO header changes require authorized Staff access.")
        if any(not can_access_operations_line(actor_user, line) for line in header_lines):
            raise OperationsValidationError("Changing the PO header requires access to every active PO Line.")
    locked_by_id: dict[int, OperationsOrderLine] = {int(line.id): line for line in header_lines}
    if submitted_ids and not header_lines:
        locked_rows = list(db.session.execute(select(OperationsOrderLine).where(
            OperationsOrderLine.id.in_(submitted_ids),
            OperationsOrderLine.operations_order_id == order.id,
            OperationsOrderLine.is_active.is_(True))
            .order_by(OperationsOrderLine.id).execution_options(populate_existing=True)
            .with_for_update()).scalars())
        locked_by_id = {int(line.id): line for line in locked_rows}
    if not set(submitted_ids).issubset(locked_by_id):
        raise OperationsEditConflict("One or more PO Lines changed or are unavailable. Reload before saving.")

    from .po_classification import prepare_existing_classification, apply_classification, entry_mode
    actor = actor_user or db.session.get(User, actor_id)
    classification = prepare_existing_classification(order, header_lines, payload, actor=actor)
    classification_impact = apply_classification(classification, payload, actor=actor)
    if proposed_po_date and order.po_date is None:
        order.po_date = proposed_po_date

    updated: list[OperationsOrderLine] = []
    for row in raw_existing:
        line = locked_by_id[int(row["operations_entry_id"])]
        if actor_user is not None and not can_access_operations_line(actor_user, line):
            raise OperationsValidationError("PO not found or not available to your account.")
        expected_version = str(row.get("updated_at") or "").strip()
        current_version = line.updated_at.isoformat() if line.updated_at is not None else ""
        if not expected_version or expected_version != current_version:
            raise OperationsEditConflict(
                f"Line {line.line_number} was updated by another user after you loaded it. Refresh the PO before saving."
            )
        edit_payload = dict(row.get("changes") or {})
        # This Add/Edit workflow never changes stored PO identity or historical Line Number.
        edit_payload.pop("po_number", None)
        edit_payload.pop("line_number", None)
        if "po_type_id" in edit_payload:
            edit_payload["po_type_id"] = classification["proposed_types"][int(line.id)]
        if not edit_payload:
            continue
        if expected_version:
            edit_payload["updated_at"] = expected_version
        changes = update_operations_line(
            line, edit_payload, actor_id=actor_id,
            reason=str(row.get("reason") or classification["reason"] or ""), allow_unchanged=True,
            _classification_reviewed=True, _po_type_records=classification["type_records"],
            _locked_order=order,
        )
        if changes:
            updated.append(line)

    if type_change is not None:
        for line in header_lines:
            changes = update_operations_line(line,
                {"po_type_id": classification["proposed_types"][int(line.id)], "updated_at": line.updated_at.isoformat()},
                actor_id=actor_id, reason=classification["reason"],
                allow_unchanged=True, _classification_reviewed=True,
                _po_type_records=classification["type_records"], _locked_order=order)
            if changes and line not in updated:
                updated.append(line)

    if currency_changed:
        previous_currency = order.currency
        order.currency = proposed_currency
        add_audit_event(
            module="operations", action="operations_po_currency_updated",
            summary=f"PO {po_number} currency was updated.",
            entity_type="operations_order", entity_id=order.id,
            reference=order.operations_ref, actor_id=actor_id,
            metadata={"before": previous_currency, "after": proposed_currency,
                      "reason": str(currency_change["reason"]).strip(),
                      "po_number": po_number},
        )

    created: list[OperationsOrderLine] = []
    if raw_new:
        # Lock all existing line identities while deriving the next human sequence.
        line_numbers = list(db.session.execute(
            select(OperationsOrderLine.line_number)
            .where(OperationsOrderLine.operations_order_id == order.id)
            .order_by(OperationsOrderLine.id)
            .with_for_update()
        ).scalars())
        numeric = [int(str(value)) for value in line_numbers if str(value or "").isdigit()]
        next_number = (((max(numeric) // 10) + 1) * 10) if numeric else 10
        common_keys = (
            "area", "type", "po_type_id", "facility_name", "facility_type_id", "delivery_mode", "hospital", "delivery_location", "moh_code", "hospital_code", "hospital_internal_po",
            "tender", "remarks", "supervisor_user_id", "salesman_user_id",
        )
        common = {key: payload.get(key) for key in common_keys if key in payload}
        for index, row in enumerate(raw_new, start=1):
            if not isinstance(row, dict):
                raise OperationsValidationError(f"New Line {index}: invalid Product row.")
            line_number = f"{next_number:05d}"
            while line_number in {str(value) for value in line_numbers}:
                next_number += 10
                line_number = f"{next_number:05d}"
            if row.get("line_number"):
                line_number = required_text(row.get("line_number"), "PO Line Number", max_length=80)
                if line_number in {str(value) for value in line_numbers}:
                    raise OperationsValidationError(f"PO Line {line_number} already exists.")
            create_payload = {**common, **row, "po_number": po_number, "line_number": line_number}
            create_payload["po_type_mode"] = entry_mode(payload)
            selected_type = classification["new_types"][index - 1]
            create_payload["po_type_id"] = selected_type.id if selected_type else None
            line = create_operations_line(create_payload, actor_id=actor_id,
                _po_type_records=classification["type_records"])
            created.append(line)
            line_numbers.append(line_number)
            next_number += 10

    if classification["changed_ids"] or classification["flag_changed"]:
        previous_flag = bool(order.marketplace_asn_po)
        order.marketplace_asn_po = classification["marketplace_asn_po"]
        add_audit_event(module="operations", action="operations_po_classification_updated",
            summary=f"PO {po_number} commercial classification or invoice workflow was updated.",
            entity_type="operations_order", entity_id=order.id, reference=order.operations_ref,
            actor_id=actor_id, metadata={"po_number": po_number,
                "affected_line_ids": sorted({str(identity) for identity in classification["changed_ids"]} |
                    {str(row["id"]) for row in (classification_impact or {}).get("affected_lines", [])}),
                "previous_marketplace_asn_po": previous_flag, "marketplace_asn_po": order.marketplace_asn_po,
                "reason": classification["reason"], "classification_impact": classification_impact})

    closed_changed = False
    if closure_change:
        from .closure import set_po_closed
        actor = db.session.get(User, actor_id)
        closed_changed = set_po_closed(order, payload["po_closed"], actor=actor,
            expected_version=payload.get("closed_version"), reason=payload.get("closure_reason"))
    if not updated and not created and not closed_changed and not currency_changed and not classification["flag_changed"]:
        return {"mode":"unchanged", "created":[], "updated":[], "order":order, "closed_changed":False,
            "classification_header_lines": header_lines}
    order.updated_by = actor_id
    order.updated_at = utcnow()
    return {"mode": "updated", "created": created, "updated": updated, "order": order, "closed_changed": closed_changed, "currency_changed": currency_changed,
        "classification_impact": classification_impact, "classification_header_lines": [*header_lines, *created]}

def transfer_operations_sales_assignment(
    line: OperationsOrderLine,
    *,
    target_salesman_user_id,
    actor_user: User,
    reason: str | None = None,
) -> OperationsSalesTransfer:
    """Immediately transfer one active Operations line to an authorized Salesman.

    The caller must lock ``line`` first and owns commit/rollback. Only Sales
    assignment fields change; PO, quantity, Booking, Inventory and delivery data
    are untouched.
    """
    if not line.is_active:
        raise OperationsValidationError("This Operations line is no longer active.")
    if not can_access_operations_line(actor_user, line):
        raise OperationsValidationError("This Operations line is outside your authorized Sales scope.")
    try:
        target_id = int(str(target_salesman_user_id or "").strip())
    except (TypeError, ValueError):
        raise OperationsValidationError("Select an active Salesman to transfer this line to.") from None
    if target_id <= 0:
        raise OperationsValidationError("Select an active Salesman to transfer this line to.")
    if line.salesman_user_id is not None and target_id == int(line.salesman_user_id):
        raise OperationsValidationError("Select a different Salesman. The current Salesman cannot be the transfer target.")

    target_profile = sales_transfer_target_for_user(actor_user, line, target_id)
    if target_profile is None:
        raise OperationsValidationError("The selected Salesman is not an active available Salesman.")

    # The transfer target has already been constrained by
    # sales_transfer_targets_for_user(). Resolve the target's current normalized
    # hierarchy directly instead of using the normal edit-assignment resolver,
    # because that resolver intentionally pins a Salesman editing his own line to
    # himself and would block this dedicated transfer workflow.
    salesman_user_id = int(target_profile.user_id)
    from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import assignment_supervisor_id
    supervisor_user_id = int(assignment_supervisor_id(target_profile) or 0)
    if supervisor_user_id <= 0:
        raise OperationsValidationError("The selected Salesman's Reporting Supervisor is not valid.")
    supervisor_profile = db.session.execute(
        select(SalesProfile).join(User, User.id == SalesProfile.user_id).where(
            SalesProfile.user_id == supervisor_user_id,
            SalesProfile.sales_role == "SUPERVISOR",
            SalesProfile.active.is_(True),
            User.is_active.is_(True),
            User.access_status == "ACTIVE",
        )
    ).scalar_one_or_none()
    if supervisor_profile is None:
        raise OperationsValidationError("The selected Salesman's Reporting Supervisor is not active.")
    salesman_name = target_profile.display_name
    supervisor_name = supervisor_profile.display_name

    old_salesman_id = int(line.salesman_user_id) if line.salesman_user_id else None
    old_salesman_name = str(line.med_rep or "")
    old_supervisor_id = int(line.supervisor_user_id) if line.supervisor_user_id else None
    old_supervisor_name = str(line.supervisor or "")
    note = clean_text(reason, max_length=1000)
    if not note:
        raise OperationsValidationError("Transfer Remark is required.")
    now = utcnow()
    transfer = OperationsSalesTransfer(
        operations_entry_id=int(line.id),
        from_salesman_user_id=old_salesman_id,
        to_salesman_user_id=int(salesman_user_id),
        requested_by_user_id=int(actor_user.id),
        reason=note,
        created_at=now,
    )
    db.session.add(transfer)

    line.salesman_user_id = int(salesman_user_id)
    line.supervisor_user_id = int(supervisor_user_id)
    line.med_rep = salesman_name
    line.supervisor = supervisor_name
    line.updated_at = now
    db.session.flush()

    add_audit_event(
        module="operations",
        action="operations_sales_assignment_transferred",
        summary=f"Operations line {line.line_number} on PO {line.order.external_po_number} transferred from {old_salesman_name or old_salesman_id or 'Unassigned'} to {salesman_name}.",
        entity_type="operations_sales_transfer",
        entity_id=transfer.id,
        reference=line.order.operations_ref,
        metadata={
            "operations_entry_id": int(line.id),
            "po_number": line.order.external_po_number,
            "line_number": line.line_number,
            "from_salesman_user_id": old_salesman_id,
            "from_salesman": old_salesman_name,
            "to_salesman_user_id": int(salesman_user_id),
            "to_salesman": salesman_name,
            "old_supervisor_user_id": old_supervisor_id,
            "old_supervisor": old_supervisor_name,
            "new_supervisor_user_id": int(supervisor_user_id),
            "new_supervisor": supervisor_name,
            "actor_user_id": int(actor_user.id),
            "reason": note,
        },
        actor_id=int(actor_user.id),
    )
    return transfer


def _audit_value(value):
    if isinstance(value, Decimal):
        return f"{value:.3f}"
    if isinstance(value, date):
        return value.isoformat()
    return value


def update_operations_line(line: OperationsOrderLine, payload: dict, *, actor_id: int, reason: str, allow_unchanged: bool = False,
                           _classification_reviewed: bool = False, _po_type_records=None, _locked_order=None) -> list[dict]:
    reason = str(reason or "").strip()
    if len(reason) > 1000:
        raise OperationsValidationError("Remarks must be at most 1,000 characters.")
    if not line.is_active:
        raise OperationsValidationError("This Operations line has already been removed.")
    if "marketplace_asn_po" in payload:
        raise OperationsValidationError("Change ASN PO through Edit PO and review the affected invoices before saving.")
    if "po_type_id" in payload:
        from SIERRA_HEALTHCARE.app.modules.po_types.presentation import parse_type_id
        if parse_type_id(payload.get("po_type_id")) != line.po_type_id and not _classification_reviewed:
            raise OperationsValidationError("Change PO Type through Edit PO and review the affected invoice workflows before saving.")
    if "type" in payload and clean_text(payload.get("type"), max_length=180) != line.type:
        raise OperationsValidationError("Use the actual PO Type selection in Edit PO; the historical Type snapshot cannot be overwritten.")
    if {'quantity','invoiced_qty'} & set(payload) and payload.get('quantity_version'):
        from .quantity_corrections import correction_context,context_version
        context=correction_context([line.id],lock=True)[int(line.id)]
        if payload['quantity_version']!=context_version(line,context):
            raise OperationsEditConflict('Quantities, invoices, DOE or commitments changed. Reload and review before saving.')
    if "quantity" in payload:
        from .editor_validation import normalize_quantity
        try:
            payload = {**payload, "quantity": normalize_quantity(payload["quantity"])}
        except ValueError as exc:
            raise OperationsValidationError(str(exc)) from None
        if payload["quantity"] != line.quantity:
            if line.order.is_closed:
                raise OperationsValidationError("This PO is closed. Reopen it through the PO Closed control before changing quantities.")
            if line.is_cancelled and payload.get("line_cancelled") is not False:
                raise OperationsValidationError("This PO Line is cancelled. Reactivate it before changing its quantity.")
    # New location edits must be based on the exact row that was reviewed.
    # Existing integrations that omit this new field retain their old contract.
    expected_version = str(payload.get("updated_at") or "").strip()
    location_changed = ("delivery_location" in payload and
        clean_text(payload.get("delivery_location"), max_length=300) != line.delivery_location)
    current_version = line.updated_at.isoformat() if line.updated_at is not None else ""
    if (location_changed and not expected_version) or (expected_version and expected_version != current_version):
        raise OperationsEditConflict("Another user updated this PO Line. Refresh and review the current values before saving.")
    if "line_cancelled" in payload:
        if not expected_version:
            raise OperationsValidationError("Reload the PO before changing Line Cancelled.")
        from .line_cancellation import validate_line_cancellation
        validate_line_cancellation(line, payload["line_cancelled"], actor_id=actor_id)
    amounts = None
    entry_fields = {'line_type','price_wo_vat','vat_rate','entry_value','adjustment_value','adjustment_description','vat_amount'}
    # Quantity-only/historical corrections must not force a legacy unknown VAT rate.
    # Penalties always validate their zero-quantity invariant.
    if entry_fields.intersection(payload) or line.line_type == 'PENALTY':
        amounts = _entry_amounts(payload,current=line)
    from SIERRA_HEALTHCARE.app.modules.historical_openings.models import HistoricalOpening
    # Sales-only edits do not need an extra historical-quantity lookup.
    if 'item_id' in payload and str(payload.get('item_id') or '') != str(line.item_id or ''):
        from .fulfillment_models import SalesDOEEntry
        if db.session.scalar(select(SalesDOEEntry.id).where(SalesDOEEntry.operations_order_line_id == line.id).limit(1)):
            raise OperationsValidationError('An Item with DOE history cannot be reassigned. Preserve its canonical fulfilment history.')
    has_opening = (db.session.execute(select(HistoricalOpening.id).where(
        HistoricalOpening.operations_line_id == line.id)).scalar_one_or_none()
        if 'item_id' in payload or 'quantity' in payload else None)
    if has_opening:
        from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
        if payload.get('item_id') and int(payload['item_id']) != int(line.item_id or 0):
            raise OperationsValidationError('A line with historical invoicing cannot be reassigned to another Item.')
    po_number = required_text(payload.get("po_number", line.order.external_po_number), "PO Number", max_length=120)
    line_number = required_text(payload.get("line_number", line.line_number), "Line Number", max_length=80)
    order = _locked_order
    if order is None:
        order = db.session.execute(
            select(OperationsOrder).where(OperationsOrder.id == line.operations_order_id).with_for_update()
        ).scalar_one()
    elif order.id != line.operations_order_id:
        raise OperationsValidationError("The reviewed PO Line does not belong to the locked PO.")

    changes: list[dict] = []
    if po_number != order.external_po_number:
        other_order = db.session.execute(
            select(OperationsOrder.id).where(
                OperationsOrder.external_po_number == po_number,
                OperationsOrder.id != order.id,
            ).limit(1)
        ).scalar_one_or_none()
        if other_order is not None:
            raise OperationsValidationError("That PO Number already exists. Changing it here would merge two Operations orders.")
        line_count = db.session.execute(
            select(func.count(OperationsOrderLine.id)).where(OperationsOrderLine.operations_order_id == order.id)
        ).scalar_one()
        changes.append({"field": "PO Number", "old": order.external_po_number, "new": po_number, "affected_lines": int(line_count or 0)})
        order.external_po_number = po_number

    if line_number != line.line_number:
        duplicate = db.session.execute(
            select(OperationsOrderLine.id).where(
                OperationsOrderLine.operations_order_id == order.id,
                OperationsOrderLine.line_number == line_number,
                OperationsOrderLine.id != line.id,
            ).limit(1)
        ).scalar_one_or_none()
        if duplicate is not None:
            raise OperationsValidationError("This PO Number + Line Number already exists.")
        changes.append({"field": "Line Number", "old": line.line_number, "new": line_number})
        line.line_number = line_number

    if "item_id" in payload and str(payload.get("item_id") or "").strip():
        item = resolve_active_item(payload.get("item_id"))
        from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_item
        if is_delivery_cost_item(item) and not delivery_cost_allowed(db.session.get(User, actor_id)):
            raise OperationsValidationError("The selected Item is not available to your account.")
        if line.item_id != item.id:
            changes.append({"field": "Product", "old": line.product_description, "new": item.item_name, "item_id": item.id})
            line.item_id = item.id
            line.item_code = item.item_code
            line.product_description = item.item_name
            line.item_type = item.item_type

    if "supervisor_user_id" in payload or "salesman_user_id" in payload:
        def _submitted_id(name):
            raw = str(payload.get(name) or "").strip()
            return int(raw) if raw.isdigit() else None
        submitted_supervisor = _submitted_id("supervisor_user_id")
        submitted_salesman = _submitted_id("salesman_user_id")
        # Keep historical blocked/removed assignments intact when an authorized
        # Staff user edits an unrelated field. Only a real assignment change
        # must resolve against the currently active Sales selector pool.
        if submitted_supervisor != line.supervisor_user_id or submitted_salesman != line.salesman_user_id:
            assignment = _sales_assignment_values(payload, actor_id=actor_id)
            for field, label in (("supervisor_user_id", "Supervisor"), ("salesman_user_id", "Salesman"), ("supervisor", "Supervisor Name"), ("med_rep", "Salesman Name")):
                new_value = assignment[field]
                old_value = getattr(line, field)
                if old_value != new_value:
                    changes.append({"field": label, "old": old_value, "new": new_value})
                    setattr(line, field, new_value)

    if "po_type_id" in payload:
        if _po_type_records is not None:
            from .po_classification import assigned_type
            po_type = assigned_type(payload.get("po_type_id"), _po_type_records, current_id=line.po_type_id,
                label=f"PO Line {line.line_number}")
        else:
            po_type = _po_type_assignment(payload.get("po_type_id"), current_id=line.po_type_id)
        new_id = po_type.id if po_type else None
        if new_id != line.po_type_id:
            changes.append({"field": "PO Type", "old": line.po_type_id, "new": new_id})
            line.po_type_id = new_id
            line.po_type = po_type

    for field, new_value in _classification_values(payload, current=line).items():
        if getattr(line, field) != new_value:
            changes.append({"field": {"facility_type_id": "Facility Type", "facility_name": "Facility Name", "delivery_mode": "Delivery Mode"}[field], "old": getattr(line, field), "new": new_value})
            setattr(line, field, new_value)
            if field == "facility_type_id":
                db.session.expire(line, ["facility_type"])

    text_specs = {
        "area": ("Area", 180), "type": ("Type", 180), "hospital": ("Delivery Type", 300),
        "delivery_location": ("Delivery Location", 300),
        "moh_code": ("MOH Code", 160), "hospital_code": ("Hospital Code", 160),
        "hospital_internal_po": ("Hospital Internal PO", 180), "tender": ("Tender", 180),
        "remarks": ("Remarks", None),
    }
    for field, (label, max_length) in text_specs.items():
        if field not in payload:
            continue
        new_value = clean_text(payload.get(field), max_length=max_length)
        old_value = getattr(line, field)
        if old_value != new_value:
            changes.append({"field": label, "old": old_value, "new": new_value})
            setattr(line, field, new_value)

    for field, label in (("schedule_date", "Schedule Date"),):
        if field not in payload:
            continue
        new_value = parse_date(payload.get(field), label)
        old_value = getattr(line, field)
        if old_value != new_value:
            changes.append({"field": label, "old": _audit_value(old_value), "new": _audit_value(new_value)})
            setattr(line, field, new_value)

    if {'quantity','invoiced_qty'} & set(payload):
        from .quantity_corrections import apply_popup_correction, QuantityCorrectionError
        if 'invoiced_qty' in payload and 'imported_remaining_qty' in payload:
            raise OperationsValidationError('Use one historical correction workflow at a time.')
        try:
            db.session.flush()
            plan=apply_popup_correction(line,payload,actor=db.session.get(User,actor_id),reason=reason,
                expected_version=None)
        except ValueError as exc:
            raise OperationsValidationError(str(exc)) from None
        if plan.old_ordered!=plan.ordered:
            changes.append({'field':'Ordered Qty','old':plan.old_ordered,'new':plan.ordered})
        if plan.old_invoiced!=plan.invoiced or plan.old_overlap!=plan.overlap:
            changes.append({'field':'Invoiced Qty','old':plan.old_invoiced,'new':plan.invoiced,
                'historical_overlap':plan.overlap})
        if plan.changed:
            changes.append({'field':'Remaining Qty','old':plan.old_remaining,'new':plan.remaining})
            sync_operations_quantities(line)

    if amounts is not None:
        for field, label, new_value in (
            ('price_wo_vat','Price W/O VAT',amounts.unit_price),
            ('vat_rate','VAT %',amounts.vat_rate),
            ('price_w_vat','Price W VAT',amounts.unit_price_with_vat),
            ('adjustment_value','Penalty Value',amounts.adjustment_value),
            ('adjustment_description','Penalty Description',amounts.adjustment_description),
        ):
            old_value=getattr(line,field)
            if old_value != new_value:
                changes.append({'field':label,'old':_audit_value(old_value),'new':_audit_value(new_value)})
                setattr(line,field,new_value)
        if line.line_type == 'PENALTY' and line.item_id is None:
            line.product_description=amounts.adjustment_description
    opening_result = _manual_opening(line,payload,actor_id=actor_id,reason=reason)
    if opening_result is not None and not opening_result.get('unchanged'):
        changes.append({'field':'Historical opening Remaining','new':payload['imported_remaining_qty'],
                        'opening_version':opening_result.get('version')})

    if "line_cancelled" in payload and payload["line_cancelled"] != line.is_cancelled:
        validate_line_cancellation(line, payload["line_cancelled"], actor_id=actor_id)
        changes.append({"field": "Line Cancelled", "old": line.is_cancelled, "new": payload["line_cancelled"]})
        line.is_cancelled = payload["line_cancelled"]

    if not changes:
        if allow_unchanged:
            return []
        raise OperationsValidationError("No changes were detected.")

    # Update Date is system-controlled. Set updated_at only after a real change
    # has been validated; a failed transaction rolls this timestamp back too.
    line.updated_at = utcnow()
    order.updated_by = actor_id
    sales_changes = [change for change in changes if change.get("field") in {"Supervisor", "Salesman", "Supervisor Name", "Salesman Name"}]
    if sales_changes:
        add_audit_event(
            module="operations",
            action="sales_assignment_updated",
            summary=f"Sales assignment updated for Operations PO {order.external_po_number} line {line.line_number}.",
            entity_type="operations_order_line",
            entity_id=line.id,
            reference=order.operations_ref,
            metadata={"po_number": order.external_po_number, "line_number": line.line_number, "reason": reason, "changes": sales_changes},
            actor_id=actor_id,
        )
    add_audit_event(
        module="operations",
        action="operations_line_updated",
        summary=f"Operations PO {order.external_po_number} line {line.line_number} was updated.",
        entity_type="operations_order_line",
        entity_id=line.id,
        reference=order.operations_ref,
        metadata={"po_number": order.external_po_number, "line_number": line.line_number, "reason": reason, "changes": changes},
        actor_id=actor_id,
    )
    return changes


def remove_operations_line(line: OperationsOrderLine, *, actor_id: int, reason: str) -> None:
    reason = required_text(reason, "Reason", max_length=1000)
    if not line.is_active:
        raise OperationsValidationError("This Operations line has already been removed.")
    line.is_active = False
    line.removed_at = utcnow()
    line.removed_by = actor_id
    line.removal_reason = reason
    line.order.updated_by = actor_id
    if line.order.marketplace_asn_po:
        from sqlalchemy.orm import joinedload
        from .po_classification import is_marketplace_type
        remaining_lines = list(db.session.scalars(select(OperationsOrderLine).where(
            OperationsOrderLine.operations_order_id == line.operations_order_id,
            OperationsOrderLine.id != line.id, OperationsOrderLine.is_active.is_(True),
            OperationsOrderLine.line_type == "NORMAL", OperationsOrderLine.item_id.is_not(None))
            .options(joinedload(OperationsOrderLine.po_type))))
        if not any(is_marketplace_type(row.po_type) for row in remaining_lines):
            # Removed lines retain their invoice snapshots/history; this only
            # removes obsolete parent intent for any future new product lines.
            line.order.marketplace_asn_po = False
            add_audit_event(module="operations", action="operations_po_classification_updated",
                summary="ASN PO cleared after the last Marketplace product line was removed.",
                entity_type="operations_order",entity_id=line.operations_order_id,
                reference=line.order.operations_ref,actor_id=actor_id,
                metadata={"po_number":line.order.external_po_number,"affected_line_ids":[str(line.id)],
                    "previous_marketplace_asn_po":True,"marketplace_asn_po":False,"reason":reason,
                    "invoice_workflows_preserved":True})
    add_audit_event(
        module="operations",
        action="operations_line_removed",
        summary=f"Operations line ID {line.id} was removed from active Sales Orders.",
        entity_type="operations_order_line",
        entity_id=line.id,
        reference=line.order.operations_ref,
        metadata={
            "id": int(line.id),
            "po_number": line.order.external_po_number,
            "line_number": line.line_number,
            "product": line.item.item_name if line.item is not None else line.product_description,
            "reason": reason,
        },
        actor_id=actor_id,
    )
