from __future__ import annotations

import re
from collections import OrderedDict
from ..items.flavours import stock_code, stock_name
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name


PAGE_WIDTH, PAGE_HEIGHT = A4


def _text(value, fallback: str = "-") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    if not text:
        return fallback
    # Standard ReportLab fonts render Western ERP content reliably. Normalize
    # punctuation that commonly causes inconsistent glyphs in PDF viewers.
    return (
        text.replace("\n", " ").replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2022", "-")
        .replace("\u00a0", " ")
    )


def _safe_html(value, fallback: str = "-") -> str:
    return escape(_text(value, fallback))


def _qty(value) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def _date_only(value) -> str:
    if value is None:
        return "-"
    if hasattr(value, "strftime"):
        try:
            return value.strftime("%d %b %Y")
        except Exception:
            pass
    return _text(value)


def transfer_out_pdf_filename(transfer) -> str:
    ref = re.sub(r"[^A-Za-z0-9_.-]+", "_", _text(getattr(transfer, "transfer_ref", "transfer_out"), "transfer_out"))
    suffix = "Replacement_Transfer" if bool(getattr(transfer, "replacement_mode", False)) else "Transfer_Out"
    return f"{ref}_{suffix}.pdf"


def _delivered_item_rows(transfer) -> list[dict]:
    grouped: OrderedDict[tuple[int, str, str], dict] = OrderedDict()
    for line in getattr(transfer, "lines", []) or []:
        item = getattr(line, "item", None)
        item_id = int(getattr(line, "item_id", 0) or 0)
        item_code = _text(getattr(item, "item_code", None))
        item_name = _text(getattr(item, "item_name", None))
        key = (item_id, item_code, item_name)
        row = grouped.setdefault(key, {"item_code": item_code, "item_name": item_name, "quantity": 0, "returned_qty": 0, "net_qty": 0})
        quantity = int(getattr(line, "quantity", 0) or 0)
        returned = sum(int(getattr(ret, "return_qty", 0) or 0) for ret in (getattr(line, "return_lines", []) or []) if getattr(getattr(ret, "return_transaction", None), "status", "Confirmed") == "Confirmed")
        row["quantity"] += quantity
        row["returned_qty"] += returned
        row["net_qty"] += max(0, quantity - returned)
    return list(grouped.values())


def _transferred_batch_rows(transfer) -> list[dict]:
    """Exact transferred sources, as recorded on each immutable TRO Line.

    No currently available stock lookup occurs: transfers may already have
    been returned, relocated or expired since the historical transaction.
    """
    rows = []
    for line in getattr(transfer, "lines", ()) or ():
        item = getattr(line, "item", None)
        location = getattr(line, "location", None)
        receipt = getattr(line, "inventory_receipt", None)
        if int(getattr(line, 'quantity', 0) or 0) <= 0:
            raise ValueError('The Transfer Out contains a nonpositive historical batch quantity.')
        if receipt is not None and int(getattr(receipt, 'item_id')) != int(getattr(line, 'item_id')):
            raise ValueError('Transfer Out batch Item identity does not match the transferred Item.')
        rows.append({
            'item_code': _text(stock_code(item, getattr(receipt, 'flavour', None)) if item else None),
            'nupco': _text(getattr(item, 'nupco_code', None)),
            'item_name': _text(stock_name(item, getattr(receipt, 'flavour', None)) if item else None),
            'batch': _text(getattr(line, 'batch', None)),
            'mfg_date': _date_only(getattr(line, 'mfg_date', None)),
            'exp_date': _date_only(getattr(line, 'exp_date', None)),
            'location': location_display_name(location) if location is not None else '-',
            'quantity': int(line.quantity),
            'po_ref': _text(getattr(getattr(receipt, 'purchase_order', None), 'po_ref', None)),
        })
    return rows


def _original_item_rows(transfer) -> list[dict]:
    rows: list[dict] = []
    for original in getattr(transfer, "replacement_original_lines", []) or []:
        item = getattr(original, "item", None)
        purchase_order = getattr(original, "purchase_order", None)
        replacement_item = getattr(original, "replacement_item", None)
        rows.append({
            "po_ref": _text(getattr(purchase_order, "po_ref", None)),
            "item_code": _text(getattr(item, "item_code", None)),
            "item_name": _text(getattr(item, "item_name", None)),
            "reference_qty": int(getattr(original, "reference_qty", 0) or 0),
            "replacement_item_code": _text(getattr(replacement_item, "item_code", None)),
            "replacement_item_name": _text(getattr(replacement_item, "item_name", None)),
            "replacement_qty": int(getattr(original, "replacement_qty", 0) or 0) if getattr(original, "replacement_qty", None) is not None else None,
            "collective": getattr(original, "operations_booking_id", None) is not None and getattr(original, "replacement_item_id", None) is None,
        })
    return rows


def _return_rows(transfer) -> list[dict]:
    """Current confirmed return lines with exact Product identity from BIGINT relations."""
    rows = []
    for txn in getattr(transfer, "returns", []) or []:
        if getattr(txn, "status", "Confirmed") != "Confirmed":
            continue
        for line in getattr(txn, "lines", []) or []:
            item = getattr(line, "item", None)
            locations = getattr(line, "locations", []) or []
            location_text = ", ".join(
                location_display_name(getattr(loc, "location", None))
                for loc in locations
                if location_display_name(getattr(loc, "location", None))
            ) or "-"
            rows.append({
                "return_ref": _text(getattr(txn, "return_ref", None)),
                "date": _date_only(getattr(txn, "confirmed_at", None) or getattr(txn, "created_at", None)),
                "item_name": _text(stock_name(item, getattr(getattr(line, "inventory_receipt", None), "flavour", None)) if item else None),
                "item_code": _text(stock_code(item, getattr(getattr(line, "inventory_receipt", None), "flavour", None)) if item else None),
                "batch": _text(getattr(line, "batch", None)),
                "quantity": int(getattr(line, "return_qty", 0) or 0),
                "location": location_text,
                "reason": _text(getattr(txn, "reason", None)),
            })
    return rows


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "TransferTitle",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=20,
            leading=24,
            textColor=colors.HexColor("#111827"),
            spaceAfter=2 * mm,
            alignment=TA_LEFT,
        ),
        "ref": ParagraphStyle(
            "TransferRef",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=15,
            textColor=colors.HexColor("#2563EB"),
            spaceAfter=5 * mm,
        ),
        "section": ParagraphStyle(
            "TransferSection",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=13,
            textColor=colors.HexColor("#111827"),
            spaceBefore=3 * mm,
            spaceAfter=2 * mm,
            keepWithNext=True,
        ),
        "label": ParagraphStyle(
            "MetaLabel",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=9,
            textColor=colors.HexColor("#6B7280"),
        ),
        "value": ParagraphStyle(
            "MetaValue",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=11,
            textColor=colors.HexColor("#111827"),
        ),
        "body": ParagraphStyle(
            "TransferBody",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#1F2937"),
        ),
        "body_right": ParagraphStyle(
            "TransferBodyRight",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#1F2937"),
            alignment=TA_RIGHT,
        ),
        "head": ParagraphStyle(
            "TransferTableHead",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=9,
            textColor=colors.white,
        ),
        "head_right": ParagraphStyle(
            "TransferTableHeadRight",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=9,
            textColor=colors.white,
            alignment=TA_RIGHT,
        ),
        "total_label": ParagraphStyle(
            "TransferTotalLabel",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#374151"),
        ),
        "total_value": ParagraphStyle(
            "TransferTotalValue",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=12,
            textColor=colors.HexColor("#111827"),
            alignment=TA_RIGHT,
        ),
    }


def _page_footer(canvas, doc):
    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#E5E7EB"))
    canvas.setLineWidth(0.5)
    canvas.line(doc.leftMargin, 13 * mm, PAGE_WIDTH - doc.rightMargin, 13 * mm)
    canvas.setFillColor(colors.HexColor("#6B7280"))
    canvas.setFont("Helvetica", 7.5)
    canvas.drawString(doc.leftMargin, 8.5 * mm, "APEX Gen2 - Transfer Out")
    canvas.drawRightString(PAGE_WIDTH - doc.rightMargin, 8.5 * mm, f"Page {canvas.getPageNumber()}")
    canvas.restoreState()


def _meta_table(transfer, styles):
    if getattr(transfer, "destination_type", None) == "Expired or Damaged":
        entries = [
            ("Destination", "Expired or Damaged"),
            ("Transfer Date", _date_only(getattr(transfer, "transfer_date", None))),
            ("External Reference", getattr(transfer, "external_reference", None)),
        ]
    else:
        entries = [
            ("Type", "Replacement" if bool(getattr(transfer, "replacement_mode", False)) else "Normal"),
            ("Destination", getattr(transfer, "destination_name", None)),
            ("Destination Type", getattr(transfer, "destination_type", None)),
            ("Transfer Date", _date_only(getattr(transfer, "transfer_date", None))),
            ("External Reference", getattr(transfer, "external_reference", None)),
        ]
    cells = []
    for label, value in entries:
        cells.append([
            Paragraph(_safe_html(label), styles["label"]),
            Paragraph(_safe_html(value), styles["value"]),
        ])

    # Two compact label/value blocks per row where possible.
    rows = []
    for index in range(0, len(cells), 2):
        left = cells[index]
        right = cells[index + 1] if index + 1 < len(cells) else [Paragraph("", styles["label"]), Paragraph("", styles["value"])]
        rows.append([left[0], left[1], right[0], right[1]])

    table = Table(rows, colWidths=[29 * mm, 55 * mm, 29 * mm, 55 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F9FAFB")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#E5E7EB")),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#E5E7EB")),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _items_table(headers: list[str], rows: list[list], widths: list[float], styles, right_columns: set[int] | None = None):
    right_columns = right_columns or set()
    data = [[
        Paragraph(_safe_html(label), styles["head_right"] if index in right_columns else styles["head"])
        for index, label in enumerate(headers)
    ]]
    for row in rows:
        data.append([
            Paragraph(_safe_html(value), styles["body_right"] if index in right_columns else styles["body"])
            for index, value in enumerate(row)
        ])
    table = LongTable(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#E5E7EB")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F9FAFB")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _total_block(label: str, value: int, styles):
    table = Table(
        [[Paragraph(_safe_html(label), styles["total_label"]), Paragraph(_qty(value), styles["total_value"]) ]],
        colWidths=[120 * mm, 48 * mm],
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F3F4F6")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return table


def build_transfer_out_pdf(transfer, *, celiac_contexts=()) -> BytesIO:
    """Build a Transfer Out PDF from one persisted TransferOut ORM object.

    The caller is responsible for loading the selected TRO and required related
    rows efficiently before calling this function. No database access occurs here.
    """
    buffer = BytesIO()
    styles = _styles()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
        title=f"{_text(getattr(transfer, 'transfer_ref', 'Transfer Out'))} Transfer Out",
        author="APEX Gen2",
        subject="Transfer Out Summary",
    )

    delivered = _delivered_item_rows(transfer)
    replacement = bool(getattr(transfer, "replacement_mode", False))
    story = [
        Paragraph("APEX Gen2", styles["section"]),
        Paragraph("TRANSFER OUT", styles["title"]),
        Paragraph(_safe_html(getattr(transfer, "transfer_ref", None)), styles["ref"]),
        _meta_table(transfer, styles),
        Spacer(1, 4 * mm),
    ]

    for context in celiac_contexts:
        story.extend([
            Paragraph('CELIAC DELIVERY REQUEST', styles['section']),
            _items_table(['Request / Selected PO', 'Area / Hospital', 'Requested Counts / Replacement Allowed' if context.get('number_of_breads') is not None else 'Meals / Replacement Allowed'], [[
                f"{context['request_ref']}\nPO: {context['po_number']}",
                f"{context['area_name']}\n{context['hospital_name']}",
                (f"Breads: {_qty(context['number_of_breads'])} · " if context.get('number_of_breads') is not None else "") + f"Meals: {_qty(context['number_of_meals'])}\nReplacement Allowed: {'Yes' if context['replacement_allowed'] else 'No'}",
            ]], [55 * mm, 65 * mm, 48 * mm], styles),
            Paragraph('Original PO lines covered by this transfer', styles['section']),
            _items_table(['PO / Line', 'Original Item', 'Original Quantity Covered'], [[
                f"{line['po_number']} / {line['line_number']}",
                f"{line['item_code']}\n{line['item_name']}",
                _qty(line['covered_qty']),
            ] for line in context.get('lines', ())], [55 * mm, 81 * mm, 32 * mm], styles, right_columns={2}),
            Spacer(1, 3 * mm),
        ])

    remarks = _text(getattr(transfer, "remarks", None))
    if remarks != "-":
        story.extend([
            KeepTogether([
                Paragraph("REMARKS", styles["section"]),
                Table(
                    [[Paragraph(_safe_html(remarks), styles["body"])]],
                    colWidths=[168 * mm],
                    style=TableStyle([
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F9FAFB")),
                        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#E5E7EB")),
                        ("LEFTPADDING", (0, 0), (-1, -1), 7),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ]),
                ),
            ]),
            Spacer(1, 3 * mm),
        ])

    if replacement:
        originals = _original_item_rows(transfer)
        original_total = sum(int(row["reference_qty"]) for row in originals)
        story.extend([
            Paragraph("ORIGINAL -> REPLACEMENT PAIRS", styles["section"]),
            _items_table(
                ["Original Item", "Original Quantity", "Replacement Item", "Replacement Quantity"],
                [[row["item_name"], _qty(row["reference_qty"]), row["replacement_item_name"] if row["replacement_qty"] is not None else "Group Replacement" if row["collective"] else "Legacy / Unpaired", _qty(row["replacement_qty"]) if row["replacement_qty"] is not None else "-"] for row in originals],
                [55 * mm, 28 * mm, 57 * mm, 28 * mm],
                styles,
                right_columns={1,3},
            ),
            Spacer(1, 2 * mm),
            _total_block("Original Reference Quantity", original_total, styles),
            Spacer(1, 5 * mm),
            Paragraph("REPLACEMENT ITEMS DELIVERED", styles["section"]),
            _items_table(
                ["Item Code", "Item Name", "Transferred Quantity", "Returned Quantity", "Current Net Out"],
                [[row["item_code"], row["item_name"], _qty(row["quantity"]), _qty(row["returned_qty"]), _qty(row["net_qty"])] for row in delivered],
                [31 * mm, 61 * mm, 25 * mm, 25 * mm, 26 * mm],
                styles,
                right_columns={2,3,4},
            ),
            Spacer(1, 2 * mm),
            _total_block("Current Net Replacement Quantity", sum(int(row["net_qty"]) for row in delivered), styles),
        ])
    else:
        story.extend([
            Paragraph("DELIVERED ITEMS", styles["section"]),
            _items_table(
                ["Item Code", "Item Name", "Transferred Quantity", "Returned Quantity", "Current Net Out"],
                [[row["item_code"], row["item_name"], _qty(row["quantity"]), _qty(row["returned_qty"]), _qty(row["net_qty"])] for row in delivered],
                [31 * mm, 61 * mm, 25 * mm, 25 * mm, 26 * mm],
                styles,
                right_columns={2,3,4},
            ),
            Spacer(1, 2 * mm),
            _total_block("CURRENT NET OUT", sum(int(row["net_qty"]) for row in delivered), styles),
        ])

    batch_rows = _transferred_batch_rows(transfer)
    # Every physical source must be represented, including multiple racks of
    # the same Batch. These are original transferred quantities, NOT today's
    # Available balance and NOT Current Net Out after later returns.
    if sum(row['quantity'] for row in batch_rows) != sum(int(line.quantity) for line in getattr(transfer, 'lines', ()) or ()):
        raise ValueError('Transferred batch totals do not reconcile.')
    story.extend([
        Spacer(1, 5 * mm),
        Paragraph("ACTUAL TRANSFERRED BATCHES & LOCATIONS", styles["section"]),
        _items_table(
            ["Item / NUPCO", "Batch", "MFG", "EXP", "Location", "Transferred Quantity"],
            [[f"{row['item_code']} / {row['nupco']}\n{row['item_name']}",row['batch'],row['mfg_date'],row['exp_date'],row['location'],_qty(row['quantity'])] for row in batch_rows],
            [39 * mm, 27 * mm, 22 * mm, 22 * mm, 34 * mm, 24 * mm],
            styles,
            right_columns={5},
        ),
        Spacer(1, 2 * mm),
        _total_block("TOTAL ACTUALLY TRANSFERRED", sum(row["quantity"] for row in batch_rows), styles),
    ])
    if any(row['po_ref'] != '-' for row in batch_rows):
        references = ', '.join(dict.fromkeys(row['po_ref'] for row in batch_rows if row['po_ref'] != '-'))
        story.append(Paragraph(f"Source Procurement PO(s): {_safe_html(references)}", styles['body']))

    returns = _return_rows(transfer)
    if returns:
        story.extend([
            Spacer(1, 5 * mm),
            Paragraph("RETURNED ITEMS", styles["section"]),
            _items_table(
                ["Return Ref", "Item Name", "Item Code", "Batch", "Returned Quantity"],
                [[row["return_ref"], row["item_name"], row["item_code"], row["batch"], _qty(row["quantity"])] for row in returns],
                [30 * mm, 60 * mm, 28 * mm, 28 * mm, 22 * mm],
                styles,
                right_columns={4},
            ),
            Spacer(1, 2 * mm),
            _total_block("TOTAL RETURNED", sum(int(row["quantity"]) for row in returns), styles),
        ])

    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    buffer.seek(0)
    return buffer
