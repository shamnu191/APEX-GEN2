"""Canonical Sales PO upload/download/export format (APEX 0274).

The matching export supplies read-only business values. The downloadable blank
upload template shares its exact headers. DOE inputs are reviewed absolute
targets posted through the canonical append-only DOE ledger; penalty summaries
and booking/stock fields remain read-only. INVOICED QTY is an authorized absolute historical correction. Delivery Mode and Facility Type are valid
Excel inputs, resolved using the existing canonical line fields and Facility Types Master Data.
"""
from io import BytesIO
from pathlib import Path

TEMPLATE_VERSION = "0274"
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
    ("DOE Unit Price Difference", "doe_unit_price_difference"),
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
EXPORT_FORMAT = "sales_po_38_columns_0240"
assert len(HEADERS) == 38 and len({name.casefold() for name in HEADERS}) == 38
assert len(set(FIELD_KEYS)) == COLUMN_COUNT

REFERENCE_ONLY_REVISED_FIELDS = frozenset({
    "penalty_report_description",
})


def template_path() -> Path:
    return Path(__file__).resolve().parent / "assets" / TEMPLATE_FILENAME


def validate_template_workbook(workbook):
    """Reject an obsolete/corrupt generated template; never fall back to legacy.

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


def build_template_workbook():
    """One deterministic, portable workbook definition; no reads or filesystem writes."""
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    wb=Workbook();ws=wb.active;ws.title=SHEET_NAME;ws.append(HEADERS)
    for index,(heading,field) in enumerate(HEADER_FIELDS,1):
        cell=ws.cell(1,index);cell.font=Font(name='Calibri',size=11,bold=True,color='FFFFFF')
        cell.fill=PatternFill('solid',fgColor='245677')
        cell.alignment=Alignment(vertical='center',wrap_text=True)
        ws.column_dimensions[get_column_letter(index)].width=32 if field in {'product_description','remarks','penalty_report_description'} else 20
    ws.row_dimensions[1].height=42
    # Preserve the approved 38-column design and derive its end from the contract.
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{get_column_letter(COLUMN_COUNT)}101'
    ws.print_title_rows = '1:1'
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    money = {'price_wo_vat', 'price_w_vat', 'doe_unit_price_difference', 'doe_value',
             'total_price', 'total_price_delivered', 'total_price_remaining'}
    quantities = {'quantity', 'invoiced_qty', 'remaining', 'on_hold', 'booked', 'doe_qty'}
    dates = {'schedule_date', 'update_date'}
    reference = {'item_type', 'item_code', 'product_description', 'price_w_vat',
                 'on_hold', 'booked', 'stock_availability_qty', 'total_price', 'total_price_delivered',
                 'total_price_remaining', 'update_date', 'penalty_report_description'}
    identifiers = {'po_number', 'line_number', 'nupco_code', 'item_code', 'moh_code', 'hospital_code',
                   'hospital_internal_po', 'tender'}
    details = {
        'delivery_mode': 'NUPCO WH or HOSPITAL WH; case and repeated whitespace are normalized.',
        'facility_name': 'Facility Name is independent text (up to 200 characters), separate from Area and Facility Type.',
        'facility_type': 'Use an assignable Master Data > Facility Types name, such as MODA. Matching ignores case and repeated whitespace.',
        'schedule_date': 'Use DD-MM-YYYY or DD-MM-YY, for example 30-11-2026 or 30-11-26. [CLEAR] deliberately clears the date.',
        'update_date': 'System-controlled date displayed as DD-MM-YYYY; DD-MM-YY is also accepted as a reference check.',
        'invoiced_qty': 'Absolute effective Invoiced Qty target. Missing or blank = No Change. Zero = explicit correction. Real invoices, DOE and active commitments are protected. Existing opening corrections require Admin.',
        'vat_rate': 'Use 0% or 15%. New normal lines require an explicit rate. Existing-line blank means No Change.',
        'quantity': 'New normal lines require QTY. Existing-line changes must satisfy canonical commitments; zero is a value.',
        'doe_qty': 'Absolute Delivery on Expense quantity. Blank means No Change; 0 requests an authorized audited reversal. Identical uploads never add the same DOE quantity twice.',
        'doe_unit_price_difference': 'DOE Unit Price Difference in SAR, with up to 3 decimal places. Required for a first positive DOE quantity. Blank preserves the existing rate. Mixed historical rates require transaction-specific correction in Sales PO details.',
        'doe_value': 'Optional check: DOE Quantity multiplied by DOE Unit Price Difference. Leave blank for automatic calculation. Existing mixed-rate totals retain their actual historical aggregate.',
        'remaining': 'Optional absolute historical Remaining correction, validated against current invoices, physical delivery, DOE and active commitments. Leave blank for automatic recalculation.',
        'nupco_code': 'Enter a Trade Code or NUPCO Code. Include Item Code if the identifier is shared. For existing lines, the identifier must match the linked item.',
        'line_status': 'Active or Cancelled. New lines default to Active. Existing blank/omitted status means No Change. Release active Booking/Holding quantities before cancellation.',
        'po_status': 'Active or Inactive (case-insensitive). One header status for all PO lines; contradictory explicit values are rejected. Resolve Bookings/Holds/pending deliveries before inactivation. New POs default to Active; existing blank or absent means No Change. [CLEAR] is not allowed.',
        'supervisor': 'Use an authorized canonical Sales account; Supervisor and Med Rep must remain a valid pair.',
        'med_rep': 'Use an authorized canonical Sales account; Supervisor and Med Rep must remain a valid pair.',
    }
    border = Border(bottom=Side(style='hair', color='D9E2EC'))
    for col, (heading, field) in enumerate(HEADER_FIELDS, 1):
        fmt = ('#,##0.000;[Red](#,##0.000);0.000' if field in money else
               '#,##0;[Red](#,##0);0' if field in quantities else
               'dd-mm-yyyy' if field in dates else '0%' if field == 'vat_rate' else '@')
        ws.column_dimensions[get_column_letter(col)].number_format = fmt
        note = ('Required identification. ' if field in {'po_number', 'line_number'} else
                'Reference only: leave blank on upload; existing business values are not overwritten. ' if field in reference else
                'Optional existing-line update: omitted or blank means No Change. ')
        if field in identifiers:
            note += 'Enter as Text to preserve leading zeros. '
        note += details.get(field, 'Use the established ERP value; optional text/assignment fields support [CLEAR].' if field not in reference | identifiers else '')
        ws.cell(1, col).comment = Comment(note, 'APEX GEN2')
        for row in range(2, 102):
            cell = ws.cell(row, col)
            cell.number_format = fmt
            cell.font = Font(name=ws.cell(1, col).font.name, size=10, color='243B53')
            cell.alignment = Alignment(vertical='top', horizontal='right' if field in money | quantities | {'vat_rate'} else 'left', wrap_text=True)
            cell.border = border
            cell.fill = PatternFill('solid', fgColor='F7FAFC' if row % 2 == 0 else 'FFFFFF')
    # Keep a single PO sheet. Lists with known fixed values need no hidden sheet.
    ws.data_validations.dataValidation = []
    for field, choices, prompt in (
        ('delivery_mode', 'NUPCO WH,HOSPITAL WH', 'Blank means No Change. [CLEAR] removes the assignment.'),
        ('vat_rate', '0%,15%', 'Use 0% or 15%; blank preserves an existing rate.'),
        ('line_status', 'Active,Cancelled', 'New lines default to Active; existing blank preserves status.'),
        ('po_status', 'Active,Inactive', 'One consistent PO status. Blank means No Change.'),
    ):
        col = get_column_letter(FIELD_KEYS.index(field) + 1)
        validation = DataValidation(type='list', formula1='"' + choices + '"', allow_blank=True)
        # The server also accepts normalized case and [CLEAR]
        # for Delivery Mode. Suggestions must not prevent these valid inputs.
        validation.showErrorMessage = False
        validation.showDropDown = False
        validation.showInputMessage = True
        validation.promptTitle = HEADERS[FIELD_KEYS.index(field)]
        validation.prompt = prompt
        ws.add_data_validation(validation)
        validation.add(f'{col}2:{col}100001')
    validate_template_workbook(wb)
    return wb


def template_bytes() -> BytesIO:
    """Validate the generated response bytes, not an unrelated or cached file."""
    from openpyxl import load_workbook
    out=BytesIO();workbook=build_template_workbook()
    try:workbook.save(out)
    finally:workbook.close()
    out.seek(0);check=load_workbook(out,keep_links=False)
    try:validate_template_workbook(check)
    finally:check.close()
    out.seek(0)
    return out
