from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BookingColumn:
    key: str
    label: str
    default_visible: bool = False
    always_visible: bool = False
    numeric: bool = False
    filter_type: str = "text"
    width_px: int = 120


BOOKING_TABLE_COLUMNS: tuple[BookingColumn, ...] = (
    BookingColumn("asn_ref", "Booking Ref", True, width_px=155),
    BookingColumn("invoice_number", "Invoice Number", True, width_px=180),
    BookingColumn("operations_id", "Operations ID", False, numeric=True, filter_type="number", width_px=120),
    BookingColumn("po_number", "PO Number", True, width_px=145),
    BookingColumn("line_number", "Line Number", True, width_px=110),
    BookingColumn("nupco_code", "NUPCO Trade Code", False, width_px=135),
    BookingColumn("item_code", "Item Code", False, width_px=130),
    BookingColumn("product_name", "Product Name", True, width_px=290),
    BookingColumn("area", "Area", True, width_px=140),
    BookingColumn("type", "Type", True, width_px=125),
    BookingColumn("booked_qty", "Booked Quantity", True, numeric=True, filter_type="number", width_px=120),
    BookingColumn("batch", "Batch", True, width_px=240),
    BookingColumn("delivery_date", "Delivery Date", True, filter_type="date", width_px=150),
    BookingColumn("remarks", "Remarks", True, width_px=260),
    BookingColumn("created_date", "Created Date", False, filter_type="date", width_px=150),
    BookingColumn("allocation_status", "Stock Allocation Status", False, filter_type="allocation_status", width_px=165),
    BookingColumn("transfer_ref", "Transfer Out Ref", False, width_px=165),
    BookingColumn("status", "Status", True, True, filter_type="status", width_px=118),
)

BOOKING_DEFAULT_COLUMN_KEYS = tuple(column.key for column in BOOKING_TABLE_COLUMNS if column.default_visible)
BOOKING_CHOOSER_COLUMNS = BOOKING_TABLE_COLUMNS
