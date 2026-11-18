"""Factory reference cover with the customer's immutable issued PO attached."""
from io import BytesIO
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from SIERRA_LIFE.app.core.timezone import format_business_date
from .references import factory_order_references


def build_factory_reference_pdf(po, document):
    """Leave the stored source bytes untouched and include them as an attachment.

    The original pages follow a local identity cover. The issued document is
    also embedded byte-for-byte for recipients needing the original attachment.
    No operational quantities or customer terms are rewritten by this report.
    """
    references = factory_order_references(po)
    styles = getSampleStyleSheet()
    green = colors.HexColor("#0B3D35")
    muted = colors.HexColor("#66758C")
    styles.add(ParagraphStyle("FactoryTitle", fontName="Helvetica-Bold", fontSize=23,
        leading=29, textColor=green, spaceAfter=12))
    styles.add(ParagraphStyle("FactoryLabel", fontName="Helvetica", fontSize=10,
        leading=14, textColor=muted))
    styles.add(ParagraphStyle("FactoryValue", fontName="Helvetica-Bold", fontSize=12,
        leading=17, textColor=colors.HexColor("#172033")))
    styles.add(ParagraphStyle("FactoryBody", fontName="Helvetica", fontSize=11,
        leading=17, textColor=colors.HexColor("#172033")))

    def text(value, style):
        return Paragraph(escape(str(value)) if value is not None else "Not recorded", styles[style])

    rows = [
        ("Sierra Life PO Number", references["life_po_number"]),
        ("Customer PO Reference", references["customer_po_reference"]),
        ("Customer Name", references["customer_name"]),
        ("Source Workspace", references["source_workspace"]),
        ("PO Date", format_business_date(po.created_at)),
        ("Issued Document Version", str(document.document_version)),
    ]
    table = Table([[text(label, "FactoryLabel"), text(value, "FactoryValue")] for label, value in rows],
        colWidths=[58 * mm, 112 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F7F6")),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#D7E0E3")),
        ("LINEBELOW", (0, 0), (-1, -2), 0.45, colors.HexColor("#D7E0E3")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 12),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
    ]))
    cover = BytesIO()
    doc = SimpleDocTemplate(cover, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=23 * mm, bottomMargin=22 * mm, title="Sierra Life Factory Order Reference")
    doc.build([
        text("SIERRA LIFE", "FactoryLabel"), Spacer(1, 3 * mm),
        text("Factory Order Reference", "FactoryTitle"), Spacer(1, 6 * mm), table,
        Spacer(1, 12 * mm),
        text("Use the Sierra Life PO Number for internal Factory tracking. Retain the Customer PO Reference when communicating with the customer.", "FactoryBody"),
        Spacer(1, 5 * mm),
        text("The customer's issued Purchase Order follows this reference sheet. Its requested items, quantities and agreed document contents are preserved. The original PDF is also embedded as an attachment.", "FactoryBody"),
    ])
    writer = PdfWriter()
    writer.append(PdfReader(BytesIO(cover.getvalue())))
    original = bytes(document.pdf_content)
    writer.append(PdfReader(BytesIO(original)))
    writer.add_attachment(document.filename, original)
    writer.add_metadata({"/Title": f"{po.po_ref} - Factory Order Reference",
        "/Subject": f"Customer PO Reference: {references['customer_po_reference'] or 'Not recorded'}",
        "/Author": "Sierra Life"})
    output = BytesIO()
    writer.write(output)
    return output.getvalue()
