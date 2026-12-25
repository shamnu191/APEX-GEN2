"""Healthcare-only views; permission, ownership, CSRF and DB scope stay enforced."""
from __future__ import annotations
from datetime import date
from io import BytesIO
from flask import Blueprint, current_app, abort, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select, or_, exists
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import noload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import permission_required, module_permissions
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from SIERRA_HEALTHCARE.app.core.list_pagination import pagination as list_pagination
from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes, xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.modules.operations.booking_services import BookingValidationError
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from .models import AutoAllocationDraft, AutoAllocationDraftLine
from . import rules, queries, services, planning
from .guarantee_pdf import GuaranteeLetterError

bp = Blueprint("auto_allocation", __name__, url_prefix="/operations/auto-allocation", template_folder="templates")
view = permission_required("operations_booked_qty", "view")
edit = permission_required("operations_booked_qty", "edit")


@bp.before_request
def healthcare_only():
    if current_workspace() != "healthcare":
        abort(404)
    limit = 3 * 1024 * 1024 if request.path.endswith(("/api/excel/upload", "/api/direct/upload", "/api/workspace/excel/validate")) else 2 * 1024 * 1024
    if request.endpoint == "auto_allocation.workspace_excel_allocate":
        limit = 5 * 1024 * 1024  # two 2 MiB workbooks plus multipart fields
        request.max_content_length = limit
        if request.content_length and request.content_length > limit:
            return jsonify(ok=False, message="Choose two .xlsx workbooks up to 2 MB each."), 413
    if request.content_length and request.content_length > limit:
        abort(413)


@bp.after_request
def private_allocation_response(response):
    if "/api/" in request.path:
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.vary.add("Cookie")
    return response


@bp.errorhandler(GuaranteeLetterError)
@bp.errorhandler(rules.AllocationError)
@bp.errorhandler(BookingValidationError)
def validation_error(error):
    db.session.rollback()
    return jsonify(ok=False, message=str(error)), 409 if isinstance(error, services.ProposalChanged) else 400


@bp.errorhandler(IntegrityError)
def conflicting_write(error):
    db.session.rollback()
    return jsonify(ok=False, message="The allocation conflicts with a concurrent change or existing reference. Recheck before retrying."), 409


@bp.errorhandler(OperationalError)
def unavailable_write(error):
    db.session.rollback()
    return jsonify(ok=False, message="The database could not complete this request. No partial booking was committed. Recheck the allocation before retrying."), 503


def body():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise rules.AllocationError("A valid allocation request is required.")
    return value


def _page(value):
    try:
        return max(1, min(10_000_000, int(value or 1)))
    except (TypeError, ValueError):
        raise rules.AllocationError("Page must be a valid positive number.") from None


def _payload(value, *, required=False):
    ids = rules.selected_ids(value.get("ids", []))
    submitted_entries = value.get("entries", {})
    if not isinstance(submitted_entries, dict) or any(
        isinstance(entry, dict) and "distribution_percent" in entry for entry in submitted_entries.values()
    ):
        raise rules.AllocationError("Distribution (%) is one global filter field; per-line percentages are not accepted.")
    context = planning.context(value.get("filters", {}), value.get("manual_quantities"))
    return ids, rules.references(submitted_entries, ids, required=required and context.get("mode") != "excel_booking"), context


def config(mode, draft_id=None):
    return {"mode": mode, "draft_id": str(draft_id) if draft_id else None, "actor": str(current_user.id),
            "workspace": "healthcare", "max_selection": rules.MAX_SELECTION,
            "session_token": services.session_token(current_user),
            "api": url_for("auto_allocation.hub").rstrip("/"),
            "create_url": url_for("auto_allocation.create"), "review_url": url_for("auto_allocation.review"),
            "drafts_url": url_for("auto_allocation.drafts"), "booking_url": url_for("operations.booked_qty"),
            "can_edit": module_permissions(current_user, "operations_booked_qty").edit}


@bp.get("")
@login_required
@view
def hub():
    from .workspace_routes import config as workspace_config
    return render_template("auto_allocation/planner.html", page_navigation=None, aa=workspace_config())


@bp.get("/create")
@login_required
@edit
def create():
    from .workspace_routes import config as workspace_config
    return render_template("auto_allocation/planner.html", page_navigation=None, aa=workspace_config())


@bp.get("/review")
@login_required
@edit
def review():
    from .workspace_routes import config as workspace_config
    return render_template("auto_allocation/planner.html", page_navigation=None, aa=workspace_config())


@bp.get("/drafts")
@login_required
@view
def drafts():
    from .workspace_routes import config as workspace_config
    return render_template("auto_allocation/planner.html", page_navigation=None, aa=workspace_config('saved'))


@bp.get("/drafts/<int:draft_id>")
@login_required
@view
def draft_view(draft_id):
    stored = db.session.scalar(select(AutoAllocationDraft.filter_context).where(AutoAllocationDraft.id == draft_id,
        AutoAllocationDraft.created_by == current_user.id))
    if (stored or {}).get('workspace_version') == 298:
        from .workspace_routes import config as workspace_config
        from .workspace_services import _get
        _get(current_user,draft_id)
        return render_template("auto_allocation/planner.html", page_navigation=None, aa=workspace_config('saved',draft_id))
    draft = services.get_draft(current_user, draft_id)
    return render_template("auto_allocation/workspace.html", page_navigation=None, aa=config("view", draft_id), po_types=[], item_types=[])


@bp.get("/drafts/<int:draft_id>/continue")
@login_required
@edit
def draft_continue(draft_id):
    stored = db.session.scalar(select(AutoAllocationDraft.filter_context).where(AutoAllocationDraft.id == draft_id,
        AutoAllocationDraft.created_by == current_user.id))
    if (stored or {}).get('workspace_version') == 298:
        return draft_view(draft_id)
    draft = services.get_draft(current_user, draft_id)
    if draft.status != "DRAFT" or any(line.booking_id is not None for line in draft.lines):
        raise rules.AllocationError("This allocation has booking history. Open View or refresh Drafts to verify its completion.")
    stored = draft.filter_context or {}
    if stored.get("mode") == "excel_booking" and (stored.get("minimum_coverage") in (None, "") and stored.get("distribution_percent") in (None, "")):
        from flask import redirect
        return redirect(url_for("auto_allocation.upload_page", draft_id=draft.id))
    return render_template("auto_allocation/workspace.html", page_navigation=None, aa=config("continue", draft_id), po_types=[], item_types=[])


@bp.get("/api/lines")
@login_required
@edit
def lines():
    return jsonify(ok=True, **_line_results(rules.filters(request.args.to_dict()), request.args.get("page")))


def _line_results(state, page=1):
    # Compatibility GET uses the same global planner, never independent pages.
    context = planning.context(state)
    result = services.global_plan(current_user, context)
    rows, pagination = planning.page(result, _page(page), per_page=list_pagination.size())
    rows = [services.presentation.present(row) for row in rows]
    return dict(rows=rows, pagination=pagination, filters=context, unfiltered=rules.no_filters(context))


@bp.post("/api/search")
@bp.post("/api/replan")
@login_required
@edit
def search_workspace():
    """One read-only result/proposal response per explicit action."""
    value = body()
    ids, entries, context = _payload(value)
    strict = request.path.endswith("/api/replan")
    try:
        per_page = list_pagination.validate(value["per_page"]) if "per_page" in value else list_pagination.size()
    except ValueError as exc:
        raise rules.AllocationError(str(exc)) from None
    result = services.workspace_result(current_user, ids, entries, context, value.get("session_token"),
        page=_page(value.get("page")), per_page=per_page, initialize=value.get("initialize") is True,
        strict_manual=strict)
    return jsonify(ok=True, **result)


@bp.get("/api/diagnostics")
@bp.post("/api/diagnostics")
@login_required
@edit
def line_diagnostics():
    if request.method == "POST":
        value = body()
        ids, entries, context = _payload(value)
        services.selection_key(value.get("session_token"), current_user)
        query = str(value.get("diagnostic_query") or "").strip()[:200]
        page = _page(value.get("page"))
    else:
        context = planning.context(request.args.to_dict())
        query, ids, page = context["q"], [], _page(request.args.get("page"))
    if not query:
        raise rules.AllocationError("Search for a PO, line, or item to view its stock eligibility.")
    return jsonify(ok=True, **services.diagnostics(current_user, context, page, ids=ids, diagnostic_query=query))


@bp.post("/api/proposal")
@login_required
@edit
def proposal():
    value = body()
    ids, entries, context = _payload(value)
    previous = {}
    if value.get("draft_id"):
        draft = services.get_draft(current_user, value["draft_id"])
        previous = {str(line.operations_entry_id): line.snapshot for line in draft.lines}
    result = services.preview(current_user, ids, value.get("session_token"), previous=previous, context=context, entries=entries)
    return jsonify(ok=True, **result)


@bp.post("/api/drafts")
@login_required
@edit
def save_draft():
    value = body()
    ids, entries, context = _payload(value)
    draft = services.save(current_user, ids, entries, context, value.get("session_token"), value.get("version"))
    result = {"id": str(draft.id), "draft_ref": draft.draft_ref, "version": draft.version}
    db.session.commit()
    return jsonify(ok=True, draft=result, message="Draft saved. No stock was reserved."), 201


@bp.post("/api/confirm")
@login_required
@edit
def confirm():
    value = body()
    ids, entries, context = _payload(value, required=True)
    draft, repeated = services.confirm(current_user, ids, entries, context, value.get("session_token"),
                                       value.get("review_token"), value.get("version"))
    result = {"id": str(draft.id), "draft_ref": draft.draft_ref, "version": draft.version,
              "references": sorted({line.booking_reference for line in draft.lines}),
              "view_url": url_for("auto_allocation.draft_view", draft_id=draft.id),
              "booking_url": url_for("operations.booked_qty")}
    db.session.commit()
    return jsonify(ok=True, draft=result, repeated=repeated,
                   message="This allocation was already booked; no duplicate was created." if repeated else "Canonical bookings and batch allocations created successfully.")


@bp.get("/api/drafts")
@login_required
@view
def draft_list():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    q = str(request.args.get("q") or "").strip()[:80]
    validation = str(request.args.get("validation") or "")
    if validation not in {"", "draft", "valid", "attention", "unavailable", "booked"}:
        raise rules.AllocationError("Choose a valid draft validation filter.")
    scope = str(request.args.get("scope") or ("history" if validation == "booked" else "active"))
    if scope not in {"active", "history"}:
        raise rules.AllocationError("Choose Active Drafts or Booked History.")
    # Labels are deliberately based on the saved validation snapshot. Only
    # opening/recalculating the draft claims a fresh stock check.
    invalid = exists(select(AutoAllocationDraftLine.id).where(
        AutoAllocationDraftLine.draft_id == AutoAllocationDraft.id,
        AutoAllocationDraftLine.validation_state.notin_(("Fully Covered", "Partially Covered"))))
    empty = ~exists(select(AutoAllocationDraftLine.id).where(
        AutoAllocationDraftLine.draft_id == AutoAllocationDraft.id))
    linked = exists(select(AutoAllocationDraftLine.id).where(
        AutoAllocationDraftLine.draft_id == AutoAllocationDraft.id,
        AutoAllocationDraftLine.booking_id.is_not(None)))
    attention = or_(invalid, empty, linked)
    unavailable = exists(select(AutoAllocationDraftLine.id).where(
        AutoAllocationDraftLine.draft_id == AutoAllocationDraft.id,
        AutoAllocationDraftLine.validation_state.in_(("Insufficient Stock", "Below 25% Coverage", "Below Selected Coverage Threshold", "Below Minimum Coverage", "No eligible available stock"))))
    stmt = select(AutoAllocationDraft).where(AutoAllocationDraft.created_by == current_user.id,
                                            AutoAllocationDraft.filter_context['workspace_version'].astext.is_(None),
                                            AutoAllocationDraft.status == ("BOOKED" if scope == "history" else "DRAFT"))
    if q:
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine, OperationsOrder
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
        from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
        needle = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        matching_lines = apply_operations_scope(select(OperationsOrderLine.id)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
            .where(item_cost_visibility_predicate(current_user), or_(
                OperationsOrder.external_po_number.ilike(needle, escape="\\"),
                Item.item_name.ilike(needle, escape="\\"), Item.item_code.ilike(needle, escape="\\"),
                (Item.nupco_code.ilike(needle, escape="\\") | Item.nupco_shared_code.ilike(needle, escape="\\")))), current_user)
        matching_draft_line = exists(select(AutoAllocationDraftLine.id).where(
            AutoAllocationDraftLine.draft_id == AutoAllocationDraft.id,
            AutoAllocationDraftLine.operations_entry_id.in_(matching_lines)))
        stmt = stmt.where(or_(AutoAllocationDraft.draft_ref.ilike(needle, escape="\\"), matching_draft_line))
    from apex_runtime.action_registry import destination
    stmt = destination(stmt, "auto_allocation_draft", AutoAllocationDraft.id, current_user)
    if scope == "active":
        if validation == "valid": stmt = stmt.where(~attention)
        elif validation == "attention": stmt = stmt.where(attention)
        elif validation == "unavailable": stmt = stmt.where(unavailable)
    summary_source = stmt.add_columns(attention.label("needs_attention"), unavailable.label("stock_unavailable")).subquery("aa_filtered_draft_checks")
    summary = db.session.execute(select(func.count().label("total"),
        func.count().filter(summary_source.c.status == "DRAFT").label("drafts"),
        func.count().filter((summary_source.c.status == "DRAFT") & ~summary_source.c.needs_attention).label("valid"),
        func.count().filter((summary_source.c.status == "DRAFT") & summary_source.c.needs_attention).label("attention"),
        func.count().filter((summary_source.c.status == "DRAFT") & summary_source.c.stock_unavailable).label("unavailable"))
        .select_from(summary_source)).mappings().one()
    total = int(summary["total"])
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(_page(request.args.get("page")), pages)
    records = list(db.session.execute(stmt.add_columns(attention.label("needs_attention"), linked.label("has_booking_links"))
        .options(noload(AutoAllocationDraft.lines))
        .order_by(AutoAllocationDraft.updated_at.desc(), AutoAllocationDraft.id.desc())
        .offset((page - 1) * per_page).limit(per_page)))
    ids = [record[0].id for record in records]
    counts = dict(db.session.execute(select(AutoAllocationDraftLine.draft_id, func.count())
        .where(AutoAllocationDraftLine.draft_id.in_(ids)).group_by(AutoAllocationDraftLine.draft_id)).all()) if ids else {}
    rows = []
    for record in records:
        d = record[0]
        rows.append({"id": str(d.id), "draft_ref": d.draft_ref, "status": d.status,
            "creator": current_user.username, "created": format_business_datetime(d.created_at),
            "modified": format_business_datetime(d.updated_at), "line_count": counts.get(d.id, 0), "version": d.version,
            "has_booking_links": bool(record.has_booking_links),
            "validation": "Booked" if d.status == "BOOKED" else "Completion needs review" if record.has_booking_links else "Saved checks need attention" if record.needs_attention else "Saved checks passed",
            "view_url": url_for("auto_allocation.draft_view", draft_id=d.id),
            "continue_url": url_for("auto_allocation.draft_continue", draft_id=d.id)})
    return jsonify(ok=True, rows=rows, scope=scope, metrics={key: int(summary[key]) for key in ("drafts", "valid", "attention", "unavailable")},
        validation_basis="saved_snapshot_recheck_on_open",
        pagination={"page": page, "pages": pages, "total": total, "per_page": per_page})


@bp.post("/api/drafts/reconcile")
@login_required
@edit
def reconcile_drafts():
    value = body()
    cursor = rules.identity(value["after_id"], "Draft cursor") if value.get("after_id") else 0
    result = services.reconcile_linked_drafts(current_user, after_id=cursor)
    db.session.commit()
    return jsonify(ok=True, **result)


@bp.get("/api/drafts/<int:draft_id>")
@login_required
@view
def draft_details(draft_id):
    draft = services.get_draft(current_user, draft_id)
    result = services.draft_context(current_user, draft)
    if draft.status == "DRAFT":
        if result.get("requires_percentage_correction"):
            # Historical, unbooked proposal remains inspectable but is NOT a
            # live stock proposal or authorization to book. User corrects the
            # existing draft filters before any new planning or confirmation.
            snapshot_rows = [{**dict(line.snapshot or {}), "id": str(line.operations_entry_id),
                              "eligible": False, "validation": result.get("legacy_distribution_warning") or rules.PERCENTAGE_ORDER_WARNING,
                              "qty": "0", "coverage": "0.00", "batches": []}
                             for line in draft.lines]
            result["proposal"] = {"rows": snapshot_rows,
                "summary": {"selected": len(snapshot_rows), "full": 0, "partial": 0,
                            "invalid": len(snapshot_rows)}, "review_token": None,
                "provisional": True}
        else:
            result["proposal"] = services.preview(current_user, [line.operations_entry_id for line in draft.lines], result["session_token"],
                                                  previous={str(line.operations_entry_id): line.snapshot for line in draft.lines}, context=result["filters"], entries=result["entries"])
    return jsonify(ok=True, draft=result)


@bp.post("/api/drafts/<int:draft_id>/delete")
@login_required
@edit
def delete_draft(draft_id):
    value = body()
    if value.get("confirmed") is not True:
        raise rules.AllocationError("Confirm deletion of this unbooked draft.")
    services.delete_draft(current_user, draft_id, value.get("version"))
    db.session.commit()
    return jsonify(ok=True, message="Draft deleted. Inventory and bookings were not changed.")


def _text(value):
    # Preserve full identifiers and prevent spreadsheet formula injection.
    value = str(value or "")
    return "'" + value if value[:1] in {"=", "+", "-", "@"} else value


def _export(rows, entries, *, provisional, reference=""):
    from .page_export import worksheet_specs, format_workbook, STATUS, COMMITTED
    status = STATUS if provisional else COMMITTED
    sheets = worksheet_specs(rows, entries=entries, maximum=rules.MAX_SELECTION, provisional=provisional)
    stream = format_workbook(xlsx_multi_sheet_response_bytes(sheets, report_name=status,
        filters={"Status": status, "Draft": reference or "Not saved", "Generated By": current_user.username,
                 "Scope": "Reviewed selected PO lines" if provisional else "Original committed booking snapshot",
                 "Quantity note": "PO line quantity = batch total = location total. Each sheet is a separate view of the same stock."}))
    return send_file(stream, as_attachment=True,
        download_name="Auto_Allocation_" + ("Provisional" if provisional else "Committed") + ".xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.post("/api/export-page")
@login_required
@edit
def export_current_page():
    value = body()
    # Page membership comes only from the signed, authorized displayed-page token.
    # Current reference/date entries annotate matching selected rows only.
    context = planning.context(value.get("filters", {}), value.get("manual_quantities"))
    rows, pagination = services.page_export_rows(current_user, context,
        value.get("session_token"), value.get("page_token"))
    from .page_export import worksheet_specs, format_workbook
    sheets = worksheet_specs(rows, maximum=pagination["per_page"],
        entries=rules.references(value.get("entries") or {}, rules.selected_ids(value.get("ids") or [])))
    stream = xlsx_multi_sheet_response_bytes(sheets,
        report_name="PROVISIONAL — NOT YET BOOKED — Current Page",
        filters={"Status": "PROVISIONAL — NOT YET BOOKED",
                 "Scope": f"Visible result page {pagination['page']} of {pagination['pages']}; independent of selection",
                 "Search": context["q"] or "All authorized matching open lines",
                 "PO Type ID": context["po_type_id"] or "All", "Item Type ID": context["item_type_id"] or "All",
                 "Area": context["area"] or "All",
                 "Schedule": " / ".join(str(context.get(k) or "") for k in ("date_mode", "date_from", "date_to")),
                 "Minimum Coverage (%)": context["minimum_coverage"] or "Not entered",
                 "Distribution (%)": context["distribution_percent"] or "Default earliest-due",
                 "Quantity note": "Summary: one row per PO line. Batch detail: line/available totals repeat; do not sum repeated totals or different items."})
    return send_file(format_workbook(stream), as_attachment=True,
        download_name=f"Allocation_Plan_Page_{pagination['page']}_PROPOSED.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.post("/api/export")
@login_required
@edit
def export_proposal():
    value = body()
    ids, entries, context = _payload(value)
    if not ids:
        raise rules.AllocationError("Select at least one line before exporting.")
    # Export the exact reviewed proposal, or fail visibly if it has changed.
    result = services.preview(current_user, ids, value.get("session_token"), context=context, entries=entries)
    previous = services._token(value.get("review_token"), current_user, "review", 3600)
    services.validate_review_context(previous, context, entries, ids)
    if previous["key"] != services.selection_key(value.get("session_token"), current_user) or previous["digest"] != result["digest"]:
        raise services.ProposalChanged(services.STALE_REVIEW)
    return _export(result["rows"], entries, provisional=True)


@bp.get("/api/drafts/<int:draft_id>/export")
@login_required
@view
def export_committed(draft_id):
    draft = services.get_draft(current_user, draft_id)
    if draft.status != "BOOKED":
        raise rules.AllocationError("Open the draft, recheck its allocation, then download the provisional export.")
    context = services.draft_context(current_user, draft)
    return _export(context["rows"], context["entries"], provisional=False, reference=draft.draft_ref)


def _guarantee_response(document):
    from .guarantee_pdf import render, filename
    response = send_file(BytesIO(render(document, current_app.config)),
        as_attachment=True, download_name=filename(document),
        mimetype="application/pdf", max_age=0, conditional=False, etag=False)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.vary.add("Cookie")
    return response


@bp.post("/api/lines/<int:line_id>/guarantee.pdf")
@login_required
@edit
def guarantee_proposal(line_id):
    from .guarantee_letters import proposal_letter
    # CSRF, workspace, current line permissions and signed review are mandatory.
    return _guarantee_response(proposal_letter(current_user, line_id, body()))


@bp.get("/api/drafts/<int:draft_id>/lines/<int:line_id>/guarantee.pdf")
@login_required
@view
def guarantee_committed(draft_id, line_id):
    from .guarantee_letters import committed_letter
    return _guarantee_response(committed_letter(current_user, draft_id, line_id))


# Excel-driven exact-quantity mode shares this Blueprint and all canonical
# Auto Allocation draft/FEFO/Booking services; Life has no Excel routes.
from .excel_booking import register_excel
register_excel(bp, config)
from .direct_routes import register_direct
register_direct(bp)
from .workspace_routes import register_workspace
register_workspace(bp)
