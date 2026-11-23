"""Compact Admin UI and authenticated contract for item-level stock removal.

All stock authority lives in services.py. Read requests never remove inventory;
the final action returns success only after that service commits atomically.
"""
from __future__ import annotations

from uuid import uuid4

from flask import Blueprint, abort, current_app, g, jsonify, render_template, request, url_for
from flask_login import current_user
from werkzeug.exceptions import HTTPException

from SIERRA_HEALTHCARE.app.core.security import admin_required
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import target

bp = Blueprint('admin_inventory_removal', __name__,
    url_prefix='/admin/inventory-removal', template_folder='templates')


@bp.before_request
def secure_endpoint():
    if target() != 'healthcare':
        abort(403, description='Inventory removal is available only in Sierra Healthcare.')
    return _require_admin()


@admin_required
def _require_admin():
    # Reuse the established central Admin/session-version guard, without the
    # separate full-reset backup or password-grant workflow.
    from SIERRA_HEALTHCARE.app.modules.inventory_reset.access import (
        ResetAccessError, require_inventory_reset_admin,
    )
    try:
        actor = require_inventory_reset_admin(actor_id=current_user.id)
    except ResetAccessError as exc:
        abort(exc.status_code, description=str(exc))
    payload = request.get_json(silent=True) if request.is_json else None
    markers = request.args.getlist('workspace') + request.args.getlist('origin_workspace')
    if isinstance(payload, dict):
        markers.extend(payload.get(key) for key in ('workspace', 'origin_workspace') if payload.get(key))
    if any(value != 'healthcare' for value in markers):
        abort(409, description='Open this action in Sierra Healthcare before continuing.')
    g.inventory_removal_actor_id = int(actor.id)


@bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.vary.add('Cookie')
    return response


def _error(message, status, code='inventory_removal_error', **extra):
    return jsonify(ok=False, message=message, code=code, **extra), status


@bp.errorhandler(403)
@bp.errorhandler(HTTPException)
def controlled_http_error(exc):
    db.session.rollback()
    return _error(exc.description or 'This request could not be completed.', exc.code or 500, 'http_error')


@bp.errorhandler(Exception)
def service_error(exc):
    db.session.rollback()
    if type(exc).__module__.startswith('SIERRA_HEALTHCARE.app.modules.admin_inventory_removal') and isinstance(exc, (ValueError, RuntimeError)):
        status = getattr(exc, 'status_code', getattr(exc, 'status', 409))
        status = int(status) if str(status).isdigit() else 409
        if status not in (400, 401, 403, 404, 409, 422, 423, 429, 503):
            status = 409
        return _error(str(exc), status, getattr(exc, 'code', 'removal_precondition_failed'))
    reference = uuid4().hex[:12]
    current_app.logger.exception('Admin inventory removal failed; reference=%s', reference)
    return _error('Inventory removal could not be completed. No success has been confirmed. Retry or contact Admin with the error reference.',
        500, 'unexpected_removal_error', error_reference=reference)


def _payload():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400, description='Send a valid structured inventory-removal request.')
    return payload


def _page():
    raw = request.args.get('page', '1')
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 10000000:
        abort(400, description='The requested page is invalid.')
    return int(raw)


@bp.get('/')
def index():
    return render_template('admin_inventory_removal/index.html', removal_config={
        'itemsUrl': url_for('admin_inventory_removal.items'),
        'previewUrl': url_for('admin_inventory_removal.preview'),
        'executeUrl': url_for('admin_inventory_removal.execute'),
        'inventoryUrl': url_for('inventory.inventory_summary'),
        'movementUrl': url_for('inventory.movement_history'),
    })


@bp.get('/items')
def items():
    from .services import list_items
    query = request.args.get('q', '').strip()
    if len(query) > 200:
        abort(400, description='Use an item name or code of 200 characters or fewer.')
    result = list_items(actor_id=g.inventory_removal_actor_id, q=query, page=_page(), per_page=10)
    response = jsonify(ok=True, **result)
    db.session.rollback()  # Read-only list: no audit, reservation or removal.
    return response


@bp.post('/preview')
def preview():
    from .services import preview_removal
    payload = _payload()
    result = preview_removal(actor_id=g.inventory_removal_actor_id,
        item_ids=payload.get('item_ids'), remarks=payload.get('remarks'))
    response = jsonify(ok=True, preview=result)
    db.session.rollback()  # Preview is read-only and never releases commitments.
    return response


@bp.post('/execute')
def execute():
    from .services import execute_removal
    payload = _payload()
    result = execute_removal(actor_id=g.inventory_removal_actor_id,
        item_ids=payload.get('item_ids'), remarks=payload.get('remarks'),
        snapshot_digest=payload.get('snapshot_digest'), request_key=payload.get('request_key'))
    # The service owns the transaction and returns JSON-safe saved identities.
    # No synchronous email call or second inventory transaction follows it.
    return jsonify(ok=True, committed=True,
        message='Selected items removed from inventory successfully', result=result)
