from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from io import BytesIO

from flask import Blueprint, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from openpyxl import load_workbook

from app.core.excel import excel_report_filename, xlsx_response_bytes
from app.core.pagination import paginate
from app.core.security import module_permissions, permission_required
from app.core.timezone import format_business_datetime
from app.extensions import db
from app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
from app.modules.invoices.queries import invoice_export_lines_statement, invoice_line_list_statement, visible_lines_statement
from app.modules.invoices.services import (
    InvoiceValidationError, MAX_BULK_ROWS, groups_from_bulk_rows, invoice_number_exists, order_line_states,
    resolve_bulk_po_lines, resolve_bulk_rows, save_invoice_groups, searchable_orders, serialize_line_state, update_invoice_header as update_invoice_header_service,
)
from app.modules.operations.sales_scope import scope_for_user

bp = Blueprint("invoices", __name__, url_prefix="/invoices", template_folder="templates")
PERMISSION_KEY = "invoices"
invoices_view_required = permission_required(PERMISSION_KEY, "view")
invoices_edit_required = permission_required(PERMISSION_KEY, "edit")


def _money_hidden() -> bool:
    return bool(scope_for_user(current_user).restricted)


def _filters() -> dict:
    return {
        key: request.args.get(key, "")
        for key in ("q", "po", "line", "item", "receipt", "paid", "payment_date", "asn", "gr", "sus", "tender", "hospital", "sales_rep", "date_from", "date_to", "status")
    }


def _line_groups(invoice_ids: list[int]) -> dict[int, list]:
    groups: dict[int, list] = defaultdict(list)
    if invoice_ids:
        for line in db.session.execute(visible_lines_statement(current_user, invoice_ids)).unique().scalars():
            groups[int(line.invoice_id)].append(line)
    return groups


def _invoice_summary(invoice: Invoice, lines: list, *, include_money: bool) -> dict:
    po_refs = []
    item_names = []
    tender_values = []
    hospital_values = []
    sales_values = []
    qty = 0
    value = Decimal("0.000")
    for line in lines:
        po = str(line.operations_order.external_po_number if line.operations_order else "").strip()
        if po and po not in po_refs:
            po_refs.append(po)
        item = str(line.item.item_name if line.item else "").strip()
        if item and item not in item_names:
            item_names.append(item)
        for collection, raw in (
            (tender_values, line.tender_snapshot), (hospital_values, line.hospital_store_snapshot),
            (sales_values, line.sales_rep_name_snapshot or (line.sales_rep.username if line.sales_rep else None)),
        ):
            text = str(raw or "").strip()
            if text and text not in collection:
                collection.append(text)
        qty += int(line.invoice_qty or 0)
        value += Decimal(line.line_value or 0)
    def compact(values, singular="Multiple"):
        if not values:
            return "—"
        if len(values) == 1:
            return values[0]
        return f"{len(values)} {singular}" if singular.endswith("s") else "Multiple"
    return {
        "invoice": invoice,
        "po_summary": po_refs[0] if len(po_refs) == 1 else (f"{len(po_refs)} POs" if po_refs else "—"),
        "line_count": len(lines),
        "item_summary": item_names[0] if len(item_names) == 1 else (f"{len(item_names)} Items" if item_names else "—"),
        "total_qty": qty,
        "total_value": value if include_money else None,
        "tender": compact(tender_values),
        "hospital": compact(hospital_values),
        "sales_rep": compact(sales_values),
    }


@bp.get("")
@login_required
@invoices_view_required
def list_invoices():
    filters = _filters()
    # Operational Invoice List is intentionally line-level: one row per Invoice
    # Line while Header normalization remains one Invoice -> many Lines.
    page = paginate(invoice_line_list_statement(current_user, filters), request.args.get("page", 1))
    include_money = not _money_hidden()
    return render_template(
        "invoices/list.html", page=page, rows=page.items, filters=filters,
        invoice_permissions=module_permissions(current_user, PERMISSION_KEY), money_hidden=not include_money,
    )


@bp.get("/add")
@login_required
@invoices_edit_required
def add_invoice():
    return render_template(
        "invoices/add.html", invoice_permissions=module_permissions(current_user, PERMISSION_KEY),
        money_hidden=_money_hidden(),
    )


@bp.get("/bulk")
@login_required
@invoices_edit_required
def bulk_entry():
    return render_template(
        "invoices/bulk.html", invoice_permissions=module_permissions(current_user, PERMISSION_KEY),
        money_hidden=_money_hidden(),
    )


@bp.get("/check-number")
@login_required
@invoices_edit_required
def check_number():
    value = request.args.get("invoice_number", "")
    try:
        exists = invoice_number_exists(value)
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, exists=exists, message="Invoice number already exists." if exists else "Invoice number is available.")


@bp.get("/lookup/orders")
@login_required
@invoices_edit_required
def lookup_orders():
    try:
        rows = searchable_orders(current_user, request.args.get("q", ""))
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, results=rows)


@bp.get("/lookup/orders/<int:order_id>/lines")
@login_required
@invoices_edit_required
def lookup_order_lines(order_id: int):
    states = order_line_states(current_user, order_id)
    include_money = not _money_hidden()
    return jsonify(ok=True, results=[serialize_line_state(row, include_money=include_money) for row in states])


@bp.post("/create")
@login_required
@invoices_edit_required
def create_invoice():
    payload = request.get_json(silent=True) or {}
    try:
        groups = [{
            "invoice_number": payload.get("invoice_number"),
            "receipt": payload.get("receipt"),
            "asn_number": payload.get("asn_number"),
            "gr_number": payload.get("gr_number"),
            "sus_number": payload.get("sus_number"),
            "paid": payload.get("paid"),
            "payment_date": payload.get("payment_date"),
            "remarks": payload.get("remarks"),
            "lines": payload.get("lines") or [],
        }]
        created = save_invoice_groups(groups=groups, actor_user=current_user, bulk=False)
        db.session.commit()
        invoice = created[0]
        return jsonify(ok=True, invoice_id=int(invoice.id), invoice_number=invoice.invoice_number, redirect=url_for("invoices.invoice_details", invoice_id=invoice.id))
    except InvoiceValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), errors=exc.errors), 400
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False, error="Invoice number already exists."), 409


@bp.post("/bulk/resolve")
@login_required
@invoices_edit_required
def resolve_bulk():
    payload = request.get_json(silent=True) or {}
    try:
        result = resolve_bulk_po_lines(payload.get("rows") or [], actor_user=current_user, include_money=not _money_hidden())
        return jsonify(result), (200 if result.get("ok") else 400)
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc), errors=exc.errors), 400


@bp.post("/bulk/save")
@login_required
@invoices_edit_required
def save_bulk():
    payload = request.get_json(silent=True) or {}
    raw_rows = payload.get("rows") or []
    try:
        preview = resolve_bulk_rows(raw_rows, actor_user=current_user, include_money=not _money_hidden())
        if not preview.get("ok"):
            raise InvoiceValidationError("Bulk validation failed. Correct all rows before saving.", errors=preview.get("errors") or [])
        # Inject canonical line IDs produced by the batch resolver. The resolver is
        # rerun above and final save locks/revalidates every exact line again.
        resolved_by_row = {int(row["row"]): row for row in preview.get("rows") or []}
        enriched = []
        for idx, row in enumerate(raw_rows, start=1):
            merged = dict(row)
            merged["operations_line_id"] = resolved_by_row[idx].get("operations_line_id")
            enriched.append(merged)
        groups = groups_from_bulk_rows(enriched)
        created = save_invoice_groups(groups=groups, actor_user=current_user, bulk=True)
        db.session.commit()
        return jsonify(
            ok=True,
            invoice_count=len(created),
            line_count=sum(len(group.get("lines") or []) for group in groups),
            invoice_numbers=[row.invoice_number for row in created],
            message=f"{len(created)} Invoice(s) saved successfully. No partial save occurred.",
            redirect=url_for("invoices.list_invoices"),
        )
    except InvoiceValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), errors=exc.errors), 400
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False, error="Bulk save rejected because an Invoice Number already exists. No Invoices were saved."), 409


@bp.get("/<int:invoice_id>")
@login_required
@invoices_view_required
def invoice_details(invoice_id: int):
    invoice = db.session.get(Invoice, invoice_id)
    if invoice is None:
        return render_template("errors/404.html"), 404
    lines = list(db.session.execute(visible_lines_statement(current_user, [invoice_id])).unique().scalars())
    if not lines:
        return render_template("errors/403.html", default_landing_endpoint="invoices.list_invoices"), 403
    include_money = not _money_hidden()
    line_ids = sorted({int(row.operations_order_line_id) for row in lines})
    previous_qty = {}
    if line_ids:
        previous_qty = {int(line_id): int(qty or 0) for line_id, qty in db.session.execute(
            select(InvoiceLine.operations_order_line_id, func.coalesce(func.sum(InvoiceLine.invoice_qty), 0))
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .where(
                Invoice.status == INVOICE_STATUS_ACTIVE,
                Invoice.id < int(invoice.id),
                InvoiceLine.operations_order_line_id.in_(line_ids),
            )
            .group_by(InvoiceLine.operations_order_line_id)
        ).all()}
    return render_template(
        "invoices/details.html", invoice=invoice, lines=lines, money_hidden=not include_money,
        previous_qty=previous_qty,
        total_qty=sum(int(row.invoice_qty or 0) for row in lines),
        total_value=sum((Decimal(row.line_value or 0) for row in lines), Decimal("0.000")) if include_money else None,
        invoice_permissions=module_permissions(current_user, PERMISSION_KEY),
    )




@bp.get("/<int:invoice_id>/quick-view")
@login_required
@invoices_view_required
def invoice_quick_view(invoice_id: int):
    invoice = db.session.get(Invoice, invoice_id)
    if invoice is None:
        return "Invoice not found.", 404
    lines = list(db.session.execute(visible_lines_statement(current_user, [invoice_id])).unique().scalars())
    if not lines:
        return "Invoice is outside your authorized scope.", 403
    include_money = not _money_hidden()
    return render_template(
        "invoices/_quick_view.html", invoice=invoice, lines=lines, money_hidden=not include_money,
        total_qty=sum(int(row.invoice_qty or 0) for row in lines),
        total_value=sum((Decimal(row.line_value or 0) for row in lines), Decimal("0.000")) if include_money else None,
    )

@bp.post("/<int:invoice_id>/header")
@login_required
@invoices_edit_required
def update_invoice_header(invoice_id: int):
    # Visibility is re-checked on the deep link before allowing edits.
    visible = list(db.session.execute(visible_lines_statement(current_user, [invoice_id]).limit(1)).scalars())
    if not visible:
        return jsonify(ok=False, error="Invoice is outside your authorized scope."), 403
    payload = request.get_json(silent=True) or {}
    try:
        invoice = update_invoice_header_service(invoice_id=invoice_id, actor_id=current_user.id, payload=payload)
        db.session.commit()
        return jsonify(ok=True, message=f"Invoice {invoice.invoice_number} updated successfully.")
    except InvoiceValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 400


def _excel_invoice_rows(upload) -> list[dict]:
    if upload is None or not getattr(upload, "filename", ""):
        raise InvoiceValidationError("Choose an Invoice Excel file.")
    if not str(upload.filename).lower().endswith(".xlsx"):
        raise InvoiceValidationError("Invoice upload must be an .xlsx file.")
    try:
        wb = load_workbook(upload.stream, read_only=True, data_only=True)
        ws = wb.active
    except Exception as exc:
        raise InvoiceValidationError("Unable to read the Invoice Excel file.") from exc
    def key(value):
        return " ".join(str(value or "").strip().upper().replace("_", " ").split())
    aliases = {
        "PO NUMBER": "po_number", "PO NUMBER *": "po_number", "PO": "po_number",
        "PO LINE": "line_number", "PO LINE *": "line_number", "LINE": "line_number",
        "INVOICE QTY": "invoice_qty", "INVOICE QTY *": "invoice_qty", "QTY": "invoice_qty",
        "INVOICE NUMBER": "invoice_number", "INVOICE NUMBER *": "invoice_number",
    }
    required = {"po_number", "line_number", "invoice_qty", "invoice_number"}
    header_row=None
    mapped=[]
    # APEX styled exports/templates place headers below report metadata; also accept a plain row-1 workbook.
    for row_no, values in enumerate(ws.iter_rows(min_row=1, max_row=min(20, ws.max_row or 20), values_only=True), start=1):
        candidate=[aliases.get(key(value)) for value in values]
        if required.issubset({value for value in candidate if value}):
            header_row=row_no; mapped=candidate; break
    if header_row is None:
        raise InvoiceValidationError("Excel must contain PO NUMBER, PO LINE, INVOICE QTY and INVOICE NUMBER columns.")
    rows=[]
    for excel_row_no, values in enumerate(ws.iter_rows(min_row=header_row+1, values_only=True), start=header_row+1):
        row={}
        for field, value in zip(mapped, values):
            if field:
                row[field] = "" if value is None else str(value).strip()
        if not any(str(row.get(field) or "").strip() for field in required):
            continue
        row.update({"receipt": False, "asn_number": "", "gr_number": "", "sus_number": "", "paid": False, "payment_date": "", "remarks": ""})
        row["excel_row"] = excel_row_no
        rows.append(row)
        if len(rows) > MAX_BULK_ROWS:
            raise InvoiceValidationError(f"Invoice Excel Upload supports up to {MAX_BULK_ROWS} rows per submission.")
    if not rows:
        raise InvoiceValidationError("Invoice Excel file contains no data rows.")
    return rows


def _save_uploaded_invoice_rows(raw_rows: list[dict]):
    preview = resolve_bulk_rows(raw_rows, actor_user=current_user, include_money=not _money_hidden())
    if not preview.get("ok"):
        raise InvoiceValidationError("Excel validation failed. Correct all rows before saving.", errors=preview.get("errors") or [])
    resolved_by_row = {int(row["row"]): row for row in preview.get("rows") or []}
    enriched=[]
    for idx,row in enumerate(raw_rows,start=1):
        merged=dict(row)
        merged["operations_line_id"] = resolved_by_row[idx].get("operations_line_id")
        enriched.append(merged)
    groups=groups_from_bulk_rows(enriched)
    created=save_invoice_groups(groups=groups, actor_user=current_user, bulk=True)
    return created, groups, preview


@bp.post("/excel/preview")
@login_required
@invoices_edit_required
def excel_preview():
    try:
        raw_rows=_excel_invoice_rows(request.files.get("file"))
        preview=resolve_bulk_rows(raw_rows, actor_user=current_user, include_money=not _money_hidden())
        return jsonify(ok=bool(preview.get("ok")), rows=preview.get("rows") or [], errors=preview.get("errors") or [], raw_rows=raw_rows, line_count=len(raw_rows)), (200 if preview.get("ok") else 400)
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc), errors=exc.errors), 400


@bp.post("/excel/save")
@login_required
@invoices_edit_required
def excel_save():
    payload=request.get_json(silent=True) or {}
    raw_rows=payload.get("rows") or []
    try:
        created,groups,_preview=_save_uploaded_invoice_rows(raw_rows)
        db.session.commit()
        return jsonify(ok=True, invoice_count=len(created), line_count=sum(len(group.get("lines") or []) for group in groups), message=f"{len(created)} Invoice(s) imported successfully. No partial save occurred.", redirect=url_for("invoices.list_invoices"))
    except InvoiceValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), errors=exc.errors), 400
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False, error="Invoice Excel Upload rejected because an Invoice Number already exists. No Invoices were saved."), 409


@bp.get("/excel-template.xlsx")
@login_required
@invoices_edit_required
def excel_template():
    headers=["PO NUMBER *","PO LINE *","INVOICE QTY *","INVOICE NUMBER *"]
    output=xlsx_response_bytes(headers, [], report_name="Invoice Excel Upload Template", sheet_name="Invoices")
    return send_file(output, as_attachment=True, download_name="APEX_Invoice_Excel_Upload_Template.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.get("/export.xlsx")
@login_required
@invoices_view_required
def export_invoices():
    filters = _filters()
    include_money = not _money_hidden()
    lines = db.session.execute(invoice_export_lines_statement(current_user, filters)).unique().scalars()
    headers = [
        "PO", "LINE", "INVOICE NUMBER", "ITEM CODE", "NUPCO", "ITEM NAME", "INVOICE QTY",
        "RECEIPT", "ASN", "GR", "SUS", "VALUE", "PAID", "PAYMENT DATE", "TENDER",
        "HOSPITAL / NUPCO STORE", "SALES REP", "CREATED",
    ]

    def rows():
        for line in lines:
            invoice = line.invoice
            item = line.item
            value = Decimal(line.line_value or 0) if include_money else "Restricted"
            yield [
                line.operations_order.external_po_number if line.operations_order else "",
                line.operations_line.line_number if line.operations_line else "",
                invoice.invoice_number,
                item.item_code if item else "", item.nupco_code if item else "", item.item_name if item else "",
                int(line.invoice_qty or 0), "Yes" if invoice.receipt else "No", invoice.asn_number or "",
                invoice.gr_number or "", invoice.sus_number or "", value, "Yes" if invoice.paid else "No",
                invoice.payment_date.isoformat() if invoice.payment_date else "", line.tender_snapshot or "",
                line.hospital_store_snapshot or "", line.sales_rep_name_snapshot or (line.sales_rep.username if line.sales_rep else ""),
                format_business_datetime(invoice.created_at),
            ]

    output = xlsx_response_bytes(
        headers, rows(), report_name="Invoice Detail Report", sheet_name="Invoices", filters={k: v for k, v in filters.items() if v},
        total_columns=["INVOICE QTY"] + (["VALUE"] if include_money else []),
    )
    return send_file(output, as_attachment=True, download_name=excel_report_filename("Invoice_Detail_Report"), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.get("/bulk-template.xlsx")
@login_required
@invoices_edit_required
def bulk_template():
    headers = ["PO NUMBER *", "PO LINE *"]
    output = xlsx_response_bytes(headers, [], report_name="Invoice Bulk Entry Template", sheet_name="Bulk Invoices")
    return send_file(output, as_attachment=True, download_name="APEX_Invoice_Bulk_Entry_Template.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)
