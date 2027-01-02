"""Healthcare Auto Allocation: target-quantity Excel entry, canonical FEFO/booking.

No independent stock ledger, reservation model or database migration. Upload and
recalculate are read-only; Save creates only the existing provisional draft;
Confirm delegates exact physical allocations to Auto Allocation's existing
reviewed, locked, transactional Operations Booking path.
"""
from __future__ import annotations
from io import BytesIO
import re
from flask import abort, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import permission_required, module_permissions
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from . import rules, planning, services
from .excel_book_io import (
    ExcelBookingFileError, MAX_ERRORS, MAX_FILE_BYTES,
    read_booking_rows, template_bytes, proposal_bytes,
)


def _normal(value):
    from apex_runtime.stock_keys import item_key
    return item_key(value)


def _matches_item(uploaded, line):
    if not uploaded:
        return True
    item = line.item
    if item is None:
        return False
    values = (
        item.item_name, item.item_code, item.nupco_code,
        f"{item.item_name} - {item.item_code}",
    )
    return _normal(uploaded) in {_normal(v) for v in values if v}


def _resolve_line(requested, by_po):
    """Exact PO and line first; numeric zero-padding fallback ONLY if unique."""
    pool = by_po.get(requested["po_number"], [])
    matches = [line for line in pool if str(line.line_number).strip() == requested["line_number"]]
    if not matches and requested["line_number"].isascii() and requested["line_number"].isdigit():
        numeric = int(requested["line_number"])
        matches = [line for line in pool
                   if str(line.line_number).strip().isascii() and
                   str(line.line_number).strip().isdigit() and int(str(line.line_number).strip()) == numeric]
    return matches[0] if len(matches) == 1 else None


def _resolve_upload(user, data, strategy):
    rows, errors = read_booking_rows(data)
    if not rows:
        return None, errors
    numbers = sorted({row["po_number"] for row in rows})
    stmt = (select(OperationsOrderLine)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
            .where(OperationsOrder.external_po_number.in_(numbers), item_cost_visibility_predicate(user))
            .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item)))
    permitted = list(db.session.execute(apply_operations_scope(stmt, user)).unique().scalars())
    by_po = {}
    for line in permitted:
        by_po.setdefault(str(line.order.external_po_number).strip(), []).append(line)
    ids, targets, snapshots, found = [], {}, {}, set()
    for row in rows:
        if len(errors) >= MAX_ERRORS:
            break
        matched = _resolve_line(row, by_po)
        if matched is None:
            errors.append({"row": row["excel_row"], "message": "PO Number / Line Number not found, ambiguous or outside your authorized scope."})
            continue
        line_id = str(matched.id)
        if line_id in found:
            errors.append({"row": row["excel_row"], "message": "Duplicate Sales PO Number + Line Number. Each line may appear only once."})
            continue
        found.add(line_id)
        if not _matches_item(row["item"], matched):
            errors.append({"row": row["excel_row"], "message": "Item does not match the canonical Item assigned to this Sales PO line."})
            continue
        ids.append(int(line_id))
        targets[line_id] = row["qty_to_book"]
        if row["excel_open_qty"] is not None:
            snapshots[line_id] = row["excel_open_qty"]
    if errors:
        return None, errors
    if not ids or len(ids) > rules.MAX_SELECTION:
        raise rules.AllocationError(f"Select between 1 and {rules.MAX_SELECTION:,} Sales PO lines.")
    context = planning.context({**strategy, "mode": "excel_booking", "excel_line_ids": ids,
                                "manual_quantities": targets, "excel_open_qty": snapshots})
    return context, []


def _request_payload():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise rules.AllocationError("Excel Booking action needs a valid JSON review.")
    context = planning.context(payload.get("context"))
    if context.get("mode") != "excel_booking":
        raise rules.AllocationError("Reopen Excel Booking Upload to prepare the requested booking targets.")
    ids = rules.selected_ids(payload.get("ids", context["excel_line_ids"]))
    if not set(ids).issubset(context["excel_line_ids"]):
        raise rules.AllocationError("Selected lines are outside this Excel allocation.")
    return payload, context, ids


def _entries(payload, ids):
    return rules.references(payload.get("entries") or {}, ids, required=False)


def register_excel(bp, config):
    @bp.get("/excel")
    @login_required
    @permission_required("operations_booked_qty", "view")
    def excel_booking():
        # Keep old draft/bookmark URLs functional in the shared workspace.
        from flask import redirect
        draft_id = request.args.get("draft_id", type=int)
        if draft_id:
            draft = services.get_draft(current_user, draft_id)
            endpoint = "auto_allocation.draft_view" if request.args.get("view") == "1" or draft.status == "BOOKED" else "auto_allocation.draft_continue"
            return redirect(url_for(endpoint, draft_id=draft_id))
        return redirect(url_for("auto_allocation.create"))

    @bp.get("/create/upload")
    @login_required
    @permission_required("operations_booked_qty", "edit")
    def upload_page():
        draft_id = request.args.get("draft_id", type=int)
        draft = services.get_draft(current_user, draft_id) if draft_id else None
        if draft and (draft.status != "DRAFT" or (draft.filter_context or {}).get("mode") != "excel_booking"):
            raise rules.AllocationError("Only an unbooked Excel draft can continue through this upload step.")
        from .direct_services import submission_token
        values = {"direct_token": submission_token(current_user),
                  "direct_url": url_for("auto_allocation.direct_upload"),
                  "direct_template_url": url_for("auto_allocation.direct_template"),
                  "direct_list_url": url_for("auto_allocation.direct_list"),
                  **config("upload", draft_id), "upload_url": url_for("auto_allocation.excel_upload"),
                  "template_url": url_for("auto_allocation.excel_template"),
                  "version": draft.version if draft else None,
                  "strategy": dict(draft.filter_context or {}) if draft else {},
                  "draft_ref": draft.draft_ref if draft else None,
                  "percentage_order_warning": rules.PERCENTAGE_ORDER_WARNING}
        return render_template("auto_allocation/upload.html", page_navigation=None, aa=values)

    @bp.get("/excel/template.xlsx")
    @login_required
    @permission_required("operations_booked_qty", "edit")
    def excel_template():
        response = send_file(BytesIO(template_bytes()), as_attachment=True,
                             download_name="Auto_Allocation_Booking_Template.xlsx",
                             mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @bp.post("/api/excel/upload")
    @login_required
    @permission_required("operations_booked_qty", "edit")
    def excel_upload():
        if request.form.get("allocation_mode", "SALES_PO_REFERENCE") != "SALES_PO_REFERENCE":
            raise rules.AllocationError("Choose Sales PO Reference for this upload. Direct Entry has its own availability check action.")
        # Validate percentages before opening or resolving any workbook.
        strategy = rules.filters(request.form.to_dict())
        if strategy["minimum_coverage"] is None and strategy["distribution_percent"] is None:
            raise rules.AllocationError("Enter Minimum PO Coverage (%) or Distribution (%), or both, before uploading.")
        draft_id = request.form.get("draft_id", type=int)
        draft = services.get_draft(current_user, draft_id) if draft_id else None
        if draft and (draft.status != "DRAFT" or (draft.filter_context or {}).get("mode") != "excel_booking"):
            raise rules.AllocationError("Only an unbooked Excel draft can be prepared here.")
        if draft and str(draft.version) != request.form.get("version"):
            raise services.ProposalChanged(services.STALE_REVIEW)
        upload = request.files.get("file")
        if upload is not None and upload.filename:
            if not upload.filename.lower().endswith(".xlsx"):
                raise rules.AllocationError("Choose an XLSX file made with the five-column Auto Allocation Booking template.")
            data = upload.stream.read(MAX_FILE_BYTES + 1)
            try:
                context, errors = _resolve_upload(current_user, data, strategy)
            except ExcelBookingFileError as exc:
                return jsonify(ok=False, message=str(exc)), 400
            if errors:
                return jsonify(ok=False, message="Correct the reported Excel rows and upload again. No stock was reserved or booked.", errors=errors), 422
        elif draft:
            context = planning.context({**draft.filter_context, **strategy})
        else:
            raise rules.AllocationError("Choose an XLSX file made with the five-column Auto Allocation Booking template.")
        token = services.session_token(current_user, draft.submission_key if draft else None)
        ids = context["excel_line_ids"]
        prior = {str(line.operations_entry_id): {"reference": line.booking_reference or "", "delivery_date": line.delivery_date.isoformat() if line.delivery_date else None} for line in draft.lines} if draft else {}
        entries = rules.references({key: value for key, value in prior.items() if int(key) in ids}, ids)
        prepared = services.workspace_result(current_user, ids, entries, context, token, page=1)
        return jsonify(ok=True, context=context, ids=[str(i) for i in ids], entries=entries,
                       session_token=token, proposal=prepared["proposal"], workspace=prepared,
                       draft_id=str(draft.id) if draft else None, version=draft.version if draft else None,
                       message="Strategy applied and FEFO allocation prepared. Review the quantities before booking.")

    @bp.post("/api/excel/replan")
    @login_required
    @permission_required("operations_booked_qty", "edit")
    def excel_replan():
        payload, context, ids = _request_payload()
        proposed = services.preview(current_user, ids, payload.get("session_token"), context=context)
        return jsonify(ok=True, context=context, proposal=proposed,
                       message="Current Open Qty, Minimum Coverage and FEFO batches rechecked; no stock was reserved.")

    @bp.post("/api/excel/save")
    @login_required
    @permission_required("operations_booked_qty", "edit")
    def excel_save():
        payload, context, ids = _request_payload()
        draft = services.save(current_user, ids, _entries(payload, ids), context,
                              payload.get("session_token"), payload.get("version"))
        db.session.commit()
        return jsonify(ok=True, draft={"id": str(draft.id), "version": draft.version, "draft_ref": draft.draft_ref,
                                       "continue_url": url_for("auto_allocation.excel_booking", draft_id=draft.id)},
                       message="Excel Booking Draft saved in Auto Allocation Drafts; no stock was reserved."), 201

    @bp.post("/api/excel/confirm")
    @login_required
    @permission_required("operations_booked_qty", "edit")
    def excel_confirm():
        payload, context, ids = _request_payload()
        if payload.get("confirmed") is not True:
            raise rules.AllocationError("Review the exact current FEFO batch proposal and confirm the Booking transaction.")
        draft, repeated = services.confirm(current_user, ids, _entries(payload, ids), context,
                                           payload.get("session_token"), payload.get("review_token"),
                                           payload.get("version"))
        results = {"id": str(draft.id), "draft_ref": draft.draft_ref,
                   "view_url": url_for("auto_allocation.draft_view", draft_id=draft.id),
                   "booking_url": url_for("operations.booked_qty"),
                   "references": sorted({line.booking_reference for line in draft.lines if line.booking_reference}),
                   "count": len(draft.lines), "version": draft.version}
        db.session.commit()
        return jsonify(ok=True, repeated=repeated, draft=results,
                       message="Booking already completed; no duplicate created." if repeated
                               else "Booking Created Successfully. Exact FEFO physical source allocations committed.")

    @bp.post("/api/excel/export")
    @login_required
    @permission_required("operations_booked_qty", "view")
    def excel_export():
        payload, context, ids = _request_payload()
        review = services._token(payload.get("review_token"), current_user, "review", 3600)
        services.validate_review_context(review, context, ids=ids)
        if review.get("key") != services.selection_key(payload.get("session_token"), current_user):
            raise rules.AllocationError("This export does not belong to the current Excel Booking review.")
        proposal = services.preview(current_user, ids, payload["session_token"], context=context)
        if review.get("digest") != proposal["digest"]:
            raise services.ProposalChanged(services.STALE_REVIEW)
        response = send_file(BytesIO(proposal_bytes(proposal["rows"], _entries(payload, ids))), as_attachment=True,
                             download_name="Auto_Allocation_Excel_Batch_Proposal.xlsx",
                             mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response.headers["Cache-Control"] = "private, no-store"
        return response
