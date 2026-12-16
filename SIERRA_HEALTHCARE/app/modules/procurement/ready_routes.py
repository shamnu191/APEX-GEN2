"""Ready to Ship presentation/API boundary; canonical changes live in ready_service."""
from __future__ import annotations

from datetime import date, datetime
from uuid import uuid4

from flask import Blueprint, flash, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.pagination import Page
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date
from SIERRA_HEALTHCARE.app.extensions import db

bp = Blueprint('ready_to_ship', __name__, url_prefix='/procurement/ready-to-ship', template_folder='templates')
view_required = permission_required('procurement_ready_to_ship', 'view')


@bp.app_template_filter('ready_business_date')
def ready_business_date(value):
    """The API snapshot serializes dates; render them in the ERP business zone."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value) if 'T' in value or ' ' in value else date.fromisoformat(value)
        except ValueError:
            return '—'
    return format_business_date(value)


def _services():
    from . import ready_service
    return ready_service


def _permissions():
    flags = {name: module_permissions(current_user, 'procurement_ready_' + name).edit
             for name in ('stage', 'release', 'dispatch', 'multi_dispatch')}
    procurement_edit = module_permissions(current_user, 'procurement_open_orders').edit
    dispatch_edit = procurement_edit or module_permissions(current_user, 'factory_confirmed_orders').edit
    for key in ('stage', 'release'):
        flags[key] = bool(flags[key] and procurement_edit)
    for key in ('dispatch', 'multi_dispatch'):
        flags[key] = bool(flags[key] and dispatch_edit)
    return flags


def _header_actions(rows):
    """One bounded supplier-scope lookup for the visible page's action links.

    Service review and confirmation perform fresh authorization independently.
    Factory permission never implies international dispatch or staging rights.
    """
    from SIERRA_HEALTHCARE.app.modules.factory.routing import supplier_scope
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    local_ids = {int(row['supplier_id']) for row in rows if row['workflow'] == 'LOCAL'}
    factory_edit = module_permissions(current_user, 'factory_confirmed_orders').edit
    local_allowed = set(db.session.scalars(select(Supplier.id).where(
        Supplier.id.in_(tuple(local_ids)), supplier_scope(current_user, Supplier.id)))) if local_ids and factory_edit else set()
    international_edit = module_permissions(current_user, 'procurement_open_orders').edit
    dispatch_edit = module_permissions(current_user, 'procurement_ready_dispatch').edit
    for row in rows:
        row['can_dispatch'] = bool(dispatch_edit and (row.get('has_active') or int(row.get('active_ready_qty') or 0) > 0) and (
            int(row['supplier_id']) in local_allowed if row['workflow'] == 'LOCAL' else international_edit))


def _page(data, rows=None):
    return Page(items=rows if rows is not None else data.get('rows', data.get('lines', [])),
                page=int(data.get('page', 1)), per_page=int(data.get('per_page',10)), total=int(data.get('total', 0)))


def _ids(value):
    values = str(value or '').split(',')
    if len(values) > 50:
        raise ValueError('Select no more than 50 Ready to Ship entries.')
    result = []
    for part in values:
        if not part:
            continue
        if not part.isascii() or not part.isdigit() or not 0 < int(part) <= 9223372036854775807:
            raise ValueError('Invalid Ready to Ship selection.')
        if int(part) not in result:
            result.append(int(part))
    return result


def _error(error):
    db.session.rollback()
    status = 403 if isinstance(error, PermissionError) else 404 if isinstance(error, LookupError) else 409 if 'Conflict' in type(error).__name__ else 400
    return jsonify(ok=False, message=str(error)), status


def _read_error(error):
    if request.args.get('format') == 'json':
        return _error(error)
    status = 403 if isinstance(error, PermissionError) else 404 if isinstance(error, LookupError) else 409 if 'Conflict' in type(error).__name__ else 400
    return render_template('procurement/ready_error.html', message=str(error)), status


@bp.get('')
@bp.get('/')
@login_required
@view_required
def list_ready():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import ready_facets
        return ready_facets(current_user)
    q = request.args.get('q', '').strip()[:160]
    status = request.args.get('status', 'ACTIVE')
    supplier_id = request.args.get('supplier_id') or None
    try:
        data = _services().list_payload(current_user, q=q, status=status, supplier_id=supplier_id, page=request.args.get('page', 1))
        _header_actions(data['rows'])
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)
    if request.args.get('format') == 'json':
        return jsonify(ok=True, **data)
    return render_template('procurement/ready_list.html', data=data, rows=data.get('rows', []),
                           page=_page(data), q=q, status=status, supplier_id=supplier_id,
                           ready_permissions=_permissions())


@bp.get('/details.xlsx')
@login_required
@view_required
def export_details():
    from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes, excel_report_filename
    q = request.args.get('q', '').strip()[:160]
    supplier_id = request.args.get('supplier_id') or None
    status = request.args.get('status', 'ACTIVE')
    try:
        # Validate authorization and filter before starting the workbook stream.
        _services().list_statement(current_user, q=q, status=status, supplier_id=supplier_id)
        # Avoid PostgreSQL compilation overhead on the filtered workbook query only.
        db.session.connection().exec_driver_sql("SET LOCAL jit = off")
        from itertools import islice
        from SIERRA_HEALTHCARE.app.modules.procurement.reporting import ProcurementReportSupplement, SUMMARY_HEADERS, summary_values
        supplement = ProcurementReportSupplement()
        def report_rows():
            source = iter(_services().export_detail_rows(current_user, q, supplier_id, status=status, include_identity=True))
            while True:
                batch = list(islice(source, 350))
                if not batch:
                    return
                po_comments, line_comments, ready_map = supplement.collect(
                    [identities[0] for identities, _ in batch],
                    line_ids=[identities[1] for identities, _ in batch])
                for (po_id, line_id), values in batch:
                    yield [*values, po_comments.get(po_id, ''), line_comments.get(line_id, ''), *summary_values(ready_map, line_id)]
        output = supplement.xlsx(
            ['Ready Reference' ,'PO Number','PO Line','Supplier','Item Code','NUPCO','Item Name',
             'Original Ready Quantity','Active Ready Quantity','Ready Date','Effective Dispatched Quantity',
             'Remaining Undispatched Quantity','Current Ready Status','PO Comments','Line Comments',*SUMMARY_HEADERS],
            report_rows(),
            report_name='Ready to Ship Details', filters={'Search':q, 'Supplier ID':supplier_id or 'All active suppliers', 'Status':status})
        response = send_file(output, as_attachment=True, download_name=excel_report_filename('Ready to Ship Details'),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)


@bp.get('/suppliers')
@login_required
@view_required
def supplier_lookup():
    try:
        data = _services().supplier_lookup(current_user, q=request.args.get('q', '').strip()[:160],
                                          page=request.args.get('page', 1))
        return jsonify(ok=True, **data)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.get('/items/<int:po_line_id>/sources')
@login_required
@view_required
def group_sources(po_line_id):
    try:
        data = _services().group_sources_payload(current_user, po_line_id, page=request.args.get('page', 1))
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)
    if request.args.get('format') == 'json':
        return jsonify(ok=True, **data)
    return render_template('procurement/ready_sources.html', data=data, group=data['group'],
                           lines=data.get('lines', []), page=_page(data))


@bp.get('/orders/<int:po_id>/add')
@login_required
@view_required
@permission_required('procurement_ready_stage', 'edit')
def stage_page(po_id):
    q = request.args.get('q', '').strip()[:160]
    from .models import PurchaseOrder
    from .local_routing import is_sierra_supplier
    from SIERRA_HEALTHCARE.app.extensions import db
    po = db.session.get(PurchaseOrder, po_id)
    if po is not None and is_sierra_supplier(po.supplier):
        return _read_error(PermissionError('Sierra readiness is managed inside Factory Confirmed Orders.'))
    try:
        data = _services().staging_payload(current_user, po_id, page=request.args.get('page', 1), q=q)
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)
    if request.args.get('format') == 'json':
        return jsonify(ok=True, **data)
    return render_template('procurement/ready_stage.html', data=data, po=data['po'], lines=data.get('lines', []),
                           page=_page(data), q=q, request_key=uuid4().hex, ready_mode='stage')


@bp.get('/orders/<int:po_id>/full-ready')
@login_required
@view_required
def full_po_ready(po_id):
    try:
        return jsonify(ok=True, **_services().full_po_ready_payload(current_user, po_id))
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.get('/<int:ready_id>')
@login_required
@view_required
def ready_details(ready_id):
    try:
        data = _services().detail_payload(current_user, ready_id, page=request.args.get('page', 1),
                                          history_page=request.args.get('history_page', 1))
        _header_actions([data['ready']])
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)
    if request.args.get('format') == 'json':
        return jsonify(ok=True, **data)
    return render_template('procurement/ready_details.html', data=data, ready=data['ready'],
                           lines=data.get('lines', []), page=_page(data),
                           history=data.get('history', []), history_page=_page(data.get('history_page', {}), data.get('history', [])),
                           ready_permissions=_permissions(), request_key=uuid4().hex)


@bp.get('/entries/<int:ready_line_id>')
@login_required
@view_required
def ready_entry(ready_line_id):
    try:
        data = _services().entry_payload(current_user, ready_line_id, request.args.get('history_page', 1))
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)
    if request.args.get('format') == 'json':
        return jsonify(ok=True, **data)
    return render_template('procurement/ready_entry.html', data=data, entry=data['entry'],
        ready_permissions=_permissions(), request_key=uuid4().hex,
        history_page=_page(data['history_page'], data['history']))


@bp.get('/dispatch')
@login_required
@view_required
def dispatch_page():
    q = request.args.get('q', '').strip()[:160]
    try:
        # The bulk entry is supplier-first. No PO or Item records are loaded
        # before an authorized supplier is selected.
        _services().require_actor(current_user, 'dispatch')
        supplier_ids = _ids(request.args.get('supplier_id'))
        if len(supplier_ids) > 1:
            raise ValueError('Select one Supplier for this dispatch operation.')
        if not supplier_ids:
            if request.args.get('format') == 'json':
                return jsonify(ok=True, select_supplier=True)
            return render_template('procurement/ready_supplier.html')
        supplier_id = supplier_ids[0]
        line_ids = _ids(request.args.get('po_line_ids'))
        ready_line_ids = _ids(request.args.get('ready_line_ids'))
        data = _services().supplier_dispatch_payload(current_user, supplier_id,
                    po_line_ids=line_ids or None, ready_line_ids=ready_line_ids or None,
                    page=request.args.get('page', 1), q=q)
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)
    if request.args.get('format') == 'json':
        return jsonify(ok=True, **data)
    return render_template('procurement/ready_dispatch.html', data=data, lines=data.get('lines', []), page=_page(data),
                           supplier_id=str(supplier_id), po_line_ids=','.join(str(x) for x in line_ids), q=q,
                           ready_line_ids=','.join(str(x) for x in ready_line_ids), ready_mode='dispatch',
                           request_key=uuid4().hex, dispatch_date=business_today().isoformat())


def _payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError('Submit the reviewed quantities using the Ready to Ship form.')
    return data


@bp.post('/orders/<int:po_id>/review')
@login_required
@view_required
@permission_required('procurement_ready_stage', 'edit')
def review_stage(po_id):
    try:
        data = _payload()
        from .models import PurchaseOrder
        from .local_routing import is_sierra_supplier
        from SIERRA_HEALTHCARE.app.extensions import db
        po = db.session.get(PurchaseOrder, po_id)
        if po is not None and is_sierra_supplier(po.supplier):
            raise PermissionError('Sierra readiness is managed inside Factory Confirmed Orders.')
        result = _services().review_stage(current_user, po_id, data.get('rows'), data.get('request_key'), data.get('remarks'), ready_date=data.get('ready_date'))
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/stage/confirm')
@login_required
@view_required
@permission_required('procurement_ready_stage', 'edit')
def confirm_stage():
    try:
        token = _payload().get('state_token')
        reviewed = _services()._load('stage', current_user, token)
        from .models import PurchaseOrder
        from .local_routing import is_sierra_supplier
        po = db.session.get(PurchaseOrder, int(reviewed['intent']['po_id']))
        if po is not None and is_sierra_supplier(po.supplier):
            raise PermissionError('Sierra readiness is managed inside Factory Confirmed Orders.')
        result = _services().confirm_stage(current_user, token)
        result.setdefault('redirect_url', url_for('ready_to_ship.list_ready'))
        flash(result.get('message', 'Selected quantities added to Ready to Ship.'), 'success')
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/dispatch/review')
@login_required
@view_required
def review_dispatch():
    try:
        data = _payload()
        rows = data.get('rows')
        legacy_sources = isinstance(rows, list) and bool(rows) and all(
            isinstance(row, dict) and 'ready_line_id' in row and 'purchase_order_line_id' not in row for row in rows)
        if legacy_sources:
            # Current forms select exact staging sources. Batch details remain
            # tied to the selected Ready entry, even for repeated PO items.
            result = _services().review_dispatch(current_user, rows, data.get('request_key'),
                        data.get('dispatch_date'), data.get('transport_mode'), data.get('expected_arrival_date'),
                        data.get('bl_number'), data.get('container_number'), data.get('remarks'),
                        supplier_id=data.get('supplier_id'))
        else:
            if isinstance(rows, list) and any(isinstance(row, dict) and 'ready_line_id' in row for row in rows):
                raise ValueError('Do not mix staging source entries with PO Item selections.')
            result = _services().review_item_dispatch(current_user, data.get('supplier_id'), rows, data.get('request_key'),
                        data.get('dispatch_date'), data.get('transport_mode'), data.get('expected_arrival_date'),
                        data.get('bl_number'), data.get('container_number'), data.get('remarks'))
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/dispatch/confirm')
@login_required
@view_required
def confirm_dispatch():
    try:
        result = _services().confirm_dispatch(current_user, _payload().get('state_token'))
        result.setdefault('redirect_url', url_for('ready_to_ship.list_ready'))
        flash(result.get('message', 'Dispatch recorded. Warehouse Receiving remains a separate operation.'), 'success')
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/release/review')
@login_required
@view_required
@permission_required('procurement_ready_release', 'edit')
def review_release():
    try:
        data = _payload()
        result = _services().review_release(current_user, data.get('rows'), data.get('request_key'), data.get('remarks'))
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/release/confirm')
@login_required
@view_required
@permission_required('procurement_ready_release', 'edit')
def confirm_release():
    try:
        result = _services().confirm_release(current_user, _payload().get('state_token'))
        result.setdefault('redirect_url', url_for('ready_to_ship.ready_details', ready_id=result['ready_id']))
        flash(result.get('message', 'Undispatched staging released.'), 'success')
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/entries/<int:ready_line_id>/delete/review')
@login_required
@view_required
@permission_required('procurement_ready_release', 'edit')
def review_delete_entry(ready_line_id):
    try:
        data = _payload()
        rows = data.get('rows')
        if not isinstance(rows, list) or len(rows) != 1 or str(rows[0].get('ready_line_id') if isinstance(rows[0], dict) else '') != str(ready_line_id):
            raise ValueError('Delete only the Ready entry shown in this View.')
        result = _services().review_release(current_user, rows, data.get('request_key'),
                                            data.get('remarks'), delete_entry=True)
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/entries/delete/confirm')
@login_required
@view_required
@permission_required('procurement_ready_release', 'edit')
def confirm_delete_entry():
    try:
        result = _services().confirm_release(current_user, _payload().get('state_token'), delete_entry=True)
        result['redirect_url'] = url_for('ready_to_ship.list_ready')
        flash('Ready entry voided. Its undispatched quantity is available for staging again.', 'success')
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.get('/<int:ready_id>/history')
@login_required
@view_required
@permission_required('procurement_ready_history', 'view')
def dispatch_history(ready_id):
    try:
        data = _services().history_payload(current_user, ready_id, page=request.args.get('page', 1))
        return jsonify(ok=True, **data)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.get('/add')
@login_required
@view_required
@permission_required('procurement_ready_stage', 'edit')
def select_stage_order():
    """International readiness starts in Ready to Ship, never Open Orders."""
    from .queries import open_purchase_orders_statement
    from .models import PurchaseOrder
    from .local_routing import sierra_supplier_condition
    from SIERRA_HEALTHCARE.app.core.pagination import paginate
    try:
        _services().require_actor(current_user, 'stage')
        q = request.args.get('q', '').strip()[:160]
        statement = open_purchase_orders_statement(q).where(~PurchaseOrder.supplier.has(sierra_supplier_condition()))
        page = paginate(statement, page=request.args.get('page', 1, type=int), per_page=10)
        return render_template('procurement/ready_select_order.html', page=page, q=q)
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)
