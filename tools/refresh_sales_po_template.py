"""Refresh the current approved Sales PO XLSX asset without replacing its design.

Run from any directory: python tools/refresh_sales_po_template.py
Uses only openpyxl and the canonical contract; no application/DB initialization.
The seed must already have the complete current headers. No legacy fallback.
"""
from copy import copy
from pathlib import Path
import runpy

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = runpy.run_path(str(ROOT / 'SIERRA_HEALTHCARE/app/modules/operations/sales_po_template_contract.py'))


def refresh():
    path = CONTRACT['template_path']()
    wb = load_workbook(path)
    ws = wb.active
    if wb.sheetnames != ['PO'] or tuple(c.value for c in ws[1]) != CONTRACT['HEADERS']:
        raise ValueError('Restore the approved current workbook before refreshing; no old-layout fallback is permitted.')
    if any(c.value is not None for row in ws.iter_rows(min_row=2) for c in row):
        raise ValueError('A blank template is required; business rows will never be overwritten.')
    # Preserve the approved 38-column design and derive its end from the contract.
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{get_column_letter(CONTRACT["COLUMN_COUNT"])}101'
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
                 'on_hold', 'booked', 'doe_qty', 'doe_unit_price_difference',
                 'doe_value', 'stock_availability_qty', 'total_price', 'total_price_delivered',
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
        'remaining': 'Optional absolute historical Remaining correction, validated against current invoices, physical delivery, DOE and active commitments. Leave blank for automatic recalculation.',
        'nupco_code': 'Optional for existing PO/Line updates. If supplied, must match the linked Item. New normal lines require a valid canonical Item.',
        'line_status': 'Active or Cancelled. New lines default to Active. Existing blank/omitted status means No Change. Release active Booking/Holding quantities before cancellation.',
        'po_status': 'Active or Inactive (case-insensitive). One header status for all PO lines; contradictory explicit values are rejected. Resolve Bookings/Holds/pending deliveries before inactivation. New POs default to Active; existing blank or absent means No Change. [CLEAR] is not allowed.',
        'supervisor': 'Use an authorized canonical Sales account; Supervisor and Med Rep must remain a valid pair.',
        'med_rep': 'Use an authorized canonical Sales account; Supervisor and Med Rep must remain a valid pair.',
    }
    border = Border(bottom=Side(style='hair', color='D9E2EC'))
    for col, (heading, field) in enumerate(CONTRACT['HEADER_FIELDS'], 1):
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
        col = get_column_letter(CONTRACT['FIELD_KEYS'].index(field) + 1)
        validation = DataValidation(type='list', formula1='"' + choices + '"', allow_blank=True)
        # The server also accepts normalized case and [CLEAR]
        # for Delivery Mode. Suggestions must not prevent these valid inputs.
        validation.showErrorMessage = False
        validation.showDropDown = False
        validation.showInputMessage = True
        validation.promptTitle = CONTRACT['HEADERS'][CONTRACT['FIELD_KEYS'].index(field)]
        validation.prompt = prompt
        ws.add_data_validation(validation)
        validation.add(f'{col}2:{col}100001')
    CONTRACT['validate_template_workbook'](wb)
    wb.save(path)
    wb.close()
    print(f'Updated {path.name}: one PO worksheet, {len(CONTRACT["HEADERS"])} columns, AJ Penalty Description, AK Line Status, AL PO Status.')


if __name__ == '__main__':
    refresh()
