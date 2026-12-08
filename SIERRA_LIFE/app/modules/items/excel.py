"""Four-column Sierra Life Item workbook using existing Aurora Excel styles."""
from io import BytesIO
from openpyxl import Workbook
from SIERRA_LIFE.app.core.excel import (
    TEMPLATE_INPUT_FILL, TEMPLATE_INPUT_ROWS, _helper_sheet, _list_validation,
    _named_range, _template_header,
)


def item_template_bytes(*, suppliers=(), units=()):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Items"
    _template_header(sheet, ["Item Code", "Item Name", "Unit of Measurement", "Supplier Name"])
    supplier_rows = [[str(row.id), row.name] for row in suppliers]
    unit_rows = [[str(row.id), row.code, row.name, row.display, row.kind,
                  f"{row.name} [{row.code}]" if row.kind == "STANDARD" else row.name] for row in units]
    supplier_sheet = _helper_sheet(workbook, "_SUPPLIERS", ["Supplier ID", "Supplier Name"], supplier_rows)
    unit_sheet = _helper_sheet(workbook, "_UNITS", ["Unit ID", "Code", "Name", "Display", "Classification", "Unit Selection"], unit_rows)
    _named_range(workbook, "ACTIVE_SUPPLIERS", supplier_sheet.title, "B", len(supplier_rows) + 1)
    _named_range(workbook, "ACTIVE_UNITS", unit_sheet.title, "F", len(unit_rows) + 1)
    for column, width in {"A": 20, "B": 48, "C": 24, "D": 36}.items():
        sheet.column_dimensions[column].width = width
    for number in range(2, TEMPLATE_INPUT_ROWS + 2):
        for column in range(1, 5):
            cell = sheet.cell(number, column)
            cell.number_format = "@"
            cell.fill = TEMPLATE_INPUT_FILL
    _list_validation(sheet, f"C2:C{TEMPLATE_INPUT_ROWS + 1}", "=ACTIVE_UNITS",
                     title="Unit of Measurement", message="Select the standard name [CODE] or a saved Custom Unit. Unambiguous names and verified aliases are also accepted.")
    _list_validation(sheet, f"D2:D{TEMPLATE_INPUT_ROWS + 1}", "=ACTIVE_SUPPLIERS",
                     title="Supplier Name", message="Select an existing Supplier Master record.")
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output
