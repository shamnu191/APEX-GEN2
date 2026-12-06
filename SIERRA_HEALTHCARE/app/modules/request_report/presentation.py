"""Code-owned display definitions; no business records or derived balances."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


def _column(key, label, width=140, *, numeric=False, visible=True, wrap=False):
    return dict(key=key, label=label, default_width=width, default_min_width=width, min_width=48,
                max_width=900, default_visible=visible, required=False,
                fixed_position=False, default_alignment="right" if numeric else "left",
                wrap_allowed=wrap, sortable=False, format="number" if numeric else "text")


COLUMNS = (
    _column("request_reference", "Request Reference", 175),
    _column("request_type", "Request Type", 145),
    _column("request_date", "Request Date", 112),
    _column("po_number", "PO Number", 138),
    _column("po_line", "PO Line", 80),
    _column("item_name", "Item Name", 300, wrap=True),
    _column("item_code", "Item Code", 115),
    _column("nupco_code", "NUPCO Code", 130),
    _column("requested_qty", "Requested Qty", 105, numeric=True),
    _column("sales_representative", "Sales Representative", 165, wrap=True),
    _column("requested_by", "Requested By", 150, wrap=True),
    _column("request_frequency", "Request Frequency", 145),
    _column("delivery_date", "Delivery Date", 112),
    _column("delivery_status", "Delivery Status", 160),
    _column("invoice_number", "Invoice Number", 165, wrap=True),
    _column("transfer_out_reference", "Transfer Out Reference", 190, wrap=True),
    _column("customer_name", "Customer Name", 200, visible=False, wrap=True),
    _column("area", "Area", 130, visible=False),
    _column("facility_name", "Facility Name", 220, visible=False, wrap=True),
    _column("delivery_mode", "Delivery Mode", 135, visible=False),
    _column("request_datetime", "Original Request Date and Time", 185, visible=False),
    _column("requester_attribution_source", "Requester Attribution Source", 185, visible=False, wrap=True),
    _column("approved_covered_qty", "Approved Covered Qty", 125, numeric=True, visible=False),
    _column("booked_qty", "Booked Qty", 105, numeric=True, visible=False),
    _column("delivered_covered_qty", "Delivered Covered Qty", 130, numeric=True, visible=False),
    _column("physical_delivery_qty", "Actual Physical Delivery Qty", 150, numeric=True, visible=False),
    _column("returned_qty", "Returned Qty", 110, numeric=True, visible=False),
    _column("outstanding_delivery_qty", "Outstanding Delivery Qty", 145, numeric=True, visible=False),
    _column("transferred_by", "Transferred By", 175, visible=False, wrap=True),
    _column("transfer_out_date", "Transfer Out Date", 150, visible=False, wrap=True),
    _column("transfer_return_reference", "Transfer Return Reference", 180, visible=False, wrap=True),
    _column("delivery_note_number", "Delivery Note Number", 175, visible=False, wrap=True),
    _column("repeat_count", "Repeat Count", 95, numeric=True, visible=False),
    _column("po_request_count", "PO Request Count", 115, numeric=True, visible=False),
    _column("po_line_request_count", "PO Line Request Count", 125, numeric=True, visible=False),
    _column("review_remarks", "Review Remarks", 260, visible=False, wrap=True),
    _column("cancellation_remarks", "Cancellation Remarks", 260, visible=False, wrap=True),
    _column("not_delivered_remarks", "Not Delivered Remarks", 260, visible=False, wrap=True),
)

SUMMARY_FIELDS = (
    ("total_requests", "Total Requests"),
    ("repeated_requests", "Repeated Requests"),
    ("pending_delivery", "Pending Delivery"),
    ("delivered", "Delivered"),
    ("partially_delivered", "Partially Delivered"),
    ("review", "Review"),
    ("not_delivered", "Not Delivered"),
    ("cancelled", "Cancelled"),
)

REQUEST_TYPES = ("PO Delivery", "Celiac", "Private / Cash", "ASN", "Direct Transfer Out")
DELIVERY_STATUSES = (
    "Pending Approval", "Pending Warehouse Response", "Pending Requester Acceptance",
    "Pending Delivery", "Delivered", "Partially Delivered", "Returned", "Partially Returned",
    "Review", "Not Delivered", "Cancelled", "Rejected", "Expired",
)

TEXT_FILTERS = (
    ("sales_representative", "Sales Representative"), ("requested_by", "Requested By"),
    ("transferred_by", "Transferred By"), ("area", "Area"), ("facility_name", "Facility Name"),
    ("po_number", "PO Number"), ("po_line", "PO Line"), ("item_name", "Item Name"),
    ("item_code", "Item Code"), ("nupco_code", "NUPCO Code"), ("invoice_number", "Invoice Number"),
    ("asn_number", "ASN Number"), ("delivery_request_reference", "Delivery Request Reference"),
    ("transfer_out_reference", "Transfer Out Reference"),
)
FILTER_KEYS = frozenset({key for key, _ in TEXT_FILTERS} | {
    "q", "request_type", "request_reference", "request_date_from", "request_date_to",
    "delivery_date_from", "delivery_date_to", "delivery_status", "request_frequency",
    "sales_representative_id", "requested_by_id", "transferred_by_id", "customer_name",
    "po_id", "po_line_id",
})
QUANTITY_KEYS = frozenset(c["key"] for c in COLUMNS if c["format"] == "number")


def display_value(value, key=""):
    """Format display values without coercing authoritative BIGINT identities."""
    if value is None or value == "":
        return "—"
    if key in QUANTITY_KEYS:
        try:
            number = Decimal(str(value))
            if not number.is_finite():
                return "—"
            text = format(number, ",f")
            return text.rstrip("0").rstrip(".") if "." in text else text
        except (InvalidOperation, TypeError, ValueError):
            return str(value)
    if isinstance(value, datetime):
        return value.strftime("%d-%m-%Y, %I:%M %p")
    if isinstance(value, date):
        return value.strftime("%d-%m-%Y")
    if key in {"request_date", "delivery_date", "request_datetime"}:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed.strftime("%d-%m-%Y, %I:%M %p" if key == "request_datetime" else "%d-%m-%Y")
        except ValueError:
            pass
    return str(value)


def export_value(row, column):
    value = row.get(column["key"])
    if value is None:
        return None
    if column["format"] == "number":
        # Quantities are actual Excel numbers, not preformatted strings.
        return Decimal(str(value)) if value != "" else None
    return value if isinstance(value, (date, datetime)) else str(value)
