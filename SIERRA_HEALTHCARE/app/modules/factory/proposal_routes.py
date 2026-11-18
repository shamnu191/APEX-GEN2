"""Compact requester review inside the existing Procurement / Factory workflow."""
from __future__ import annotations

from uuid import uuid4
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workspaces import HEALTHCARE, LIFE, current_workspace, workspace_url_for
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, exact_qty
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderLine
from .current_status import current_po_status
from .proposal_models import FactoryQuantityDecision, FactoryQuantityProposal, FactoryQuantityProposalLine
from .proposals import (PROPOSAL_LABELS, authorized_proposal_po, can_decide_factory_proposal,
    decide_factory_proposal, proposal_decision_token)

bp = Blueprint("factory_proposals", __name__, url_prefix="/procurement/factory-proposals", template_folder="templates")


def _workspace_proposal_po(actor, po_id):
    if current_workspace() == LIFE:
        from .routing import authorized_factory_po, FACTORY_PERMISSION, CONFIRMED_PERMISSION
        permission = FACTORY_PERMISSION if module_permissions(actor, FACTORY_PERMISSION).view else CONFIRMED_PERMISSION
        return authorized_factory_po(actor, po_id, permission_key=permission)
    if not any(module_permissions(actor, key).view for key in
            ('procurement_purchase_orders','procurement_pending_orders','procurement_open_orders',
             'procurement_shortfall_orders','procurement_my_orders','procurement_create_po')):
        raise PermissionError('Procurement proposal access is not authorized.')
    return authorized_proposal_po(actor, po_id)


def _load_proposal(proposal_id):
    try: identifier = exact_qty(proposal_id, "Factory Proposal", positive=True)
    except ValueError: abort(404)
    proposal = db.session.get(FactoryQuantityProposal, identifier)
    if proposal is None: abort(404)
    try: po = _workspace_proposal_po(current_user, proposal.purchase_order_id)
    except LookupError: abort(404)
    except PermissionError: abort(403)
    return po, proposal


@bp.get("/order/<int:po_id>")
@login_required
def order_proposals(po_id):
    try: po = _workspace_proposal_po(current_user, po_id)
    except LookupError: abort(404)
    except PermissionError: abort(403)
    page = paginate(select(FactoryQuantityProposal).where(FactoryQuantityProposal.purchase_order_id == po.id)
        .order_by((FactoryQuantityProposal.status == "PENDING").desc(), FactoryQuantityProposal.id.desc()),
        request.args.get("page", 1), per_page=10)
    current = current_po_status(po)
    return render_template("factory/proposal_list.html", po=po, proposal_page=page, proposal_labels=PROPOSAL_LABELS,
        current_status=current, back_url=_back_url(po.id))


def _back_url(po_id):
    if current_workspace() == LIFE:
        return url_for("factory.order_details", po_id=po_id)
    if module_permissions(current_user, "procurement_my_orders").view:
        return url_for("procurement.my_orders", open=po_id)
    if any(module_permissions(current_user, key).view for key in ("factory_order_requests", "factory_confirmed_orders")):
        return url_for("factory.order_details", po_id=po_id)
    if not module_permissions(current_user, "procurement_purchase_orders").view and module_permissions(current_user, "procurement_create_po").view:
        return url_for("procurement.new_order_request")
    return url_for("procurement.purchase_orders", open=po_id)


@bp.get("/<int:proposal_id>")
@login_required
def proposal_details(proposal_id):
    po, proposal = _load_proposal(proposal_id)
    page = paginate(select(FactoryQuantityProposalLine).where(FactoryQuantityProposalLine.proposal_id == proposal.id)
        .options(joinedload(FactoryQuantityProposalLine.purchase_order_line).joinedload(PurchaseOrderLine.item))
        .order_by(FactoryQuantityProposalLine.purchase_order_line_id), request.args.get("page", 1), per_page=10)
    decision = db.session.scalar(select(FactoryQuantityDecision).where(FactoryQuantityDecision.proposal_id == proposal.id))
    can_decide = current_workspace() == HEALTHCARE and can_decide_factory_proposal(current_user, po) and proposal.status == "PENDING"
    current = current_po_status(po)
    if request.args.get("format") == "json":
        return jsonify(ok=True, proposal={"id": str(proposal.id), "po_id": str(po.id), "po_ref": po.po_ref,
            "status": proposal.status, "status_label": PROPOSAL_LABELS[proposal.status], "document_version": int(proposal.document_version),
            "current_status": current["status"], "current_status_label": current["status_label"], "can_decide": can_decide,
            "state_token": proposal_decision_token(po, proposal, current_user.id) if can_decide else None,
            "request_key": uuid4().hex if can_decide else None,
            "decision": {"action": decision.decision, "remarks": decision.remarks or "", "actor_id": str(decision.actor_id)} if decision else None},
            lines=[{"id": str(row.id), "purchase_order_line_id": str(row.purchase_order_line_id),
                "line_number": row.purchase_order_line.line_number, "active_ordered_qty": str(row.active_ordered_qty),
                "proposed_qty": str(row.proposed_qty), "proposal_change_type": row.proposal_change_type, "eta": row.proposed_eta.isoformat() if row.proposed_eta else None,
                "previous_accepted_qty": str(row.previous_confirmed_qty) if row.previous_response_recorded else None,
                "remarks": row.proposed_remarks or ""} for row in page.items],
            page=page.page, pages=page.pages, total=page.total, per_page=10, has_prev=page.has_prev, has_next=page.has_next)
    return render_template("factory/proposal_review.html", po=po, proposal=proposal, proposal_labels=PROPOSAL_LABELS,
        line_page=page, decision=decision, can_decide=can_decide, current_status=current,
        state_token=proposal_decision_token(po, proposal, current_user.id) if can_decide else "",
        request_key=uuid4().hex, back_url=_back_url(po.id))


@bp.post("/<int:proposal_id>/decision")
@login_required
def requester_decision(proposal_id):
    payload = request.get_json(silent=True) or {}
    try:
        saved, replayed = decide_factory_proposal(proposal_id=proposal_id, actor_id=current_user.id,
            decision=payload.get("decision"), remarks=payload.get("remarks"), request_key=payload.get("request_key"),
            state_token=payload.get("state_token"))
        message = "This requester decision was already saved." if replayed else {
            "APPROVE": "Factory proposal approved. The accepted quantities and ETA are now recorded.",
            "REJECT": "Factory proposal rejected. The proposed commitment was not accepted.",
            "REQUEST_CHANGES": "Changes requested. Factory can revise and resubmit its response."}[saved.decision]
        from SIERRA_HEALTHCARE.app.independent.order_references import outgoing_synchronization_state
        proposal = db.session.get(FactoryQuantityProposal, saved.proposal_id)
        synchronization = outgoing_synchronization_state(proposal.purchase_order_id)
        if synchronization["state"] == "pending":
            message += " Decision saved — Sierra Life synchronization pending."
        elif synchronization["state"] == "acknowledged":
            message += " Sierra Life has acknowledged the saved decision."
        flash(message, "success")
        return jsonify(ok=True, message=message, replayed=replayed, decision_id=str(saved.id),
            proposal_id=str(proposal.id), purchase_order_id=str(proposal.purchase_order_id),
            decision=saved.decision, status=proposal.status, synchronization=synchronization,
            redirect_url=workspace_url_for("factory_proposals.proposal_details", proposal_id=proposal_id))
    except LookupError as exc: return jsonify(ok=False, message=str(exc)), 404
    except PermissionError as exc: return jsonify(ok=False, message=str(exc)), 403
    except ConfirmationConflictError as exc: return jsonify(ok=False, message=str(exc)), 409
    except ConfirmationValidationError as exc: return jsonify(ok=False, message=str(exc)), 400
