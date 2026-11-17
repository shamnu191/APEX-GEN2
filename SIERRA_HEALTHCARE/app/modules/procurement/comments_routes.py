"""Healthcare-only Procurement PO comment API used by all authorized PO views."""
from flask import Blueprint, abort, jsonify, request, current_app
from flask_login import current_user, login_required
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import can_access_order_request
from .models import PurchaseOrder
from . import comments

bp = Blueprint('procurement_comments', __name__, url_prefix='/procurement/purchase-orders')
KEYS = ('procurement_purchase_orders','procurement_open_orders','procurement_pending_orders',
        'procurement_my_orders','procurement_ready_to_ship')


@bp.before_request
def healthcare_only():
    if current_workspace() != 'healthcare':
        abort(404)
    if request.content_length and request.content_length > 16384:
        abort(413)


@bp.after_request
def prevent_private_cache(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def _access(po_id, write=False):
    po = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id == po_id))
    if po is None:
        abort(404)
    capabilities = [module_permissions(current_user, key).normalized() for key in KEYS]
    can_read = any(p.view for p in capabilities)
    can_write = any(p.edit for p in capabilities)
    # Preserve requester-specific scope for Sales identities; central Admin/Staff
    # may access only with existing module permission.
    if not (getattr(current_user, 'is_admin', False) or getattr(current_user, 'staff_access', False)
            or can_access_order_request(current_user, po)):
        abort(403)
    if not can_read or (write and not can_write):
        abort(403)
    return po, can_write


def _line_arg():
    line_id = (request.args.get('line_id') if request.method == 'GET'
               else (request.get_json(silent=True) or {}).get('line_id'))
    if line_id in (None, ''):
        return None
    try:
        line_id = int(line_id)
    except (TypeError, ValueError):
        abort(400)
    if not 0 < line_id <= 9223372036854775807:
        abort(400)
    return line_id


@bp.get('/<int:po_id>/comments')
@login_required
def get_comments(po_id):
    po, can_write = _access(po_id)
    try:
        line_id = _line_arg()
        result = comments.list_comments(po.id, current_user, line_id=line_id,
                    page=request.args.get('page', 1, type=int))
        result['po_ref'] = po.po_ref
        result['can_edit'] = can_write
        # Canonical line IDs, not display Item names, drive the chooser.
        result['lines'] = [{'id':str(line.id),'line_number':line.line_number,
                            'item_name':line.item.item_name if line.item else 'Unknown Item',
                            'item_code':line.item.item_code if line.item else '',
                            'nupco_code':line.item.nupco_code if line.item else '',
                            'ordered_qty':str(line.ordered_qty)} for line in po.lines]
        return jsonify(ok=True, **result)
    except comments.POCommentError as exc:
        return jsonify(ok=False, message=str(exc)), 404


@bp.post('/<int:po_id>/comments')
@login_required
def post_comments(po_id):
    po, _ = _access(po_id, write=True)
    payload = request.get_json(silent=True) or {}
    try:
        identifier = comments.add_comment(po.id, current_user, payload.get('comment'), line_id=_line_arg())
        db.session.commit()
        return jsonify(ok=True, id=str(identifier), message='Comment saved.'), 201
    except comments.POCommentError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception('PO comment save failed')
        return jsonify(ok=False, message='Unable to save comment. No PO values changed.'), 500


@bp.post('/<int:po_id>/comments/<int:comment_id>/edit')
@login_required
def edit_comments(po_id, comment_id):
    po, _ = _access(po_id, write=True)
    payload = request.get_json(silent=True) or {}
    try:
        comments.edit_comment(po.id, comment_id, current_user, line_id=_line_arg(),
             content=payload.get('comment'), reason=payload.get('reason'), version=payload.get('version'))
        db.session.commit()
        return jsonify(ok=True, message='Comment updated.')
    except PermissionError:
        db.session.rollback(); abort(403)
    except comments.POCommentError as exc:
        db.session.rollback(); return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback(); current_app.logger.exception('PO comment edit failed')
        return jsonify(ok=False, message='Unable to edit comment.'), 500


@bp.post('/<int:po_id>/comments/<int:comment_id>/remove')
@login_required
def remove_comments(po_id, comment_id):
    po, _ = _access(po_id, write=True)
    payload = request.get_json(silent=True) or {}
    try:
        comments.remove_comment(po.id, comment_id, current_user, line_id=_line_arg(),
             reason=payload.get('reason'), version=payload.get('version'), password=payload.get('password'))
        db.session.commit()
        return jsonify(ok=True, message='Comment removed from active view. History preserved.')
    except PermissionError:
        db.session.rollback(); abort(403)
    except comments.POCommentError as exc:
        db.session.rollback(); return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback(); current_app.logger.exception('PO comment removal failed')
        return jsonify(ok=False, message='Unable to remove comment.'), 500
