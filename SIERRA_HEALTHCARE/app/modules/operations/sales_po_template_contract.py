"""Canonical Sales PO upload/download/export format (APEX 0239).

The matching export supplies read-only business values. The downloadable blank
upload template shares its exact headers but cannot directly post DOE/penalties,
booking/stock fields. INVOICED QTY is an authorized absolute historical correction. Delivery Mode and Facility Type are valid
Excel inputs, resolved using the existing canonical line fields and Facility Types Master Data.
"""
from io import BytesIO
from pathlib import Path

TEMPLATE_VERSION = "0239"
TEMPLATE_FILENAME = "Sales_PO_38_Column_Template.xlsx"
SHEET_NAME = "PO"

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
    ("QTY", "quantity"),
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
    ("Line Status", "line_status"),
    ("PO Status", "po_status"),
)
HEADERS = tuple(name for name, _ in HEADER_FIELDS)
FIELD_KEYS = tuple(key for _, key in HEADER_FIELDS)
COLUMN_COUNT = len(HEADERS)
EXPORT_FORMAT = "sales_po_38_columns_0239"
assert len(HEADERS) == 38 and len({name.casefold() for name in HEADERS}) == 38
assert len(set(FIELD_KEYS)) == COLUMN_COUNT

REFERENCE_ONLY_REVISED_FIELDS = frozenset({
    "doe_unit_price_difference", "doe_value", "penalty_report_description",
})


def template_path() -> Path:
    return Path(__file__).resolve().parent / "assets" / TEMPLATE_FILENAME


def validate_template_workbook(workbook):
    """Reject an obsolete/corrupt bundled template; never fall back to legacy.

    This is only for the complete blank download. User partial-update uploads
    continue to use smart_columns.patch_header_mapping and its two IDs.
    """
    if workbook.sheetnames != [SHEET_NAME]:
        raise ValueError("The Sales PO template must contain exactly one PO worksheet.")
    sheet = workbook[SHEET_NAME]
    if sheet.max_column != COLUMN_COUNT or tuple(cell.value for cell in sheet[1]) != HEADERS:
        raise ValueError("The Sales PO template does not match the approved 38-column contract.")
    if sheet.freeze_panes != "A2" or sheet.auto_filter.ref != "A1:AL101":
        raise ValueError("The Sales PO template is missing the current freeze panes or filter.")
    return sheet


def template_bytes() -> BytesIO:
    """Read and verify the exact bytes served by every template entry point."""
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    from xml.etree.ElementTree import ParseError
    from zipfile import BadZipFile

    content = template_path().read_bytes()
    try:
        workbook = load_workbook(BytesIO(content), keep_links=False)
    except (BadZipFile, InvalidFileException, ParseError, KeyError) as exc:
        raise ValueError("The bundled Sales PO workbook cannot be read.") from exc
    try:
        validate_template_workbook(workbook)
    finally:
        workbook.close()
    return BytesIO(content)
