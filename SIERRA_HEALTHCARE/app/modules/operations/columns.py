from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("Asia/Riyadh")


def _whole_qty(value) -> int:
    return max(0, int(value or 0))


def _canonical_qty_parts(line):
    quantity = _whole_qty(getattr(line, "quantity", 0))
    on_hold = _whole_qty(getattr(line, "on_hold", 0))
    booked = _whole_qty(getattr(line, "booked", 0))
    delivered = _whole_qty(getattr(line, "delivered", 0))
    from .tracking_quantities import remaining_qty_value
    remaining = remaining_qty_value(quantity,getattr(line,'tracking_invoiced_qty',0),booked,on_hold,
        getattr(line,'tracking_doe_qty',0),getattr(line,'opening_delivered_qty',0),
        getattr(line,'historical_remaining_adjustment',0),getattr(line,'opening_invoiced_overlap_qty',0),delivered,getattr(line,'tracking_historical_invoiced_qty',0))
    if getattr(line, "is_cancelled", False):
        remaining = 0
    return quantity, on_hold, booked, delivered, remaining

def _timestamp_business_date(value):
    if value is None:
        return None
    if getattr(value, "tzinfo", None) is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(BUSINESS_TZ).date()


@dataclass(frozen=True)
class OperationsColumn:
    key: str
    label: str
    numeric: bool = False
    quantity: bool = False
    money: bool = False
    date: bool = False
    long_text: bool = False
    width_px: int = 110
    alignment: str = "left"
    default_visible: bool = False
    always_visible: bool = False
    importable: bool = True
    exportable: bool = True
    editable: bool = True
    sortable: bool = True
    searchable: bool = False
    filterable: bool = False
    filter_control_type: str = "none"
    details_section: str = ""
    system: bool = False


# Permanent individual Operations-entry identity. This is the existing
# operations_order_lines.id BIGINT PostgreSQL Identity primary key; it is not
# imported, editable, or derived from PO/Line values.
ID_COLUMN = OperationsColumn(
    "id", "ID", numeric=True, width_px=70, alignment="center",
    default_visible=True, always_visible=True, importable=False, editable=False,
    sortable=True, searchable=False, filterable=True, filter_control_type="number", details_section="system", system=True,
)


# The original 29 business fields remain supported; VAT % extends the current professional business format.
# Table presentation metadata lives here so future typed fields can be added in
# one place and then exposed consistently through the UI/export layers.
OPERATIONS_COLUMNS: tuple[OperationsColumn, ...] = (
    OperationsColumn("po_number", "PO Number", width_px=130, default_visible=True, searchable=True, filterable=True, filter_control_type="text", details_section="order"),
    OperationsColumn("line_number", "Line Number", width_px=96, default_visible=True, searchable=True, filterable=True, filter_control_type="text", details_section="order"),
    OperationsColumn("line_status", "Line Status", width_px=110, default_visible=True, always_visible=True, editable=False, sortable=True, filterable=True, filter_control_type="select", details_section="order"),
    OperationsColumn("po_status", "PO Status", width_px=100, default_visible=False, importable=False, editable=False, sortable=False, filterable=True, filter_control_type="select", details_section="order"),
    OperationsColumn("po_type", "PO Type", width_px=145, default_visible=True, always_visible=True, searchable=True, filterable=True, filter_control_type="po_type", details_section="order"),
    OperationsColumn("delivery_mode", "Delivery Mode", width_px=130, importable=True, sortable=False, details_section="order"),
    OperationsColumn("facility_name", "Facility Name", width_px=195, details_section="order", searchable=True, filterable=True, filter_control_type="text"),
    OperationsColumn("facility_type", "Facility Type", width_px=150, importable=True, editable=False, sortable=False, details_section="order"),
    OperationsColumn("nupco_code", "NUPCO Trade Code", width_px=125, default_visible=True, searchable=True, filterable=True, filter_control_type="text", editable=False, details_section="product"),
    OperationsColumn("item_code", "Item Code", width_px=125, default_visible=True, searchable=True, filterable=True, filter_control_type="text", details_section="product"),
    OperationsColumn("product_description", "Product Name", long_text=True, width_px=300, default_visible=True, searchable=True, filterable=True, filter_control_type="text", details_section="product"),
    OperationsColumn("item_type", "Item Type", width_px=92, default_visible=True, filterable=True, filter_control_type="select", details_section="product"),
    OperationsColumn("area", "Area", width_px=105, default_visible=True, filterable=True, filter_control_type="select", details_section="order"),
    OperationsColumn("hospital", "Delivery Type", width_px=155, default_visible=True, searchable=True, filterable=True, filter_control_type="select", details_section="order"),
    OperationsColumn("delivery_location", "Delivery Location", width_px=200, default_visible=True, searchable=True, filterable=True, filter_control_type="text", details_section="order"),
    OperationsColumn("schedule_date", "Schedule Date", date=True, width_px=176, filterable=True, filter_control_type="date", default_visible=True, details_section="order"),
    OperationsColumn("price_wo_vat", "Price W/O VAT", numeric=True, money=True, width_px=112, alignment="right", filterable=True, filter_control_type="number", details_section="pricing"),
    OperationsColumn("vat_rate", "VAT %", numeric=True, width_px=78, alignment="right", filterable=True, filter_control_type="vat", details_section="pricing"),
    OperationsColumn("price_w_vat", "Price W VAT", importable=False, numeric=True, money=True, width_px=112, alignment="right", filterable=True, filter_control_type="number", editable=False, details_section="pricing"),
    OperationsColumn("quantity", "QUANTITY", numeric=True, quantity=True, width_px=86, alignment="right", default_visible=True, filterable=True, filter_control_type="number", details_section="quantity"),
    OperationsColumn("booked", "BOOKED QUANTITY", numeric=True, quantity=True, width_px=100, alignment="right", default_visible=True, filterable=True, filter_control_type="number", details_section="quantity"),
    OperationsColumn("doe_qty", "DOE Quantity", numeric=True, quantity=True, width_px=105, alignment="right", importable=False, editable=False, sortable=False, details_section="quantity"),
    OperationsColumn("on_hold", "ON HOLD QUANTITY", numeric=True, quantity=True, width_px=104, alignment="right", default_visible=True, filterable=True, filter_control_type="number", details_section="quantity"),
    OperationsColumn("remaining", "REMAINING QUANTITY", numeric=True, quantity=True, width_px=112, alignment="right", default_visible=True, importable=False, editable=False, filterable=True, filter_control_type="number", details_section="quantity"),
    OperationsColumn("invoiced_qty", "INVOICED QUANTITY", numeric=True, quantity=True, width_px=112, alignment="right", default_visible=True, importable=False, editable=False, filterable=True, filter_control_type="number", details_section="quantity"),
    OperationsColumn("stock_availability_qty", "Stock Availability", width_px=200, default_visible=True, importable=False, editable=False, filterable=True, filter_control_type="stock_status", details_section="quantity"),
    OperationsColumn("delivered", "Delivered", numeric=True, quantity=True, width_px=92, alignment="right", default_visible=True, filterable=True, filter_control_type="number", details_section="quantity"),
    OperationsColumn("total_price", "Total Price", numeric=True, money=True, width_px=120, alignment="right", filterable=True, filter_control_type="number", editable=False, details_section="pricing"),
    OperationsColumn("total_price_on_hold", "Total Price On Hold", numeric=True, money=True, width_px=130, alignment="right", filterable=True, filter_control_type="number", editable=False, details_section="pricing"),
    OperationsColumn("total_price_booked", "Total Price Booked", numeric=True, money=True, width_px=132, alignment="right", filterable=True, filter_control_type="number", editable=False, details_section="pricing"),
    OperationsColumn("total_price_delivered", "Total Price Delivered", numeric=True, money=True, width_px=136, alignment="right", filterable=True, filter_control_type="number", editable=False, details_section="pricing"),
    OperationsColumn("total_price_remaining", "Total Price Remaining", numeric=True, money=True, width_px=136, alignment="right", filterable=True, filter_control_type="number", editable=False, details_section="pricing"),
    OperationsColumn("moh_code", "MOH Code", width_px=112, searchable=True, filterable=True, filter_control_type="text", details_section="product"),
    OperationsColumn("hospital_code", "Hospital Code", width_px=118, searchable=True, filterable=True, filter_control_type="text", details_section="product"),
    OperationsColumn("hospital_internal_po", "Hospital Internal PO", width_px=138, searchable=True, filterable=True, filter_control_type="text", details_section="order"),
    OperationsColumn("tender", "Tender", width_px=108, searchable=True, filterable=True, filter_control_type="text", details_section="order"),
    # Legacy physical update_date remains in PostgreSQL for compatibility only.
    # The current operational Update Date is system-controlled from updated_at.
    OperationsColumn("update_date", "Update Date", date=True, width_px=112, filterable=True, filter_control_type="date", importable=False, editable=False, details_section="order"),
    OperationsColumn("remarks", "Remarks", long_text=True, width_px=190, searchable=True, filterable=True, filter_control_type="text", details_section="management"),
    OperationsColumn("supervisor", "Supervisor", width_px=122, searchable=True, filterable=True, filter_control_type="select", details_section="management"),
    OperationsColumn("line_type", "Line Type", width_px=115, default_visible=False, searchable=True, filterable=True, filter_control_type="select", editable=False, details_section="order"),
    OperationsColumn("adjustment_description", "Penalty Description", width_px=210, long_text=True, default_visible=False, importable=False, sortable=False, editable=False, details_section="pricing"),
    OperationsColumn("med_rep", "Med Rep", width_px=122, searchable=True, filterable=True, filter_control_type="select", details_section="management"),
)

EDIT_LINE_COLUMN = OperationsColumn(
    "edit_line", "Action", width_px=96, alignment="center", default_visible=True, always_visible=True,
    importable=False, exportable=False, editable=False, sortable=False, system=True,
)

TABLE_COLUMNS: tuple[OperationsColumn, ...] = (ID_COLUMN,) + OPERATIONS_COLUMNS
BUSINESS_COLUMN_BY_KEY = {column.key: column for column in OPERATIONS_COLUMNS}
TABLE_COLUMN_BY_KEY = {column.key: column for column in TABLE_COLUMNS}
# Backward-compatible business-column alias used by importer/export code.
COLUMN_BY_KEY = BUSINESS_COLUMN_BY_KEY
CANONICAL_COLUMN_KEYS = tuple(column.key for column in OPERATIONS_COLUMNS)
TABLE_COLUMN_KEYS = tuple(column.key for column in TABLE_COLUMNS)
DEFAULT_COLUMN_KEYS = tuple(column.key for column in OPERATIONS_COLUMNS if column.default_visible)


def line_value(line, key: str, *, quantity_snapshot=None):
    # Display callers supply a canonical, immutable batch snapshot. SQLAlchemy
    # query_expression attributes are temporary loader state: a refresh/expiry
    # can discard them even while the real Invoice/Booking/Hold rows still exist.
    # Never interpret that missing state as a zero in list/detail/export output.
    if quantity_snapshot is not None:
        quantity_fields = {
            "quantity": "quantity", "invoiced_qty": "invoiced_qty",
            "booked": "booked_qty", "on_hold": "on_hold_qty",
            "remaining": "remaining_qty", "doe_qty": "doe_qty",
        }
        if key in quantity_fields:
            return getattr(quantity_snapshot, quantity_fields[key])
    if key == "stock_availability_qty":
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import line_stock_coverage
        return line_stock_coverage(line,line_value(line, "remaining", quantity_snapshot=quantity_snapshot)).label
    if key == "id":
        return int(line.id)
    if key == "facility_type":
        return line.facility_type.name if getattr(line, "facility_type", None) is not None else None
    if key == "doe_qty":
        return int(getattr(line, "tracking_doe_qty", None) or 0)
    if key == "po_type":
        return line.po_type.name if getattr(line, "po_type", None) is not None else None
    if key == "po_status":
        return line.order.po_status
    if key == "po_number":
        return line.order.external_po_number
    if key == "nupco_code":
        return line.item.nupco_code if getattr(line, "item", None) is not None else None
    if key == "item_code" and getattr(line, "item", None) is not None:
        return line.item.item_code
    if key == "product_description" and getattr(line, "item", None) is not None:
        return line.item.item_name
    if key == "item_type" and getattr(line, "item", None) is not None:
        return line.item.item_type
    if key == "update_date":
        return _timestamp_business_date(line.updated_at)
    if key == "invoiced_qty":
        return int(getattr(line, "tracking_invoiced_qty", None) or 0)
    if key == "booked":
        loaded = getattr(line, "tracking_booked_qty", None)
        if loaded is not None:
            return int(loaded)
        return _canonical_qty_parts(line)[2]
    if key == "on_hold":
        loaded = getattr(line, "tracking_on_hold_qty", None)
        if loaded is not None:
            return int(loaded)
        return _canonical_qty_parts(line)[1]
    if key == "line_status":
        return "Cancelled" if getattr(line, "is_cancelled", False) else "Active"
    if key == "remaining":
        if getattr(line, "is_cancelled", False):
            return 0
        loaded = getattr(line, "tracking_remaining_qty", None)
        if loaded is not None:
            return int(loaded)
        from .tracking_quantities import remaining_qty_value
        return remaining_qty_value(line.quantity,getattr(line,'tracking_invoiced_qty',0),
            getattr(line,'tracking_booked_qty',0),getattr(line,'tracking_on_hold_qty',0),getattr(line,'tracking_doe_qty',0),
            line.opening_delivered_qty,line.historical_remaining_adjustment,line.opening_invoiced_overlap_qty,line.delivered,getattr(line,'tracking_historical_invoiced_qty',0))
    if key == "delivered":
        return _canonical_qty_parts(line)[3]
    if key in {"total_price_on_hold", "total_price_booked", "total_price_delivered"}:
        qty = {
            "total_price_on_hold": line_value(line, "on_hold", quantity_snapshot=quantity_snapshot),
            "total_price_booked": line_value(line, "booked", quantity_snapshot=quantity_snapshot),
            "total_price_delivered": _canonical_qty_parts(line)[3],
        }[key]
        price = Decimal(getattr(line, "price_w_vat", None) or 0)
        return (price * Decimal(qty)).quantize(Decimal("0.001"))
    if key == "total_price_remaining":
        loaded = getattr(line, "tracking_total_price_remaining", None) if quantity_snapshot is None else None
        if loaded is not None:
            return Decimal(loaded).quantize(Decimal("0.001"))
        price = Decimal(getattr(line, "price_w_vat", None) or 0)
        return (price * Decimal(line_value(line, "remaining", quantity_snapshot=quantity_snapshot))).quantize(Decimal("0.001"))
    if key in {"total_price", "total_price_delivered", "total_price_remaining"}:
        return getattr(line, key)
    return getattr(line, key)


def json_value(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return f"{value:.3f}"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def serialize_line(line, *, quantity_snapshot=None) -> dict:
    data = {key: json_value(line_value(line, key, quantity_snapshot=quantity_snapshot)) for key in CANONICAL_COLUMN_KEYS}
    data.update({
        "id": int(line.id),
        "operations_ref": line.order.operations_ref,
        "po_type_id": int(line.po_type_id) if getattr(line, "po_type_id", None) is not None else None,
        "po_type_active": bool(line.po_type.is_active) if getattr(line, "po_type", None) else None,
        "delivery_mode": line.delivery_mode,
        "facility_type_id": str(line.facility_type_id) if line.facility_type_id is not None else None,
        "facility_type": line.facility_type.name if line.facility_type else None,
        "facility_type_active": bool(line.facility_type.is_active) if line.facility_type else None,
        "operations_order_id": int(line.operations_order_id),
        "item_id": int(line.item_id) if line.item_id is not None else None,
        "supervisor_user_id": int(line.supervisor_user_id) if getattr(line, "supervisor_user_id", None) is not None else None,
        "salesman_user_id": int(line.salesman_user_id) if getattr(line, "salesman_user_id", None) is not None else None,
        "nupco_code": line.item.nupco_code if getattr(line, "item", None) is not None else None,
        "product_name": line.item.item_name if getattr(line, "item", None) is not None else line.product_description,
        "added_date": json_value(_timestamp_business_date(line.created_at)),
        "updated_at": json_value(line.updated_at),
        "is_active": bool(getattr(line, "is_active", True)),
        "invoice_overage": bool(int(line_value(line, "remaining", quantity_snapshot=quantity_snapshot)) < 0),
    })
    return data
