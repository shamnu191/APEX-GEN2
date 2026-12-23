from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from io import BytesIO

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError, DBAPIError
from openpyxl import load_workbook

from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.import_identifiers import nupco_identifier
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.invoices.queries import invoice_export_lines_statement, invoice_line_list_statement, invoice_quantity_filter, visible_lines_statement
from SIERRA_HEALTHCARE.app.modules.invoices.services import (
    InvoiceValidationError, MAX_BULK_ROWS, groups_from_bulk_rows, invoice_identity_for_number, invoice_number_exists, order_line_states,
    resolve_bulk_po_lines, resolve_bulk_rows, save_invoice_groups, searchable_orders, serialize_line_state, update_invoice_header as update_invoice_header_service,
)
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.core.upload_contracts import MAX_XLSX_ROWS
from SIERRA_HEALTHCARE.app.modules.invoices.uploading import (upload_bytes, parse_invoice_workbook,
    invoice_template_path, MAX_INVOICE_XLSX_BYTES)
from SIERRA_HEALTHCARE.app.modules.invoices.upload_flow import (preview_token, checked_preview,
    begin_idempotent_import, record_import, confirmation_outcome, bound_large_import)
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


@bp.before_request
def bound_invoice_excel_request():
    if request.endpoint in {'invoices.excel_preview', 'invoices.excel_save', 'invoices.excel_errors',
            'invoices.excel_preview_page', 'invoices.excel_confirmation_status'}:
        # Cap multipart buffering before request.files even without Content-Length.
        request.max_content_length = MAX_INVOICE_XLSX_BYTES + 2 * 1024 * 1024
        request.max_form_memory_size = 2 * 1024 * 1024
        request.max_form_parts = 12


@bp.after_request
def private_invoice_excel_response(response):
    if request.endpoint and request.endpoint.startswith('invoices.excel_'):
        response.headers['Cache-Control'] = 'no-store, private'
    return response


def _money_hidden() -> bool:
    return bool(scope_for_user(current_user).restricted)


def _public_import_result(result):
    """The receipt keeps every identity; the browser needs only its summary."""
    return {key:value for key,value in result.items() if key!='invoice_ids'}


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
    from .commitments import booking_id_from_payload
    booking_context = None
    try:
        booking_id = booking_id_from_payload(request.args)
        if booking_id:
            from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import booking_invoice_credits
            from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
            credits = booking_invoice_credits(current_user, booking_id)
            if not any(credits.values()):
                raise InvoiceValidationError('This delivery booking has no uninvoiced quantity remaining.')
            header = db.session.get(OperationsBookingHeader, booking_id)
            booking_context = dict(booking_header_id=str(header.id), booking_ref=header.booking_ref,
                operations_order_id=str(header.operations_order_id), po_number=header.order.external_po_number)
    except (ValueError, InvoiceValidationError) as exc:
        abort(400, description=str(exc))
    except PermissionError as exc:
        abort(403, description=str(exc))
    return render_template(
        "invoices/add.html", booking_context=booking_context, invoice_permissions=module_permissions(current_user, PERMISSION_KEY),
        money_hidden=_money_hidden(), invoice_business_date=business_today().isoformat(), invoice_action_permissions=permissions(current_user),
    )


@bp.get("/bulk")
@login_required
@invoices_edit_required
def bulk_entry():
    return render_template(
        "invoices/bulk.html", invoice_permissions=module_permissions(current_user, PERMISSION_KEY),
        money_hidden=_money_hidden(), invoice_business_date=business_today().isoformat(),
    )


@bp.get("/check-number")
@login_required
@invoices_edit_required
def check_number():
    value = request.args.get("invoice_number", "")
    status = 200
    try:
        excluded = request.args.get('exclude_invoice_id')
        if excluded not in (None, ''):
            from .amendments import _load
            from .operations_services import integer
            excluded = integer(excluded, 'Invoice ID')
            _load(current_user, excluded)
        else:
            excluded = None
        identity = invoice_identity_for_number(value, exclude_invoice_id=excluded)
        exists = identity is not None
        payload = {'ok': True, 'exists': exists,
            'message': 'Invoice Number already exists.' if exists else 'Invoice Number is available.'}
        # Existence is required by the shared uniqueness scope. A details link
        # is returned only if the entire existing invoice is authorized.
        if exists and module_permissions(current_user, PERMISSION_KEY).view:
            from .operations_services import _base_register
            authorized = _base_register(current_user, invoice_ids=(identity,))
            if db.session.scalar(select(authorized.c.id).where(authorized.c.id == identity)) is not None:
                payload['existing_url'] = url_for('invoices.invoice_details', invoice_id=identity)
    except InvoiceValidationError as exc:
        payload, status = {'ok': False, 'error': str(exc)}, 400
    except PermissionError as exc:
        payload, status = {'ok': False, 'error': str(exc)}, 403
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception('Invoice Number lookup failed.')
        payload, status = {'ok': False, 'error': 'Invoice Number could not be checked. Please try again.'}, 503
    response = jsonify(payload)
    response.status_code = status
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get("/lookup/orders")
@login_required
@invoices_edit_required
def lookup_orders():
    try:
        from .manual import orders
        rows = orders(current_user, request.args.get("q", ""), workflow=request.args.get("workflow",""))
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, results=rows)


@bp.get("/lookup/orders/<int:order_id>/lines")
@login_required
@invoices_edit_required
def lookup_order_lines(order_id: int):
    from .manual import order_lines
    from .commitments import booking_id_from_payload
    try:
        return jsonify(ok=True, **order_lines(current_user, order_id, workflow=request.args.get('workflow',''), include_money=not _money_hidden(),
            booking_header_id=booking_id_from_payload(request.args), query=request.args.get('q',''),
            page=request.args.get('page',1), per_page=request.args.get('per_page',10)))
    except InvoiceValidationError as exc:
        return _preparation_error(exc)
    except PermissionError as exc:
        return _preparation_error(exc, 403)


@bp.get('/lookup/items')
@login_required
@invoices_edit_required
def lookup_items():
    from .manual import item_options
    try:
        return jsonify(ok=True, **item_options(current_user, request.args.get('q',''),
            page=request.args.get('page',1), per_page=request.args.get('per_page',10)))
    except InvoiceValidationError as exc:
        return _preparation_error(exc)
    except PermissionError as exc:
        return _preparation_error(exc,403)


def _preparation_error(exc, status=400):
    db.session.rollback()
    return jsonify(ok=False, error=str(exc)), status, {'Cache-Control': 'private, no-store'}


@bp.get('/api/po/<int:order_id>/lines/<int:line_id>/active-bookings')
@login_required
@invoices_edit_required
def active_line_booking_options(order_id, line_id):
    """Only current booking lines linked to this exact PO AND PO Line."""
    try:
        from .line_booking_entry import candidates
        return jsonify(ok=True, **candidates(current_user, order_id, line_id,
            page=request.args.get('page', 1), per_page=request.args.get('per_page', 50))), 200, {'Cache-Control': 'private, no-store'}
    except InvoiceValidationError as exc: return _preparation_error(exc)
    except PermissionError as exc: return _preparation_error(exc, 403)
    except SQLAlchemyError:
        current_app.logger.exception('Exact PO-line booking options could not be loaded.')
        return _preparation_error(InvoiceValidationError('Unable to read active bookings for this PO line.'), 503)


@bp.get('/api/bookings')
@login_required
@invoices_edit_required
def list_active_bookings():
    try:
        from .booking_creation import search
        data=search(current_user,request.args.get('q',''),page=request.args.get('page',1),per_page=request.args.get('per_page',10))
        return jsonify(ok=True,**data),200,{'Cache-Control':'private, no-store'}
    except InvoiceValidationError as exc:return _preparation_error(exc)
    except PermissionError as exc:return _preparation_error(exc,403)
    except SQLAlchemyError:
        current_app.logger.exception('Active booking invoice choices could not be loaded.')
        return _preparation_error(InvoiceValidationError('Active bookings could not be loaded. Please try again.'),503)


@bp.get('/api/bookings/<kind>/<int:booking_id>')
@login_required
@invoices_edit_required
def active_booking_details(kind,booking_id):
    try:
        from .booking_creation import detail
        data=detail(current_user,kind,booking_id,operations_order_id=request.args.get('operations_order_id'),include_money=not _money_hidden())
        return jsonify(ok=True,booking=data),200,{'Cache-Control':'private, no-store'}
    except InvoiceValidationError as exc:return _preparation_error(exc)
    except PermissionError as exc:return _preparation_error(exc,403)
    except SQLAlchemyError:
        current_app.logger.exception('Booked invoice information could not be loaded.')
        return _preparation_error(InvoiceValidationError('The booked invoice information could not be loaded. Please try again.'),503)


@bp.post('/api/preview')
@login_required
@invoices_edit_required
def preview_invoice():
    try:
        from .manual import preview
        data = preview(current_user, request.get_json(silent=True), include_money=not _money_hidden())
        return jsonify(ok=True, **data), 200, {'Cache-Control': 'private, no-store'}
    except InvoiceValidationError as exc: return _preparation_error(exc)
    except PermissionError as exc: return _preparation_error(exc, 403)
    except SQLAlchemyError:
        current_app.logger.exception('Invoice preview could not be loaded.')
        return _preparation_error(InvoiceValidationError('Invoice information could not be loaded. Your entered values have been kept; please try again.'), 503)


@bp.get('/<int:invoice_id>/amend')
@login_required
@invoices_edit_required
def amend_invoice(invoice_id):
    try:
        from .amendments import _load
        from .operations_services import permissions
        invoice, _, _, _ = _load(current_user, invoice_id)
        return render_template('invoices/add.html', amend_invoice_id=str(invoice_id),
            invoice_permissions=module_permissions(current_user, PERMISSION_KEY), money_hidden=_money_hidden(),
            invoice_business_date=invoice.invoice_date.isoformat(), invoice_action_permissions=permissions(current_user)), 200, {'Cache-Control': 'private, no-store'}
    except InvoiceValidationError as exc: return _preparation_error(exc)
    except PermissionError as exc: return _preparation_error(exc, 403)


@bp.get('/api/invoices/<int:invoice_id>/amend-options')
@login_required
@invoices_edit_required
def amend_options(invoice_id):
    try:
        from .amendments import options
        return jsonify(ok=True, **options(current_user, invoice_id, include_money=not _money_hidden(),
            operations_order_id=request.args.get('operations_order_id'),
            order_supplied='operations_order_id' in request.args, query=request.args.get('q',''),
            page=request.args.get('page',1), per_page=request.args.get('per_page',10))), 200, {'Cache-Control': 'private, no-store'}
    except InvoiceValidationError as exc: return _preparation_error(exc)
    except PermissionError as exc: return _preparation_error(exc, 403)
    except SQLAlchemyError:
        current_app.logger.exception('Invoice amendment options could not be loaded.')
        return _preparation_error(InvoiceValidationError('Invoice items could not be loaded. Please try again.'), 503)


@bp.post('/api/invoices/<int:invoice_id>/amend-review')
@login_required
@invoices_edit_required
def preview_amendment(invoice_id):
    try:
        from .amendments import preview
        data = preview(current_user, invoice_id, request.get_json(silent=True), include_money=not _money_hidden())
        return jsonify(ok=True, **data), 200, {'Cache-Control': 'private, no-store'}
    except InvoiceValidationError as exc: return _preparation_error(exc)
    except PermissionError as exc: return _preparation_error(exc, 403)
    except SQLAlchemyError:
        current_app.logger.exception('Invoice amendment review could not be loaded.')
        return _preparation_error(InvoiceValidationError('The amendment could not be reviewed. Your entered values have been kept; please try again.'), 503)


@bp.post('/api/invoices/<int:invoice_id>/amend')
@login_required
@invoices_edit_required
def confirm_amendment(invoice_id):
    try:
        from .amendments import confirm
        from . import operations_services as service
        from .operations_routes import FILTER_KEYS
        payload=request.get_json(silent=True)
        if not isinstance(payload,dict):
            raise InvoiceValidationError('Provide valid amendment information.')
        supplied=payload.get('view_filters',{})
        if not isinstance(supplied,dict) or any(not isinstance(value,(str,int,float,type(None))) for value in supplied.values()):
            raise InvoiceValidationError('The current invoice filters must be a valid form.')
        sublist=service.normalize_sublist(payload.get('sublist') or 'all')
        current_filters={key:supplied.get(key,'') for key in FILTER_KEYS}
        current_filters['sublist']=sublist
        result = confirm(current_user, invoice_id, payload, listing_filters=current_filters,
            visible_ids=payload.get('visible_ids',[]))
        db.session.flush()
        result['invoice']=service.detail_data(current_user,invoice_id,sublist)
        result['version']=result['invoice']['version']
        if result.get('replayed'):
            result['listing_absolute']=service.listing_absolute_state(current_user,current_filters)
        db.session.commit()
        return jsonify(ok=True, **result, redirect=url_for('invoices.invoice_details', invoice_id=invoice_id)), 200, {'Cache-Control': 'private, no-store'}
    except InvoiceValidationError as exc: return _preparation_error(exc)
    except PermissionError as exc: return _preparation_error(exc, 403)
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None)
        message = ('Invoice Number already belongs to another invoice. Enter an available number and review the amendment again.'
            if constraint == 'uq_invoices_number_norm' else
            'The invoice changed concurrently. Review its current items before confirming again.')
        return _preparation_error(InvoiceValidationError(message), 409)
    except SQLAlchemyError:
        current_app.logger.exception('Invoice amendment could not be saved.')
        return _preparation_error(InvoiceValidationError('The amendment could not be saved. Your entered values have been kept; retry the same confirmation.'), 503)


@bp.get('/<int:invoice_id>/pdf')
@login_required
@invoices_view_required
def invoice_pdf(invoice_id):
    try:
        from .invoice_pdf import load_document, render, filename, InvoicePDFError
        document = load_document(current_user, invoice_id)
        response = send_file(BytesIO(render(document, current_app.config)), mimetype='application/pdf',
            as_attachment=True, download_name=filename(document), max_age=0, conditional=False, etag=False)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.vary.add('Cookie')
        return response
    except PermissionError as exc: return _preparation_error(exc, 403)
    except (InvoiceValidationError, InvoicePDFError) as exc: return _preparation_error(exc)
    except SQLAlchemyError:
        current_app.logger.exception('Invoice PDF could not be generated.')
        return _preparation_error(InvoiceValidationError('The invoice document could not be loaded. Please try again.'), 503)


@bp.post("/create")
@login_required
@invoices_edit_required
def create_invoice():
    payload = request.get_json(silent=True) or {}
    try:
        from .manual import create
        from SIERRA_HEALTHCARE.app.core.timezone import business_today
        result = create(current_user, payload)
        db.session.commit()
        detail_url = url_for('invoices.invoice_details', invoice_id=int(result['invoice_id']))
        return jsonify(ok=True, **result, detail_url=detail_url,
            pdf_url=url_for('invoices.invoice_pdf', invoice_id=int(result['invoice_id'])),
            invoice_date_default=business_today().isoformat(), redirect=detail_url), 200, {'Cache-Control': 'private, no-store'}
    except InvoiceValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), errors=exc.errors), 400
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False, error="Invoice number already exists."), 409
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 403
    except SQLAlchemyError:
        current_app.logger.exception('Manual invoice could not be saved.')
        return _preparation_error(InvoiceValidationError('The invoice could not be saved. Your entered values have been kept; retry the same confirmation.'), 503)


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


@bp.get("/<int:invoice_id>/full-view")
@login_required
@invoices_view_required
def invoice_full_detail(invoice_id: int):
    from .register_queries import authorized_ids
    from .operations_routes import render_register
    if not 0 < invoice_id <= 9223372036854775807:
        return "Invoice not found.",404
    # Authorize the permanent parent ID without loading register cards, counts,
    # financial projections or other invoices. The canonical detail endpoint
    # performs its existing independent authorization when the page loads it.
    if db.session.scalar(authorized_ids(current_user,bounded=True).where(Invoice.id==invoice_id)) is None:
        return "Invoice was not found in your authorized workspace and scope.",403
    return render_register(detail_id=invoice_id)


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
        active_invoice_remarks=canonical['remarks'], canonical=canonical,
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


@bp.get("/excel-upload")
@login_required
@invoices_edit_required
def excel_workspace():
    return render_template('invoices/upload.html',
        invoice_permissions=module_permissions(current_user, PERMISSION_KEY))


def _invoice_excel_filename():
    upload = request.files.get('file')
    filename = str(getattr(upload, 'filename', '') or 'Invoice.xlsx').replace('\\', '/').rsplit('/', 1)[-1]
    return ''.join(character for character in filename if ord(character) >= 32)[:240]


def _invoice_import_database_failure(exc):
    db.session.rollback()
    state = getattr(getattr(exc, 'orig', None), 'sqlstate', None)
    if state in {'55P03', '40P01', '40001', '57014', '23514', '23505', '23503'}:
        return jsonify(ok=False, error='The database rejected or timed out this import because of a concurrent change or validation constraint. No partial import was committed. Upload & Compare the workbook again.'), 409
    return jsonify(ok=False, outcome_unknown=True,
        error='The database response was interrupted. Check Current Import before retrying this confirmation; a lost response does not prove rollback.'), 503


@bp.post("/excel/preview")
@login_required
@invoices_edit_required
def excel_preview():
    try:
        from .upload_preview import store_preview, preview_page
        bound_large_import()
        data=upload_bytes(request.files.get("file"))
        raw_rows=parse_invoice_workbook(data)
        options=normalized_options(request.form.get('options'))
        result=universal_preview(raw_rows, current_user, options=options, include_money=not _money_hidden())
        token = preview_token(data, current_user.id, fingerprint=result['fingerprint'], options=options) if result.get('ok') else None
        cached = store_preview(result, current_user, filename=_invoice_excel_filename(), confirmation_token=token)
        public = preview_page(cached, current_user)
        return jsonify(public), (200 if result.get("ok") else 400)
    except PermissionError as exc:
        return jsonify(ok=False,error=str(exc)),403
    except InvoiceValidationError as exc:
        db.session.rollback()
        from .upload_flow import public_validation_failure
        return jsonify(public_validation_failure(exc)),400
    except DBAPIError as exc:
        return _invoice_import_database_failure(exc)


@bp.post("/excel/preview/page")
@login_required
@invoices_edit_required
def excel_preview_page():
    from .upload_preview import preview_page
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify(ok=False, error='Submit a valid invoice preview page request.'), 400
    try:
        return jsonify(preview_page(payload.get('preview_cache_token'), current_user,
            page=payload.get('page', 1), per_page=payload.get('per_page', 10),
            search=payload.get('q', ''), status=payload.get('status', ''),
            view=payload.get('view', 'invoices'), invoice_key=payload.get('invoice_key')))
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 400


@bp.post("/excel/confirmation-status")
@login_required
@invoices_edit_required
def excel_confirmation_status():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify(ok=False, error='Submit a valid invoice confirmation identity.'), 400
    try:
        return jsonify(ok=True, **confirmation_outcome(payload.get('preview_token'), current_user.id))
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 400


@bp.post("/excel/save")
@login_required
@invoices_edit_required
def excel_save():
    try:
        bound_large_import()
        data=upload_bytes(request.files.get("file"))
        options=normalized_options(request.form.get('options'))
        claims=checked_preview(request.form.get("preview_token"),data,current_user.id,options=options)
        # One statement remains bounded even while a large transaction processes
        # many batches. Do not wait indefinitely behind another user's correction.
        db.session.execute(text("SELECT set_config('lock_timeout', '5000ms', true), "
            "set_config('statement_timeout', '55000ms', true)"))
        replay=begin_idempotent_import(claims)
        if replay is not None:
            db.session.rollback()
            return jsonify(ok=True, **_public_import_result(replay), message="This confirmed workbook was already imported.", redirect=url_for("invoices.list_invoices"))
        raw_rows=parse_invoice_workbook(data)
        preview=universal_preview(raw_rows,current_user,options=options,include_money=not _money_hidden(),lock=True)
        if not preview['ok']:
            db.session.rollback()
            from .upload_preview import store_preview, preview_page
            cached = store_preview(preview, current_user, filename=_invoice_excel_filename())
            public = preview_page(cached, current_user)
            return jsonify(public),400
        if preview['fingerprint'] != claims['state']:
            db.session.rollback()
            return jsonify(ok=False,error='Sales PO information, quantities or invoice workflow changed after preview. Validate the workbook again to review the current result.'),409
        # Browser comparison rows are already stored in the immutable preview.
        # After the exact fingerprint passes, retain only the authoritative write
        # plan and summaries while inserting the large transaction.
        del raw_rows
        preview.pop('rows', None)
        preview.pop('opening_requirements', None)
        from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
        result=apply_universal_preview(preview,current_user,upload_reference=next_serial_reference('IXU'))
        filename=_invoice_excel_filename()
        record_import(claims,**result,file_name=filename)
        db.session.commit()
        return jsonify(ok=True, **_public_import_result(result), message=f"{result['invoice_count']} invoice(s) processed. {result['summary']['new_lines']} new line(s), {result['summary']['proposed_updates']} update(s); re-imported lines were preserved without additional quantity.", redirect=url_for("invoices.list_invoices"))
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False,error=str(exc)),403
    except InvoiceValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False,error=str(exc),errors=exc.errors),400
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False,error="Invoice import conflicts with an existing Invoice Number or changed relationship. No partial import was committed."),409
    except DBAPIError as exc:
        return _invoice_import_database_failure(exc)
    except Exception:
        db.session.rollback()
        raise


@bp.post("/excel/errors.xlsx")
@login_required
@invoices_edit_required
def excel_errors():
    from .upload_errors import error_workbook_bytes
    try:
        cached = request.form.get('preview_cache_token')
        if cached:
            from .upload_preview import preview_errors
            errors, count = preview_errors(cached, current_user)
            return send_file(error_workbook_bytes(errors, total_error_count=count), as_attachment=True,
                download_name='APEX_Invoice_Upload_Errors.xlsx',
                mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', max_age=0)
        bound_large_import()
        raw_rows=_excel_invoice_rows(request.files.get("file"))
        result=universal_preview(raw_rows,current_user,options=normalized_options(request.form.get('options')),include_money=not _money_hidden())
        errors=result['errors']
    except PermissionError as exc:
        return jsonify(ok=False,error=str(exc)),403
    except InvoiceValidationError as exc:
        if cached:
            return jsonify(ok=False, error=str(exc)), 400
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


@bp.get("/export.xlsx")  # Compatibility for existing links, now served as CSV.
@bp.route("/export.csv", methods=["GET", "POST"])
@login_required
@invoices_view_required
def export_invoices():
    from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
    from SIERRA_HEALTHCARE.app.core.csv_reports import csv_control, csv_download
    from .csv_export import HEADERS, export_rows
    from .operations_services import normalize_sublist, permissions, require_permission
    from .operations_routes import filters

    try:
        require_permission(current_user, "export")
        control = csv_control()
        if control is not None:
            return control
        money = not permissions(current_user)["money_hidden"]
        selected = filters()
        from apex_runtime.report_filters import validate
        validate(choices={'scope': ('filtered', 'full')},
                 fields=(*selected, 'dataset', 'csv_job', 'paid', 'asn', 'origin_workspace',
                         'invoice_id', 'selected_invoice', 'invoice_page', 'invoice_item_page'))
        sublist = normalize_sublist(selected.get("sublist"))
        scope = "full" if request.args.get("scope") == "full" else "filtered"
        if scope == "full":
            selected = {"sublist": sublist, "sort": selected.get("sort")}
        else:
            for key in ("page", "per_page", "selected"):
                selected.pop(key, None)
        dataset = request.args.get("dataset", "register")
        rows = export_rows(current_user, selected, dataset, money)
    except PermissionError as exc:
        return jsonify(ok=False, error=str(exc)), 403
    except InvoiceValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 400

    name = "APEX_Cancelled_Invoices" if sublist == "cancelled" else "APEX_Invoices"
    add_audit_event(module="INVOICES", action="invoices_exported", entity_type="invoice_export",
                    summary=f"Invoices {dataset} CSV download requested.", actor_id=current_user.id,
                    metadata={"format": "CSV", "scope": scope, "dataset": dataset, "filters": selected,
                              "financial_values_visible": money, "columns": HEADERS[dataset]})
    return csv_download(f"{name}_{dataset}", HEADERS[dataset], rows, permission="invoices")


@bp.get("/bulk-template.xlsx")
@login_required
@invoices_edit_required
def bulk_template():
    headers = ["PO NUMBER *", "PO LINE *"]
    output = xlsx_response_bytes(headers, [], report_name="Invoice Bulk Entry Template", sheet_name="Bulk Invoices")
    return send_file(output, as_attachment=True, download_name="APEX_Invoice_Bulk_Entry_Template.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


from .operations_routes import register_routes
register_routes(bp)
