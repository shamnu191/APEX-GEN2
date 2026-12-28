from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from io import BytesIO

from flask import Blueprint, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from openpyxl import load_workbook

from SIERRA_LIFE.app.core.excel import excel_report_filename, xlsx_response_bytes
from SIERRA_LIFE.app.core.import_identifiers import nupco_identifier
from SIERRA_LIFE.app.core.pagination import paginate
from SIERRA_LIFE.app.core.security import module_permissions, permission_required
from SIERRA_LIFE.app.core.timezone import format_business_datetime
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
from SIERRA_LIFE.app.modules.invoices.queries import invoice_export_lines_statement, invoice_line_list_statement, invoice_quantity_filter, visible_lines_statement
from SIERRA_LIFE.app.modules.invoices.services import (
    InvoiceValidationError, MAX_BULK_ROWS, groups_from_bulk_rows, invoice_number_exists, order_line_states,
    resolve_bulk_po_lines, resolve_bulk_rows, save_invoice_groups, searchable_orders, serialize_line_state, update_invoice_header as update_invoice_header_service,
)
from SIERRA_LIFE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_LIFE.app.core.upload_contracts import MAX_XLSX_ROWS
from SIERRA_LIFE.app.modules.invoices.uploading import upload_bytes, parse_invoice_workbook, invoice_template_bytes
from SIERRA_LIFE.app.modules.invoices.upload_flow import (preview_token, checked_preview, begin_idempotent_import, record_import, public_preview)
from SIERRA_LIFE.app.modules.po_types.services import type_options
from SIERRA_LIFE.app.modules.po_types.presentation import ColoredRow

bp = Blueprint("invoices", __name__, url_prefix="/invoices", template_folder="templates")
PERMISSION_KEY = "invoices"
invoices_view_required = permission_required(PERMISSION_KEY, "view")
invoices_edit_required = permission_required(PERMISSION_KEY, "edit")


def _money_hidden() -> bool:
    return bool(scope_for_user(current_user).restricted)


def _filters() -> dict:
    return {
        key: request.args.get(key, "")
        for key in ("missing", "q", "po", "line", "item", "receipt", "paid", "payment_date", "payment_date_to", "asn", "gr", "sus", "tender", "hospital", "sales_rep", "date_from", "date_to", "status", "po_type_id", "sort", "dir", "invoice_qty", "qty_op")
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


@bp.get("/full-view", endpoint="full_view")
@bp.get("")
@login_required
@invoices_view_required
def list_invoices():
    if request.args.get("_folio") == "invoice_activity" and request.endpoint == 'invoices.list_invoices':
        from apex_runtime.mobile_documents import life_invoice_activity, identity
        return life_invoice_activity(identity('selected_invoice'), identity('cursor'))
    if request.args.get("_folio") == "invoice" and request.endpoint=='invoices.list_invoices':
        from apex_runtime.mobile_documents import invoice_view, identity
        return jsonify(invoice_view('life',identity('selected_invoice'))),200,{'Cache-Control':'private, no-store'}
    if request.args.get("_facets") == "1":
        from SIERRA_LIFE.app.core.facets import invoice_facets
        return invoice_facets(current_user)
    full_view = getattr(request, "endpoint", None) == "invoices.full_view"
    filters = _filters()
    if not full_view and request.headers.get("X-APEX-Preview") == "record":
        from SIERRA_LIFE.app.core.aurora_workspace import invoice_workspace, workspace_url
        workspace = invoice_workspace(filters, current_user, preview_only=True)
        html = render_template("invoices/_preview.html", workspace=workspace,
            workspace_url=workspace_url, filters=filters,
            invoice_permissions=module_permissions(current_user, PERMISSION_KEY), money_hidden=_money_hidden())
        return html, 200, {"Cache-Control":"no-store, private", "Vary":"X-APEX-Preview, Cookie", "X-APEX-Preview":"record"}
    # Operational Invoice List is intentionally line-level: one row per Invoice
    # Line while Header normalization remains one Invoice -> many Lines.
    page = paginate(
        invoice_line_list_statement(current_user, filters),
        request.args.get("page", 1),
        per_page=10,
        max_per_page=10,
    )
    include_money = not _money_hidden()
    partial = request.headers.get("X-Invoice-Fragment") == "results"
    context = dict(page=page, rows=page.items, filters=filters, full_view=full_view,
                   view_endpoint="invoices.full_view" if full_view else "invoices.list_invoices",
                   invoice_filter_error=invoice_quantity_filter(filters)[2],
                   invoice_permissions=module_permissions(current_user, PERMISSION_KEY), money_hidden=not include_money)
    from SIERRA_LIFE.app.core.aurora_workspace import invoice_workspace, workspace_url
    context.update(workspace=None if full_view else invoice_workspace(filters,current_user), workspace_url=workspace_url)
    if not partial:
        context["po_type_options"] = type_options(active_only=False)
    # Same authorized query/sort/pagination for both full page and compact refresh.
    html = render_template("invoices/_list_results.html" if partial else "invoices/list.html", **context)
    return html, 200, {"Cache-Control": "no-store, private", "Vary": "X-Invoice-Fragment, Cookie"}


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
    return parse_invoice_workbook(upload_bytes(upload))


def _save_uploaded_invoice_rows(raw_rows: list[dict]):
    preview = resolve_bulk_rows(raw_rows, actor_user=current_user, include_money=not _money_hidden(), require_nupco=True, max_rows=MAX_XLSX_ROWS)
    if not preview.get("ok"):
        raise InvoiceValidationError("Excel validation failed. Correct all rows before saving.", errors=preview.get("errors") or [])
    resolved_by_row = {int(row["row"]): row for row in preview.get("rows") or []}
    enriched=[]
    for idx,row in enumerate(raw_rows,start=1):
        merged=dict(row)
        merged["operations_line_id"] = resolved_by_row[idx].get("operations_line_id")
        merged["expected_item_id"] = resolved_by_row[idx].get("item_id")
        merged["expected_nupco_code"] = nupco_identifier(row.get("nupco_code"))
        merged["upload_identity"] = {"po_number":row.get("po_number"),"line_number":row.get("line_number")}
        merged["uploaded_context"] = {key:row.get(key) for key in ("value","tender","hospital_store","sales_rep")}
        enriched.append(merged)
    groups=groups_from_bulk_rows(enriched)
    created=save_invoice_groups(groups=groups, actor_user=current_user, bulk=True)
    return created, groups, preview


@bp.post("/excel/preview")
@login_required
@invoices_edit_required
def excel_preview():
    try:
        data=upload_bytes(request.files.get("file"))
        raw_rows=parse_invoice_workbook(data)
        result=resolve_bulk_rows(raw_rows, actor_user=current_user, include_money=not _money_hidden(), require_nupco=True, max_rows=MAX_XLSX_ROWS)
        public=public_preview(result, raw_rows)
        if result.get("ok"):
            public["preview_token"]=preview_token(data, current_user.id)
        return jsonify(public), (200 if result.get("ok") else 400)
    except InvoiceValidationError as exc:
        from .upload_flow import public_validation_failure
        return jsonify(public_validation_failure(exc)),400


@bp.post("/excel/save")
@login_required
@invoices_edit_required
def excel_save():
    try:
        data=upload_bytes(request.files.get("file"))
        claims=checked_preview(request.form.get("preview_token"),data,current_user.id)
        replay=begin_idempotent_import(claims)
        if replay is not None:
            db.session.rollback()
            return jsonify(ok=True, **replay, message="This confirmed workbook was already imported.", redirect=url_for("invoices.list_invoices"))
        raw_rows=parse_invoice_workbook(data)
        created,groups,_preview=_save_uploaded_invoice_rows(raw_rows)
        result={"invoice_count":len(created),"line_count":sum(len(g.get("lines") or []) for g in groups)}
        record_import(claims,**result)
        db.session.commit()
        return jsonify(ok=True, **result, message=f"{len(created)} Invoice(s) imported. All rows committed together.", redirect=url_for("invoices.list_invoices"))
    except InvoiceValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False,error=str(exc),errors=exc.errors),400
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False,error="Invoice import conflicts with an existing Invoice Number or changed relationship. No partial import was committed."),409
    except Exception:
        db.session.rollback()
        raise


@bp.post("/excel/errors.xlsx")
@login_required
@invoices_edit_required
def excel_errors():
    from SIERRA_LIFE.app.core.upload_errors import error_workbook_bytes
    try:
        raw_rows=_excel_invoice_rows(request.files.get("file"))
        result=resolve_bulk_rows(raw_rows, actor_user=current_user, include_money=not _money_hidden(), require_nupco=True, max_rows=MAX_XLSX_ROWS)
        errors=public_preview(result,raw_rows,error_limit=None)['errors']
    except InvoiceValidationError as exc:
        errors=exc.errors or [{"row":1,"column":"Workbook","reason":str(exc)}]
    return send_file(error_workbook_bytes(errors),as_attachment=True,download_name="APEX_Invoice_Upload_Errors.xlsx",mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",max_age=0)


@bp.get("/excel-template.xlsx")
@login_required
@invoices_edit_required
def excel_template():
    return send_file(invoice_template_bytes(), as_attachment=True, download_name="APEX_Invoice_Excel_Upload_Template.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.get("/export.xlsx")
@login_required
@invoices_view_required
def export_invoices():
    filters = _filters()
    include_money = not _money_hidden()
    lines = db.session.execute(invoice_export_lines_statement(current_user, filters)).unique().scalars()
    headers = [
        "PO", "LINE", "PO TYPE", "INVOICE NUMBER", "ITEM CODE", "NUPCO", "ITEM NAME", "INVOICE QUANTITY",
        "RECEIPT", "ASN", "GR", "SUS", "VALUE", "PAID", "PAYMENT DATE", "TENDER",
        "HOSPITAL / NUPCO STORE", "SALES REP", "CREATED", "REMARKS", "STATUS",
    ]

    def rows():
        for line in lines:
            invoice = line.invoice
            item = line.item
            value = Decimal(line.line_value or 0) if include_money else "Restricted"
            yield ColoredRow([
                line.operations_order.external_po_number if line.operations_order else "",
                line.operations_line.line_number if line.operations_line else "",
                line.operations_line.po_type.name if line.operations_line and line.operations_line.po_type else "",
                invoice.invoice_number,
                item.item_code if item else "", item.nupco_code if item else "", item.item_name if item else "",
                int(line.invoice_qty or 0), "Yes" if invoice.receipt else "No", invoice.asn_number or "",
                invoice.gr_number or "", invoice.sus_number or "", value, "Yes" if invoice.paid else "No",
                invoice.payment_date.isoformat() if invoice.payment_date else "", line.tender_snapshot or "",
                line.hospital_store_snapshot or "", line.sales_rep_name_snapshot or (line.sales_rep.username if line.sales_rep else ""),
                format_business_datetime(invoice.created_at), invoice.remarks or "", invoice.status,
            ], line.operations_line.po_type if line.operations_line else None)

    output = xlsx_response_bytes(
        headers, rows(), report_name="Invoice Detail Report", sheet_name="Invoices", filters={k: v for k, v in filters.items() if v},
        total_columns=["INVOICE QUANTITY"] + (["VALUE"] if include_money else []),
    )
    return send_file(output, as_attachment=True, download_name=excel_report_filename("Invoice_Detail_Report"), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.get("/bulk-template.xlsx")
@login_required
@invoices_edit_required
def bulk_template():
    headers = ["PO NUMBER *", "PO LINE *"]
    output = xlsx_response_bytes(headers, [], report_name="Invoice Bulk Entry Template", sheet_name="Bulk Invoices")
    return send_file(output, as_attachment=True, download_name="APEX_Invoice_Bulk_Entry_Template.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)
