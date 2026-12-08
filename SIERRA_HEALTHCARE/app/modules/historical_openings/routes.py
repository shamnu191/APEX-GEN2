from __future__ import annotations
import csv
from io import StringIO
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError
from openpyxl.utils.exceptions import InvalidFileException
from flask import Blueprint, abort, jsonify, render_template, render_template_string, request, Response, stream_with_context, send_file
from flask_login import current_user, login_required
from sqlalchemy import select, func, or_, delete, update
from sqlalchemy.exc import IntegrityError, DBAPIError
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.security import permission_required
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
from .models import (OpeningImportBatch as Batch, OpeningImportRow as Stage, HistoricalOpening,
                     OpeningInvoiceMatch, OpeningImportInvoiceSelection as Selection, SalesPOImportChange as Change)
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from .smart_comparison import (StaleComparison, public_status, public_changes, new_line_values)
from .rules import OpeningValidationError, quantity, MAX_IMPORT_BYTES, EXISTING_MODES
from .request_imports import (accept_workbook, validation_step, restart_validation,
    mutable_batch, dismiss_attempt, cleanup_temporary, authorize_token, token_for,
    transaction_limits, owner_gate, ensure_current, SOURCE_KIND, BUSY_STATES,
    RequestConflict, RequestBudgetExceeded, _request_key)
from .request_commit import commit_request
from .services import require_admin, require_reason, opening_states, correct_opening, reconcile_existing_invoice
from .importing import _policy

bp = Blueprint('historical_openings', __name__, url_prefix='/operations/import', template_folder='templates')


@bp.before_request
@login_required
@permission_required('operations_order_tracking', 'edit')
def check_access():
    # Same restriction as the pre-existing unrestricted bulk Operations upload.
    if scope_for_user(current_user).restricted:
        abort(403, description='Bulk Sales Orders upload is not available to Sales-scoped accounts.')
    # Limit multipart buffering before accessing request.files, even without a
    # Content-Length header (Flask 3.1+ per-request body limit).
    request.max_content_length = MAX_IMPORT_BYTES + 1024 * 1024
    if getattr(request, 'content_length', None) is not None and request.content_length > request.max_content_length:
        raise OpeningValidationError('Maximum Sales Orders workbook size is 50 MB.')
    # Bound database lock/query waits on every workspace request.
    transaction_limits()


@bp.after_request
def no_cached_upload_state(response):
    response.headers['Cache-Control'] = 'no-store, private'
    return response


@bp.errorhandler(BadZipFile)
@bp.errorhandler(ParseError)
@bp.errorhandler(InvalidFileException)
def invalid_workbook(exc):
    db.session.rollback()
    return jsonify(ok=False, code='INVALID_WORKBOOK', error='The uploaded XLSX workbook could not be read. Re-save it as .xlsx and select the file again.'), 400


@bp.errorhandler(413)
def upload_too_large(exc):
    db.session.rollback()
    return jsonify(ok=False, code='FILE_TOO_LARGE', error='Upload exceeds the 50 MB workbook limit.'), 413


@bp.errorhandler(OpeningValidationError)
def validation_error(exc):
    db.session.rollback()
    return jsonify(ok=False, code='VALIDATION_ERROR', error=str(exc)), 400


@bp.errorhandler(RequestBudgetExceeded)
def request_budget_error(exc):
    db.session.rollback()
    return jsonify(ok=False, code='REQUEST_BUDGET', error=str(exc)), 422


@bp.errorhandler(RequestConflict)
def request_conflict(exc):
    db.session.rollback()
    return jsonify(ok=False, code='IN_FLIGHT', error=str(exc)), 409


@bp.errorhandler(StaleComparison)
def stale_comparison(exc):
    db.session.rollback()
    return jsonify(ok=False, code='STALE_COMPARISON', error=str(exc)), 409


@bp.errorhandler(IntegrityError)
def integrity_error(exc):
    db.session.rollback()
    return jsonify(ok=False, code='CONCURRENT_CHANGE', error='A concurrent edit or canonical constraint rejected the entire transaction. Revalidate the current workbook; no partial import was committed.'), 409


@bp.errorhandler(DBAPIError)
def database_error(exc):
    db.session.rollback()
    state = getattr(getattr(exc, 'orig', None), 'sqlstate', None)
    if state in {'55P03', '40P01', '40001', '57014', '23514', '23505', '23503'}:
        return jsonify(ok=False, code='DATABASE_CONFLICT', error='The database rejected or timed out this transaction. No partial business import was committed. Revalidate the current workbook.'), 409
    if state in {'42P01', '42703'}:
        return jsonify(ok=False, code='SCHEMA_MISSING', error='The database is missing a required import migration. Verify the complete migration chain through 20261129_0239_po_quantity; do not reset or stamp the database.'), 503
    # A lost COMMIT response cannot prove rollback. The receipt/state and business
    # records share one transaction; status checks resolve that same attempt.
    return jsonify(ok=False, code='OUTCOME_UNKNOWN', error='The transaction outcome could not be confirmed. Check the current confirmation result before retrying; a lost response does not prove rollback.'), 503


def _actor():
    return current_user._get_current_object()


def _batch(batch_id, *, lock=False, outcome_only=False):
    stmt = select(Batch).where(Batch.id == batch_id).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update(nowait=True)
    batch = db.session.execute(stmt).scalar_one_or_none()
    if batch is None:
        abort(404)
    # A temporary upload belongs to its authenticated owner, including Admin.
    # Separate canonical opening correction endpoints retain their Admin scope.
    if int(batch.created_by) != int(current_user.id):
        abort(403)
    authorize_token(batch, actor=_actor(), token=request.headers.get('X-Import-Token'), outcome_only=outcome_only)
    return batch


def _bool(data, key, default=False):
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise OpeningValidationError(f'{key} must be true or false.')
    return value


def _page():
    try:
        return max(1, int(request.args.get('page', 1))), min(100, max(1, int(request.args.get('per_page', 50))))
    except (ValueError, TypeError):
        raise OpeningValidationError('Invalid page number.')


def _batch_data(batch):
    return dict(id=str(batch.id), reference=batch.reference, state=batch.state, version=batch.version,
        filename=batch.file_name, summary=batch.summary or {},
        existing_invoice_mode=batch.existing_invoice_mode, acknowledge_commitments=batch.acknowledge_commitments,
        reconciliation_reason=batch.reconciliation_reason or '', processed_rows=batch.processed_rows,
        total_rows=batch.total_rows, cursor=batch.validation_cursor, error_code=batch.error_code,
        error=batch.error_summary, timings=batch.timings or {}, busy=batch.state in BUSY_STATES,
        closed=batch.dismissed_at is not None,
        expires_at=batch.expires_at.isoformat() if batch.expires_at else None,
        comparison_version=batch.comparison_version,
        created_at=batch.created_at.isoformat() if batch.created_at else None,
        compared_at=batch.compared_at.isoformat() if batch.compared_at else None,
        committed_at=batch.committed_at.isoformat() if batch.committed_at else None)


@bp.get('/')
def workspace():
    # Always empty. No current/previous attempt is queried or restored here.
    from SIERRA_HEALTHCARE.app.modules.operations.sales_po_template_contract import COLUMN_COUNT, TEMPLATE_VERSION
    return render_template('historical_openings/workspace.html', can_reconcile=bool(current_user.is_admin),
                           template_column_count=COLUMN_COUNT, template_version=TEMPLATE_VERSION)


@bp.post('/preview')
def preview():
    upload = request.files.get('file')
    if upload is None or not str(upload.filename or '').lower().endswith('.xlsx'):
        raise OpeningValidationError('Choose an .xlsx Sales Orders workbook.')
    cleanup_temporary(limit=1, row_limit=500)
    batch, token, replay = accept_workbook(upload.stream, filename=upload.filename, actor=_actor(),
        request_key=request.headers.get('Idempotency-Key') or request.form.get('request_key'), comparison_version=1)
    db.session.commit()  # temporary staging/audit only, no Sales Orders records
    return jsonify(ok=True, token=token, replay=replay, batch=_batch_data(batch)), 201


@bp.get('/current')
def current_upload():
    # Compatibility/outcome endpoint: an ordinary reopen returns nothing.
    # The browser uses a key ONLY from an unresolved request in THIS interaction.
    key = request.args.get('request_key')
    if not key:
        return jsonify(ok=True, batch=None, acceptance_pending=False)
    key = _request_key(key)
    if not owner_gate(current_user.id, probe=True):
        return jsonify(ok=True, batch=None, acceptance_pending=True)
    batch = db.session.execute(select(Batch).where(Batch.created_by == current_user.id,
        Batch.request_key == key, Batch.source_kind == SOURCE_KIND)).scalar_one_or_none()
    if batch is None:
        return jsonify(ok=True, batch=None, acceptance_pending=False)
    ensure_current(batch)
    if (batch.dismissed_at is not None or batch.cleaned_at is not None
            or batch.expires_at is None or batch.expires_at <= utcnow()):
        return jsonify(ok=True, batch=None, acceptance_pending=False)
    return jsonify(ok=True, token=token_for(batch), batch=_batch_data(batch), acceptance_pending=False)


@bp.post('/batches/<int:batch_id>/step')
def validate_next(batch_id):
    batch = _batch(batch_id, lock=True)
    payload = request.get_json(silent=True) or {}
    validation_step(batch, actor=_actor(), version=payload.get('version'), cursor=payload.get('cursor'))
    db.session.commit()  # one checkpoint, still no business records
    return jsonify(ok=True, batch=_batch_data(batch))


@bp.post('/batches/<int:batch_id>/dismiss')
def dismiss_upload(batch_id):
    batch = _batch(batch_id, lock=True, outcome_only=True)
    dismiss_attempt(batch, actor=_actor())
    db.session.commit()
    return jsonify(ok=True, batch=_batch_data(batch))


@bp.post('/batches/<int:batch_id>/recover')
def recover_upload(batch_id):
    return jsonify(ok=False, code='RETIRED_ENDPOINT', error='Start a fresh upload. Previous execution attempts are not resumed.'), 410


@bp.get('/batches')
def batches():
    return jsonify(ok=False, code='RETIRED_ENDPOINT', error='The upload screen does not list previous attempts. Required business audit records remain retained.'), 410


@bp.get('/batches/<int:batch_id>/status')
def job_status(batch_id):
    # Probe BEFORE reading state so a transaction finishing between reads cannot
    # be falsely described as rolled back. Success holds the gate to request end.
    in_progress = not owner_gate(current_user.id, probe=True)
    batch = _batch(batch_id, outcome_only=True)
    return jsonify(ok=True, batch=_batch_data(batch), confirmation_in_progress=in_progress)


@bp.get('/batches/<int:batch_id>/access')
def comparison_access(batch_id):
    # A signed token never enters a bookmark or URL. Reopening a saved result
    # uses the same authenticated owner and Staff/Edit gates as the upload.
    batch = db.session.execute(select(Batch).where(Batch.id == batch_id,
        Batch.created_by == current_user.id, Batch.comparison_version == 1)).scalar_one_or_none()
    if batch is None:
        abort(404)
    return jsonify(ok=True, batch=_batch_data(batch), token=token_for(batch))


def _comparison_pager(page_obj, *, comparison=None, history=False):
    args = request.args.to_dict()
    args.pop('per_page', None)
    if comparison is not None:
        args['comparison'] = str(comparison)
    if history:
        args = {'history_page': page_obj.page}
    return render_template_string(
        "{% from 'components/pagination.html' import render_pagination %}"
        "{{ render_pagination(page_obj, label=label, endpoint='historical_openings.workspace', "
        "page_param=page_param, page_window=5, query_args=args) }}",
        page_obj=page_obj, label='comparisons' if history else 'source lines',
        page_param='history_page' if history else 'page', args=args)


@bp.get('/history')
def comparison_history():
    page, _ = _page()
    result = paginate(select(Batch).where(Batch.created_by == current_user.id,
        Batch.comparison_version == 1).order_by(Batch.id.desc()), page, per_page=10)
    return jsonify(ok=True, batches=[_batch_data(b) for b in result.items], page=result.page,
        pages=result.pages, total=result.total, pagination_html=_comparison_pager(result, history=True))


@bp.get('/batches/<int:batch_id>/changes.xlsx')
def comparison_excel(batch_id):
    from .smart_report import comparison_workbook
    from SIERRA_HEALTHCARE.app.core.excel import ExcelExportError
    # Refresh, checkpoint and confirm share this lock. All workbook sheets must
    # describe one saved version even when another tab requests a comparison.
    batch = _batch(batch_id, lock=True, outcome_only=True)
    try:
        output = comparison_workbook(batch)
    except ExcelExportError:
        db.session.rollback()
        return jsonify(ok=False, code='REPORT_FAILED', error='The saved comparison report could not be generated within the available resources. No Sales Order changes were applied by this download.'), 422
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name=f'{batch.reference}_Changes.xlsx', max_age=0)


@bp.get('/batches/<int:batch_id>')
def batch_preview(batch_id):
    batch = _batch(batch_id, lock=True, outcome_only=True)
    if batch.comparison_version == 1:
        return _smart_batch_preview(batch)
    authorize_token(batch, actor=_actor(), token=request.headers.get('X-Import-Token'))
    page, size = _page()
    filters = [Stage.batch_id == batch_id]
    status = request.args.get('status', '').strip().upper()
    if status:
        if status == 'ISSUES':
            filters.append(Stage.status.in_(['INVALID','RECONCILIATION']))
        elif status in ('VALID','UNCHANGED','DUPLICATE','INVALID','RECONCILIATION'):
            filters.append(Stage.status == status)
        else:
            raise OpeningValidationError('Invalid validation status.')
    search = request.args.get('q', '').strip()[:160]
    if search:
        filters.append(or_(Stage.po_number.contains(search, autoescape=True), Stage.line_number == search, Stage.nupco_code == search))
    count = int(db.session.execute(select(func.count(Stage.id)).where(*filters)).scalar_one())
    rows = db.session.execute(select(Stage).where(*filters).order_by(Stage.excel_row).offset((page-1)*size).limit(size)).scalars()
    public = []
    for row in rows:
        public.append({**{key:getattr(row,key) for key in (
            'excel_row','po_number','line_number','nupco_code','item_name','po_qty','imported_remaining_qty',
            'historical_invoiced_qty','existing_effective_qty','projected_effective_qty','current_remaining_qty',
            'projected_remaining_qty','booked_qty','on_hold_qty','status','action','errors',
            'existing_invoice_mode','acknowledge_commitments','reconciliation_reason')},
            'line_type':(row.payload or {}).get('line_type','NORMAL'),
            'value':(row.payload or {}).get('adjustment_value') if (row.payload or {}).get('line_type') == 'PENALTY' else (row.payload or {}).get('entry_value'),
            'indicator':(row.payload or {}).get('entry_indicator','NORMAL'),
            'id':str(row.id), 'operations_line_id':str(row.operations_line_id) if row.operations_line_id else None})
    return jsonify(ok=True, batch=_batch_data(batch), rows=public, page=page, per_page=size,
                   total=count, pages=max(1,(count+size-1)//size))


def _smart_batch_preview(batch):
    page, _ = _page()
    stmt = select(Stage).where(Stage.batch_id == batch.id)
    status = request.args.get('status', '').strip().upper()
    if status == 'CHANGED':
        stmt = stmt.where(Stage.action == 'UPDATE_LINE', Stage.status == 'VALID')
    elif status == 'NEW':
        stmt = stmt.where(Stage.action == 'NEW_LINE', Stage.status == 'VALID')
    elif status in {'UNCHANGED', 'INVALID', 'CONFLICT', 'CONFLICTS'}:
        stmt = stmt.where(Stage.status == ('CONFLICT' if status == 'CONFLICTS' else status))
    elif status not in {'', 'ALL'}:
        raise OpeningValidationError('Invalid comparison status.')
    search = request.args.get('q', '').strip()[:160]
    if search:
        stmt = stmt.where(or_(Stage.po_number.contains(search, autoescape=True),
                            Stage.line_number == search, Stage.nupco_code == search))
    result = paginate(stmt.order_by(Stage.excel_row), page, per_page=10)
    grouped = {}
    if result.items:
        for change in db.session.execute(select(Change).where(Change.stage_row_id.in_([r.id for r in result.items]))
                .order_by(Change.stage_row_id, Change.field_name)).scalars():
            grouped.setdefault(change.stage_row_id, []).append(change)
    public = []
    for row in result.items:
        public.append(dict(id=str(row.id), excel_row=row.excel_row, po_number=row.po_number,
            line_number=row.line_number, nupco_code=row.nupco_code, item_code=(row.payload or {}).get('item_code'),
            item_name=row.item_name, review=(row.payload or {}).get("_review", {}), status=public_status(row), action=row.action, errors=row.errors,
            operations_order_id=str(row.operations_order_id) if row.operations_order_id else None,
            operations_line_id=str(row.operations_line_id) if row.operations_line_id else None,
            changes=public_changes(grouped.get(row.id, [])) if row.action != 'NEW_LINE' else new_line_values(row)))
    return jsonify(ok=True, batch=_batch_data(batch), rows=public, page=result.page, per_page=result.per_page,
                   total=result.total, pages=result.pages, pagination_html=_comparison_pager(result, comparison=batch.id))


def _invalidate_after_known_failure(batch_id, message):
    """Separate metadata transaction AFTER a known business rollback, never success."""
    try:
        owner_gate(current_user.id)
        batch = _batch(batch_id, lock=True, outcome_only=True)
        if batch.state != 'COMMITTED' and batch.dismissed_at is None:
            batch.state = 'INVALID'
            batch.version += 1
            batch.error_code = 'STALE_COMPARISON' if batch.comparison_version == 1 else 'CONFIRMATION_REVALIDATION_REQUIRED'
            batch.error_summary = str(message)[:1600]
            db.session.commit()
    except Exception:
        db.session.rollback()  # never mask the original error/outcome


@bp.post('/batches/<int:batch_id>/classification-preview')
def classification_preview(batch_id):
    owner_gate(current_user.id)
    batch = _batch(batch_id, lock=True)
    payload = request.get_json(silent=True) or {}
    from .routing_changes import preview_import_routing
    impact = preview_import_routing(batch, actor=_actor(), expected_version=payload.get('version'))
    db.session.commit()  # Saved review metadata only; no PO or invoice changes.
    return jsonify(ok=True, classification_impact=impact, batch=_batch_data(batch))


@bp.post('/batches/<int:batch_id>/confirm')
def confirm(batch_id):
    owner_gate(current_user.id)
    batch = _batch(batch_id, lock=True, outcome_only=True)
    payload = request.get_json(silent=True) or {}
    if batch.comparison_version == 1 and payload.get('confirm') is not True:
        raise OpeningValidationError('Explicit Confirm Update is required. No Sales Order data has changed.')
    if batch.state != 'COMMITTED':
        authorize_token(batch, actor=_actor(), token=request.headers.get('X-Import-Token'))
    try:
        if batch.comparison_version == 1:
            from .smart_commit import commit_smart_comparison
            result = commit_smart_comparison(batch, actor=_actor(), expected_version=payload.get('version'), correction_reason=payload.get('correction_reason'))
        else:
            result = commit_request(batch, actor=_actor(), expected_version=payload.get('version'))
    except (OpeningValidationError, IntegrityError) as exc:
        db.session.rollback()
        _invalidate_after_known_failure(batch_id, str(exc) if isinstance(exc, OpeningValidationError) else 'A canonical conflict rejected the import. Revalidate.')
        raise
    except DBAPIError as exc:
        db.session.rollback()
        state = getattr(getattr(exc, 'orig', None), 'sqlstate', None)
        if state in {'55P03','40P01','40001','57014','23514','23505','23503'}:
            _invalidate_after_known_failure(batch_id, 'Database conflict or timeout. Revalidate the current workbook.')
        raise
    # All canonical writes AND the COMMITTED receipt are one transaction. A
    # failure to acknowledge COMMIT is handled as uncertain, not false rollback.
    db.session.commit()
    return jsonify(ok=True, result=result, batch=_batch_data(batch))


@bp.post('/batches/<int:batch_id>/refresh')
@bp.post('/batches/<int:batch_id>/retry')
def refresh(batch_id):
    batch = _batch(batch_id, lock=True)
    restart_validation(batch, actor=_actor())
    db.session.commit()
    return jsonify(ok=True, batch=_batch_data(batch))


@bp.post('/batches/<int:batch_id>/policy')
def batch_policy(batch_id):
    require_admin(_actor())
    batch = _batch(batch_id, lock=True)
    mutable_batch(batch)
    payload = request.get_json(silent=True) or {}
    mode = str(payload.get('existing_invoice_mode','UNCLASSIFIED')).upper()
    if mode == 'SELECTED':
        raise OpeningValidationError('Choose specific invoices using a row-level reconciliation.')
    ack = _bool(payload, 'acknowledge_commitments')
    reason = _policy(actor=_actor(), existing_mode=mode, acknowledge=ack, reason=payload.get('reason'))
    batch.existing_invoice_mode=mode; batch.acknowledge_commitments=ack; batch.reconciliation_reason=reason
    restart_validation(batch, actor=_actor())
    add_audit_event(module='operations', action='opening_import_policy_reviewed', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=current_user.id, summary='Admin explicitly classified existing invoice/commitment relationship.',
        metadata={'mode':mode,'acknowledge_commitments':ack,'reason':reason})
    db.session.commit()
    return jsonify(ok=True, batch=_batch_data(batch))


def _row(batch_id, row_id):
    row = db.session.execute(select(Stage).where(Stage.batch_id==batch_id, Stage.id==row_id)).scalar_one_or_none()
    if row is None:
        abort(404)
    return row


@bp.get('/batches/<int:batch_id>/rows/<int:row_id>/invoices')
def row_invoices(batch_id, row_id):
    require_admin(_actor()); _batch(batch_id)
    row = _row(batch_id,row_id)
    return _invoice_page(row.operations_line_id, stage_row_id=row.id)


def _invoice_page(line_id, *, stage_row_id=None):
    page,size=_page()
    stmt=select(InvoiceLine.id, Invoice.invoice_number, Invoice.status, InvoiceLine.effective_qty.label("invoice_qty"),
                OpeningInvoiceMatch.matched_qty.label('matched_qty'))
    stmt=stmt.join(Invoice, Invoice.id==InvoiceLine.invoice_id).outerjoin(OpeningInvoiceMatch, OpeningInvoiceMatch.invoice_line_id==InvoiceLine.id)
    stmt=stmt.where(InvoiceLine.operations_order_line_id==line_id)
    count=int(db.session.execute(select(func.count(InvoiceLine.id)).where(InvoiceLine.operations_order_line_id==line_id)).scalar_one()) if line_id else 0
    if page>max(1,(count+size-1)//size):page=1
    entries=list(db.session.execute(stmt.order_by(InvoiceLine.id).offset((page-1)*size).limit(size)).mappings())
    choices={}
    if stage_row_id and entries:
        choices=dict(db.session.execute(select(Selection.invoice_line_id,Selection.matched_qty).where(
            Selection.stage_row_id==stage_row_id,Selection.invoice_line_id.in_([e['id'] for e in entries]))).all())
    rows=[]
    for entry in entries:
        rows.append(dict(entry,id=str(entry['id']),selected_qty=choices.get(entry['id'],0)))
    return jsonify(ok=True,rows=rows,page=page,pages=max(1,(count+size-1)//size),total=count)


@bp.post('/batches/<int:batch_id>/rows/<int:row_id>/policy')
def row_policy(batch_id,row_id):
    actor=_actor(); require_admin(actor)
    batch=_batch(batch_id,lock=True)
    mutable_batch(batch)
    row=_row(batch_id,row_id)
    data=request.get_json(silent=True) or {}
    mode=str(data.get('existing_invoice_mode') or 'UNCLASSIFIED').upper()
    ack=_bool(data,'acknowledge_commitments')
    reason=_policy(actor=actor,existing_mode=mode,acknowledge=ack,reason=data.get('reason'))
    selected=data.get('selections') or []
    if not isinstance(selected,list) or len(selected)>10000:
        raise OpeningValidationError('Invalid invoice selection list.')
    desired={}
    for item in selected:
        if not isinstance(item, dict):
            raise OpeningValidationError('Invalid Invoice Line selection.')
        try: invoice_id=int(item.get('invoice_line_id'))
        except (ValueError,TypeError): raise OpeningValidationError('Invalid Invoice Line identity.')
        qty=quantity(item.get('matched_qty'),'Matched Quantity',optional=False)
        if invoice_id in desired: raise OpeningValidationError('Duplicate Invoice Line selection.')
        desired[invoice_id]=qty
    # Each request updates only selections on the current invoice page. Other
    # pages remain in normalized staging; no full browser dataset is necessary.
    ids=sorted(desired)
    found={}
    for start in range(0,len(ids),500):
        for inv_line,status in db.session.execute(select(InvoiceLine,Invoice.status).join(Invoice,Invoice.id==InvoiceLine.invoice_id).where(InvoiceLine.id.in_(ids[start:start+500]))):
            found[int(inv_line.id)]=(inv_line,status)
    for invoice_id,qty in desired.items():
        pair=found.get(invoice_id)
        if pair is None or pair[0].operations_order_line_id!=row.operations_line_id:
            raise OpeningValidationError('Invoice selection does not belong to this exact PO Line.')
        if qty and (pair[1]!=INVOICE_STATUS_ACTIVE or qty>pair[0].effective_qty):
            raise OpeningValidationError('Selected quantity exceeds an active actual Invoice Line.')
    if desired:
        db.session.execute(delete(Selection).where(Selection.stage_row_id==row.id,Selection.invoice_line_id.in_(ids)))
        for invoice_id,qty in desired.items():
            if qty:
                db.session.add(Selection(stage_row_id=row.id,invoice_line_id=invoice_id,matched_qty=qty,created_by=actor.id,reason=require_reason(reason)))
    row.existing_invoice_mode=mode; row.acknowledge_commitments=ack; row.reconciliation_reason=reason
    db.session.flush()
    restart_validation(batch, actor=actor)
    add_audit_event(module='operations',action='opening_import_row_reviewed',entity_type='OpeningImportRow',entity_id=row.id,
        reference=batch.reference,actor_id=actor.id,summary='Admin reviewed a single import row and explicit real-invoice matches.',
        metadata={'mode':mode,'reason':reason,'acknowledge_commitments':ack,'invoice_line_ids':ids,'selected_qty':sum(desired.values())})
    db.session.commit()
    return jsonify(ok=True,batch=_batch_data(batch))


@bp.get('/batches/<int:batch_id>/errors.csv')
def errors_csv(batch_id):
    batch=_batch(batch_id)
    def safe(value):
        text=str(value if value is not None else '')
        return "'"+text if text.startswith(('=','+','-','@','\t','\r')) else text
    @stream_with_context
    def rows():
        out=StringIO(); writer=csv.writer(out)
        yield '\ufeff'
        writer.writerow(['Excel Row','PO Number','PO Line','Column','Value','Validation Error'])
        yield out.getvalue();out.seek(0);out.truncate(0)
        for row in db.session.execute(select(Stage).where(Stage.batch_id==batch_id,Stage.status.in_(['INVALID','RECONCILIATION']))
            .order_by(Stage.excel_row).execution_options(yield_per=500)).scalars():
            for error in row.errors:
                writer.writerow([row.excel_row,safe(row.po_number),safe(row.line_number),safe(error.get('column')),safe(error.get('value')),safe(error.get('reason'))])
                yield out.getvalue();out.seek(0);out.truncate(0)
    return Response(rows(),mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename="{batch.reference}_validation_errors.csv"','Cache-Control':'no-store'})


@bp.get('/openings')
def openings_search():
    require_admin(_actor())
    po=request.args.get('po','').strip(); number=request.args.get('line','').strip()
    if not po:
        return jsonify(ok=True,rows=[])
    stmt=(select(HistoricalOpening,OperationsOrder.external_po_number,OperationsOrderLine.line_number)
        .join(OperationsOrderLine,OperationsOrderLine.id==HistoricalOpening.operations_line_id)
        .join(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id)
        .where(OperationsOrder.external_po_number==po))
    if number: stmt=stmt.where(OperationsOrderLine.line_number==number)
    page,size=_page()
    total=int(db.session.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    if page>max(1,(total+size-1)//size):page=1
    found=db.session.execute(stmt.order_by(HistoricalOpening.id).offset((page-1)*size).limit(size)).all()
    states=opening_states([o.operations_line_id for o,_,_ in found])
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
    quantities=tracking_quantity_snapshots_by_line_ids(states.keys())
    return jsonify(ok=True,page=page,pages=max(1,(total+size-1)//size),total=total,rows=[dict(id=str(o.id),line_id=str(o.operations_line_id),po=po_no,line=line_no,
        original_po_qty=o.original_po_qty,imported_remaining_qty=o.imported_remaining_qty,
        historical_invoiced_qty=o.historical_invoiced_qty,unmatched_qty=states[o.operations_line_id].unmatched_qty,
        effective_invoiced_qty=quantities[o.operations_line_id].invoiced_qty,
        live_remaining_qty=quantities[o.operations_line_id].remaining_qty,version=o.version)
        for o,po_no,line_no in found])


@bp.get('/openings/<int:opening_id>/invoices')
def opening_invoices(opening_id):
    require_admin(_actor())
    line_id=db.session.execute(select(HistoricalOpening.operations_line_id).where(HistoricalOpening.id==opening_id)).scalar_one_or_none()
    if line_id is None: abort(404)
    return _invoice_page(line_id)


@bp.post('/openings/<int:opening_id>/correct')
def correction(opening_id):
    data=request.get_json(silent=True) or {}
    if type(data.get('expected_version')) is not int:
        raise OpeningValidationError('Reload the opening before correcting it.')
    result=correct_opening(opening_id=opening_id,imported_remaining_qty=data.get('remaining_qty'),
        expected_version=data['expected_version'],actor=_actor(),reason=data.get('reason'),
        acknowledge_commitments=_bool(data,'acknowledge_commitments'))
    db.session.commit();return jsonify(ok=True,result=result)


@bp.post('/invoice-lines/<int:invoice_line_id>/reconcile')
def reconcile_invoice(invoice_line_id):
    data=request.get_json(silent=True) or {}
    result=reconcile_existing_invoice(invoice_line_id=invoice_line_id,matched_qty=data.get('matched_qty'),actor=_actor(),reason=data.get('reason'))
    db.session.commit();return jsonify(ok=True,result=result)
