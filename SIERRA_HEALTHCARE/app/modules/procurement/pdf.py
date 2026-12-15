from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Image, KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.models import FactoryIssuedUnit, PurchaseOrder, PurchaseOrderLine
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import SupplierOrderSnapshot, current_supplier_order_snapshot


PAGE_WIDTH, PAGE_HEIGHT = A4
BRAND_GREEN = colors.HexColor("#0B3D35")
BRAND_ORANGE = colors.HexColor("#F4A340")
LIGHT_PANEL = colors.HexColor("#F2F5F6")
LINE = colors.HexColor("#D7E0E3")
TEXT = colors.HexColor("#172033")
MUTED = colors.HexColor("#66758C")
APPROVAL_BG = colors.HexColor("#E9F6F1")
APPROVAL_BORDER = colors.HexColor("#B9DDD1")

# These fixed commercial/document values come from the user-approved Sierra
# Healthcare Purchase Order reference PDF supplied for this ERP build.
BUYER_NAME = "SIERRA HEALTHCARE"
BUYER_ADDRESS = "Head Office Address, Riyadh, Saudi Arabia"
DELIVERY_NAME = "Main Warehouse"
DELIVERY_ADDRESS = "Warehouse Address, Riyadh, Saudi Arabia"
DELIVERY_RECEIVING = "Receiving: +966 50 000 0000"
PAYMENT_TERMS = "30 days from invoice date"
DELIVERY_TERMS = "DAP - Riyadh Warehouse"
PURCHASE_ORDER_NOTES = (
    "Quote the PO number on all invoices, packing lists and delivery documents.",
    "Partial delivery or schedule changes require prior written approval unless explicitly stated otherwise.",
    "Goods are subject to quality and documentation verification at receiving.",
    "Any variance from the agreed specification or delivery date must be reported before dispatch.",
)
LEGAL_NOTE = (
    "This Purchase Order is issued subject to the agreed commercial terms and Sierra Healthcare procurement policy. "
    "Supplier acceptance confirms agreement with the stated specifications, delivery conditions and payment terms "
    "unless a written exception is accepted by the buyer."
)
LOGO_PATH = Path(__file__).resolve().parents[2] / "static" / "img" / "sierra_healthcare_po_logo.png"


class PurchaseOrderPdfError(ValueError):
    """Raised when an official Purchase Order PDF cannot be generated safely."""


@dataclass(frozen=True)
class PurchaseOrderPdf:
    filename: str
    content: bytes


def _text(value, fallback: str = "-") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    if not text:
        return fallback
    return (
        text.replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2022", "-")
        .replace("\u00a0", " ")
    )


def _safe(value, fallback: str = "-") -> str:
    return escape(_text(value, fallback))


def _qty(value) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def purchase_order_pdf_filename(po_ref: str) -> str:
    safe_ref = re.sub(r"[^A-Za-z0-9_.-]+", "_", _text(po_ref, "Purchase_Order"))
    safe_ref = safe_ref.strip("._") or "Purchase_Order"
    return f"{safe_ref}_Purchase_Order.pdf"


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "SierraPoTitle", parent=base["Title"], fontName="Helvetica-Bold",
            fontSize=18, leading=21, textColor=colors.white, alignment=TA_CENTER,
        ),
        "status": ParagraphStyle(
            "SierraPoStatus", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=7.5, leading=9, textColor=colors.HexColor("#168366"), alignment=TA_CENTER,
        ),
        "meta_label": ParagraphStyle(
            "SierraPoMetaLabel", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.5, leading=9, textColor=MUTED,
        ),
        "meta_value": ParagraphStyle(
            "SierraPoMetaValue", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=8.5, leading=10.5, textColor=TEXT,
        ),
        "card_head": ParagraphStyle(
            "SierraPoCardHead", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=8.2, leading=10, textColor=BRAND_GREEN,
        ),
        "card_body": ParagraphStyle(
            "SierraPoCardBody", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.6, leading=10, textColor=TEXT,
        ),
        "card_body_bold": ParagraphStyle(
            "SierraPoCardBodyBold", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=7.8, leading=10, textColor=TEXT,
        ),
        "table_head": ParagraphStyle(
            "SierraPoTableHead", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=7, leading=8.4, textColor=colors.white, alignment=TA_CENTER,
        ),
        "table_body": ParagraphStyle(
            "SierraPoTableBody", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.4, leading=9.2, textColor=TEXT,
        ),
        "table_code": ParagraphStyle(
            "SierraPoCode", parent=base["BodyText"], fontName="Helvetica",
            fontSize=6.8, leading=8.8, textColor=TEXT,
        ),
        "table_body_center": ParagraphStyle(
            "SierraPoTableBodyCenter", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.4, leading=9.2, textColor=TEXT, alignment=TA_CENTER,
        ),
        "table_body_right": ParagraphStyle(
            "SierraPoTableBodyRight", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.4, leading=9.2, textColor=TEXT, alignment=TA_RIGHT,
        ),
        "section_head": ParagraphStyle(
            "SierraPoSectionHead", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=8.2, leading=10, textColor=BRAND_GREEN,
        ),
        "note": ParagraphStyle(
            "SierraPoNote", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.2, leading=10, textColor=TEXT,
        ),
        "legal": ParagraphStyle(
            "SierraPoLegal", parent=base["BodyText"], fontName="Helvetica",
            fontSize=6.4, leading=8.2, textColor=MUTED,
        ),
        "footer": ParagraphStyle(
            "SierraPoFooter", parent=base["BodyText"], fontName="Helvetica",
            fontSize=6.3, leading=8, textColor=MUTED,
        ),
    }


def _logo_flowable():
    if LOGO_PATH.is_file():
        logo = Image(str(LOGO_PATH), width=41 * mm, height=23.7 * mm)
        logo.hAlign = "LEFT"
        return logo
    styles = _styles()
    return Paragraph("<b>Sierra</b><br/><font size='8'>Healthcare</font>", styles["card_body_bold"])


def _document_header(styles, po=None, *, factory_document=False, document_version=None):
    version = int(document_version or getattr(po, "document_version", 1) or 1)
    title = Table(
        [[Paragraph("AMENDED PURCHASE ORDER" if version > 1 else "PURCHASE ORDER", styles["title"])], [Paragraph("INTERNAL FACTORY ORDER" if factory_document else "APPROVED", styles["status"])]],
        colWidths=[79 * mm],
        rowHeights=[20 * mm, 9.5 * mm],
        hAlign="RIGHT",
    )
    title.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), BRAND_GREEN),
        ("BACKGROUND", (0, 1), (0, 1), APPROVAL_BG),
        ("BOX", (0, 1), (0, 1), 0.6, APPROVAL_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    table = Table([[_logo_flowable(), title]], colWidths=[89 * mm, 79 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return table


def _po_meta(po: PurchaseOrder, styles, *, factory_document=False, document_version=None):
    version = int(document_version or getattr(po, "document_version", 1) or 1)
    row = [
        Paragraph("PO DATE", styles["meta_label"]),
        Paragraph(_safe(format_business_date(getattr(po, "created_at", None))), styles["meta_value"]),
        Paragraph("PO NUMBER", styles["meta_label"]),
        Paragraph(_safe(po.po_ref) + ("<br/><font size='8'>Document version " + str(version) + "</font>" if factory_document or version > 1 else ""), styles["meta_value"]),
    ]
    table = Table([row], colWidths=[24 * mm, 42 * mm, 32 * mm, 70 * mm], rowHeights=[13 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_PANEL),
        ("BOX", (0, 0), (-1, -1), 0.55, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.45, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    return table


def _info_card(title: str, body_lines: list[tuple[str, bool]], styles, width: float, *, expand=False):
    body = []
    for text, bold in body_lines:
        body.append(Paragraph(_safe(text), styles["card_body_bold"] if bold else styles["card_body"]))
        body.append(Spacer(1, 1.2 * mm))
    if body:
        body.pop()
    body_table = Table([[body]], colWidths=[width - 2.8 * mm], rowHeights=None if expand else [29 * mm])
    body_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    table = Table(
        [[Paragraph(_safe(title), styles["card_head"])], [body_table]],
        colWidths=[width],
        rowHeights=None if expand else [8 * mm, 31 * mm],
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), LIGHT_PANEL),
        ("LINEBEFORE", (0, 0), (0, 0), 3, BRAND_ORANGE),
        ("BOX", (0, 0), (-1, -1), 0.55, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, 0), 6),
        ("RIGHTPADDING", (0, 0), (-1, 0), 5),
        ("TOPPADDING", (0, 0), (-1, 0), 5),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("LEFTPADDING", (0, 1), (-1, 1), 0),
        ("RIGHTPADDING", (0, 1), (-1, 1), 0),
        ("TOPPADDING", (0, 1), (-1, 1), 0),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 0),
    ]))
    return table


def _party_cards(po: PurchaseOrder, styles, *, factory_document=False):
    widths = [55 * mm, 55 * mm, 55 * mm]
    supplier_lines = [(_text(getattr(getattr(po, "supplier", None), "name", None) or getattr(po, "supplier_name_snapshot", None), "Supplier"), True)]
    if factory_document:
        supplier_record = getattr(po, "supplier", None)
        for attribute in ("address", "rep_name", "contact_number", "email"):
            value = getattr(supplier_record, attribute, None)
            if value:
                supplier_lines.append((_text(value), False))
    supplier = _info_card(
        "SUPPLIER",
        supplier_lines,
        styles,
        widths[0],
        expand=factory_document,
    )
    buyer = _info_card(
        "BUYER",
        [(BUYER_NAME, True)] if factory_document else [(BUYER_NAME, True), (BUYER_ADDRESS, False)],
        styles,
        widths[1],
        expand=factory_document,
    )
    deliver = _info_card(
        "DELIVER TO",
        [("Warehouse Receiving", True), (DELIVERY_TERMS, False)] if factory_document else
        [(DELIVERY_NAME, True), (DELIVERY_ADDRESS, False), (DELIVERY_RECEIVING, False)],
        styles,
        widths[2],
        expand=factory_document,
    )
    table = Table([[supplier, buyer, deliver]], colWidths=widths, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return table


def _items_table(po: PurchaseOrder, styles, supplier_order: SupplierOrderSnapshot | None = None, *, factory_document=False):
    from .local_routing import is_sierra_supplier
    from .ready_queries import FACTORY_PACK_UNITS
    factory_order = factory_document or is_sierra_supplier(getattr(po, "supplier", None))
    headers = (["PO LINE", "ITEM CODE", "NUPCO", "ITEM NAME", "UOM", "ORDERED QUANTITY"] if factory_document
               else ["PO LINE", "ITEM CODE", "DESCRIPTION", "UOM", "ORDER QUANTITY"])
    data = [[Paragraph(label, styles["table_head"]) for label in headers]]
    active_map = {}
    if factory_document:
        from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_po_line_quantities
        active_map = {row.purchase_order_line_id: row.remaining_qty for row in current_po_line_quantities(po.id, purchase_order=po)}
    if factory_document:
        active_lines = [line for line in po.lines if active_map.get(int(line.id), 0) > 0]
        display_rows = [(line.item, active_map[int(line.id)]) for line in active_lines]
        display_ids = [line.id for line in active_lines]
    elif supplier_order is None:
        display_rows = [(line.item, int(line.ordered_qty or 0)) for line in list(po.lines or [])]
        display_ids = [line.id for line in po.lines or []]
    else:
        display_rows = [(line.item, int(line.active_qty)) for line in supplier_order.lines]
        display_ids = [line.purchase_order_line_id for line in supplier_order.lines]
    line_numbers={int(line.id):str(getattr(line,"line_number",None) or index) for index,line in enumerate(po.lines or [],1)}
    issued_units = dict(db.session.execute(select(FactoryIssuedUnit.item_id, FactoryIssuedUnit.unit).where(
        FactoryIssuedUnit.po_id == po.id)).all()) if factory_order and po.id else {}
    for index, (item, active_qty) in enumerate(display_rows, 1):
        line_id = int(display_ids[index-1])
        description = _safe(getattr(item, "item_name", None))
        unit = issued_units.get(item.id, getattr(item, "factory_order_uom", None)) if factory_order else None
        row = [
            Paragraph(line_numbers.get(int(display_ids[index-1]),str(index)), styles["table_body_center"]),
            Paragraph(_safe(getattr(item, "item_code", None)), styles["table_code"] if factory_document else styles["table_body"]),
        ]
        if factory_document:
            row.append(Paragraph(_safe(getattr(item, "nupco_code", None)), styles["table_code"]))
        row.extend([
            Paragraph(description, styles["table_body"]),
            Paragraph(unit if unit in FACTORY_PACK_UNITS else "PCS", styles["table_body_center"]),
            Paragraph(_qty(active_qty), styles["table_body_right"]),
        ])
        data.append(row)
    if factory_document and not display_rows:
        data.append([Paragraph("No active items — order cancelled.", styles["table_body"])] + [""] * 5)
    # Keep exact whole quantities on one line, including canonical BIGINTs.
    # The normal layout is unchanged; only a long number borrows item-name width.
    qty_width = max(20 * mm, max((stringWidth(_qty(qty), "Helvetica", 7.4) + 12
        for _, qty in display_rows), default=0)) if factory_document else 20 * mm
    table = LongTable(
        data,
        colWidths=([13 * mm, 28 * mm, 31 * mm, 83 * mm - qty_width, 13 * mm, qty_width] if factory_document
                   else [12 * mm, 33 * mm, 82 * mm, 21 * mm, 20 * mm]),
        repeatRows=1,
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), BRAND_GREEN),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOX", (0, 0), (-1, -1), 0.55, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.45, LINE),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#FBFCFC")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("TOPPADDING", (0, 1), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
    ]))
    if factory_document and not display_rows:
        table.setStyle(TableStyle([("SPAN", (0, 1), (-1, 1))]))
    return table


def _section_box(title: str, flowables: list, styles, *, width=168 * mm):
    body = Table([[flowables]], colWidths=[width])
    body.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    table = Table([[Paragraph(_safe(title), styles["section_head"])], [body]], colWidths=[width])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), LIGHT_PANEL),
        ("LINEBEFORE", (0, 0), (0, 0), 3, BRAND_ORANGE),
        ("BOX", (0, 0), (-1, -1), 0.55, LINE),
        ("LEFTPADDING", (0, 0), (-1, 0), 6),
        ("RIGHTPADDING", (0, 0), (-1, 0), 6),
        ("TOPPADDING", (0, 0), (-1, 0), 5),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("LEFTPADDING", (0, 1), (-1, 1), 0),
        ("RIGHTPADDING", (0, 1), (-1, 1), 0),
        ("TOPPADDING", (0, 1), (-1, 1), 0),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 0),
    ]))
    return table


def _notes_box(styles):
    flowables = []
    for index, note in enumerate(PURCHASE_ORDER_NOTES, 1):
        flowables.append(Paragraph(f"{index}. {_safe(note)}", styles["note"]))
        if index != len(PURCHASE_ORDER_NOTES):
            flowables.append(Spacer(1, 0.8 * mm))
    return _section_box("PURCHASE ORDER NOTES", flowables, styles)


def _terms_table(styles, *, factory_document=False):
    if factory_document:
        table = Table([[Paragraph("DELIVERY TERMS", styles["meta_label"]), Paragraph(_safe(DELIVERY_TERMS), styles["card_body"])]],
            colWidths=[35 * mm, 133 * mm], rowHeights=[13 * mm])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), LIGHT_PANEL), ("BOX", (0, 0), (-1, -1), 0.55, LINE),
            ("INNERGRID", (0, 0), (-1, -1), 0.45, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ]))
        return table
    table = Table([
        [
            Paragraph("PAYMENT<br/>TERMS", styles["meta_label"]),
            Paragraph(_safe(PAYMENT_TERMS), styles["card_body"]),
            Paragraph("DELIVERY<br/>TERMS", styles["meta_label"]),
            Paragraph(_safe(DELIVERY_TERMS), styles["card_body"]),
        ]
    ], colWidths=[24 * mm, 60 * mm, 25 * mm, 59 * mm], rowHeights=[13 * mm])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_PANEL),
        ("BOX", (0, 0), (-1, -1), 0.55, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.45, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    return table


def _approval_cards(po: PurchaseOrder, styles, *, factory_document=False):
    prepared_by = getattr(getattr(po, "requester", None), "username", None) or "ERP Procurement User"
    po_date = format_business_date(getattr(po, "created_at", None))
    prepared = _section_box(
        "PREPARED BY",
        [Paragraph("Procurement Department", styles["card_body_bold"]), Spacer(1, 1.2 * mm), Paragraph(_safe(prepared_by), styles["card_body"])],
        styles, width=81 * mm - 6,
    )
    approved = _section_box(
        "INTERNAL ISSUE" if factory_document else "AUTHORIZED APPROVAL",
        [
            Paragraph("ERP Procurement", styles["card_body_bold"]) if factory_document else Paragraph("Authorized Approver", styles["card_body_bold"]),
            Spacer(1, 1.2 * mm),
            Paragraph("Placed through APEX GEN2", styles["card_body"]) if factory_document else Paragraph("Approved electronically", styles["card_body"]),
            Spacer(1, 1.2 * mm),
            Paragraph(f"PO Date: {_safe(po_date)}" if factory_document else f"Date: {_safe(po_date)}", styles["card_body"]),
        ],
        styles, width=81 * mm - 6,
    )
    table = Table([[prepared, approved]], colWidths=[81 * mm, 81 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return table


def _page_chrome(po_ref: str):
    safe_ref = _text(po_ref)

    def draw(canvas, doc):
        canvas.saveState()
        # Reference design: strong Sierra-green cap with a thin orange rule.
        canvas.setFillColor(BRAND_GREEN)
        canvas.rect(0, PAGE_HEIGHT - 12 * mm, PAGE_WIDTH, 12 * mm, fill=1, stroke=0)
        canvas.setFillColor(BRAND_ORANGE)
        canvas.rect(0, PAGE_HEIGHT - 13.4 * mm, PAGE_WIDTH, 1.4 * mm, fill=1, stroke=0)

        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.line(15 * mm, 13 * mm, PAGE_WIDTH - 15 * mm, 13 * mm)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 6.4)
        canvas.drawString(15 * mm, 8.5 * mm, "Sierra Healthcare | System-generated Purchase Order | Valid only when issued from the ERP")
        canvas.drawRightString(PAGE_WIDTH - 15 * mm, 8.5 * mm, f"Page {canvas.getPageNumber()}")
        if canvas.getPageNumber() > 1:
            canvas.setFont("Helvetica-Bold", 7)
            canvas.drawRightString(PAGE_WIDTH - 15 * mm, PAGE_HEIGHT - 18.5 * mm, safe_ref)
        canvas.restoreState()

    return draw


def build_purchase_order_pdf(
    po: PurchaseOrder,
    *,
    supplier_order: SupplierOrderSnapshot | None = None,
    factory_document: bool = False,
    document_version: int | None = None,
    include_current_report_details: bool = True,
) -> PurchaseOrderPdf:
    """Render the official Sierra Healthcare PO from a persisted PO object."""
    lines = list(getattr(po, "lines", []) or [])
    if not getattr(po, "id", None) or not getattr(po, "po_ref", None):
        raise PurchaseOrderPdfError("Purchase Order must be persisted before PDF generation.")
    if not lines:
        raise PurchaseOrderPdfError("Purchase Order has no Product lines.")
    for line in lines:
        if getattr(line, "item", None) is None:
            raise PurchaseOrderPdfError("Purchase Order Product information is incomplete.")
    if supplier_order is not None and not supplier_order.has_active_quantity:
        raise PurchaseOrderPdfError("Purchase Order has no active Supplier quantity to issue.")

    styles = _styles()
    buffer = BytesIO()
    filename = purchase_order_pdf_filename(po.po_ref)
    version = int(document_version or getattr(po, "document_version", 1) or 1)
    if factory_document or version > 1:
        filename=filename.removesuffix(".pdf")+f"_V{version}.pdf"
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=21 * mm,
        rightMargin=21 * mm,
        topMargin=25 * mm,
        bottomMargin=20 * mm,
        title=f"{_text(po.po_ref)} Purchase Order",
        author="Sierra Healthcare ERP",
        subject="Purchase Order",
    )

    story = [
        _document_header(styles, po, factory_document=factory_document, document_version=version),
        Spacer(1, 8 * mm),
        _po_meta(po, styles, factory_document=factory_document, document_version=version),
        Spacer(1, 6 * mm),
        _party_cards(po, styles, factory_document=factory_document),
        Spacer(1, 7 * mm),
        _items_table(po, styles, supplier_order, factory_document=factory_document),
        Spacer(1, 6 * mm),
        KeepTogether([_notes_box(styles), Spacer(1, 4 * mm), _terms_table(styles, factory_document=factory_document)]),
        Spacer(1, 6 * mm),
        KeepTogether([_approval_cards(po, styles, factory_document=factory_document), Spacer(1, 5 * mm), Paragraph(_safe(LEGAL_NOTE), styles["legal"])]),
    ]
    if factory_document and getattr(po, "planned_etd", None):
        story.insert(3, Paragraph("Planned dispatch date: " + _safe(format_business_date(po.planned_etd)), styles["note"]))
    if factory_document and getattr(po, "remarks", None):
        story.insert(3, Paragraph("PO remarks: " + _safe(po.remarks), styles["note"]))

    if include_current_report_details:
        from .reporting_pdf import procurement_report_flowables
        story.extend(procurement_report_flowables(po.id, lines))
    chrome = _page_chrome(po.po_ref)
    doc.build(story, onFirstPage=chrome, onLaterPages=chrome)
    return PurchaseOrderPdf(filename=filename, content=buffer.getvalue())


def load_purchase_order_document(purchase_order_id: int) -> PurchaseOrder | None:
    """Load only the relational data required by the official PO document/email."""
    return db.session.execute(
        select(PurchaseOrder)
        .where(PurchaseOrder.id == int(purchase_order_id))
        .options(
            joinedload(PurchaseOrder.requester),
            joinedload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.lines).joinedload(PurchaseOrderLine.item),
        )
        .execution_options(populate_existing=True)
        .limit(1)
    ).scalar_one_or_none()


def generate_purchase_order_pdf(
    purchase_order_id: int,
    *,
    purchase_order: PurchaseOrder | None = None,
    supplier_order: SupplierOrderSnapshot | None = None,
) -> PurchaseOrderPdf:
    """Central official PO PDF service used by download and supplier email."""
    po = purchase_order or load_purchase_order_document(purchase_order_id)
    if po is None:
        raise PurchaseOrderPdfError("Purchase Order was not found.")
    if int(getattr(po, "id", 0) or 0) != int(purchase_order_id):
        raise PurchaseOrderPdfError("Purchase Order document identity is invalid.")
    if supplier_order is not None and int(supplier_order.purchase_order_id) != int(purchase_order_id):
        raise PurchaseOrderPdfError("Purchase Order supplier snapshot identity is invalid.")
    if supplier_order is None:
        try:
            supplier_order = current_supplier_order_snapshot(int(purchase_order_id), purchase_order=po)
        except ValueError as exc:
            raise PurchaseOrderPdfError(str(exc)) from exc
    return build_purchase_order_pdf(po, supplier_order=supplier_order)
