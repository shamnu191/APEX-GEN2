"""Read-only, persisted Invoice PDF on the approved Healthcare letterhead.

The data boundary applies existing invoice export and record-scope permissions.
The renderer has no database access and reuses the original Guarantee Letter
PDF artwork and seal. No customer metadata, tax rate, approval or signature is
invented; issued financial snapshots are never replaced with today's PO price.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate, Frame, KeepTogether, LongTable, PageTemplate,
    Paragraph, Spacer, Table, TableStyle,
)


MONEY = Decimal("0.001")
ZERO = Decimal("0.000")


class InvoicePDFError(ValueError):
    """Incomplete or inconsistent canonical data must not become an invoice."""


@dataclass(frozen=True)
class InvoicePDFLine:
    id: str
    po_line_id: str | None
    po_number: str
    line_number: str
    item_code: str
    nupco_code: str
    description: str
    quantity: int
    net_unit_price: Decimal | None
    vat_rate: Decimal | None
    net_amount: Decimal | None
    vat_amount: Decimal | None
    total_amount: Decimal
    financial_review: bool = False


@dataclass(frozen=True)
class InvoiceDocument:
    id: str
    invoice_number: str
    invoice_date: date | None
    currency: str
    status: str
    po_number: str
    po_type: str
    facility: str
    area: str
    destination: str
    lines: tuple[InvoicePDFLine, ...]
    total_quantity: int
    net_amount: Decimal | None
    vat_amount: Decimal | None
    total_amount: Decimal
    has_cancellations: bool
    financial_review: bool
    city: str = ""
    customer_reference: str = ""
    direct_customers: bool = False
    workflow_entries: tuple[tuple[str, str], ...] = ()


def _text(value, label, *, required=False):
    value = str(value or "").strip()
    if required and not value:
        raise InvoicePDFError(f"{label} is missing from the saved invoice.")
    if any(ord(char) < 32 and char not in "\n\t" for char in value):
        raise InvoicePDFError(f"{label} contains unsupported control characters.")
    return value


def _decimal(value, label):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise InvoicePDFError(f"{label} is not a valid saved financial value.") from None
    if not result.is_finite() or result < 0:
        raise InvoicePDFError(f"{label} is not a valid saved financial value.")
    return result


def _unique(values):
    """Display distinct metadata only; never use text to resolve business IDs."""
    return ", ".join(dict.fromkeys(value for value in values if value))


def document_data(invoice, lines, register=None):
    """Build an immutable document from authorized, persisted ORM records.

    This pure conversion performs no queries, flushes, reservations or writes.
    ``load_document`` is the public authorization boundary for HTTP callers.
    """
    register = register or {}
    direct_customers = (register.get("operation_type") == "direct_customers"
        or register.get("resolved_operation_type") == "direct_customers")
    number = _text(invoice.invoice_number, "Invoice Number", required=True)
    currency = _text(invoice.currency, "Invoice currency", required=True).upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise InvoicePDFError("The saved invoice currency is invalid. Complete its authorized financial review.")
    invoice_date = invoice.invoice_date
    if isinstance(invoice_date, datetime):
        invoice_date = invoice_date.date()
    if invoice_date is not None and not isinstance(invoice_date, date):
        raise InvoicePDFError("The saved Invoice Date is invalid.")
    cancelled = invoice.status == "CANCELLED"
    prepared = []
    lines = tuple(lines)
    metadata_lines = [line for line in lines if int(line.effective_qty) > 0] or list(lines)

    def source_relationships(line):
        po_line, order, item = line.operations_line, line.operations_order, line.item
        if item is None or str(item.id) != str(line.item_id):
            raise InvoicePDFError("An invoice line has an inconsistent Item relationship.")
        without_po = line.operations_order_line_id is None and line.operations_order_id is None
        if without_po and direct_customers:
            if po_line is not None or order is not None:
                raise InvoicePDFError("An invoice line has inconsistent Sales PO relationships.")
        elif (po_line is None or order is None
                or str(po_line.id) != str(line.operations_order_line_id)
                or str(order.id) != str(line.operations_order_id)
                or str(po_line.operations_order_id) != str(order.id)):
            raise InvoicePDFError("An invoice line has inconsistent Sales PO relationships.")
        return po_line, order, item

    for line in lines:
        if str(line.invoice_id) != str(invoice.id):
            raise InvoicePDFError("An invoice line belongs to another invoice.")
        quantity = 0 if cancelled else int(line.effective_qty)
        if quantity <= 0:
            continue
        po_line, order, item = source_relationships(line)
        review = bool(line.financial_review_required)
        total = _decimal(line.effective_value, "Effective invoice line total").quantize(MONEY, rounding=ROUND_HALF_UP)
        net_unit = vat_rate = net = vat = None
        if not review:
            net_unit = _decimal(line.net_unit_price, "Invoice Unit Price")
            vat_rate = _decimal(line.vat_rate, "Invoice VAT")
            if vat_rate > 100:
                raise InvoicePDFError("The saved invoice VAT is outside the supported range.")
            net = (Decimal(quantity) * net_unit).quantize(MONEY, rounding=ROUND_HALF_UP)
            vat = (net * vat_rate / Decimal(100)).quantize(MONEY, rounding=ROUND_HALF_UP)
            if net + vat != total:
                raise InvoicePDFError("The invoice financial snapshot needs review before PDF download.")
        prepared.append(InvoicePDFLine(
            id=str(line.id), po_line_id=str(po_line.id) if po_line else None,
            po_number=_text(order.external_po_number, "Sales PO Number", required=True) if order else "",
            line_number=_text(po_line.line_number, "PO Line", required=True) if po_line else "",
            item_code=_text(item.item_code, "Item Code"),
            nupco_code=_text(item.nupco_code, "NUPCO Code"),
            description=_text(item.item_name or (po_line.product_description if po_line else None), "Item Description", required=True),
            quantity=quantity, net_unit_price=net_unit, vat_rate=vat_rate,
            net_amount=net, vat_amount=vat, total_amount=total, financial_review=review,
        ))
    if not prepared and not cancelled:
        raise InvoicePDFError("The invoice has no active items. Review its current cancellation or amendment state.")
    review = any(line.financial_review for line in prepared)
    po_numbers, types, facilities, areas, destinations = [], [], [], [], []
    for line in metadata_lines:
        po_line, order, item = source_relationships(line)
        if order:
            po_numbers.append(_text(order.external_po_number, "Sales PO Number"))
            po_type = getattr(po_line, "po_type", None)
            types.append(_text(getattr(po_type, "name", None) or po_line.type, "PO Type"))
        facilities.append(_text(getattr(invoice, "customer_name", None) or line.hospital_store_snapshot
            or getattr(po_line, "facility_name", None) or getattr(po_line, "hospital", None), "Customer / Facility"))
        areas.append(_text(getattr(invoice, "area", None) or getattr(po_line, "area", None), "Area"))
        destinations.append(_text(getattr(invoice, "destination", None) or getattr(po_line, "delivery_location", None), "Delivery destination"))
    # Display the same current parent follow-up as the invoice register. Archived
    # per-line import evidence never overrides an authorized parent correction.
    values = dict(register)
    values.update((register.get('workflow') or {}).get('values') or {})
    for key in ('gr_status', 'asn_number', 'gr_number', 'payment_date'):
        if values.get(key) is None:
            values[key] = getattr(invoice, key, None)
    if values.get('payment_status') is None:
        values['payment_status'] = 'PAID' if getattr(invoice, 'paid', False) else 'PENDING'
    values['nupco_gr_number'] = values.get('nupco_gr_number') or values.get('gr_number')
    tracking = []
    for field, label in (
        ('gr_status', 'GR / Receipt'), ('payment_status', 'Payment Status'),
        ('payment_date', 'Payment Date'), ('proforma_number', 'Proforma Number'),
        ('asn_number', 'ASN Number'), ('asn_delivery_date', 'ASN Delivery Date'),
        ('rgr_number', 'RGR Number'), ('marketplace_reference', 'Marketplace Upload Reference'),
        ('hospital_portal_reference', 'Hospital Upload Reference'),
        ('nupco_gr_number', 'NUPCO GR Number'), ('nupco_invoice_number', 'NUPCO Invoice Number'),
        ('hospital_approval_status', 'Hospital Approval'),
        ('hospital_approval_reference', 'Hospital Approval Reference'), ('payment_reference', 'Payment Reference'),
    ):
        value = values.get(field)
        if value in (None, ''):
            continue
        if field == 'hospital_approval_status' and value == 'PENDING' and not values.get('hospital_portal_reference'):
            continue
        if field == 'payment_status':
            value = {'PAID':'Paid','PENDING':'Unpaid','PARTIAL':'Partially Paid'}.get(value, value)
        elif field == 'gr_status':
            value = {'NO':'No GR / POD','GR':'GR Received','POD':'POD Received'}.get(value, value)
        elif field.endswith('_date'):
            try:
                value = date.fromisoformat(str(value)[:10]).strftime('%d-%m-%Y')
            except (TypeError, ValueError):
                pass
        tracking.append((label, _text(value, label)))
    return InvoiceDocument(
        id=str(invoice.id), invoice_number=number, invoice_date=invoice_date,
        currency=currency, status="CANCELLED" if cancelled else "ACTIVE",
        po_number=_unique(po_numbers), po_type="Multiple" if register.get("operation_type")=="mixed" or len(set(filter(None, types))) > 1 else "Direct Customers" if direct_customers else _unique(types),
        facility=_unique(facilities), area=_unique(areas), destination=_unique(destinations),
        lines=tuple(prepared), total_quantity=sum(line.quantity for line in prepared),
        net_amount=None if review else sum((line.net_amount for line in prepared), ZERO),
        vat_amount=None if review else sum((line.vat_amount for line in prepared), ZERO),
        total_amount=sum((line.total_amount for line in prepared), ZERO),
        has_cancellations=cancelled or any(int(line.cancelled_qty or 0) > 0 for line in lines),
        financial_review=review,
        city=_text(getattr(invoice, "city", None), "City"),
        customer_reference=_text(getattr(invoice, "customer_reference", None), "Customer Reference"),
        direct_customers=direct_customers, workflow_entries=tuple(tracking),
    )


def load_document(user, invoice_id):
    """Authorized Healthcare export, bounded to this exact invoice, read-only."""
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload
    from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
    from .models import Invoice, InvoiceLine, InvoiceWorkflow
    from .operations_services import permissions, register_row, require_permission

    if current_workspace() != "healthcare":
        raise PermissionError("Invoice PDF is available only in Sierra Healthcare.")
    require_permission(user, "view")
    require_permission(user, "export")
    if permissions(user)["money_hidden"]:
        raise PermissionError("Your current access does not include financial invoice PDF values.")
    # Unlike status workflows, a download must never call ensure_workflow or flush.
    with db.session.no_autoflush:
        row = register_row(user, invoice_id)
        invoice = db.session.scalar(select(Invoice).where(Invoice.id == invoice_id)
                                    .execution_options(populate_existing=True))
        if invoice is None:
            raise PermissionError("Invoice was not found in your authorized workspace and scope.")
        version = int(row["workflow_version"])
        if int(invoice.workflow_version) != version:
            raise InvoicePDFError("The invoice changed during download. Download its current PDF again.")
        lines = list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == invoice_id)
            .options(joinedload(InvoiceLine.item), joinedload(InvoiceLine.operations_order),
                joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.po_type))
            .order_by(InvoiceLine.id).execution_options(populate_existing=True)))
        workflow = db.session.scalar(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id == invoice_id))
        parent = dict(row)
        if workflow is not None:
            parent['resolved_operation_type'] = workflow.resolved_operation_type
            for key in ('proforma_number','rgr_number','marketplace_reference','nupco_gr_number',
                        'nupco_invoice_number','hospital_portal_reference','hospital_approval_status',
                        'hospital_approval_reference','asn_delivery_date','payment_status','payment_reference'):
                if parent.get(key) is None:
                    parent[key] = getattr(workflow, key, None)
        document = document_data(invoice, lines, parent)
        # Detect a concurrent amendment between the scoped header and line reads.
        current_version = db.session.scalar(select(Invoice.workflow_version).where(Invoice.id == invoice_id))
        if current_version is None or int(current_version) != version:
            raise InvoicePDFError("The invoice changed during download. Download its current PDF again.")
    return document


def filename(data):
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", data.invoice_number).strip("._")[:120]
    return f"Invoice_{value or data.id}.pdf"


def _money(value):
    return "Unrecorded" if value is None else f"{value.quantize(MONEY, rounding=ROUND_HALF_UP):,.3f}"


def _vat(value):
    return "-" if value is None else format(value.normalize(), "f") + "%"


def _validate_fonts(font_names, values):
    for name in set(font_names):
        font = pdfmetrics.getFont(name)
        for value in values:
            for char in value:
                if char in "\n\t":
                    continue
                if hasattr(font.face, "charToGlyph"):
                    valid = ord(char) in font.face.charToGlyph
                else:
                    try:
                        char.encode("cp1252")
                        valid = True
                    except UnicodeEncodeError:
                        valid = False
                if not valid:
                    raise InvoicePDFError("The invoice contains characters unsupported by the configured PDF font. Configure the approved Unicode Guarantee Letter fonts before downloading it.")


def render(data: InvoiceDocument, config: dict) -> bytes:
    """Render effective persisted quantities inside the unchanged official art."""
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.guarantee_pdf import (
        GuaranteeLetterError, REFERENCE_COMPANY, _font, _official_background,
    )
    from pypdf import PdfReader, PdfWriter

    try:
        normal = _font(config, "GUARANTEE_FONT_PATH", "Helvetica")
        bold = _font(config, "GUARANTEE_BOLD_FONT_PATH", normal if normal != "Helvetica" else "Helvetica-Bold")
        company = _text(config.get("GUARANTEE_COMPANY_NAME") or REFERENCE_COMPANY, "Company name", required=True)
        _validate_fonts((normal, bold), [company, data.invoice_number, data.po_number, data.po_type,
            data.facility, data.area, data.destination, data.city, data.customer_reference, data.currency,
            *[label + ": " + value for label, value in data.workflow_entries],
            *[value for line in data.lines for value in (line.line_number, line.item_code,
                line.nupco_code, line.description, line.po_number)]])
        ink, green = colors.HexColor("#243F38"), colors.HexColor("#34594D")
        muted, border = colors.HexColor("#59685F"), colors.HexColor("#CBD4CE")
        styles = {
            "title": ParagraphStyle("InvoiceTitle", fontName=bold, fontSize=19, leading=23, textColor=green),
            "label": ParagraphStyle("InvoiceLabel", fontName=bold, fontSize=7.5, leading=10, textColor=muted),
            "value": ParagraphStyle("InvoiceValue", fontName=normal, fontSize=9, leading=12, textColor=ink),
            "head": ParagraphStyle("InvoiceHead", fontName=bold, fontSize=7.5, leading=9.5, textColor=ink),
            "cell": ParagraphStyle("InvoiceCell", fontName=normal, fontSize=8, leading=10.5, textColor=ink, splitLongWords=True),
            "number": ParagraphStyle("InvoiceNumber", fontName=normal, fontSize=7.8, leading=10.5, textColor=ink, alignment=TA_RIGHT, splitLongWords=True),
            "center": ParagraphStyle("InvoiceCenter", fontName=normal, fontSize=7.8, leading=10.5, textColor=ink, alignment=TA_CENTER),
            "total": ParagraphStyle("InvoiceTotal", fontName=bold, fontSize=10.5, leading=14, textColor=green, alignment=TA_RIGHT),
            "note": ParagraphStyle("InvoiceNote", fontName=normal, fontSize=7.5, leading=10, textColor=muted),
            "cancelled": ParagraphStyle("InvoiceCancelled", fontName=bold, fontSize=11, leading=15, textColor=colors.HexColor("#A33D38")),
        }
        def para(value, kind="cell"):
            return Paragraph(escape(str(value)).replace("\n", "<br/>"), styles[kind])

        buffer = BytesIO()
        margin = 16 * mm
        # Same approved body and seal clearance as Guarantee Letters: the artwork
        # header ends near 82pt from the top and the original seal starts at 557pt.
        # All body content ends by 529pt, leaving page marks and seal unobstructed.
        doc = BaseDocTemplate(buffer, pagesize=A4, leftMargin=margin, rightMargin=margin,
            topMargin=37.5 * mm, bottomMargin=110 * mm,
            title=f"Invoice {data.invoice_number}", author=company)
        width = doc.width

        class InvoiceCanvas(Canvas):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._invoice_pages = []

            def showPage(self):
                self._invoice_pages.append(dict(self.__dict__))
                self._startPage()

            def save(self):
                count = len(self._invoice_pages)
                for state in self._invoice_pages:
                    self.__dict__.update(state)
                    self.saveState()
                    self.setFont(normal, 7.5)
                    self.setFillColor(muted)
                    self.drawRightString(A4[0] - margin, 105 * mm, f"Page {self._pageNumber} of {count}")
                    self.restoreState()
                    super().showPage()
                super().save()

        def page_marks(canvas, document):
            canvas.saveState()
            # Full references are printed in the header. Keep this secondary
            # footer label to one line so an unusually long number cannot intrude
            # into the fixed company seal or the page counter.
            label = f"Invoice {data.invoice_number}"
            if pdfmetrics.stringWidth(label, normal, 7.5) > width - 100:
                while pdfmetrics.stringWidth(label + "...", normal, 7.5) > width - 100:
                    label = label[:-1]
                label += "..."
            canvas.setFont(normal, 7.5)
            canvas.setFillColor(muted)
            canvas.drawString(margin, 105 * mm, label)
            canvas.restoreState()

        story = [para("INVOICE", "title"), Spacer(1, 2.5 * mm)]
        if data.status == "CANCELLED":
            story += [para("CANCELLED", "cancelled"),
                para("No active quantities or payable invoice balance.", "note"), Spacer(1, 2.5 * mm)]
        elif data.has_cancellations:
            story += [para("Partially cancelled - current effective quantities and values are shown.", "note"), Spacer(1, 2 * mm)]

        detail_rows = [
            [para("INVOICE NUMBER", "label"), para(data.invoice_number, "value"),
             para("INVOICE DATE", "label"), para(data.invoice_date.strftime("%d-%m-%Y") if data.invoice_date else "Not recorded", "value")],
            [para("INVOICE TYPE" if data.direct_customers and not data.po_number else "SALES PO", "label"),
             para("Direct Customers" if data.direct_customers and not data.po_number else data.po_number or "Not recorded", "value"),
             para("CURRENCY", "label"), para(data.currency, "value")],
        ]
        details = Table(detail_rows, colWidths=[26 * mm, width / 2 - 26 * mm, 25 * mm, width / 2 - 25 * mm], hAlign="LEFT")
        details.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story += [details, Spacer(1, 1.5 * mm)]
        customer_rows = [("BILL TO / FACILITY", data.facility), ("CITY", data.city),
                         ("REFERENCE", data.customer_reference), ("DELIVERY TO", data.destination), ("AREA", data.area)]
        if data.po_number or not data.direct_customers:
            customer_rows.append(("INVOICE TYPE" if data.direct_customers else "PO TYPE", data.po_type))
        customer_rows = [[para(label, "label"), para(value, "value")] for label, value in customer_rows if value]
        if customer_rows:
            customer = Table(customer_rows, colWidths=[34 * mm, width - 34 * mm], hAlign="LEFT")
            customer.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
            story.append(customer)
        story.append(Spacer(1, 3 * mm))
        if data.financial_review:
            story += [para("Financial review required: unrecorded net prices or VAT are not inferred. The saved effective inclusive values are retained.", "note"), Spacer(1, 2 * mm)]

        summary_rows = [
            [para("Total Quantity", "label"), para(f"{data.total_quantity:,}", "number")],
            [para("Net Amount", "label"), para(_money(data.net_amount), "number")],
            [para("VAT Amount", "label"), para(_money(data.vat_amount), "number")],
            [para(f"Grand Total ({data.currency})", "label"), para(_money(data.total_amount), "total")],
        ]
        totals = Table(summary_rows, colWidths=[52 * mm, 43 * mm], hAlign="RIGHT")
        totals.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LINEABOVE", (0, -1), (-1, -1), 0.7, green),
            ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EDF3EE")),
        ]))
        # A table inside a spanning table cell ignores its hAlign. A full-width
        # two-column wrapper explicitly anchors the financial block on the right.
        summary = Table([["", totals]], colWidths=[width - 95 * mm, 95 * mm], hAlign="LEFT")
        summary.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        closing = [Spacer(1, 3 * mm), summary]
        if data.lines:
            has_po_lines = any(line.po_line_id is not None for line in data.lines)
            widths = [10 * mm] + ([12 * mm] if has_po_lines else []) + [26 * mm, width - (114 if has_po_lines else 102) * mm, 15 * mm, 20 * mm, 11 * mm, 20 * mm]
            headings = ["S.No."] + (["PO Line"] if has_po_lines else []) + ["Item Code / NUPCO", "Item Description", "Qty", "Unit Price", "VAT %", "Total Incl. VAT"]
            rows = [[para(value, "head") for value in headings]]
            multiple_po = len({line.po_number for line in data.lines}) > 1
            for index, line in enumerate(data.lines, 1):
                description = line.description + (f"\nPO: {line.po_number}" if multiple_po else "")
                codes = line.item_code + ("\n" if line.item_code and line.nupco_code else "") + line.nupco_code
                rows.append([para(str(index), "center")] + ([para(line.line_number)] if has_po_lines else []) + [para(codes),
                    para(description), para(f"{line.quantity:,}", "number"), para(_money(line.net_unit_price) if line.net_unit_price is not None else "-", "number"),
                    para(_vat(line.vat_rate), "number"), para(_money(line.total_amount), "number")])
            commands = [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EAF0EB")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#FAFCFA")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.35, border),
                ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
            # Normally keep the final item and totals together, avoiding a page
            # carrying only the seal and a detached financial summary. If a long
            # description exceeds that space, permit its natural continuation.
            last_row_height = max(cell.wrap(widths[i] - 8, doc.height)[1] for i, cell in enumerate(rows[-1])) + 10
            max_row_height = max(max(cell.wrap(widths[i] - 8, doc.height)[1] for i, cell in enumerate(row)) + 10 for row in rows[1:])
            header_height = max(cell.wrap(widths[i] - 8, doc.height)[1] for i, cell in enumerate(rows[0])) + 10
            split_in_row = int(max_row_height + header_height > doc.height)
            totals_height = totals.wrap(95 * mm, doc.height)[1] + 3 * mm
            if last_row_height + totals_height + 35 < doc.height:
                rows.append([closing] + [""] * (len(widths) - 1))
                commands[1] = ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#FAFCFA")])
                commands[3] = ("GRID", (0, 0), (-1, -2), 0.35, border)
                commands += [("SPAN", (0, -1), (-1, -1)), ("NOSPLIT", (0, -2), (-1, -1)),
                    ("LEFTPADDING", (0, -1), (-1, -1), 0), ("RIGHTPADDING", (0, -1), (-1, -1), 0),
                    ("TOPPADDING", (0, -1), (-1, -1), 0), ("BOTTOMPADDING", (0, -1), (-1, -1), 0)]
                table = LongTable(rows, colWidths=widths, repeatRows=1, hAlign="LEFT", splitByRow=1, splitInRow=split_in_row)
                table.setStyle(TableStyle(commands))
                story.append(table)
            else:
                table = LongTable(rows, colWidths=widths, repeatRows=1, hAlign="LEFT", splitByRow=1, splitInRow=split_in_row)
                table.setStyle(TableStyle(commands))
                story += [table, KeepTogether(closing)]
        else:
            story += [para("No active invoice items.", "note"), KeepTogether(closing)]

        if data.workflow_entries:
            story += [Spacer(1, 4 * mm), para("INVOICE STATUS AND DOCUMENT REFERENCES", "label"), Spacer(1, 2 * mm)]
            tracking_rows = [[para("Field", "head"), para("Invoice Reference / Status", "head")]]
            tracking_rows.extend([para(label), para(value)] for label, value in data.workflow_entries)
            tracking = LongTable(tracking_rows, colWidths=[48 * mm, width - 48 * mm], repeatRows=1,
                hAlign="LEFT", splitByRow=1, splitInRow=1)
            tracking.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EAF0EB")),
                ("GRID", (0, 0), (-1, -1), 0.35, border), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story.append(tracking)

        frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
            leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        doc.addPageTemplates(PageTemplate(id="OfficialInvoice", frames=[frame], onPage=page_marks))
        doc.build(story, canvasmaker=InvoiceCanvas)
        # The existing composition retains the original header/footer resources
        # and flattens the approved seal once, on the final page, without redrawing.
        composed = _official_background(buffer.getvalue())
        reader = PdfReader(BytesIO(composed))
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        writer.add_metadata({"/Title": f"Invoice {data.invoice_number}", "/Author": company,
            "/Subject": "Current effective invoice" if data.status != "CANCELLED" else "Cancelled invoice"})
        output = BytesIO()
        writer.write(output)
        return output.getvalue()
    except InvoicePDFError:
        raise
    except GuaranteeLetterError as exc:
        raise InvoicePDFError(str(exc).replace("Guarantee Letter", "Invoice PDF").replace("issuing a letter", "downloading an invoice")) from exc
    except Exception as exc:
        raise InvoicePDFError("The invoice could not be formatted inside the approved letterhead. Review its saved content and PDF font configuration.") from exc
