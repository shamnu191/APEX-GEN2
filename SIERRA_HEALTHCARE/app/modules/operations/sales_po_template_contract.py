"""Canonical 37-column Sales PO upload/download format (APEX 0209).

The matching export supplies read-only business values. The downloadable blank
upload template shares its exact headers but cannot directly post DOE/penalties,
booking/invoice/stock fields or edit Facility Type/Delivery Mode assignments.
Those changes use their existing authorized ERP workflows.
"""
from pathlib import Path

HEADERS = (
    "PO Number", "Line Number", "Tender", "Hospital Internal PO", "Item Type",
    "NUPCO Code", "Item Code", "Product Name", "Area", "PO Type",
    "Delivery Mode", "Facility Name", "Facility Type", "Schedule Date", "Price", "VAT %",
    "Price With VAT", "QTY", "Delivered", "REMAINING QTY", "ON HOLD QTY",
    "BOOKED QTY", "INVOICED QTY", "DOE Quantity", "DOE Unit Price Deffernce",
    "DOE Value", "Stock Availability", "Total PO Price", "Total Delivered Price",
    "Total Remaining Price", "MOH Code", "Hospital Code", "Update Date",
    "Remarks", "Supervisor", "Med Rep", "Penalty Description",
)

# Exact additional/renamed column headings accepted by the established
# partial-update upload parser; all older official headings remain valid.
# The Penalty Description heading needs special revised-layout disambiguation:
# legacy PENALTY lines have an editable adjustment_description, while the
# revised report's column AJ is a history summary that must never post one.
HEADER_FIELDS = (
    ("PO Number", "po_number"), ("Line Number", "line_number"),
    ("Tender", "tender"), ("Hospital Internal PO", "hospital_internal_po"),
    ("Item Type", "item_type"), ("NUPCO Code", "nupco_code"),
    ("Item Code", "item_code"), ("Product Name", "product_description"),
    ("Area", "area"), ("PO Type", "po_type"),
    ("Delivery Mode", "delivery_mode"), ("Facility Name", "facility_name"), ("Facility Type", "facility_type"),
    ("Schedule Date", "schedule_date"), ("Price", "price_wo_vat"),
    ("VAT %", "vat_rate"), ("Price With VAT", "price_w_vat"),
    ("QTY", "quantity"), ("Delivered", "delivered"),
    ("REMAINING QTY", "remaining"), ("ON HOLD QTY", "on_hold"),
    ("BOOKED QTY", "booked"), ("INVOICED QTY", "invoiced_qty"),
    ("DOE Quantity", "doe_qty"),
    ("DOE Unit Price Deffernce", "doe_unit_price_difference"),
    ("DOE Value", "doe_value"),
    ("Stock Availability", "stock_availability_qty"),
    ("Total PO Price", "total_price"),
    ("Total Delivered Price", "total_price_delivered"),
    ("Total Remaining Price", "total_price_remaining"),
    ("MOH Code", "moh_code"), ("Hospital Code", "hospital_code"),
    ("Update Date", "update_date"), ("Remarks", "remarks"),
    ("Supervisor", "supervisor"), ("Med Rep", "med_rep"),
    ("Penalty Description", "penalty_report_description"),
)
assert tuple(name for name, _ in HEADER_FIELDS) == HEADERS
assert len(HEADERS) == 37 and len({name.casefold() for name in HEADERS}) == 37

REFERENCE_ONLY_REVISED_FIELDS = frozenset({
    "doe_unit_price_difference", "doe_value", "penalty_report_description",
})


def template_path() -> Path:
    return Path(__file__).resolve().parent / "assets" / "Sales_PO_37_Column_Template.xlsx"
