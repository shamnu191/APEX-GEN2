"""Optional external PO email actions within the existing Procurement UI."""
from io import BytesIO

from flask import Blueprint, jsonify, request, send_file, url_for
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.modules.procurement.email_workflow import (
    confirm_external_sent, draft_email_bytes, external_draft,
    external_draft_payload, prepare_external_email, record_external_handoff,
)
from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError

bp = Blueprint("procurement_email", __name__, url_prefix="/procurement")


def _payload():
    return (request.get_json(silent=True) or {}) if request.is_json else request.form


def _draft_response(attempt):
    data = external_draft_payload(attempt)
    args = {"po_id": int(attempt.purchase_order_id), "attempt_id": int(attempt.id)}
    data.update(pdf_url=url_for("procurement_email.external_pdf", **args),
                eml_url=url_for("procurement_email.external_eml", **args),
                confirm_url=url_for("procurement_email.mark_external_sent", **args),
                handoff_url=url_for("procurement_email.external_handoff", **args))
    return data


@bp.post("/purchase-orders/<int:po_id>/email-created")
@login_required
def create_external(po_id):
    data = _payload()
    try:
        po, attempt = prepare_external_email(po_id=po_id, actor_id=int(current_user.id),
            request_key=data.get("external_request_key") or data.get("send_request_key"),
            subject=data.get("subject"), body_text=data.get("email_body"), cc=data.get("cc_recipients"),
            loaded_state_token=data.get("loaded_state_token"),
            loaded_recipient_email=data.get("loaded_recipient_email"),
            loaded_document_version=data.get("loaded_document_version"))
        return jsonify(ok=True, message="Email Created. This is a prepared draft; the PO has not been marked sent by this action.",
                       po_ref=po.po_ref, draft=_draft_response(attempt))
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/external-email/<int:attempt_id>/mark-sent")
@login_required
def mark_external_sent(po_id, attempt_id):
    data = _payload()
    try:
        po, attempt = confirm_external_sent(po_id=po_id, attempt_id=attempt_id,
            actor_id=int(current_user.id), confirmed_sent=data.get("confirmed_sent") is True)
        return jsonify(ok=True, message=f"External sending of {po.po_ref} was confirmed by you. Recipient delivery is not independently verified.",
            po_ref=po.po_ref, draft=_draft_response(attempt),
            redirect_url=url_for("procurement.pending_orders", open=po.id))
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.get("/purchase-orders/<int:po_id>/external-email/<int:attempt_id>")
@login_required
def external_detail(po_id, attempt_id):
    try:
        attempt = external_draft(po_id=po_id, attempt_id=attempt_id, actor_id=int(current_user.id))
        return jsonify(ok=True, draft=_draft_response(attempt))
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/external-email/<int:attempt_id>/handoff")
@login_required
def external_handoff(po_id, attempt_id):
    try:
        record_external_handoff(po_id=po_id, attempt_id=attempt_id, actor_id=int(current_user.id),
                                method=_payload().get("method"))
        return jsonify(ok=True, message="External handoff recorded; this does not confirm sending.")
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.get("/purchase-orders/<int:po_id>/external-email/<int:attempt_id>/pdf")
@login_required
def external_pdf(po_id, attempt_id):
    try:
        attempt = external_draft(po_id=po_id, attempt_id=attempt_id, actor_id=int(current_user.id))
        if not attempt.pdf_content:
            raise ProcurementValidationError("This historical email does not contain a saved PDF.")
        return send_file(BytesIO(bytes(attempt.pdf_content)), mimetype="application/pdf", as_attachment=True,
                         download_name=attempt.pdf_filename, max_age=0)
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.get("/purchase-orders/<int:po_id>/external-email/<int:attempt_id>/eml")
@login_required
def external_eml(po_id, attempt_id):
    try:
        attempt = external_draft(po_id=po_id, attempt_id=attempt_id, actor_id=int(current_user.id))
        return send_file(BytesIO(draft_email_bytes(attempt)), mimetype="message/rfc822", as_attachment=True,
                         download_name=f"{attempt.email_ref}_Unsent_PO.eml", max_age=0)
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
