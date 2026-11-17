"""Authorized Healthcare Excluded PO manager; separate from supplier Procurement POs."""
from flask import Blueprint, abort, current_app, jsonify, render_template, request
from flask_login import current_user, login_required
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
from . import exclusions
from .rules import AllocationError
from sqlalchemy.exc import IntegrityError

bp = Blueprint('auto_allocation_exclusions',__name__,url_prefix='/operations/auto-allocation')

@bp.before_request
def healthcare_only():
    if current_workspace() != 'healthcare':
        abort(404)
    if request.content_length and request.content_length > 65536:
        abort(413)

@bp.after_request
def private(response):
    response.headers['Cache-Control']='private, no-store'
    return response

@bp.get('/excluded-po')
@login_required
@permission_required('operations_booked_qty','view')
def index():
    return render_template('auto_allocation/excluded_po.html',page_navigation=None,
             may_edit=module_permissions(current_user,'operations_booked_qty').edit)

@bp.get('/api/excluded-po')
@login_required
@permission_required('operations_booked_qty','view')
def listed():
    return jsonify(ok=True,**exclusions.list_excluded(current_user,
        request.args.get('q','').strip(),request.args.get('page',1,type=int)))

@bp.get('/api/excluded-po/candidates')
@login_required
@permission_required('operations_booked_qty','edit')
def candidates():
    return jsonify(ok=True,**exclusions.search_open(current_user,
        request.args.get('q','').strip(),request.args.get('page',1,type=int)))

@bp.post('/api/excluded-po')
@login_required
@permission_required('operations_booked_qty','edit')
def add():
    try:
        data = request.get_json(silent=True) or {}
        added=exclusions.add_scope(current_user, data.get('po_id'), data.get('scope'),
            data.get('line_ids'), data.get('reason'), expected_state=data.get('expected_state'),
            confirm_conversion=data.get('confirm_conversion') is True)
        db.session.commit()
        return jsonify(ok=True,added=added,message=f'{len(added)} exclusion rule(s) saved.')
    except (AllocationError,IntegrityError) as error:
        db.session.rollback()
        return jsonify(ok=False,message=str(error) if isinstance(error,AllocationError) else 'Exclusion was changed by another user. Refresh and retry.'),409
    except Exception:
        db.session.rollback();current_app.logger.exception('Excluded PO add failed')
        return jsonify(ok=False,message='Could not exclude Sales POs.'),500

@bp.post('/api/excluded-po/<int:exclusion_id>/remove')
@login_required
@permission_required('operations_booked_qty','edit')
def remove(exclusion_id):
    try:
        removed=exclusions.remove(current_user,exclusion_id)
        db.session.commit()
        return jsonify(ok=True,message='PO removed from Excluded list.' if removed else 'PO was already reinstated.')
    except AllocationError as error:
        db.session.rollback();return jsonify(ok=False,message=str(error)),409
    except Exception:
        db.session.rollback();current_app.logger.exception('Excluded PO removal failed')
        return jsonify(ok=False,message='Could not remove exclusion.'),500


@bp.get('/api/excluded-po/<int:po_id>/lines')
@login_required
@permission_required('operations_booked_qty','edit')
def lines(po_id):
    try:
        return jsonify(ok=True, **exclusions.po_lines(current_user, po_id))
    except AllocationError as error:
        return jsonify(ok=False, message=str(error)), 400


@bp.post('/api/excluded-po/<int:po_id>/restore-lines')
@login_required
@permission_required('operations_booked_qty','edit')
def restore_lines(po_id):
    try:
        count = exclusions.restore_lines(current_user, po_id)
        db.session.commit()
        return jsonify(ok=True, restored=count, message=f'{count} authorized line exclusion(s) restored.')
    except AllocationError as error:
        db.session.rollback()
        return jsonify(ok=False, message=str(error)), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Line exclusion restore failed')
        return jsonify(ok=False, message='Could not restore line exclusions.'), 500
