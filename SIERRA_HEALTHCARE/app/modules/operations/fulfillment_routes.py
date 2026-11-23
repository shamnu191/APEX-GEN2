"""Sales PO fulfilment API; successful responses follow the actual DB commit."""
from flask import Blueprint, current_app, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError
from SIERRA_HEALTHCARE.app.core.security import permission_required
from SIERRA_HEALTHCARE.app.extensions import db
from . import fulfillment_services as service

bp = Blueprint("sales_fulfillment", __name__, url_prefix="/operations/sales-po", template_folder="templates")


def _payload():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise service.FulfillmentValidationError("Submit a valid Sales PO transaction.")
    return value


def _error(exc):
    db.session.rollback()
    if isinstance(exc, PermissionError):
        return jsonify(ok=False, message=str(exc)), 403
    if isinstance(exc, service.FulfillmentValidationError):
        return jsonify(ok=False, message=str(exc)), exc.status_code
    current_app.logger.exception("Sales PO fulfilment database transaction failed")
    return jsonify(ok=False, message="The transaction could not be saved. No fulfilment changes were committed. Please retry or contact your administrator."), 500


@bp.get("/lines/<int:line_id>")
@login_required
@permission_required("operations_order_tracking", "view")
def line_page(line_id):
    try:
        line = service.get_line(current_user, line_id)
        return render_template("operations/sales_po_fulfillment.html", line=line,
            back_url=url_for("operations.full_view", q=line.order.external_po_number))
    except (service.FulfillmentValidationError, PermissionError) as exc:
        return _error(exc)


@bp.get("/lines/<int:line_id>/history")
@login_required
@permission_required("operations_order_tracking", "view")
def line_history(line_id):
    try:
        return jsonify(service.line_history(current_user, line_id))
    except (service.FulfillmentValidationError, PermissionError) as exc:
        return _error(exc)


@bp.post("/lines/<int:line_id>/doe")
@login_required
@permission_required("sales_doe_post", "edit")
def post_doe(line_id):
    try:
        record, created = service.post_doe(current_user, line_id, _payload())
        result = service.line_history(current_user, line_id)
        result.update(message="DOE recorded successfully." if created else "This DOE transaction was already recorded.",
            transaction_id=str(record.id), duplicate=not created)
        db.session.commit()
        return jsonify(result), 201 if created else 200
    except (service.FulfillmentValidationError, PermissionError, SQLAlchemyError) as exc:
        return _error(exc)


@bp.post("/doe/<int:entry_id>/reverse")
@login_required
@permission_required("sales_doe_reverse", "edit")
def reverse_doe(entry_id):
    try:
        record, entry, created = service.reverse_doe(current_user, entry_id, _payload())
        result = service.line_history(current_user, entry.operations_order_line_id)
        result.update(message="DOE reversed successfully." if created else "This DOE reversal was already recorded.",
            transaction_id=str(record.id), duplicate=not created)
        db.session.commit()
        return jsonify(result), 201 if created else 200
    except (service.FulfillmentValidationError, PermissionError, SQLAlchemyError) as exc:
        return _error(exc)


@bp.post("/orders/<int:order_id>/penalties")
@login_required
@permission_required("sales_penalty_manage", "edit")
def add_penalty(order_id):
    try:
        record, created = service.add_penalty(current_user, order_id, _payload())
        result = service.line_history(current_user, record.operations_order_line_id) if record.operations_order_line_id else {"ok": True}
        result.update(message="Penalty recorded successfully." if created else "This penalty was already recorded.",
            transaction_id=str(record.id), duplicate=not created)
        db.session.commit()
        return jsonify(result), 201 if created else 200
    except (service.FulfillmentValidationError, PermissionError, SQLAlchemyError) as exc:
        return _error(exc)


@bp.post("/penalties/<int:penalty_id>/correct")
@login_required
@permission_required("sales_penalty_manage", "edit")
def correct_penalty(penalty_id):
    try:
        record, penalty, created = service.correct_penalty(current_user, penalty_id, _payload())
        result = service.line_history(current_user, penalty.operations_order_line_id) if penalty.operations_order_line_id else {"ok": True}
        result.update(message="Penalty correction recorded successfully." if created else "This correction was already recorded.",
            transaction_id=str(record.id), duplicate=not created)
        db.session.commit()
        return jsonify(result), 201 if created else 200
    except (service.FulfillmentValidationError, PermissionError, SQLAlchemyError) as exc:
        return _error(exc)
