"""Three reconciled projections of the SAME reviewed or committed sources."""
from datetime import date
from decimal import Decimal
import re
from . import rules, presentation

LINE_HEADERS = ["PO Number", "PO Line Number", "Item Name", "Item Code", "NUPCO Code", "Schedule Date",
    "Current PO Remaining Qty", "Excel Requested Qty to Book", "Proposed Allocation Qty", "Unfunded Requested Qty",
    "Coverage (%)", "Minimum PO Coverage (%)", "Distribution (%)", "Allocation Status", "Booking Reference", "Delivery Date"]
BATCH_HEADERS = ["PO Number", "PO Line Number", "Item Name", "Item Code", "NUPCO Code", "Batch Number", "MFG", "EXP",
    "Allocated Quantity", "Coverage (%)", "Booking Reference"]
LOCATION_HEADERS = ["PO Number", "PO Line Number", "Item Name", "Item Code", "Batch Number", "MFG", "EXP",
    "Warehouse", "Storage Location", "Inventory Reference", "Inventory Receipt/Lot ID", "Inventory Allocation/Source ID",
    "Allocated Quantity", "Booking Reference"]
STATUS = "PROVISIONAL — NOT YET BOOKED"
COMMITTED = "COMMITTED — BOOKED"


def text(value):
    value = str(value if value is not None else "")
    return "'" + value if value[:1] in {"=", "+", "-", "@"} else value


def day(value):
    if value in (None, ""): return None
    if value == presentation.MULTIPLE_DATES: return value
    if isinstance(value, date): return value
    try: return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise rules.AllocationError("An allocation date is invalid. Recalculate before exporting.") from None


def worksheet_specs(rows, entries=None, *, maximum=rules.PAGE_SIZE, provisional=True):
    if not rows or len(rows) > maximum:
        raise rules.AllocationError(f"Select between 1 and {maximum} PO lines for this allocation report.")
    presentation.validate_sources(rows)
    summaries, batches, locations = [], [], []
    strategy = None
    for source_row in rows:
        row = presentation.present(source_row)
        qty, remaining = presentation.units(row["qty"]), presentation.units(row["remaining"])
        requested = presentation.units(row["requested_qty"]) if row.get("requested_qty") is not None else None
        minimum = rules.minimum_coverage(row.get("minimum_coverage"))
        distribution = rules.distribution_percent(row.get("distribution_percent"))
        if provisional:
            rules.validate_percentage_pair(minimum, distribution)
            if minimum is None and distribution is None:
                raise rules.AllocationError("An allocation percentage strategy is required before exporting.")
            current = (minimum, distribution)
            if strategy is not None and current != strategy:
                raise rules.AllocationError("These lines belong to different allocation strategies. Recalculate before exporting.")
            strategy = current
            if (qty > remaining or (requested is not None and qty > requested) or
                (qty > 0 and (not row.get("eligible") or not rules.sufficient(qty, remaining, minimum)))):
                raise rules.AllocationError(presentation.RECONCILIATION_ERROR)
        expected = (Decimal(qty) * 100 / Decimal(remaining)).quantize(Decimal("0.01")) if remaining else Decimal("0")
        try: coverage = Decimal(str(row["coverage"]))
        except Exception: raise rules.AllocationError(presentation.RECONCILIATION_ERROR) from None
        if not coverage.is_finite() or coverage != expected:
            raise rules.AllocationError(presentation.RECONCILIATION_ERROR)
        entry = (entries or {}).get(str(row["id"]), {})
        reference, delivery = text(entry.get("reference")), day(entry.get("delivery_date"))
        identity = [text(row.get(k)) for k in ("po_number", "line_number", "item_name", "item_code", "nupco")]
        summaries.append(identity + [day(row.get("schedule_date")), remaining, requested, qty,
            requested - qty if requested is not None else None, coverage, minimum,
            Decimal(distribution) if distribution is not None else None,
            row["allocation_status"] if provisional else COMMITTED, reference, delivery])
        groups = presentation.batch_rows(row)
        for batch in groups:
            batches.append(identity + [text(batch["batch"]), day(batch["mfg_date"]), day(batch["exp_date"]),
                int(batch["qty"]), coverage, reference])
        for batch in row.get("batches", []):
            locations.append(identity[:4] + [text(batch["batch"]), day(batch.get("mfg_date")), day(batch.get("exp_date")),
                text(batch.get("warehouse")), text(batch.get("location")), text(batch.get("inventory_reference")),
                text(batch["inventory_id"]), text(batch["allocation_id"]), int(batch["qty"]), reference])
    widths = {"PO Number": 20, "PO Line Number": 16, "Item Name": 35, "Item Code": 18, "NUPCO Code": 22,
        "Schedule Date": 18, "Current PO Remaining Qty": 21, "Excel Requested Qty to Book": 24,
        "Proposed Allocation Qty": 23, "Unfunded Requested Qty": 24, "Coverage (%)": 17,
        "Minimum PO Coverage (%)": 24, "Distribution (%)": 19, "Allocation Status": 31,
        "Booking Reference": 23, "Delivery Date": 19, "Batch Number": 24, "MFG": 28, "EXP": 28,
        "Allocated Quantity": 21, "Warehouse": 18, "Storage Location": 29, "Inventory Reference": 24,
        "Inventory Receipt/Lot ID": 26, "Inventory Allocation/Source ID": 29}
    identifiers = ["PO Number", "PO Line Number", "Item Code", "NUPCO Code", "Batch Number", "Booking Reference",
                   "Inventory Reference", "Inventory Receipt/Lot ID", "Inventory Allocation/Source ID"]
    status = STATUS if provisional else COMMITTED
    return [{"name": name, "headers": headers, "rows": data, "report_name": status + " — " + name,
             "typed_value_formats": True, "text_columns": identifiers,
             "wrap_columns": ["Item Name", "Storage Location", "Allocation Status", "MFG", "EXP"], "column_widths": widths}
            for name, headers, data in (("Allocation Summary", LINE_HEADERS, summaries),
                                       ("Batch Allocation", BATCH_HEADERS, batches),
                                       ("Location Allocation", LOCATION_HEADERS, locations))]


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
            for number, last in ((1, "P"), (2, "K"), (3, "N")):
                path = f"xl/worksheets/sheet{number}.xml"
                sheet = ET.fromstring(original.read(path))
                for row in sheet.findall("./" + tag("sheetData") + "/" + tag("row")):
                    row_number = int(row.get("r"))
                    height = 44 if row_number in (4, 8) or row_number >= 9 else None
                    if height:
                        row.set("ht", str(height)); row.set("customHeight", "1")
                    if row_number >= 9:
                        identifiers = {1: {"A", "B", "D", "E", "O"}, 2: {"A", "B", "D", "E", "F", "K"}, 3: {"A", "B", "D", "E", "J", "K", "L", "N"}}[number]
                        numbers = {1: {"G", "H", "I", "J", "K", "L", "M"}, 2: {"I", "J"}, 3: {"M"}}[number]
                        dates = {1: {"F", "P"}, 2: {"G", "H"}, 3: {"F", "G"}}[number]
                        percentages = {1: {"K", "L", "M"}, 2: {"J"}, 3: set()}[number]
                        wrapped = {1: {"C", "N"}, 2: {"C", "F", "G", "H"}, 3: {"C", "E", "H", "I"}}[number]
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
