from __future__ import annotations

from io import BytesIO
from hashlib import sha256
from flask import Blueprint, abort, flash, jsonify, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from SIERRA_LIFE.app.core.pagination import paginate
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationValidationError, exact_qty
from .document_models import FactoryPurchaseOrderDocument
from .documents import (FactoryDocumentConflict, FactoryDocumentError, authorize_document_po,
    issued_factory_document, resend_internal_order, document_url)

bp = Blueprint("factory_documents", __name__)


@bp.get("/factory/order-requests/<int:po_id>/factory-reference.pdf")
@login_required
def factory_reference_document(po_id):
    """A separate Life report; never replace or mutate the customer's PDF."""
    from .reference_pdf import build_factory_reference_pdf
    try:
        po = authorize_document_po(current_user, po_id, lock=True, access_scope="factory")
        document = issued_factory_document(po, current_user.id)
        content = build_factory_reference_pdf(po, document)
        filename = f"Factory_{po.po_ref}_v{document.document_version}.pdf"
        db.session.commit()
    except PermissionError:
        db.session.rollback()
        abort(403)
    except LookupError:
        db.session.rollback()
        abort(404)
    except FactoryDocumentConflict as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 409
    except FactoryDocumentError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    response = send_file(BytesIO(content), mimetype="application/pdf",
        as_attachment=request.args.get("download") == "1", download_name=filename,
        etag=sha256(content).hexdigest(), max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _document_access_scope():
    if request.endpoint in {'factory_documents.healthcare_document', 'factory_documents.healthcare_document_history'}:
        from SIERRA_LIFE.app.core.security import module_permissions
        if not any(module_permissions(current_user, key).view for key in
                ('procurement_purchase_orders','procurement_pending_orders','procurement_open_orders',
                 'procurement_shortfall_orders','procurement_my_orders')):
            abort(403)
        return "procurement"
    return "factory"


@bp.get("/procurement/purchase-orders/<int:po_id>/factory-document.pdf", endpoint="healthcare_document")
@bp.get("/factory/order-requests/<int:po_id>/purchase-order.pdf")
@login_required
def current_document(po_id):
    access_scope = _document_access_scope()
    try:
        po = authorize_document_po(current_user, po_id, lock=True, access_scope=access_scope)
        if request.args.get("version"):
            try:
                version = exact_qty(request.args["version"], "Document version", positive=True)
            except (TypeError, ValueError):
                abort(400)
            document = db.session.execute(select(FactoryPurchaseOrderDocument).where(
                FactoryPurchaseOrderDocument.purchase_order_id == po.id,
                FactoryPurchaseOrderDocument.document_version == version)).scalar_one_or_none()
            if document is None:
                raise LookupError("This issued Purchase Order document version was not found.")
        else:
            document = issued_factory_document(po, current_user.id)
        content, filename, checksum = document.pdf_content, document.filename, document.pdf_sha256
        db.session.commit()
    except PermissionError:
        db.session.rollback()
        abort(403)
    except LookupError:
        db.session.rollback()
        abort(404)
    except FactoryDocumentConflict as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 409
    except FactoryDocumentError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    response = send_file(BytesIO(content), mimetype="application/pdf",
        as_attachment=request.args.get("download") == "1", download_name=filename,
        etag=checksum, max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@bp.get("/procurement/purchase-orders/<int:po_id>/factory-documents", endpoint="healthcare_document_history")
@bp.get("/factory/order-requests/<int:po_id>/documents")
@login_required
def document_history(po_id):
    access_scope = _document_access_scope()
    try:
        po = authorize_document_po(current_user, po_id, access_scope=access_scope)
    except PermissionError:
        abort(403)
    except LookupError:
        abort(404)
    page = paginate(select(FactoryPurchaseOrderDocument).where(
        FactoryPurchaseOrderDocument.purchase_order_id == po.id)
        .order_by(FactoryPurchaseOrderDocument.document_version.desc(), FactoryPurchaseOrderDocument.id.desc()),
        request.args.get("page", 1), per_page=10)
    return jsonify(ok=True, po_id=str(po.id), current_version=int(po.document_version),
        issued_version=int(po.issued_version), documents=[{
            "id": str(row.id), "document_version": int(row.document_version),
            "filename": row.filename, "generated_at": row.generated_at.isoformat(),
            "current_issued": int(row.document_version) == int(po.issued_version),
            "pdf_sha256": row.pdf_sha256,
            "view_url": document_url(po.id, version=row.document_version),
            "download_url": document_url(po.id, version=row.document_version, download=1),
        } for row in page.items], page=page.page, pages=page.pages, total=page.total,
        has_next=page.has_next, has_prev=page.has_prev, per_page=page.per_page)


@bp.post("/procurement/purchase-orders/<int:po_id>/send-to-factory")
@login_required
def resend(po_id):
    payload = request.get_json(silent=True) or {}
    try:
        result = resend_internal_order(po_id=po_id, actor_id=current_user.id,
            state_token=payload.get("state_token"), request_key=payload.get("request_key"))
        if result.changed:
            flash("Corrected Purchase Order and its current PDF sent internally to Factory.", "success")
        return jsonify(ok=True, replayed=result.replayed, changed=result.changed,
            document_version=int(result.document.document_version),
            message=("This version was already sent to Factory." if result.replayed else
                     "Corrected Purchase Order and its current PDF sent internally to Factory." if result.changed else
                     "The current Purchase Order PDF is already available to Factory."),
            pdf_url=document_url(po_id))
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403
    except LookupError:
        return jsonify(ok=False, message="Purchase Order was not found."), 404
    except FactoryDocumentConflict as exc:
        return jsonify(ok=False, message=str(exc)), 409
    except (FactoryDocumentError, ConfirmationValidationError) as exc:
        return jsonify(ok=False, message=str(exc)), 400
