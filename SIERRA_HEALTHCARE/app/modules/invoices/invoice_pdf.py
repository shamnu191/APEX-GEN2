"""Read-only, persisted Healthcare invoice document.

Existing invoice permissions and financial snapshots remain authoritative.
The bilingual renderer uses the approved fixed seller profile; no fiscal status,
signature, allocation, or customer metadata is fabricated during a download.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from reportlab.pdfbase import pdfmetrics


MONEY = Decimal("0.001")
ZERO = Decimal("0.000")


class InvoicePDFError(ValueError):
    """Incomplete or inconsistent canonical data must not become an invoice."""


@dataclass(frozen=True)
class InvoicePDFBatch:
    batch: str
    mfg_date: str
    exp_date: str
    quantity: int
    item_code: str = ""
    item_name: str = ""
    source: str = ""
    kind: str = "DELIVERED"
    shared: bool = False
    replacement: bool = False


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
    description_ar: str = ""
    uom: str = ""
    batches: tuple[InvoicePDFBatch, ...] = ()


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
    e_inv_number: str = ""
    sales_order_number: str = ""
    created_by: str = ""
    created_at: datetime | None = None
    notes: str = ""
    # This build has no verified fiscal issuance/QR integration. An external
    # E-Inv Number is never treated as evidence of tax-document issuance.
    document_kind: str = "PREVIEW"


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
            description_ar=_text(getattr(item, "item_name_ar", None) or getattr(item, "arabic_name", None), "Arabic item name"),
            uom=_text(getattr(line, "uom_snapshot", None) or getattr(po_line, "unit_of_measure", None)
                      or getattr(item, "unit_of_measure", None), "Unit of measure"),
            quantity=quantity, net_unit_price=net_unit, vat_rate=vat_rate,
            net_amount=net, vat_amount=vat, total_amount=total, financial_review=review,
        ))
    if not prepared and not cancelled:
        raise InvoicePDFError("The invoice has no active items. Review its current cancellation or amendment state.")
    review = any(line.financial_review for line in prepared)
    po_numbers, types, facilities, areas, destinations, order_refs, customer_refs, cities = [], [], [], [], [], [], [], []
    for line in metadata_lines:
        po_line, order, item = source_relationships(line)
        if order:
            po_numbers.append(_text(order.external_po_number, "Sales PO Number"))
            order_refs.append(_text(getattr(order, "order_ref", None), "Sales Order Number"))
            customer_refs.append(_text(getattr(po_line, "hospital_internal_po", None), "Customer reference"))
            cities.append(_text(getattr(po_line, "city", None), "Facility city"))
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
        city=_text(getattr(invoice, "city", None), "City") or _unique(cities),
        customer_reference=_text(getattr(invoice, "customer_reference", None), "Customer Reference") or _unique(customer_refs),
        direct_customers=direct_customers, workflow_entries=tuple(tracking),
        e_inv_number=_text(getattr(invoice, "e_inv_number", None), "E-Inv Number"),
        sales_order_number=_unique(order_refs),
        created_by=_text(getattr(getattr(invoice, "created_by", None), "username", None), "Created by"),
        created_at=getattr(invoice, "created_at", None),
        notes=_text(getattr(invoice, "remarks", None), "Invoice notes"),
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
        row = register_row(user, invoice_id, include_delivery=False)
        invoice = db.session.scalar(select(Invoice).where(Invoice.id == invoice_id)
                                    .options(joinedload(Invoice.created_by)).execution_options(populate_existing=True))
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
        from .invoice_pdf_sources import invoice_batch_data
        batches = invoice_batch_data(user, invoice, lines)
        document = replace(document, lines=tuple(replace(line, batches=batches.get(line.id, ())) for line in document.lines))
        # Detect a concurrent amendment between the scoped header and line reads.
        current_version = db.session.scalar(select(Invoice.workflow_version).where(Invoice.id == invoice_id))
        if current_version is None or int(current_version) != version:
            raise InvoicePDFError("The invoice changed during download. Download its current PDF again.")
    return document


def filename(data):
    # Preserve the actual business reference, replacing filesystem separators
    # and control characters only. Download never creates or reserves a number.
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", data.invoice_number).strip(" .")[:160]
    return f"{value or data.id}.pdf"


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
    """Render only the immutable authorized document; no database access."""
    from .invoice_pdf_render import render_invoice
    try:
        return render_invoice(data)
    except InvoicePDFError:
        raise
    except Exception as exc:
        raise InvoicePDFError("The invoice PDF could not be generated. Review its saved document data and installed bilingual PDF resources.") from exc
