from __future__ import annotations
import csv
from io import StringIO
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError
from openpyxl.utils.exceptions import InvalidFileException
from flask import Blueprint, abort, jsonify, render_template, request, Response, stream_with_context
from flask_login import current_user, login_required
from sqlalchemy import select, func, or_, delete, update
from sqlalchemy.exc import IntegrityError, DBAPIError
from app.extensions import db
from app.core.audit import add_audit_event
from app.core.security import permission_required
from app.modules.operations.sales_scope import scope_for_user
from app.modules.operations.models import OperationsOrder, OperationsOrderLine
from app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
from .models import (OpeningImportBatch as Batch, OpeningImportRow as Stage, HistoricalOpening,
                     OpeningInvoiceMatch, OpeningImportInvoiceSelection as Selection)
from .rules import OpeningValidationError, quantity, MAX_IMPORT_BYTES, EXISTING_MODES
from .services import require_admin, require_reason, opening_states, correct_opening, reconcile_existing_invoice
from .importing import (stage_workbook, commit_batch, revalidate_batch, summary_for, _policy,
                        _evaluate_chunk, _source, _duplicates, RELATION_FIELDS)

bp = Blueprint('historical_openings', __name__, url_prefix='/operations/import', template_folder='templates')


@bp.before_request
@login_required
@permission_required('operations_order_tracking', 'edit')
def check_access():
    # Same restriction as the pre-existing unrestricted bulk Operations upload.
    if scope_for_user(current_user).restricted:
        abort(403, description='Bulk Order Tracking upload is not available to Sales-scoped accounts.')


@bp.errorhandler(OpeningValidationError)
def validation_error(exc):
    db.session.rollback()
    return jsonify(ok=False, error=str(exc), message='No business changes were committed.'), 400


@bp.errorhandler(IntegrityError)
def integrity_error(exc):
    db.session.rollback()
    return jsonify(ok=False, error='A concurrent edit or canonical constraint rejected the entire transaction. Reload and revalidate; no partial import was committed.'), 409


@bp.errorhandler(DBAPIError)
def database_error(exc):
    db.session.rollback()
    # Do not reveal connection details or raw SQL to the browser.
    return jsonify(ok=False, error='The transaction failed or its confirmation could not be verified. Import is all-or-nothing; reload the batch status before retrying.'), 409


def _actor():
    return current_user._get_current_object()


def _batch(batch_id, *, lock=False):
    stmt = select(Batch).where(Batch.id == batch_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    batch = db.session.execute(stmt).scalar_one_or_none()
    if batch is None:
        abort(404)
    if int(batch.created_by) != int(current_user.id) and not current_user.is_admin:
        abort(403)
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
        filename=batch.file_name, summary=batch.summary, created_at=batch.created_at.isoformat(),
        existing_invoice_mode=batch.existing_invoice_mode, acknowledge_commitments=batch.acknowledge_commitments,
        reconciliation_reason=batch.reconciliation_reason or '')


@bp.get('/')
def workspace():
    return render_template('historical_openings/workspace.html', can_reconcile=bool(current_user.is_admin))


@bp.post('/preview')
def preview():
    upload = request.files.get('file')
    if upload is None or not str(upload.filename or '').lower().endswith('.xlsx'):
        raise OpeningValidationError('Choose an .xlsx Order Tracking workbook.')
    data = upload.stream.read(MAX_IMPORT_BYTES + 1)
    try:
        batch = stage_workbook(data, filename=upload.filename, actor=_actor())
    except (ValueError, BadZipFile, ParseError, InvalidFileException, EOFError) as exc:
        raise OpeningValidationError(str(exc) or 'Invalid XLSX workbook.') from None
    db.session.commit()  # staging only; no Order/Invoice/opening writes
    return jsonify(ok=True, batch=_batch_data(batch)), 201


@bp.get('/batches')
def batches():
    stmt = select(Batch)
    if not current_user.is_admin:
        stmt = stmt.where(Batch.created_by == current_user.id)
    rows = db.session.execute(stmt.order_by(Batch.id.desc()).limit(20)).scalars()
    return jsonify(ok=True, batches=[_batch_data(row) for row in rows])


@bp.get('/batches/<int:batch_id>')
def batch_preview(batch_id):
    batch = _batch(batch_id)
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
            'id':str(row.id), 'operations_line_id':str(row.operations_line_id) if row.operations_line_id else None})
    return jsonify(ok=True, batch=_batch_data(batch), rows=public, page=page, per_page=size,
                   total=count, pages=max(1,(count+size-1)//size))


@bp.post('/batches/<int:batch_id>/confirm')
def confirm(batch_id):
    batch = _batch(batch_id, lock=True)
    payload = request.get_json(silent=True) or {}
    result = commit_batch(batch, actor=_actor(), expected_version=payload.get('version'))
    db.session.commit()  # only business commit in this import path
    return jsonify(ok=True, result=result, batch=_batch_data(batch))


@bp.post('/batches/<int:batch_id>/refresh')
def refresh(batch_id):
    batch = _batch(batch_id, lock=True)
    revalidate_batch(batch, actor=_actor())
    db.session.commit()
    return jsonify(ok=True, batch=_batch_data(batch))


@bp.post('/batches/<int:batch_id>/policy')
def batch_policy(batch_id):
    require_admin(_actor())
    batch = _batch(batch_id, lock=True)
    if batch.state == 'COMMITTED':
        raise OpeningValidationError('Committed batches cannot be changed.')
    payload = request.get_json(silent=True) or {}
    mode = str(payload.get('existing_invoice_mode','UNCLASSIFIED')).upper()
    if mode == 'SELECTED':
        raise OpeningValidationError('Choose specific invoices using a row-level reconciliation.')
    ack = _bool(payload, 'acknowledge_commitments')
    reason = _policy(actor=_actor(), existing_mode=mode, acknowledge=ack, reason=payload.get('reason'))
    batch.existing_invoice_mode=mode; batch.acknowledge_commitments=ack; batch.reconciliation_reason=reason
    revalidate_batch(batch, actor=_actor())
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
    stmt=select(InvoiceLine.id, Invoice.invoice_number, Invoice.status, InvoiceLine.invoice_qty,
                OpeningInvoiceMatch.matched_qty.label('matched_qty'))
    stmt=stmt.join(Invoice, Invoice.id==InvoiceLine.invoice_id).outerjoin(OpeningInvoiceMatch, OpeningInvoiceMatch.invoice_line_id==InvoiceLine.id)
    stmt=stmt.where(InvoiceLine.operations_order_line_id==line_id)
    count=int(db.session.execute(select(func.count(InvoiceLine.id)).where(InvoiceLine.operations_order_line_id==line_id)).scalar_one()) if line_id else 0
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
    if batch.state=='COMMITTED':
        raise OpeningValidationError('Committed batches cannot be changed.')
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
        qty=quantity(item.get('matched_qty'),'Matched Qty',optional=False)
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
        if qty and (pair[1]!=INVOICE_STATUS_ACTIVE or qty>pair[0].invoice_qty):
            raise OpeningValidationError('Selected quantity exceeds an active actual Invoice Line.')
    if desired:
        db.session.execute(delete(Selection).where(Selection.stage_row_id==row.id,Selection.invoice_line_id.in_(ids)))
        for invoice_id,qty in desired.items():
            if qty:
                db.session.add(Selection(stage_row_id=row.id,invoice_line_id=invoice_id,matched_qty=qty,created_by=actor.id,reason=require_reason(reason)))
    row.existing_invoice_mode=mode; row.acknowledge_commitments=ack; row.reconciliation_reason=reason
    db.session.flush()
    expected={row.excel_row:dict(id=row.id,operations_line_id=row.operations_line_id,**{k:getattr(row,k) for k in RELATION_FIELDS},existing_invoice_mode=mode,acknowledge_commitments=ack)}
    record=_evaluate_chunk([(_source(row),row.payload.get('_parse_errors',[]))],batch,expected=expected)[0]
    record['id']=row.id
    db.session.execute(update(Stage),[record]); _duplicates(batch.id)
    batch.summary=summary_for(batch.id); batch.version+=1
    batch.state='VALID' if not(batch.summary['invalid_rows'] or batch.summary['reconciliation_rows']) else 'INVALID'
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
    found=db.session.execute(stmt.order_by(HistoricalOpening.id).offset((page-1)*size).limit(size)).all()
    states=opening_states([o.operations_line_id for o,_,_ in found])
    from app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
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
        expected_version=data['expected_version'],actor=_actor(),reason=data.get('reason'))
    db.session.commit();return jsonify(ok=True,result=result)


@bp.post('/invoice-lines/<int:invoice_line_id>/reconcile')
def reconcile_invoice(invoice_line_id):
    data=request.get_json(silent=True) or {}
    result=reconcile_existing_invoice(invoice_line_id=invoice_line_id,matched_qty=data.get('matched_qty'),actor=_actor(),reason=data.get('reason'))
    db.session.commit();return jsonify(ok=True,result=result)
