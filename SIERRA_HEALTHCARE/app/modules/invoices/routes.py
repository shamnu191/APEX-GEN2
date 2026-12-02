from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from io import BytesIO

from flask import Blueprint, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from openpyxl import load_workbook

from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.import_identifiers import nupco_identifier
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.invoices.queries import invoice_export_lines_statement, invoice_line_list_statement, invoice_quantity_filter, visible_lines_statement
from SIERRA_HEALTHCARE.app.modules.invoices.services import (
    InvoiceValidationError, MAX_BULK_ROWS, groups_from_bulk_rows, invoice_number_exists, order_line_states,
    resolve_bulk_po_lines, resolve_bulk_rows, save_invoice_groups, searchable_orders, serialize_line_state, update_invoice_header as update_invoice_header_service,
)
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.core.upload_contracts import MAX_XLSX_ROWS
from SIERRA_HEALTHCARE.app.modules.invoices.uploading import upload_bytes, parse_invoice_workbook, invoice_template_path
from SIERRA_HEALTHCARE.app.modules.invoices.upload_flow import (preview_token, checked_preview, begin_idempotent_import, record_import)
from SIERRA_HEALTHCARE.app.modules.invoices.universal_upload import (
    build_preview as universal_preview, public_preview as public_universal_preview,
    apply_preview as apply_universal_preview, normalized_options,
)
from SIERRA_HEALTHCARE.app.modules.po_types.services import type_options
from SIERRA_HEALTHCARE.app.modules.po_types.presentation import ColoredRow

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
        qty += line.effective_qty
        value += line.effective_value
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
    from .operations_routes import render_register
    return render_register()


@bp.get("/add")
@login_required
@invoices_edit_required
def add_invoice():
    from SIERRA_HEALTHCARE.app.core.timezone import business_today
    from .operations_services import permissions
    return render_template(
        "invoices/add.html", invoice_permissions=module_permissions(current_user, PERMISSION_KEY),
        money_hidden=_money_hidden(), invoice_business_date=business_today().isoformat(), invoice_action_permissions=permissions(current_user),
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
            "invoice_date": payload.get("invoice_date"),
            "currency": payload.get("currency"),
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
    from .operations_services import register_row
    from flask import redirect
    try:
        register_row(current_user,invoice_id)
    except PermissionError:
        return "Invoice is outside your authorized scope.",403
    return redirect(url_for("invoices.list_invoices",selected=str(invoice_id)))


@bp.get("/<int:invoice_id>/quick-view")
@login_required
@invoices_view_required
def invoice_quick_view(invoice_id: int):
    from .operations_services import detail_data
    try:canonical=detail_data(current_user,invoice_id)
    except PermissionError:return "Invoice is outside your authorized scope.",403
    invoice = db.session.get(Invoice, invoice_id)
    if invoice is None:
        return "Invoice not found.", 404
    lines = list(db.session.execute(visible_lines_statement(current_user, [invoice_id])).unique().scalars())
    if not lines:
        return "Invoice is outside your authorized scope.", 403
    include_money = not _money_hidden()
    class EffectiveLine:
        def __init__(self,line):self.line=line
        def __getattr__(self,key):
            if key=='invoice_qty':return self.line.effective_qty
            if key=='line_value':return self.line.effective_value
            return getattr(self.line,key)
    return render_template(
        "invoices/_quick_view.html", invoice=invoice, lines=[EffectiveLine(line) for line in lines], money_hidden=not include_money,
        active_invoice_remarks=canonical['remarks'],
        total_qty=sum(row.effective_qty for row in lines),
        total_value=sum((row.effective_value for row in lines), Decimal("0.000")) if include_money else None,
    )

@bp.post("/<int:invoice_id>/header")
@login_required
@invoices_edit_required
def update_invoice_header(invoice_id: int):
    return jsonify(ok=False,error="Open the invoice under Operations > Invoicing and use its authorized GR, Status Updates or Remarks controls."),409


def _excel_invoice_rows(upload) -> list[dict]:
    return parse_invoice_workbook(upload_bytes(upload))


@bp.post("/excel/preview")
@login_required
@invoices_edit_required
def excel_preview():
    try:
        data=upload_bytes(request.files.get("file"))
        raw_rows=parse_invoice_workbook(data)
        options=normalized_options(request.form.get('options'))
        result=universal_preview(raw_rows, current_user, options=options, include_money=not _money_hidden())
        try:
            offset=max(0,int(request.form.get('preview_offset') or 0))
        except (TypeError,ValueError):
            offset=0
        public=public_universal_preview(result,row_offset=offset)
        if result.get("ok"):
            public["preview_token"]=preview_token(data, current_user.id, fingerprint=result['fingerprint'], options=options)
        return jsonify(public), (200 if result.get("ok") else 400)
    except PermissionError as exc:
        return jsonify(ok=False,error=str(exc)),403
    except InvoiceValidationError as exc:
        from .upload_flow import public_validation_failure
        return jsonify(public_validation_failure(exc)),400


@bp.post("/excel/save")
@login_required
@invoices_edit_required
def excel_save():
    try:
        data=upload_bytes(request.files.get("file"))
        options=normalized_options(request.form.get('options'))
        claims=checked_preview(request.form.get("preview_token"),data,current_user.id,options=options)
        replay=begin_idempotent_import(claims)
        if replay is not None:
            db.session.rollback()
            return jsonify(ok=True, **replay, message="This confirmed workbook was already imported.", redirect=url_for("invoices.list_invoices"))
        raw_rows=parse_invoice_workbook(data)
        preview=universal_preview(raw_rows,current_user,options=options,include_money=not _money_hidden(),lock=True)
        if not preview['ok']:
            public=public_universal_preview(preview)
            db.session.rollback()
            return jsonify(public),400
        if preview['fingerprint'] != claims['state']:
            db.session.rollback()
            return jsonify(ok=False,error='Sales PO information, quantities or invoice workflow changed after preview. Validate the workbook again to review the current result.'),409
        from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
        result=apply_universal_preview(preview,current_user,upload_reference=next_serial_reference('IXU'))
        filename=str(request.files['file'].filename or 'Invoice.xlsx').replace('\\','/').rsplit('/',1)[-1]
        filename=''.join(c for c in filename if ord(c)>=32)[:240]
        record_import(claims,**result,file_name=filename)
        db.session.commit()
        return jsonify(ok=True, **result, message=f"{result['invoice_count']} invoice(s) processed. {result['summary']['new_lines']} new line(s), {result['summary']['proposed_updates']} update(s); duplicates preserved without additional quantity.", redirect=url_for("invoices.list_invoices"))
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False,error=str(exc)),403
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
    from SIERRA_HEALTHCARE.app.core.upload_errors import error_workbook_bytes
    try:
        raw_rows=_excel_invoice_rows(request.files.get("file"))
        result=universal_preview(raw_rows,current_user,options=normalized_options(request.form.get('options')),include_money=not _money_hidden())
        errors=result['errors']
    except PermissionError as exc:
        return jsonify(ok=False,error=str(exc)),403
    except InvoiceValidationError as exc:
        errors=exc.errors or [{"row":1,"column":"Workbook","reason":str(exc)}]
    return send_file(error_workbook_bytes(errors),as_attachment=True,download_name="APEX_Invoice_Upload_Errors.xlsx",mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",max_age=0)


@bp.get("/excel-template.xlsx")
@login_required
@invoices_edit_required
def excel_template():
    template = invoice_template_path()
    return send_file(
        template, as_attachment=True, download_name=template.name,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        conditional=True, max_age=0,
    )


@bp.get("/export.xlsx")
@login_required
@invoices_view_required
def export_invoices():
    from .operations_services import export_data
    from .operations_routes import filters
    try:
        output=export_data(current_user,filters())
    except PermissionError as exc:
        return jsonify(ok=False,error=str(exc)),403
    except InvoiceValidationError as exc:
        return jsonify(ok=False,error=str(exc)),400
    return send_file(output,as_attachment=True,download_name=excel_report_filename("Operations_Invoices"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",max_age=0)


@bp.get("/bulk-template.xlsx")
@login_required
@invoices_edit_required
def bulk_template():
    headers = ["PO NUMBER *", "PO LINE *"]
    output = xlsx_response_bytes(headers, [], report_name="Invoice Bulk Entry Template", sheet_name="Bulk Invoices")
    return send_file(output, as_attachment=True, download_name="APEX_Invoice_Bulk_Entry_Template.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


from .operations_routes import register_routes
register_routes(bp)
