"""0163: official, read-only A4 Guarantee Letter rendering.

Only server-resolved canonical values enter this module. No database access,
network requests, stock writes, or generated official marks. The supplied official
letterhead and its original seal are bundled verbatim. Only approved wording and
font configuration are variable; the browser cannot provide artwork or file paths.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Image, KeepTogether, LongTable, Paragraph, Spacer, Table, TableStyle

REFERENCE_COMPANY = "Alasgmary Trading Company"
REFERENCE_WORDING = "We ({company_name}) would like to confirm that we guarantee to replace any expired and slow-moving item as per below details."
MAX_INT = 9223372036854775807

class GuaranteeLetterError(ValueError):
    """Missing or inconsistent document data must never become an official letter."""

@dataclass(frozen=True)
class LetterBatch:
    receipt_id: str
    batch: str
    expiry: date
    quantity: int

@dataclass(frozen=True)
class LetterData:
    po_number: str
    line_number: str
    item_name: str
    area: str
    quantity: int
    batches: tuple[LetterBatch, ...]
    issue_date: date
    provisional: bool
    booking_reference: str = ""


def text(value, label, *, required=True):
    result = str(value or "").strip()
    if required and not result:
        raise GuaranteeLetterError(f"{label} is missing. Correct the canonical record before downloading a Guarantee Letter.")
    if any(ord(c) < 32 and c not in "\n\t" for c in result):
        raise GuaranteeLetterError(f"{label} contains invalid control characters.")
    return result


def positive_integer(value, label):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise GuaranteeLetterError(f"{label} must be a positive whole number.")
    result = int(value)
    if result > MAX_INT:
        raise GuaranteeLetterError(f"{label} exceeds the supported quantity range.")
    return result


def as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise GuaranteeLetterError("A selected batch has no valid expiry date. Correct its canonical batch record.") from None


def letter_data(row, *, issue_date, provisional, booking_reference=""):
    """Combine positions only by canonical receipt ID, never printed batch name."""
    if not isinstance(provisional, bool):
        raise GuaranteeLetterError("An explicit draft/final document status is required.")
    po = text(row.get("po_number"), "PO Number")
    line = text(row.get("line_number"), "PO Line Number")
    item = text(row.get("item_name"), "Item Name")
    area = text(row.get("area"), "PO Line Area")
    if area.casefold() in {"multiple areas", "unknown", "not specified", "—", "-"}:
        raise GuaranteeLetterError("The PO Line Area is missing or ambiguous. A single canonical area is required.")
    qty = positive_integer(row.get("qty"), "Allocated quantity")
    grouped = {}
    for batch in row.get("batches", []):
        rid = str(positive_integer(batch.get("inventory_id"), "Batch identity"))
        name = text(batch.get("batch"), "Batch Number")
        exp = as_date(batch.get("exp_date"))
        value = positive_integer(batch.get("qty"), "Batch quantity")
        old = grouped.get(rid)
        if old and (old[0] != name or old[1] != exp):
            raise GuaranteeLetterError("One canonical batch has conflicting metadata. Recheck the allocation.")
        grouped[rid] = (name, exp, value + (old[2] if old else 0))
    if not grouped or sum(v[2] for v in grouped.values()) != qty:
        raise GuaranteeLetterError("Batch quantities do not equal the selected line quantity. Recheck the allocation.")
    if not provisional and not str(booking_reference or "").strip():
        raise GuaranteeLetterError("A finalized letter requires a canonical committed Booking Reference.")
    batches = tuple(LetterBatch(rid, v[0], v[1], v[2]) for rid, v in
                    sorted(grouped.items(), key=lambda pair: (pair[1][1], int(pair[0]))))
    return LetterData(po, line, item, area, qty, batches, as_date(issue_date), provisional, str(booking_reference or ""))


def filename(data):
    safe = lambda v: re.sub(r"[^A-Za-z0-9_.-]+", "_", v).strip("._")[:90] or "Line"
    return f"Guarantee_{safe(data.po_number)}_{safe(data.line_number)}.pdf"


def _font(config, key, fallback):
    path = str(config.get(key) or "").strip()
    if not path:
        return fallback
    file = Path(path)
    if not file.is_file() or file.suffix.lower() not in {".ttf", ".otf"}:
        raise GuaranteeLetterError(f"Configured {key} is not a supported local font file.")
    name = "GL_" + sha256(str(file.resolve()).encode()).hexdigest()[:16]
    if name not in pdfmetrics.getRegisteredFontNames():
        try:
            pdfmetrics.registerFont(TTFont(name, str(file)))
        except Exception as exc:
            raise GuaranteeLetterError(f"Configured {key} could not be loaded.") from exc
    return name


# The original upload is a scanned PDF page. It is embedded as PDF artwork:
# no re-rendering, recompression, replacement logo or newly generated seal.
OFFICIAL_LETTERHEAD = Path(__file__).resolve().parents[2] / "resources/guarantee/sierra_healthcare_letterhead.pdf"
OFFICIAL_LETTERHEAD_SHA256 = "10da686c9b50b777bb9d8fbebaa0ebd129026f0e74b736a20003983eaa1f206d"


def _official_background(overlay_bytes: bytes) -> bytes:
    from copy import deepcopy
    from pypdf import PdfReader, PdfWriter, Transformation
    from pypdf.generic import RectangleObject, NameObject, DictionaryObject, DecodedStreamObject
    try:
        original = OFFICIAL_LETTERHEAD.read_bytes()
        if sha256(original).hexdigest() != OFFICIAL_LETTERHEAD_SHA256:
            raise GuaranteeLetterError("The official letterhead resource is missing or changed. Restore the approved PDF before issuing a letter.")
        source = PdfReader(BytesIO(original))
        if len(source.pages) != 1:
            raise GuaranteeLetterError("The approved letterhead must contain exactly one page.")
        artwork = source.pages[0]
        # The uploaded blue seal is an existing Stamp annotation with its own
        # appearance stream. Flatten that exact appearance once for printing;
        # never regenerate, trace, rasterize, or duplicate a company mark.
        final_artwork = deepcopy(artwork)
        annotations = artwork.get("/Annots")
        annotations = annotations.get_object() if annotations else []
        seal_ops = []
        xobjects = final_artwork["/Resources"].get("/XObject")
        if xobjects is None:
            xobjects = DictionaryObject()
            final_artwork["/Resources"][NameObject("/XObject")] = xobjects
        else:
            xobjects = xobjects.get_object()
        for annotation in annotations:
            annotation = annotation.get_object()
            if annotation.get("/Subtype") != "/Stamp":
                continue
            appearance = annotation["/AP"]["/N"]
            if list(appearance.get("/Matrix", [1,0,0,1,0,0])) != [1,0,0,1,0,0]:
                raise GuaranteeLetterError("The approved seal appearance has an unsupported transform.")
            x0,y0,x1,y1 = map(float,annotation["/Rect"])
            bx0,by0,bx1,by1 = map(float,appearance["/BBox"])
            sx,sy = (x1-x0)/(bx1-bx0),(y1-y0)/(by1-by0)
            name = NameObject("/GLOriginalSeal"+str(len(seal_ops)))
            xobjects[name] = appearance
            seal_ops.append(f"q {sx:.12f} 0 0 {sy:.12f} {x0-bx0*sx:.12f} {y0-by0*sy:.12f} cm {name} Do Q\n")
        if len(seal_ops) != 1:
            raise GuaranteeLetterError("The approved letterhead must contain its one original seal.")
        stream = DecodedStreamObject()
        stream.set_data(final_artwork.get_contents().get_data()+b"\n"+"".join(seal_ops).encode("ascii"))
        final_artwork[NameObject("/Contents")] = stream
        for background in (artwork,final_artwork):
            if "/Annots" in background:
                del background["/Annots"]
        pages = PdfReader(BytesIO(overlay_bytes))
        writer = PdfWriter()
        w, h = A4
        sw, sh = float(artwork.mediabox.width), float(artwork.mediabox.height)
        transform = Transformation().scale(w/sw, h/sh)
        for index, content in enumerate(pages.pages):
            page = writer.add_blank_page(width=w, height=h)
            if index == len(pages.pages)-1:
                # Only the final page carries the original seal, once.
                page.merge_transformed_page(final_artwork, transform)
            else:
                # Authorized continuation treatment: retain the exact original
                # header and footer artwork, but do not repeat the printed seal.
                # PDF clipping uses the original resources without rasterizing.
                for box in ((0, sh-100, sw, sh), (0, 0, sw, 155)):
                    band = deepcopy(artwork)
                    band.cropbox = RectangleObject(box)
                    page.merge_transformed_page(band, transform)
            page.merge_page(content)
        writer.add_metadata({"/Title": "Guarantee Letter", "/Author": REFERENCE_COMPANY,
                             "/Subject": "PO-line Guarantee Letter"})
        output = BytesIO(); writer.write(output)
        return output.getvalue()
    except GuaranteeLetterError:
        raise
    except Exception as exc:
        raise GuaranteeLetterError("The official Guarantee Letter could not be composed. Verify the installed PDF dependency and approved letterhead resource.") from exc


def render(data: LetterData, config: dict, *, recipient=None, attention=None) -> bytes:
    """Overlay customer content without a booking-status label or signature block.

    `provisional` remains internal evidence used by the data boundary, never a
    printed customer status. The caller must revalidate unbooked proposals.
    """
    company = text(config.get("GUARANTEE_COMPANY_NAME", REFERENCE_COMPANY), "Issuing company")
    wording = text(config.get("GUARANTEE_WORDING", REFERENCE_WORDING), "Approved guarantee wording").replace("{company_name}", company)
    normal = _font(config, "GUARANTEE_FONT_PATH", "Helvetica")
    bold = _font(config, "GUARANTEE_BOLD_FONT_PATH", normal if normal != "Helvetica" else "Helvetica-Bold")
    recipient = text(recipient, "Recipient") if recipient else "National Unified Procurement Co (NUPCO)"
    attention = text(attention, "Attention") if attention else "Warehouse Manager"
    values = [company, wording, recipient, attention, data.item_name, data.area, data.po_number, data.line_number,
              data.booking_reference, *[batch.batch for batch in data.batches]]
    for font_name in {normal, bold}:
        font = pdfmetrics.getFont(font_name)
        for value in values:
            for char in value:
                if char in "\n\t": continue
                if hasattr(font.face, "charToGlyph"):
                    valid = ord(char) in font.face.charToGlyph
                else:
                    try: char.encode("cp1252"); valid = True
                    except UnicodeEncodeError: valid = False
                if not valid:
                    raise GuaranteeLetterError("The letter contains characters unsupported by the configured PDF font. Configure an approved Unicode font before issuing it.")
    ink, green = colors.HexColor("#243F38"), colors.HexColor("#34594D")
    muted, border = colors.HexColor("#59685F"), colors.HexColor("#CBD4CE")
    styles = {
        "body": ParagraphStyle("GLBody", fontName=normal, fontSize=10, leading=14, textColor=ink),
        "label": ParagraphStyle("GLLabel", fontName=bold, fontSize=9, leading=12.5, textColor=muted),
        "value": ParagraphStyle("GLValue", fontName=normal, fontSize=9.6, leading=13, textColor=ink),
        "title": ParagraphStyle("GLTitle", fontName=bold, fontSize=17, leading=23, textColor=green),
        "th": ParagraphStyle("GLTH", fontName=bold, fontSize=9, leading=12, textColor=ink),
        "cell": ParagraphStyle("GLCell", fontName=normal, fontSize=9.2, leading=12.3, textColor=ink, splitLongWords=True),
        "qty": ParagraphStyle("GLQty", fontName=normal, fontSize=9.2, leading=12.3, textColor=ink, alignment=TA_RIGHT),
        "small": ParagraphStyle("GLSmall", fontName=normal, fontSize=8, leading=11, textColor=muted),
    }
    para = lambda value, kind="body": Paragraph(escape(str(value)).replace("\n", "<br/>"), styles[kind])
    buffer = BytesIO()
    # Original header ends near y=82pt from top; seal begins near y=557pt.
    # The full body is confined to y=106..529pt, leaving a clear seal gap.
    margin = 16*mm
    doc = BaseDocTemplate(buffer, pagesize=A4, leftMargin=margin, rightMargin=margin,
        topMargin=37.5*mm, bottomMargin=110*mm,
        title=f"Guarantee Letter - PO {data.po_number} / {data.line_number}", author=company)
    width = doc.width
    def page_marks(canvas, document):
        canvas.saveState(); canvas.setFont(normal, 7.5); canvas.setFillColor(muted)
        canvas.drawRightString(A4[0]-margin, 105*mm, f"Page {document.page}  |  PO {data.po_number} / Line {data.line_number}")
        canvas.restoreState()
    story = [para("GUARANTEE LETTER", "title"), Spacer(1, 3.2*mm)]
    details = [("Date", data.issue_date.strftime("%A, %B %d, %Y").replace(" 0", " ")),
        ("Customer Name", recipient+" - "+data.area),
        ("Attention", attention), ("Subject", "Guarantee Letter"),
        ("PO / Line", data.po_number+" / "+data.line_number+("  |  "+data.booking_reference if not data.provisional or data.booking_reference.startswith("GL-") else ""))]
    metadata = Table([[para(label+":", "label"), para(value, "value")] for label,value in details],
                     colWidths=[33*mm, width-33*mm], hAlign="LEFT")
    metadata.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),
        ("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),7),
        ("TOPPADDING",(0,0),(-1,-1),1.5),("BOTTOMPADDING",(0,0),(-1,-1),2.5)]))
    story += [metadata, Spacer(1,4*mm), para("Dear Sir,"), Spacer(1,2*mm), para(wording), Spacer(1,4*mm)]
    columns = [17*mm, width-17*mm-19*mm-38*mm-27*mm, 19*mm, 38*mm, 27*mm]
    rows = [[para(v, "th") for v in ("PO Item", "Item", "Quantity", "Batch", "Expiry")]]
    for batch in data.batches:
        rows.append([para(data.line_number,"cell"), para(data.item_name,"cell"),
            para(f"{batch.quantity:,}","qty"), para(batch.batch,"cell"),
            para(batch.expiry.strftime("%d-%m-%Y"),"cell")])
    total = Table([[para("Total Quantity", "label"),para(f"{data.quantity:,}", "qty")]],colWidths=[width-35*mm,35*mm])
    total.setStyle(TableStyle([("LINEBELOW",(0,0),(-1,-1),.5,border),
        ("LEFTPADDING",(0,0),(-1,-1),6),("RIGHTPADDING",(0,0),(-1,-1),6),
        ("TOPPADDING",(0,0),(-1,-1),7),("BOTTOMPADDING",(0,0),(-1,-1),7)]))
    closing = [total,Spacer(1,4*mm),para("Regards,"),Spacer(1,1.5*mm),para(company)]
    base_style = [("BACKGROUND",(0,0),(-1,0),colors.HexColor("#EAF0EB")),
        ("VALIGN",(0,0),(-1,-1),"TOP"),("GRID",(0,0),(-1,-1),.35,border),
        ("LEFTPADDING",(0,0),(-1,-1),6),("RIGHTPADDING",(0,0),(-1,-1),6),
        ("TOPPADDING",(0,0),(-1,-1),5),("BOTTOMPADDING",(0,0),(-1,-1),5)]
    item_height = para(data.item_name,"cell").wrap(columns[1]-12,doc.height)[1]
    if item_height < doc.height/3:
        # A final batch travels with the total/closing, preventing an isolated
        # closing-and-seal page when the table continues.
        table = LongTable(rows+[[closing,"","","",""]],colWidths=columns,repeatRows=1,hAlign="LEFT",splitByRow=1)
        base_style[2] = ("GRID",(0,0),(-1,-2),.35,border)
        table.setStyle(TableStyle(base_style+[("SPAN",(0,-1),(-1,-1)),("NOSPLIT",(0,-2),(-1,-1)),
            ("LEFTPADDING",(0,-1),(-1,-1),0),("RIGHTPADDING",(0,-1),(-1,-1),0),
            ("TOPPADDING",(0,-1),(-1,-1),0),("BOTTOMPADDING",(0,-1),(-1,-1),0)]))
        story.append(table)
    else:
        table=LongTable(rows,colWidths=columns,repeatRows=1,hAlign="LEFT",splitByRow=1,splitInRow=1)
        table.setStyle(TableStyle(base_style)); story.extend([table,KeepTogether(closing)])
    try:
        frame=Frame(doc.leftMargin,doc.bottomMargin,doc.width,doc.height,leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)
        doc.addPageTemplates(PageTemplate(id="OfficialGuarantee",frames=[frame],onPage=page_marks))
        doc.build(story)
    except Exception as exc:
        raise GuaranteeLetterError("The Guarantee Letter could not be formatted inside the official letterhead. Check document data and configured fonts.") from exc
    return _official_background(buffer.getvalue())
