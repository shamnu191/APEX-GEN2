"""0179 read-only current-page report: line summary plus canonical batch detail.

Both sheets are built in one pass over the SAME server-validated page snapshot.
This module never queries or writes inventory/bookings and is separate from ASN.
"""
from datetime import date
from decimal import Decimal
import re
from . import rules

LINE_HEADERS = ["PO Number", "PO Line Number", "Item Name", "Item Code", "NUPCO Code", "Area",
                "Schedule Date", "PO Line Remaining Quantity", "Eligible Available Quantity",
                "Proposed Auto Allocation Quantity", "Coverage (%)", "Minimum PO Coverage (%)",
                "Distribution (%)", "Provisional Allocation Status", "Qty to Book", "Shortfall", "Booking Reference", "Delivery Date"]
BATCH_HEADERS = ["PO Number", "PO Line Number", "Item Name", "Item Code", "NUPCO Code", "Area",
                 "Schedule Date", "PO Line Remaining Quantity", "Total Auto Allocation Quantity",
                 "Batch Number", "MFG Date", "EXP Date", "Warehouse", "Storage Location",
                 "Batch Eligible Available Quantity", "Proposed Allocated Quantity From This Batch", "Line Coverage (%)",
                 "Qty to Book", "Minimum PO Coverage (%)", "Distribution (%)", "Booking Reference", "Delivery Date", "Allocation Status"]
STATUS = "PROVISIONAL — NOT YET BOOKED"


def text(value):
    value = str(value if value is not None else "")
    return "'" + value if value[:1] in {"=", "+", "-", "@"} else value


def day(value):
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise rules.AllocationError("An allocation date is invalid. Recalculate before exporting.") from None


def units(value, label, *, positive=False):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
        raise rules.AllocationError(f"{label} is missing or invalid. Recalculate before exporting.")
    result = int(value)
    if positive and result <= 0:
        raise rules.AllocationError(f"{label} must be positive. Recalculate before exporting.")
    return result


def worksheet_specs(rows, entries=None, *, maximum=rules.PAGE_SIZE):
    """Validate/reconcile a bounded current page; do not derive another FEFO plan.

    A canonical placement stays distinct if a receipt spans several locations.
    This preserves each warehouse/location and its true available quantity,
    rather than grouping different physical stock merely by printed batch name.
    Line totals deliberately repeat on batch rows and must NOT be summed.
    """
    if not rows or len(rows) > maximum:
        raise rules.AllocationError(f"Export requires funded eligible PO lines (maximum {maximum}).")
    summaries, batches = [], []
    seen_lines, positions, position_totals = set(), {}, {}
    strategy = None
    for row in rows:
        lid = rules.identity(row.get("id"), "PO line")
        item = rules.identity(row.get("item_id"), "Item")
        if lid in seen_lines:
            raise rules.AllocationError("A duplicate PO line cannot be exported.")
        seen_lines.add(lid)
        qty = units(row.get("qty"), "Proposed Auto Allocation Quantity", positive=True)
        remaining = units(row.get("remaining"), "PO Line Remaining Quantity", positive=True)
        available = units(row.get("available"), "Eligible Available Quantity")
        minimum = rules.minimum_coverage(row.get("minimum_coverage"))
        distribution = rules.distribution_percent(row.get("distribution_percent"))
        rules.validate_percentage_pair(minimum, distribution)
        if minimum is None and distribution is None:
            raise rules.AllocationError("An allocation percentage strategy is required before exporting.")
        current_strategy = (rules.coverage_text(minimum), distribution)
        if strategy is not None and current_strategy != strategy:
            raise rules.AllocationError("Exported lines must belong to the same allocation strategy.")
        strategy = current_strategy
        if not row.get("eligible") or qty > remaining or qty > available or not rules.sufficient(qty, remaining, minimum):
            raise rules.AllocationError("An unfunded or invalid line cannot be included in the allocation-page export.")
        try:
            coverage = Decimal(str(row["coverage"]))
        except Exception as error:
            raise rules.AllocationError("The allocation coverage is missing or invalid.") from error
        expected = (Decimal(qty) * 100 / Decimal(remaining)).quantize(Decimal("0.01"))
        if not coverage.is_finite() or coverage != expected:
            raise rules.AllocationError("The displayed allocation coverage does not reconcile. Recalculate before exporting.")
        identity = [text(row.get("po_number")), text(row.get("line_number")), text(row.get("item_name")),
                    text(row.get("item_code")), text(row.get("nupco")), text(row.get("area")), day(row.get("schedule_date"))]
        summaries.append(identity + [remaining, available, qty, coverage, minimum,
                                     Decimal(distribution) if distribution is not None else None, STATUS,
                                     units(row.get("requested_qty") or row["qty"], "Qty to Book"), units(row.get("shortfall", "0"), "Shortfall"),
                                     text((entries or {}).get(str(row["id"]), {}).get("reference")), day((entries or {}).get(str(row["id"]), {}).get("delivery_date"))])
        batch_total, seen_positions = 0, set()
        for batch in row.get("batches", []):
            position = rules.identity(batch.get("allocation_id"), "Stock position")
            receipt = rules.identity(batch.get("inventory_id"), "Batch receipt")
            batch_item = rules.identity(batch.get("item_id"), "Batch Item")
            location = rules.identity(batch.get("location_id"), "Batch Location")
            batch_qty = units(batch.get("qty"), "Proposed batch quantity", positive=True)
            batch_available = units(batch.get("available_qty"), "Batch eligible availability", positive=True)
            if position in seen_positions or batch_item != item or batch_qty > batch_available:
                raise rules.AllocationError("The batch identity, quantity or placement does not reconcile with its PO line.")
            seen_positions.add(position)
            metadata = (receipt, item, location, batch.get("warehouse_id"), batch.get("batch"),
                        batch.get("mfg_date"), batch.get("exp_date"), batch_available)
            if position in positions and positions[position] != metadata:
                raise rules.AllocationError("A canonical stock position has inconsistent metadata.")
            positions[position] = metadata
            position_totals[position] = position_totals.get(position, 0) + batch_qty
            if position_totals[position] > batch_available:
                raise rules.AllocationError("The proposed batch quantity exceeds its eligible shared stock budget.")
            batch_total += batch_qty
            batches.append(identity + [remaining, qty, text(batch.get("batch")), day(batch.get("mfg_date")),
                day(batch.get("exp_date")), text(batch.get("warehouse")), text(batch.get("location")),
                batch_available, batch_qty, coverage, units(row.get("requested_qty") or row["qty"], "Qty to Book"), minimum,
                Decimal(distribution) if distribution is not None else None,
                text((entries or {}).get(str(row["id"]), {}).get("reference")), day((entries or {}).get(str(row["id"]), {}).get("delivery_date")), STATUS])
        if batch_total != qty:
            raise rules.AllocationError("The exported FEFO batches do not match the proposed PO line quantity.")

    widths = {"PO Number": 20, "PO Line Number": 16, "Item Name": 36, "Item Code": 20, "NUPCO Code": 23,
              "Area": 20, "Schedule Date": 18, "PO Line Remaining Quantity": 20, "Eligible Available Quantity": 20,
              "Proposed Auto Allocation Quantity": 22, "Coverage (%)": 16, "Minimum PO Coverage (%)": 21,
              "Distribution (%)": 18, "Provisional Allocation Status": 31, "Total Auto Allocation Quantity": 22,
              "Batch Number": 22, "MFG Date": 18, "EXP Date": 18, "Warehouse": 17, "Storage Location": 27,
              "Qty to Book": 18, "Shortfall": 16, "Booking Reference": 22, "Delivery Date": 18, "Allocation Status": 32,
              "Batch Eligible Available Quantity": 23, "Proposed Allocated Quantity From This Batch": 25, "Line Coverage (%)": 18}
    identifiers = ["PO Number", "PO Line Number", "Item Code", "NUPCO Code", "Batch Number", "Booking Reference"]
    return [{"name": name, "headers": list(headers), "rows": data,
             "report_name": STATUS + " — " + name, "typed_value_formats": True,
             "text_columns": identifiers, "wrap_columns": ["Item Name", "Storage Location", "Provisional Allocation Status"],
             "column_widths": widths}
            for name, headers, data in (("PO Line Allocation", LINE_HEADERS, summaries),
                                       ("Batch Allocation", BATCH_HEADERS, batches))]


def format_workbook(stream):
    """Bounded layout-only OOXML polish, using the unchanged ERP Excel writer.

    Set readable fixed row heights and merge the existing metadata value bands.
    Preserve exact values, native dates, numeric types, styles, filters and panes.
    """
    from copy import deepcopy
    from tempfile import SpooledTemporaryFile
    from zipfile import ZipFile
    import xml.etree.ElementTree as ET
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    tag = lambda name: "{" + ns + "}" + name
    ET.register_namespace("", ns)
    output = SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
    try:
        stream.seek(0)
        with ZipFile(stream, "r") as original:
            replacement = {}
            styles = ET.fromstring(original.read("xl/styles.xml"))
            formats = styles.find(tag("cellXfs"))
            if formats is None:
                raise rules.AllocationError("Allocation workbook styles are unavailable.")
            style_cache = {}
            def body_style(old, *, numeric=False, wrap=False, number_format=None):
                key = (old, numeric, wrap, number_format)
                if key not in style_cache:
                    node = deepcopy(formats[int(old)])
                    if number_format is not None:
                        node.set("numFmtId", str(number_format)); node.set("applyNumberFormat", "1")
                    alignment = node.find(tag("alignment"))
                    if alignment is None:
                        alignment = ET.SubElement(node, tag("alignment"))
                    alignment.set("horizontal", "right" if numeric else "left")
                    alignment.set("vertical", "center"); alignment.set("wrapText", "1" if wrap else "0")
                    node.set("applyAlignment", "1")
                    style_cache[key] = str(len(formats)); formats.append(node)
                return style_cache[key]
            for number, last in ((1, "R"), (2, "W")):
                path = f"xl/worksheets/sheet{number}.xml"
                sheet = ET.fromstring(original.read(path))
                for row in sheet.findall("./" + tag("sheetData") + "/" + tag("row")):
                    row_number = int(row.get("r"))
                    height = 44 if row_number in (4, 8) or row_number >= 9 else None
                    if height:
                        row.set("ht", str(height)); row.set("customHeight", "1")
                    if row_number >= 9:
                        identifiers = {"A", "B", "D", "E"} | ({"J", "U"} if number == 2 else {"Q"})
                        numbers = {"H", "I", "J", "K", "L", "M", "O", "P"} if number == 1 else {"H", "I", "O", "P", "Q", "R", "S", "T"}
                        dates = {"G"} | ({"K", "L", "V"} if number == 2 else {"R"})
                        percentages = {"K", "L", "M"} if number == 1 else {"Q", "S", "T"}
                        wrapped = {"C", "F", "N"} | ({"W"} if number == 2 else set())
                        for cell in row.findall(tag("c")):
                            column = re.match(r"[A-Z]+", cell.get("r", "")).group()
                            number_format = 49 if column in identifiers else 2 if column in percentages else None
                            cell.set("s", body_style(cell.get("s", "0"), numeric=column in numbers or column in dates,
                                wrap=column in wrapped, number_format=number_format))
                merges = sheet.find(tag("mergeCells"))
                if merges is None:
                    merges = ET.Element(tag("mergeCells"))
                    following = {tag(name) for name in ("phoneticPr", "conditionalFormatting", "dataValidations",
                        "hyperlinks", "printOptions", "pageMargins", "pageSetup", "headerFooter", "rowBreaks", "colBreaks",
                        "customProperties", "cellWatches", "ignoredErrors", "smartTags", "drawing", "legacyDrawing",
                        "legacyDrawingHF", "picture", "oleObjects", "controls", "webPublishItems", "tableParts", "extLst")}
                    sheet.insert(next((i for i, child in enumerate(sheet) if child.tag in following), len(sheet)), merges)
                for ref in (f"B4:{last}4",):
                    if not any(node.get("ref") == ref for node in merges):
                        ET.SubElement(merges, tag("mergeCell"), {"ref": ref})
                merges.set("count", str(len(merges)))
                replacement[path] = ET.tostring(sheet, encoding="utf-8")
            formats.set("count", str(len(formats)))
            replacement["xl/styles.xml"] = ET.tostring(styles, encoding="utf-8")
            with ZipFile(output, "w") as final:
                for member in original.infolist():
                    final.writestr(member, replacement.get(member.filename, original.read(member.filename)))
        output.seek(0)
        return output
    except Exception:
        output.close()
        raise
    finally:
        stream.close()
