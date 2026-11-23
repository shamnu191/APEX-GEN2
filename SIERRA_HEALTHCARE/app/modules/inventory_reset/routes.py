"""Admin-only presentation/API for the one canonical Healthcare reset service."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hmac
import re
from uuid import UUID, uuid4

from flask import Blueprint, current_app, g, jsonify, render_template, request, send_file, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import ProgrammingError
from werkzeug.exceptions import HTTPException

from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.extensions import db
from .access import (CONFIRMATIONS, MODE_LABELS, ResetAccessError,
                     issue_execution_grant, require_inventory_reset_admin,
                     reset_mode, session_auth_version)

bp = Blueprint('inventory_reset', __name__, url_prefix='/admin/inventory-reset', template_folder='templates')
PAGE_SIZE = 50
HISTORY_PAGE_SIZE = 10
_PAGES = ('positions', 'blockers', 'module_impact', 'preserved', 'records', 'attachments')


@bp.before_request
def secure_reset_endpoint():
    actor = require_inventory_reset_admin()
    g.inventory_reset_actor_id = int(actor.id)
    g.inventory_reset_auth_version = session_auth_version()


@bp.after_request
def no_cached_reset_data(response):
    response.headers['Cache-Control'] = 'no-store, private'
    response.headers['Pragma'] = 'no-cache'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def _error(message, status, code='reset_error', **extra):
    return jsonify(ok=False, message=message, code=code, **extra), status


@bp.errorhandler(ResetAccessError)
def access_error(exc):
    db.session.rollback()
    return _error(str(exc), exc.status, exc.code)


@bp.errorhandler(HTTPException)
def http_error(exc):
    db.session.rollback()
    # Includes Flask-WTF CSRF failures. Never return an HTML error as success.
    return _error(exc.description or 'This request could not be completed.', exc.code or 500, 'http_error')


@bp.errorhandler(Exception)
def service_error(exc):
    db.session.rollback()
    if isinstance(exc, ProgrammingError):
        current_app.logger.exception('Inventory reset schema access failed.')
        return _error('The Inventory & Operational Reset schema is unavailable. Review and apply the required Healthcare migration before continuing.', 503, 'schema_unavailable')
    # Domain exceptions expose their intentional safe client contract. They
    # must originate inside this module, never from arbitrary SQL exceptions.
    if type(exc).__module__.startswith('SIERRA_HEALTHCARE.app.modules.inventory_reset') and isinstance(exc, (ValueError, RuntimeError)):
        status = getattr(exc, 'status', getattr(exc, 'status_code', 409))
        return _error(str(exc), int(status) if int(status) in (400, 401, 403, 404, 409, 422, 423, 429, 503) else 409,
                      getattr(exc, 'code', 'reset_precondition_failed'))
    reference = uuid4().hex[:12]
    current_app.logger.exception('Inventory reset request failed; reference=%s', reference)
    return _error('The reset request failed. No success has been confirmed. Review reset history before retrying.',
                  500, 'unexpected_reset_error', error_reference=reference)


def _actor():
    return {'actor_id': g.inventory_reset_actor_id, 'auth_version': g.inventory_reset_auth_version}


def _payload():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ResetAccessError('Send a valid structured request.', 400, 'invalid_payload')
    return value


def _number(value, default=1):
    try:
        parsed = int(value or default)
    except (TypeError, ValueError):
        raise ResetAccessError('The requested page is invalid.', 400, 'invalid_page') from None
    if not 1 <= parsed <= 10000000:
        raise ResetAccessError('The requested page is invalid.', 400, 'invalid_page')
    return parsed


def _snapshot(mode, expected=None, *, require_digest=False):
    if (require_digest or expected is not None) and (not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected)):
        raise ResetAccessError('Run and review a current reset diagnostic first.', 400, 'invalid_preflight')
    from .service import diagnose_inventory
    result = diagnose_inventory(**_actor(), mode=reset_mode(mode))
    if expected is not None and (not isinstance(expected, str) or not hmac.compare_digest(expected, result['snapshot_digest'])):
        raise ResetAccessError('The reviewed data changed. Run Check Reset Dependencies again and review the new impact.', 409, 'stale_preflight')
    return result


def _workflow_links(blockers):
    result = []
    for row in blockers:
        item = dict(row)
        endpoint = item.pop('workflow_endpoint', None)
        params = item.pop('workflow_params', {})
        item.pop('workflow_url', None)
        # Destinations originate from the diagnostic service, but still must
        # resolve to an actual local application endpoint.
        if endpoint and endpoint in current_app.view_functions:
            try:
                item['workflow_url'] = url_for(endpoint, **(params if isinstance(params, dict) else {}))
            except Exception:
                item['workflow_url'] = None
        result.append(item)
    return result


def _paged_snapshot(snapshot):
    # Full diagnostic traversal is authoritative; responses stay bounded so a
    # large database never creates an enormous all-rows DOM.
    value = {key: snapshot.get(key) for key in ('mode', 'snapshot_digest', 'generated_at', 'summary', 'eligible')}
    value['summary'] = {key: val for key, val in (snapshot.get('summary') or {}).items()
                        if key.endswith('_count') and isinstance(val, int) and not isinstance(val, bool)}
    pagination = {}
    for name in _PAGES:
        rows = list(snapshot.get(name) or [])
        page = _number(request.args.get(name + '_page'))
        total = len(rows)
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, pages)
        selected = rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
        value[name] = _workflow_links(selected) if name == 'blockers' else selected
        pagination[name] = {'page': page, 'pages': pages, 'page_size': PAGE_SIZE, 'total': total,
                            'has_prev': page > 1, 'has_next': page < pages}
    value['pagination'] = pagination
    # Never expose a private backup location/connection string through a generic
    # dump of execution internals. Public target metadata is explicitly bounded.
    target = snapshot.get('target') or {}
    value['target'] = {key: target.get(key) for key in ('workspace', 'database', 'instance_id')}
    value['mode'] = reset_mode(snapshot.get('mode', request.args.get('mode')))
    return value


@bp.get('/')
def index():
    return render_template('inventory_reset/index.html', reset_config={
        'diagnosticUrl': url_for('inventory_reset.diagnostic'),
        'backupUrl': url_for('inventory_reset.backups'),
        'reauthUrl': url_for('inventory_reset.reauthenticate'),
        'executeUrl': url_for('inventory_reset.execute'),
        'historyUrl': url_for('inventory_reset.history'),
        'resultUrl': url_for('inventory_reset.result'),
        'previewUrl': url_for('inventory_reset.preview_excel'),
        'inventoryUrl': url_for('inventory.inventory_summary'),
        'movementUrl': url_for('inventory.movement_history'),
        'modeLabels': MODE_LABELS, 'confirmations': CONFIRMATIONS,
    })


@bp.get('/diagnostic')
def diagnostic():
    result = _snapshot(request.args.get('mode'), request.args.get('snapshot_digest'))
    public = _paged_snapshot(result)
    db.session.rollback()  # diagnostics do not create a run, audit or business write
    return jsonify(ok=True, diagnostic=public)


@bp.get('/backups')
def backups():
    from .backup import list_verified_backups
    mode = reset_mode(request.args.get('mode'))
    snapshot = _snapshot(mode, request.args.get('snapshot_digest'), require_digest=True)
    from .constants import SCOPE_VERSION
    result = list_verified_backups(db.session, snapshot['target'], snapshot['snapshot_digest'], mode=mode, scope_version=SCOPE_VERSION)
    db.session.rollback()
    return jsonify(ok=True, backups=result)


@bp.post('/reauthenticate')
def reauthenticate():
    from .backup import validate_backup
    value = _payload()
    mode = reset_mode(value.get('mode'))
    snapshot = _snapshot(mode, value.get('snapshot_digest'), require_digest=True)
    if not snapshot.get('eligible') or snapshot.get('blockers'):
        raise ResetAccessError('Resolve the blocking dependencies and run diagnostics again before authentication.', 409, 'blocking_dependencies')
    from .constants import SCOPE_VERSION
    validate_backup(db.session, value.get('backup_id'), snapshot['target'], snapshot['snapshot_digest'], mode=mode, scope_version=SCOPE_VERSION)
    db.session.rollback()
    result = issue_execution_grant(**_actor(), mode=mode, snapshot_digest=snapshot['snapshot_digest'],
        backup_id=value.get('backup_id'), request_key=value.get('request_key'), password=value.get('password'))
    return jsonify(ok=True, authorization=result)


@bp.post('/execute')
def execute():
    from .service import execute_reset, public_run
    value = _payload()
    mode = reset_mode(value.get('mode'))
    if value.get('confirmation') != CONFIRMATIONS[mode]:
        raise ResetAccessError('Enter the exact confirmation phrase for the selected reset mode.', 400, 'confirmation_required')
    reason = value.get('reason')
    if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 1000:
        raise ResetAccessError('Enter a clear reset reason between 10 and 1,000 characters.', 400, 'reason_required')
    run = execute_reset(**_actor(), mode=mode, snapshot_digest=value.get('snapshot_digest'),
        backup_id=value.get('backup_id'), confirmation=value.get('confirmation'), reason=reason.strip(),
        request_key=value.get('request_key'), authorization_grant=value.get('authorization_grant'))
    record = public_run(run)
    record['view_url'] = url_for('inventory_reset.run_detail', run_id=run.id)
    record['report_url'] = url_for('inventory_reset.run_report', run_id=run.id)
    # Only the authoritative service can declare a committed verified outcome.
    if run.status != 'COMPLETED' or (run.verification or {}).get('verified_zero') is not True:
        return _error('The reset has not completed successfully. Review the recorded result.', 409, 'reset_not_completed', run=record)
    return jsonify(ok=True, run=record)


def _run(run_id):
    from .models import InventoryResetRun
    row = db.session.get(InventoryResetRun, run_id)
    if row is None:
        raise ResetAccessError('That reset run was not found.', 404, 'reset_not_found')
    return row


@bp.get('/history')
def history():
    from .models import InventoryResetRun
    from .service import public_run
    page = _number(request.args.get('page'))
    total = int(db.session.scalar(select(func.count(InventoryResetRun.id))) or 0)
    pages = max(1, (total + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE)
    page = min(page, pages)
    rows = db.session.scalars(select(InventoryResetRun).order_by(InventoryResetRun.id.desc())
        .limit(HISTORY_PAGE_SIZE).offset((page - 1) * HISTORY_PAGE_SIZE)).all()
    records = []
    for row in rows:
        value = public_run(row)
        records.append({key: value.get(key) for key in (
            'id', 'reset_ref', 'mode', 'scope', 'actor_username', 'created_at', 'completed_at',
            'status', 'stage', 'backup_reference', 'backup_id', 'verification', 'failure_reason')})
        records[-1].update(view_url=url_for('inventory_reset.run_detail', run_id=row.id),
                           report_url=url_for('inventory_reset.run_report', run_id=row.id))
    db.session.rollback()
    return jsonify(ok=True, records=records, pagination={'page': page, 'pages': pages,
        'total': total, 'page_size': HISTORY_PAGE_SIZE, 'has_prev': page > 1, 'has_next': page < pages})


@bp.get('/result')
def result():
    from .models import InventoryResetRun
    from .service import public_run
    key = request.args.get('request_key')
    try:
        if not isinstance(key, str) or str(UUID(key)) != key:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ResetAccessError('A valid reset operation identity is required.', 400, 'invalid_request_key') from None
    row = db.session.scalar(select(InventoryResetRun).where(InventoryResetRun.request_key == key))
    if row is None:
        return jsonify(ok=True, found=False, message='No committed reset run was found for this operation. No success has been confirmed.')
    value = public_run(row)
    value.update(view_url=url_for('inventory_reset.run_detail', run_id=row.id),
                 report_url=url_for('inventory_reset.run_report', run_id=row.id))
    db.session.rollback()
    return jsonify(ok=True, found=True, run=value)


@bp.get('/runs/<int:run_id>')
def run_detail(run_id):
    from .service import public_run
    row = _run(run_id)
    value = public_run(row)
    return render_template('inventory_reset/run.html', reset_run=value, mode_labels=MODE_LABELS,
                           report_url=url_for('inventory_reset.run_report', run_id=row.id))


def _numeric(value):
    if value is None or value == '':
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite():
            return int(number) if number == number.to_integral_value() else number
    except (ValueError, InvalidOperation):
        pass
    return str(value)


def _date(value):
    if isinstance(value, (datetime, date)):
        return value.date() if isinstance(value, datetime) else value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            pass
    return value or None


def _export(snapshot, *, run=None):
    # The shared Excel exporter escapes formula-like strings, preserves text
    # identities, and gives quantities/dates real workbook formats.
    positions = snapshot.get('positions') or []
    sheets = [{
        'name': 'Inventory',
        'headers': ['Position ID', 'Item Code', 'NUPCO Code', 'Item Name', 'UOM', 'Warehouse', 'Location',
                    'Batch Number', 'MFG', 'EXP', 'Current Quantity', 'Available Quantity', 'Booked Quantity',
                    'On Hold Quantity', 'Pending Allocation Quantity', 'Proposed Reset Adjustment',
                    'Expected Post-Reset Quantity', 'Stock State', 'Dependency Status'],
        'rows': ((str(p.get('position_id', p.get('id', ''))), str(p.get('item_code') or ''), str(p.get('nupco_code') or ''),
                  p.get('item_name'), p.get('uom'), p.get('warehouse'), p.get('location'), p.get('batch'),
                  _date(p.get('mfg', p.get('mfg_date'))), _date(p.get('exp', p.get('exp_date'))),
                  _numeric(p.get('current_qty')), _numeric(p.get('available_qty')), _numeric(p.get('booked_qty')),
                  _numeric(p.get('held_qty')), _numeric(p.get('pending_qty')), _numeric(p.get('adjustment_qty')),
                  _numeric(p.get('result_qty')), p.get('state'), p.get('dependency_status')) for p in positions),
        'text_columns': ['Position ID', 'Item Code', 'NUPCO Code', 'Batch Number'],
        'wrap_columns': ['Item Name', 'Location', 'Dependency Status'],
    }]
    impacts = snapshot.get('module_impact') or []
    records = snapshot.get('records') or []
    for name in ('Procurement', 'Shipments', 'Warehouse & Inventory', 'Sales Orders',
                 'Operations', 'Delivery Requests', 'Invoices & Finance', 'Tasks',
                 'Healthcare Factory Transactions', 'ERP Business Messages'):
        entries = [row for row in records if row.get('module') == name]
        if not entries:
            entries = [row for row in impacts if row.get('module') == name]
        sheets.append({'name': name, 'headers': ['Entity Type', 'Reference', 'Related Parent', 'Record Count', 'Proposed Action', 'Dependency Status'],
            'rows': ((row.get('entity_type'), str(row.get('reference') or ''), str(row.get('parent_reference') or ''),
                      _numeric(row.get('record_count')), row.get('action'), row.get('dependency_status')) for row in entries),
            'text_columns': ['Reference', 'Related Parent'], 'wrap_columns': ['Entity Type', 'Dependency Status']})
    # Preserve every classified impact even if its canonical owner has a more
    # specific name than one of the user-facing module sheets above.
    sheets.append({'name': 'All Reset Impact', 'headers': ['Module', 'Entity Type', 'Reference', 'Related Parent', 'Record Count', 'Proposed Action', 'Dependency Status'],
        'rows': ((row.get('module'), row.get('entity_type'), str(row.get('reference') or ''), str(row.get('parent_reference') or ''),
                  _numeric(row.get('record_count')), row.get('action'), row.get('dependency_status')) for row in impacts),
        'text_columns': ['Reference', 'Related Parent']})
    sheets.append({'name': 'Affected Records', 'headers': ['Module', 'Entity Type', 'Reference', 'Related Parent', 'Record Count', 'Proposed Action', 'Dependency Status'],
        'rows': ((row.get('module'), row.get('entity_type'), str(row.get('reference') or ''), str(row.get('parent_reference') or ''),
                  _numeric(row.get('record_count')), row.get('action'), row.get('dependency_status')) for row in records),
        'text_columns': ['Reference', 'Related Parent']})
    sheets.append({'name': 'Owned Documents', 'headers': ['Entity Type', 'Reference', 'Record Count', 'Bytes', 'Proposed Action', 'Dependency Status'],
        'rows': ((row.get('entity_type'), str(row.get('reference') or ''), _numeric(row.get('record_count')),
                  _numeric(row.get('byte_count')), row.get('action'), row.get('dependency_status')) for row in snapshot.get('attachments') or []),
        'text_columns': ['Reference'], 'wrap_columns': ['Entity Type', 'Dependency Status']})
    sheets.append({'name': 'Blocking Dependencies', 'headers': ['Type', 'Reference', 'Item', 'Batch Number', 'Quantity', 'Status', 'Reason', 'Resolution'],
        'rows': ((row.get('kind', row.get('entity_type', row.get('code'))), str(row.get('reference') or ''), row.get('item', row.get('item_name')),
                  str(row.get('batch') or ''), _numeric(row.get('quantity')), row.get('status'), row.get('reason'),
                  row.get('resolution', row.get('workflow'))) for row in snapshot.get('blockers') or []),
        'text_columns': ['Reference', 'Batch Number'], 'wrap_columns': ['Reason', 'Resolution']})
    sheets.append({'name': 'Preserved Records', 'headers': ['Entity Type', 'Record Count', 'Action', 'Dependency Status'],
        'rows': ((row.get('entity_type'), _numeric(row.get('record_count')), row.get('action', 'Preserve'), row.get('dependency_status'))
                 for row in snapshot.get('preserved') or []), 'wrap_columns': ['Entity Type', 'Dependency Status']})
    if run is not None:
        result = run.verification or {}
        sheets.append({'name': 'Post-Reset Verification', 'headers': ['Check', 'Result'],
            'rows': ((str(key), str(value)) for key, value in result.items()), 'wrap_columns': ['Check', 'Result']})
    target = snapshot.get('target') or {}
    filters = {'Mode': MODE_LABELS.get(snapshot.get('mode'), snapshot.get('mode')),
        'Workspace': 'Sierra Healthcare', 'Database': target.get('database'),
        'Database Identity': target.get('instance_id'), 'Snapshot SHA-256': snapshot.get('snapshot_digest'),
        'Snapshot Timestamp': snapshot.get('generated_at')}
    if run is not None:
        filters.update({'Reset Reference': run.reset_ref, 'Administrator': run.actor_username,
                        'Status': run.status, 'Backup': str(run.backup_id) if run.backup_id is not None else 'Not provided', 'Reason': run.reason})
    return xlsx_multi_sheet_response_bytes(sheets, report_name='Healthcare Reset Report' if run else 'Healthcare Reset Impact Preview', filters=filters)


@bp.get('/preview.xlsx')
def preview_excel():
    snapshot = _snapshot(request.args.get('mode'), request.args.get('snapshot_digest'), require_digest=True)
    output = _export(snapshot)
    db.session.rollback()
    return send_file(output, as_attachment=True, download_name=excel_report_filename('Healthcare_Reset_Preview'),
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@bp.get('/runs/<int:run_id>/report.xlsx')
def run_report(run_id):
    run = _run(run_id)
    output = _export(run.before_snapshot or {}, run=run)
    reference = run.reset_ref
    db.session.rollback()
    return send_file(output, as_attachment=True, download_name=excel_report_filename('Healthcare_Reset_' + reference),
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
