from __future__ import annotations

from decimal import Decimal
from functools import wraps

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.utils import secure_filename

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_item, item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date, format_business_datetime, to_business_tz
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.columns import (
    CANONICAL_COLUMN_KEYS, DEFAULT_COLUMN_KEYS, EDIT_LINE_COLUMN, OPERATIONS_COLUMNS, TABLE_COLUMNS, TABLE_COLUMN_BY_KEY,
    line_value, serialize_line,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation, OperationsBooking, OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
from SIERRA_HEALTHCARE.app.modules.operations.booking_columns import BOOKING_CHOOSER_COLUMNS, BOOKING_DEFAULT_COLUMN_KEYS, BOOKING_TABLE_COLUMNS
from SIERRA_HEALTHCARE.app.modules.operations.importing import (
    MAX_UPLOAD_BYTES, import_operations_rows, validate_operations_workbook,
)
from SIERRA_HEALTHCARE.app.modules.operations.queries import filter_options, operations_export_statement, operations_line_statement, operations_summary
from SIERRA_HEALTHCARE.app.modules.operations.services import (
    OperationsValidationError, OperationsEditConflict, create_operations_line, create_operations_order_with_lines,
    operations_po_exists, remove_operations_line, save_operations_order_add_or_edit, transfer_operations_sales_assignment, update_operations_line,
)
from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import (
    booking_by_id_statement, booking_export_statement, booking_list_statement, bookable_operations_lines_statement,
    bookable_operations_pos_statement,
)
from SIERRA_HEALTHCARE.app.modules.operations.booking_services import (
    BookingValidationError, allocate_booking_stock, booking_line_payload, cancel_booking, create_booking, create_bookings_bulk,
    deliver_booking_with_transfer_out, update_booking,
)
from SIERRA_HEALTHCARE.app.modules.operations.booking_quantities import canonical_quantities
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.po_types.services import type_options
from SIERRA_HEALTHCARE.app.modules.facility_types.services import facility_options
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import assignment_candidates_statement, _active_profiles_by_ids, _optional_user_id, assignment_options_for_user, require_operations_line_access, sales_transfer_targets_for_user, scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.booking_importing import (
    MAX_BOOKING_UPLOAD_BYTES, BookingImportError, booking_template_bytes, import_booking_rows, validate_booking_workbook,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import (
    active_batches_for_item_statement, active_locations_for_inventory_ids_statement,
    active_locations_for_inventory_statement,
)

from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import assignment_supervisor_id

bp = Blueprint("operations", __name__, url_prefix="/operations", template_folder="templates")
PERMISSION_KEY = "operations_order_tracking"
operations_view_required = permission_required(PERMISSION_KEY, "view")
operations_edit_required = permission_required(PERMISSION_KEY, "edit")


def order_entry_required(view):
    """Sales View permits a pending request, not a direct effective-order write."""
    @wraps(view)
    def guarded(*args, **kwargs):
        permissions = module_permissions(current_user, PERMISSION_KEY)
        scope = scope_for_user(current_user)
        sales_request = scope.restricted and scope.sales_role in {"SALESMAN", "SUPERVISOR"}
        if not (permissions.view if sales_request else permissions.edit):
            abort(403)
        return view(*args, **kwargs)
    return guarded

BOOKING_PERMISSION_KEY = "operations_booked_qty"
booking_view_required = permission_required(BOOKING_PERMISSION_KEY, "view")
booking_edit_required = permission_required(BOOKING_PERMISSION_KEY, "edit")

# The Sales-facing Operations view is intentionally operational-only. Monetary data remains
# stored and available to authorized Staff/Admin users, but is not rendered,
# exported, or returned by the Sales-facing Sales Orders JSON endpoints.
SALES_HIDDEN_OPERATION_KEYS = frozenset({
    "price_wo_vat", "vat_rate", "price_w_vat",
    "adjustment_value", "entry_value", "vat_amount", "adjustment_description",
    "imported_remaining_qty", "opening_reason", "opening_version", "acknowledge_commitments", "line_type",
    "total_price", "total_price_on_hold", "total_price_booked",
    "total_price_delivered", "total_price_remaining",
})
SALES_DEFAULT_OPERATION_KEYS = (
    "po_number", "po_status", "line_status", "line_number", "item_code", "product_description",
    "area", "po_type", "hospital", "delivery_location", "schedule_date", "quantity", "booked", "on_hold", "doe_qty", "remaining", "invoiced_qty", "stock_availability_qty",
    "delivered",
)


def _sales_order_view() -> bool:
    return bool(scope_for_user(current_user).restricted)


def _serialize_operations_line_for_current_user(line, *, include_opening=False) -> dict:
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability
    attach_stock_availability([line])
    quantities = tracking_quantity_snapshots_by_line_ids([line.id])
    data = serialize_line(line, quantity_snapshot=quantities[int(line.id)])
    data["stock_status"] = line_value(line, "stock_availability_qty", quantity_snapshot=quantities[int(line.id)])
    if include_opening:
        data.pop("delivered",None)
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry
        data["requested_qty"] = active_requested_qty_by_entry([line.id]).get(int(line.id), 0)
        from .fulfillment_services import line_history
        history=line_history(current_user,line.id)
        data['doe_details']={'summary':history['line'],'entries':history['doe_entries'],'financial_visible':history['permissions']['view_doe_money']}
        if not _sales_order_view():
            from .quantity_corrections import correction_context,context_version
            context=correction_context([line.id])[int(line.id)]
            state=context['state']
            data.update(adjustment_value=str(line.adjustment_value) if line.adjustment_value is not None else None,
                can_correct_invoiced=bool(current_user.is_admin or state is None),
                quantity_version=context_version(line,context),
                quantity_basis={'adjustment':line.historical_remaining_adjustment},
                preview_url=url_for('operations.quantity_preview',line_id=line.id))
    if _sales_order_view():
        for key in SALES_HIDDEN_OPERATION_KEYS:
            data.pop(key, None)
    return data


def _query_state() -> dict:
    keys = (
        "home_filter", "q", "po_status", "line_status", "item_type", "area", "type", "po_type_id", "hospital", "delivery_location", "schedule_from", "schedule_to", "delivery_from", "delivery_to",
        "supervisor", "med_rep", "update_from", "update_to", "sort", "dir",
    )
    state = {key: request.args.get(key, "").strip() for key in keys}
    for column in TABLE_COLUMNS:
        if column.filterable:
            state[f"cf_{column.key}"] = request.args.get(f"cf_{column.key}", "").strip()
    if _sales_order_view():
        if state.get("sort") in SALES_HIDDEN_OPERATION_KEYS:
            state["sort"] = ""
            state["dir"] = ""
        for key in SALES_HIDDEN_OPERATION_KEYS:
            state[f"cf_{key}"] = ""
    from .date_ranges import normalize_ranges, DateRangeError
    try:return normalize_ranges(state)
    except DateRangeError as exc:abort(400,description=str(exc))


def _error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


def _uploaded_xlsx_bytes():
    upload = request.files.get("file")
    if upload is None or not str(upload.filename or "").strip():
        raise OperationsValidationError("Choose an .xlsx file first.")
    filename = secure_filename(upload.filename or "operations.xlsx")
    if not filename.lower().endswith(".xlsx"):
        raise OperationsValidationError("Only .xlsx Operations workbooks are supported.")
    if request.content_length and request.content_length > MAX_UPLOAD_BYTES + 1024 * 1024:
        raise OperationsValidationError("The workbook is too large. Maximum upload size is 10 MB.")
    file_bytes = upload.read(MAX_UPLOAD_BYTES + 1)
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise OperationsValidationError("The workbook is too large. Maximum upload size is 10 MB.")
    if not file_bytes:
        raise OperationsValidationError("The selected workbook is empty.")
    return filename, file_bytes


def _render_tracking(*, full_view: bool):
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import sales_facets
        return sales_facets(current_user)
    # Defensive idempotent expiry keeps Operations On Hold current even if the
    # external hourly scheduler is delayed. Never uses a browser timer.
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.offer_services import expire_delivery_request_offers
    expired = expire_delivery_request_offers(limit=500)
    if expired:
        db.session.commit()
    state = _query_state()
    if not full_view and request.headers.get("X-APEX-Preview") == "record":
        from SIERRA_HEALTHCARE.app.core.aurora_workspace import sales_workspace, workspace_url
        workspace = sales_workspace(state, current_user, preview_only=True)
        workspace["quantities"] = tracking_quantity_snapshots_by_line_ids(line.id for line in workspace["lines"].items)
        html = render_template("operations/_preview.html", workspace=workspace,
            workspace_url=workspace_url, state=state,
            operations_permissions=module_permissions(current_user, PERMISSION_KEY),
            delivery_request_permissions=module_permissions(current_user, "operations_delivery_request"),
            sales_restricted=_sales_order_view())
        return html, 200, {"Cache-Control":"no-store, private", "Vary":"X-APEX-Preview, Cookie", "X-APEX-Preview":"record"}
    # Both presentations show ten rows. The first five pages cover the latest
    # fifty lines; the authoritative total keeps older matches accessible.
    per_page = 10
    open_line = request.args.get("open_line", type=int)
    if not full_view:
        # The main page queries only its PO queue and selected preview.
        # No hidden duplicate line table, pagination count, or stock lookup.
        line_page = Page(items=[], page=1, per_page=per_page, total=0)
    elif open_line:
        rows = list(db.session.execute(operations_line_statement({}, user=current_user).where(OperationsOrderLine.id == open_line)).scalars().unique().all())
        line_page = Page(items=rows, page=1, per_page=per_page, total=len(rows))
    else:
        # Both list presentations share the authorized, filtered SQL query.
        # Its default is newest first with the canonical line ID as a stable
        # tie-breaker; older matches remain reachable through the same pager.
        page = request.args.get("page", 1, type=int)
        line_page = paginate(
            operations_line_statement(state, user=current_user),
            page=page,
            per_page=per_page,
            max_per_page=per_page,
        )
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability
    if full_view:
        attach_stock_availability(line_page.items)
    summary = None if full_view else operations_summary(state, user=current_user)
    # Only authorized visible IDs are passed to the shared grouped calculation.
    # Keep its immutable values outside the ORM's expirable query_expression state.
    permissions = module_permissions(current_user, PERMISSION_KEY)
    delivery_request_permissions = module_permissions(current_user, "operations_delivery_request")
    sales_restricted = _sales_order_view()
    table_columns = tuple(
        column for column in TABLE_COLUMNS
        if not (sales_restricted and column.key in SALES_HIDDEN_OPERATION_KEYS)
    )
    business_columns = tuple(
        column for column in OPERATIONS_COLUMNS
        if not (sales_restricted and column.key in SALES_HIDDEN_OPERATION_KEYS)
    )
    columns = (*table_columns, EDIT_LINE_COLUMN)
    selectable_columns = (*business_columns, EDIT_LINE_COLUMN)
    if sales_restricted:
        default_base = tuple(key for key in SALES_DEFAULT_OPERATION_KEYS if key in {column.key for column in business_columns})
    else:
        default_base = DEFAULT_COLUMN_KEYS
    default_columns = (*default_base, "edit_line")
    from SIERRA_HEALTHCARE.app.core.aurora_workspace import sales_workspace, workspace_url
    workspace = None if full_view else sales_workspace(state, current_user, summary)
    visible_lines = [*line_page.items, *(workspace["lines"].items if workspace else [])]
    quantity_snapshots = tracking_quantity_snapshots_by_line_ids(line.id for line in visible_lines)
    if workspace:
        workspace["quantities"] = quantity_snapshots
    # Both menus use the same freshly queried, ordered master list. Editing
    # still receives only active types; historical filters retain every type.
    po_type_filter_options = type_options(active_only=False)
    return render_template(
        "operations/order_tracking.html",
        workspace=workspace, workspace_url=workspace_url,
        po_type_options=[row for row in po_type_filter_options if row.is_active],
        po_type_filter_options=po_type_filter_options,
        facility_type_options=facility_options(),
        line_page=line_page,
        quantity_snapshots=quantity_snapshots,
        line_value=line_value,
        summary=summary,
        columns=columns,
        selectable_columns=selectable_columns,
        default_columns=default_columns,
        state=state,
        operations_permissions=permissions,
        delivery_request_permissions=delivery_request_permissions,
        full_view=full_view,
        stock_coverage=__import__("SIERRA_HEALTHCARE.app.modules.inventory.availability",fromlist=["stock_coverage"]).stock_coverage,
        column_filters={column.key: state.get(f"cf_{column.key}", "") for column in TABLE_COLUMNS if column.filterable},
        view_endpoint="operations.full_view" if full_view else "operations.order_tracking",
        sales_assignment_options=assignment_options_for_user(current_user),
        sales_restricted=sales_restricted,
    )


@bp.get("/")
@login_required
@operations_view_required
def order_tracking():
    return _render_tracking(full_view=False)


@bp.get("/full-view")
@login_required
@operations_view_required
def full_view():
    return _render_tracking(full_view=True)


def _entry_existing_line_payload(line: OperationsOrderLine, *, snapshot=None, compact=False) -> dict:
    item = line.item
    payload = {
        "operations_entry_id": str(line.id),
        "line_cancelled": bool(line.is_cancelled),
        "line_type": line.line_type,
        "po_type_id": line.po_type_id,
        "po_type": line.po_type.name if line.po_type else None,
        "facility_name": line.facility_name,
        "facility_type_id": str(line.facility_type_id) if line.facility_type_id else None,
        "facility_type": line.facility_type.name if line.facility_type else None,
        "facility_type_active": bool(line.facility_type.is_active) if line.facility_type else None,
        "delivery_mode": line.delivery_mode,
        "line_number": line.line_number,
        "item_id": str(line.item_id) if line.item_id else None,
        "nupco_code": item.nupco_code if item else "",
        "item_code": item.item_code if item else (line.item_code or ""),
        "product_name": item.item_name if item else (line.product_description or ""),
        "item_type": item.item_type if item else (line.item_type or ""),
        "hospital": line.hospital,
        "delivery_location": line.delivery_location,
        "schedule_date": line.schedule_date.isoformat() if line.schedule_date else "",
        "quantity": str(line.quantity) if line.quantity is not None else "",
        "on_hold": str(snapshot.on_hold_qty) if snapshot else str(line.on_hold or 0),
        "booked": str(snapshot.booked_qty) if snapshot else str(line.booked or 0),
        "delivered": str(line.delivered or 0),
        "invoiced_qty": str(snapshot.invoiced_qty) if snapshot else None,
        "remaining": str(snapshot.remaining_qty) if snapshot else None,
        "po_closed": bool(line.order.is_closed),
        "po_status": line.order.po_status,
        "po_number": line.order.external_po_number,
        "updated_at": line.updated_at.isoformat() if line.updated_at else "",
    }
    if compact:
        payload["details_loaded"] = False
        return payload
    payload["details_loaded"] = True
    payload.update({key: getattr(line, key) for key in ("area", "type", "remarks", "tender", "hospital_internal_po", "moh_code", "hospital_code")})
    if not _sales_order_view():
        payload.update({
            "line_type": line.line_type,
            "imported_remaining_qty": getattr(line,'manual_opening_remaining',None),
            "opening_version": getattr(line,'manual_opening_version',None),
            "adjustment_value": str(line.adjustment_value) if line.adjustment_value is not None else "",
            "adjustment_description": line.adjustment_description or "",
            "price_wo_vat": str(line.price_wo_vat) if line.price_wo_vat is not None else "",
            "vat_rate": int(line.vat_rate) if line.vat_rate is not None else None,
            "price_w_vat": str(line.price_w_vat) if line.price_w_vat is not None else "",
        })
    return payload


def _consistent_line_value(lines, field):
    values = {getattr(line, field) for line in lines}
    return next(iter(values)) if len(values) == 1 else None


@bp.get("/sales-assignment-options")
@login_required
@operations_edit_required
def sales_assignment_options():
    """Committed ten-result canonical picker; no account directory preloading."""
    try:
        field = str(request.args.get("field", "medrep"))
        page = int(request.args.get("page", "1"))
        if page < 1 or page > 100000:
            raise ValueError("Invalid Sales selection page.")
        supervisor_id = _optional_user_id(request.args.get("supervisor_user_id"), "Supervisor")
        stmt = assignment_candidates_statement(current_user, field=field,
            search=request.args.get("q", ""), supervisor_id=supervisor_id)
        total=int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
        pages=max(1,(total+9)//10)
        if page>pages:page=1
        fetched = list(db.session.execute(stmt.offset((page - 1) * 10).limit(10)).scalars())
        rows = fetched[:10]
        parents = _active_profiles_by_ids({assignment_supervisor_id(p) for p in rows})
        results = []
        for profile in rows:
            sid = assignment_supervisor_id(profile)
            parent = parents.get(sid)
            results.append({
                "user_id": str(profile.user_id), "display_name": profile.display_name,
                "role_label": "Supervisor" if profile.sales_role == "SUPERVISOR" else "MedRep",
                "assignment_supervisor_user_id": str(sid) if sid is not None else None,
                "assignment_supervisor_name": parent.display_name if parent is not None else "",
            })
        response = jsonify({"ok": True, "results": results, "page": page, "pages": pages, "total": total, "per_page": 10, "has_more": page < pages})
        response.headers["Cache-Control"] = "no-store"
        return response
    except (ValueError, TypeError) as exc:
        return _error(str(exc) or "Invalid Sales selection.", 400)


@bp.get("/add-entry")
@login_required
@order_entry_required
def order_tracking_add_entry():
    selected_po = None
    po_id = request.args.get('po_id', type=int)
    if po_id:
        selected_line = db.session.scalar(operations_line_statement({}, user=current_user)
            .where(OperationsOrderLine.operations_order_id == po_id).limit(1))
        if selected_line is None:
            abort(404)
        selected_po = selected_line.order
    return render_template(
        "operations/order_tracking_add.html",
        po_type_options=type_options(),
        facility_type_options=facility_options(),
        sales_assignment_options=assignment_options_for_user(current_user),
        sales_restricted=_sales_order_view(),
        can_edit_existing=module_permissions(current_user, PERMISSION_KEY).edit or _sales_order_view(),
        selected_po=selected_po,
    )


@bp.get("/add-entry/check-po")
@login_required
@order_entry_required
def order_tracking_check_po():
    try:
        po_number = str(request.args.get("po_number", "") or "").strip()
        if not po_number:
            raise OperationsValidationError("PO Number is required.")
        order = db.session.execute(
            select(OperationsOrder).where(OperationsOrder.external_po_number == po_number).limit(1)
        ).scalar_one_or_none()
        if order is None:
            return jsonify({
                "ok": True, "exists": False, "mode": "new", "po_number": po_number,
                "message": "New PO Number accepted.", "lines": [],
            })

        scoped_stmt = (
            operations_line_statement({}, user=current_user)
            .where(OperationsOrderLine.operations_order_id == int(order.id))
            .order_by(None)
            .order_by(*po_line_ordering())
        )
        lines = list(db.session.execute(scoped_stmt).scalars().unique().all())
        if _sales_order_view() and not lines:
            return _error("PO not found or not available to your account.", 404)
        # Staff/Admin may legitimately reopen a PO whose active lines are currently empty.
        all_active = lines if _sales_order_view() else list(db.session.execute(
            select(OperationsOrderLine)
            .where(OperationsOrderLine.operations_order_id == int(order.id), OperationsOrderLine.is_active.is_(True))
            .options(joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.po_type), joinedload(OperationsOrderLine.facility_type))
            .order_by(*po_line_ordering())
        ).scalars().unique().all())
        # Batched lookup, never one historical-balance query per displayed line.
        compact = request.args.get("compact") == "1"
        if not _sales_order_view() and not compact:
            from SIERRA_HEALTHCARE.app.modules.historical_openings.services import opening_states
            states = opening_states([line.id for line in all_active])
            for line in all_active:
                state = states.get(int(line.id))
                line.manual_opening_remaining = state.opening.imported_remaining_qty if state else None
                line.manual_opening_version = state.opening.version if state else None
        quantities = tracking_quantity_snapshots_by_line_ids(line.id for line in all_active)
        common_fields = ("area", "type", "po_type_id", "facility_name", "facility_type_id", "delivery_mode", "hospital", "delivery_location", "moh_code", "hospital_code", "hospital_internal_po", "tender", "remarks", "supervisor_user_id", "salesman_user_id")
        common = {field: _consistent_line_value(all_active, field) if all_active else None for field in common_fields}
        for key in ("po_type_id", "facility_type_id", "supervisor_user_id", "salesman_user_id"):
            common[key] = str(common[key]) if common[key] is not None else None
        common["facility_type"] = all_active[0].facility_type.name if all_active and common.get("facility_type_id") and all_active[0].facility_type else None
        common["po_date"] = order.po_date.isoformat() if order.po_date else None
        if not _sales_order_view():
            common["currency"] = order.currency
        common["supervisor"] = _consistent_line_value(all_active, "supervisor") if all_active else None
        common["med_rep"] = _consistent_line_value(all_active, "med_rep") if all_active else None
        return jsonify({
            "ok": True,
            "exists": True,
            "mode": "existing",
            "po_number": po_number,
            "operations_order_id": str(order.id),
            "message": "Existing PO Loaded",
            "po_closed": order.is_closed, "closed_version": str(order.closed_version),
            "order_updated_at": order.updated_at.isoformat() if order.updated_at else "",
            "common": common,
            "lines": [_entry_existing_line_payload(line, snapshot=quantities.get(int(line.id)), compact=compact) for line in all_active],
        })
    except OperationsValidationError as exc:
        return _error(str(exc), 400)


@bp.get("/add-entry/lines/<int:line_id>")
@login_required
@order_entry_required
def editor_line_details(line_id: int):
    line = db.session.scalar(operations_line_statement({}, user=current_user)
        .where(OperationsOrderLine.id == line_id).order_by(None).limit(1))
    if line is None or not line.is_active:
        return _error("PO Line not found or not available to your account.", 404)
    require_operations_line_access(current_user, line)
    if not _sales_order_view():
        from SIERRA_HEALTHCARE.app.modules.historical_openings.services import opening_states
        state = opening_states([line.id]).get(int(line.id))
        line.manual_opening_remaining = state.opening.imported_remaining_qty if state else None
        line.manual_opening_version = state.opening.version if state else None
    snapshot = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id))
    response = jsonify(ok=True, line=_entry_existing_line_payload(line, snapshot=snapshot))
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.post("/add-entry")
@login_required
@order_entry_required
def create_order_tracking_entry():
    payload = request.get_json(silent=True) or {}
    try:
        po_number = str(payload.get("po_number") or "").strip()
        if _sales_order_view() and "po_type_change" in payload:
            return _error("PO Type changes require authorized Staff access.", 403)
        if _sales_order_view() and ("currency_change" in payload or "currency" in payload):
            return _error("PO Currency changes require authorized Staff access.", 403)
        if _sales_order_view() and (payload.get('existing_lines') or 'po_closed' in payload):
            from .line_change_services import submit_change
            if payload.get('new_lines') or payload.get('lines'):
                raise OperationsValidationError('Save existing PO proposals separately from new lines.')
            if not isinstance(payload.get('existing_lines', []), list):
                raise OperationsValidationError('Invalid existing PO lines.')
            edits = [dict(row) for row in payload.get('existing_lines', [])]
            order = db.session.scalar(select(OperationsOrder).where(OperationsOrder.external_po_number == po_number))
            if order is None:
                return _error('PO not found or not available to your account.', 404)
            if 'po_closed' in payload and payload['po_closed'] != order.is_closed:
                anchor = db.session.scalar(operations_line_statement({}, user=current_user)
                    .where(OperationsOrderLine.operations_order_id == order.id).order_by(None).order_by(OperationsOrderLine.id).limit(1))
                if anchor is None:
                    return _error('PO not found or not available to your account.', 404)
                target = next((row for row in edits if str(row.get('operations_entry_id')) == str(anchor.id)), None)
                if target is None:
                    target = {'operations_entry_id': str(anchor.id), 'updated_at': payload.get('anchor_updated_at'),
                              'changes': {}, 'reason': payload.get('closure_reason')}
                    edits.append(target)
                target['changes'] = {**target.get('changes', {}), 'po_closed': payload['po_closed']}
            proposed = []
            for index, row in enumerate(edits):
                line_id = int(row.get('operations_entry_id', 0))
                if db.session.scalar(select(OperationsOrderLine.operations_order_id).where(OperationsOrderLine.id == line_id)) != order.id:
                    raise OperationsValidationError('A proposed line does not belong to the selected PO.')
                proposed.append(submit_change(current_user, line_id, {**row.get('changes', {}),
                    'updated_at': row.get('updated_at'), 'reason': row.get('reason'),
                    'closed_version': payload.get('closed_version'),
                    'submission_token': str(payload.get('submission_token') or '') + '-' + str(index)}))
            if not proposed:
                raise OperationsValidationError('No changed Sales fields were submitted.')
            db.session.commit()
            return jsonify(ok=True, mode='pending_approval', proposal_ids=[str(p.id) for p in proposed],
                redirect_url=url_for('operations.order_tracking', po_id=order.id),
                message='PO changes submitted for Staff approval. Open the affected item line to review their pending status.'), 201
        if _sales_order_view() and (payload.get('new_lines') or payload.get('lines')):
            from SIERRA_HEALTHCARE.app.modules.operations.approval_services import submit_sales_order
            pending = submit_sales_order(payload, current_user)
            db.session.commit()
            return jsonify(ok=True, mode='pending_approval', request_id=str(pending.id),
                redirect_url=url_for('operations.approval_details', request_id=pending.id),
                message=f'{pending.request_ref} submitted for Admin approval. Sales Orders and stock remain unchanged.'), 201
        if not module_permissions(current_user, PERMISSION_KEY).edit:
            return _error("Your account may request new PO lines, but cannot edit effective Sales Orders.", 403)
        existing_order = db.session.execute(
            select(OperationsOrder).where(OperationsOrder.external_po_number == po_number).limit(1)
        ).scalar_one_or_none() if po_number else None
        if existing_order is not None and _sales_order_view():
            visible = db.session.execute(
                operations_line_statement({}, user=current_user)
                .where(OperationsOrderLine.operations_order_id == int(existing_order.id))
                .order_by(None)
                .limit(1)
            ).scalar_one_or_none()
            if visible is None:
                return _error("PO not found or not available to your account.", 404)
        if _sales_order_view():
            # Sales must never submit/overwrite monetary fields through this workflow.
            for row in list(payload.get("existing_lines") or []):
                if isinstance(row, dict) and isinstance(row.get("changes"), dict):
                    row["changes"] = {k: v for k, v in row["changes"].items() if k not in SALES_HIDDEN_OPERATION_KEYS}
            for row in list(payload.get("new_lines") or []):
                if isinstance(row, dict):
                    for key in SALES_HIDDEN_OPERATION_KEYS:
                        row.pop(key, None)
        result = save_operations_order_add_or_edit(
            payload, actor_id=current_user.id, actor_user=current_user
        )
        db.session.flush()
        created = result["created"]
        updated = result["updated"]
        mode = result["mode"]
        status = 201 if mode == "created" else 200
        message = (
            f"PO {po_number} created with {len(created)} line(s)."
            if mode == "created" else
            f"PO {po_number} updated successfully: {len(updated)} line(s) edited, {len(created)} line(s) added."
        )
        if result.get("closed_changed"):
            message = f"PO {po_number} {'closed' if result['order'].is_closed else 'reopened'} successfully."
        if result.get("currency_changed"):
            message += " PO Currency updated; issued invoice snapshots are preserved."
        editor_lines = []
        if payload.get("editor_response") is True:
            ids = [line.id for line in (*updated, *created)]
            if not ids:
                ids = [int(row["operations_entry_id"]) for row in payload.get("existing_lines", [])]
            if ids:
                refreshed_lines = list(db.session.scalars(operations_line_statement({}, user=current_user)
                    .where(OperationsOrderLine.id.in_(ids)).order_by(None).order_by(*po_line_ordering())).unique())
                snapshots = tracking_quantity_snapshots_by_line_ids(ids)
                from SIERRA_HEALTHCARE.app.modules.historical_openings.services import opening_states
                openings = opening_states(ids)
                for line in refreshed_lines:
                    state = openings.get(int(line.id))
                    line.manual_opening_remaining = state.opening.imported_remaining_qty if state else None
                    line.manual_opening_version = state.opening.version if state else None
                    editor_lines.append(_entry_existing_line_payload(line, snapshot=snapshots.get(int(line.id))))
        if mode == "unchanged":
            message = "No changes to save. The current PO Line values are unchanged."
        response_payload = {
            "editor_lines": editor_lines,
            "po_closed": bool(result["order"].is_closed),
            "closed_version": str(result["order"].closed_version),
            "order_updated_at": result["order"].updated_at.isoformat() if result["order"].updated_at else "",
            "currency": result["order"].currency if not _sales_order_view() else None,
            "ok": True, "message": message, "mode": mode,
            "created_line_ids": [int(line.id) for line in created],
            "updated_line_ids": [int(line.id) for line in updated],
            "line_numbers": [line.line_number for line in (*updated, *created)],
        }
        db.session.commit()
        return jsonify(response_payload), status
    except OperationsEditConflict as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), field="updated_at", code="edit_conflict"), 409
    except PermissionError as exc:
        db.session.rollback()
        return _error(str(exc), 403)
    except ValueError as exc:
        db.session.rollback()
        from .editor_validation import error_field
        return jsonify(ok=False, error=str(exc), field=error_field(exc)), 400
    except IntegrityError:
        db.session.rollback()
        return _error("Sales Orders changed while you were saving. Refresh the PO and try again.", 409)
    except Exception:
        db.session.rollback()
        raise


@bp.get("/filter-options")
@login_required
@operations_view_required
def filter_options_route():
    from SIERRA_HEALTHCARE.app.core.facets import sales_facets
    return sales_facets(current_user)


@bp.get("/lookup/items")
@login_required
@order_entry_required
def lookup_items():
    q = request.args.get("q", "").strip()
    mode = request.args.get("mode", "name").strip().lower()
    if not q:
        return jsonify({"ok": True, "results": []})
    pattern = f"%{q}%"
    exact = q.casefold()
    if mode == "nupco":
        predicate = Item.nupco_code.ilike(pattern)
        ordering = (case((func.lower(Item.nupco_code) == exact, 0), else_=1), Item.nupco_code.asc(), Item.id.asc())
    else:
        predicate = or_(Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern))
        ordering = (case((func.lower(Item.item_name) == exact, 0), else_=1), Item.item_name.asc(), Item.id.asc())
    rows = db.session.execute(
        select(Item).where(Item.is_active.is_(True), predicate, item_cost_visibility_predicate(current_user)).order_by(*ordering).limit(20)
    ).scalars().all()
    return jsonify({"ok": True, "results": [{
        "id": str(item.id), "nupco_code": item.nupco_code, "item_code": item.item_code,
        "item_name": item.item_name, "item_type": item.item_type,
    } for item in rows]})


@bp.get("/lines/<int:line_id>")
@login_required
@operations_view_required
def line_details(line_id: int):
    line = db.session.execute(
        operations_line_statement({}, user=current_user).where(OperationsOrderLine.id == int(line_id)).order_by(None).limit(1)
    ).scalar_one_or_none()
    if line is None:
        return _error("Operations record not found.", 404)
    from .line_change_services import can_propose, can_review, change_history, FIELDS
    sales_scope = scope_for_user(current_user)
    proposal_allowed = can_propose(current_user) and line.line_type == 'NORMAL'
    can_edit = module_permissions(current_user, PERMISSION_KEY).edit and not sales_scope.restricted
    delivery_url = None
    if line.item_id and line.is_active and not line.is_cancelled and line.order.po_status == 'Active' and (module_permissions(current_user, 'operations_delivery_request').edit or can_edit):
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import celiac_line_predicate
        is_celiac = db.session.scalar(select(OperationsOrderLine.id).where(OperationsOrderLine.operations_order_id == line.operations_order_id, OperationsOrderLine.is_active.is_(True), celiac_line_predicate()).limit(1)) is not None
        delivery_url = url_for('delivery_requests.celiac_request_page', area_id=line.area_id, po_number=line.order.external_po_number) if is_celiac else url_for(
            'delivery_requests.po_request_page', po_number=line.order.external_po_number, line_id=line.id)

    # Transfer Line is a Sales Team workflow action, not stored-data Edit mode.
    # Any active Salesman/Supervisor who already passed the canonical row-scope
    # query for this Line may see it; no extra transfer/Edit permission gates it.
    can_transfer = bool(
        sales_scope.restricted
        and sales_scope.sales_role in {"SALESMAN", "SUPERVISOR"}
        and line.is_active
    )
    return jsonify({
        "ok": True,
        "line": _serialize_operations_line_for_current_user(line, include_opening=True),
        "can_edit": can_edit,
        "can_transfer": can_transfer,
        "can_propose": proposal_allowed,
        "proposal_fields": list(FIELDS) if proposal_allowed else [],
        "proposal_url": url_for('operations.propose_line_change', line_id=line.id) if proposal_allowed else None,
        "proposals": [{**row, 'review_url': url_for('operations.review_line_change', line_id=line.id, proposal_id=int(row['id']))}
                      for row in change_history(current_user, line.id)],
        "delivery_url": delivery_url,
    })


@bp.get("/lines/<int:line_id>/transfer-targets")
@login_required
@operations_view_required
def transfer_sales_targets(line_id: int):
    sales_scope = scope_for_user(current_user)
    if not sales_scope.restricted or sales_scope.sales_role not in {"SALESMAN", "SUPERVISOR"}:
        return _error("Transfer Line is available only to authorized Sales Team users.", 403)
    line = db.session.execute(
        operations_line_statement({}, user=current_user).where(OperationsOrderLine.id == int(line_id)).order_by(None).limit(1)
    ).scalar_one_or_none()
    if line is None or not line.is_active:
        return _error("Operations record not found.", 404)
    require_operations_line_access(current_user, line)
    query = str(request.args.get("q", "") or "").strip()
    if not query:
        return jsonify({"ok": True, "results": []})
    rows = sales_transfer_targets_for_user(current_user, line, search=query, limit=10)
    return jsonify({
        "ok": True,
        "results": [
            {
                "user_id": int(profile.user_id),
                "display_name": profile.display_name,
                "username": profile.user.username if profile.user else "",
                "supervisor_user_id": assignment_supervisor_id(profile),
                "role_label": "Supervisor" if profile.sales_role == "SUPERVISOR" else "MedRep",
            }
            for profile in rows
        ],
    })


@bp.post("/lines")
@login_required
@operations_edit_required
def create_line():
    if _sales_order_view():
        return _error("New Sales Order lines must be submitted through Add / Edit Entry for Admin approval.", 403)
    payload = request.get_json(silent=True) or request.form.to_dict()
    # The legacy single-line endpoint must not bypass the same Staff-only
    # opening/adjustment controls used by bulk entry and the import workspace.
    if _sales_order_view() and any(key in payload for key in {
        "line_type", "adjustment_value", "entry_value", "vat_amount",
        "adjustment_description", "imported_remaining_qty", "opening_reason",
        "opening_version", "acknowledge_commitments",
    }):
        return _error("Historical openings and financial adjustments require authorized Staff access.", 403)
    try:
        line = create_operations_line(payload, actor_id=current_user.id)
        db.session.commit()
        return jsonify({"ok": True, "message": "Operations entry created.", "line": _serialize_operations_line_for_current_user(line)}), 201
    except OperationsValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except IntegrityError:
        db.session.rollback()
        return _error("This PO Number + Line Number already exists.", 409)


@bp.post("/lines/<int:line_id>")
@login_required
@operations_edit_required
def update_line(line_id: int):
    payload = request.get_json(silent=True) or request.form.to_dict()
    if _sales_order_view():
        return _error("Submit Sales edits for Staff approval using the existing PO popup.", 403)
    if {'quantity','invoiced_qty'} & set(payload) and not payload.get('quantity_version'):
        return _error('Reload the PO line to review current quantities before saving.',409)
    from .closure import lock_order_for_line
    lock_order_for_line(line_id)
    # Lock only the target line here. Reusing the list statement would also carry
    # joined eager-loading into SELECT ... FOR UPDATE, which PostgreSQL can reject
    # when the eager join is nullable. The service separately locks the parent order.
    line = db.session.execute(
        select(OperationsOrderLine).where(OperationsOrderLine.id == int(line_id))
        .execution_options(populate_existing=True).with_for_update()
    ).scalar_one_or_none()
    if line is None:
        return _error("Operations record not found.", 404)
    require_operations_line_access(current_user, line)
    try:
        changes = update_operations_line(
            line,
            payload,
            actor_id=current_user.id,
            reason=str(payload.get("reason", "") or ""),
        )
        db.session.commit()
        # Reload through the tracking statement so ACTIVE Invoice / Booking / Hold
        # totals and the final derived Remaining are accurate after an edit.
        refreshed = db.session.execute(
            operations_line_statement({}, user=current_user)
            .where(OperationsOrderLine.id == int(line_id))
            .order_by(None)
            .limit(1)
        ).scalar_one()
        return jsonify({"ok": True, "message": "Operations entry updated.", "line": _serialize_operations_line_for_current_user(refreshed, include_opening=True), "changes": changes})
    except OperationsValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except IntegrityError:
        db.session.rollback()
        return _error("This PO Number + Line Number already exists.", 409)


@bp.post('/lines/<int:line_id>/quantity-preview')
@login_required
@operations_edit_required
def quantity_preview(line_id):
    from .quantity_corrections import require_actor,correction_context,plan_correction,context_version
    payload=request.get_json(silent=True) or {}
    try:
        require_actor(current_user)
        line=db.session.scalar(select(OperationsOrderLine).where(OperationsOrderLine.id==line_id))
        if line is None:return _error('Operations record not found.',404)
        require_operations_line_access(current_user,line)
        context=correction_context([line_id])[line_id]
        if payload.get('quantity_version')!=context_version(line,context):
            return _error('Quantities or commitments changed. Reload and review this PO line.',409)
        plan=plan_correction(line,payload,actor=current_user,context=context)
        price=line.price_w_vat
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability,stock_coverage
        attach_stock_availability([line])
        return jsonify(ok=True,quantities=plan.as_dict(),stock_status=stock_coverage(line.stock_availability_qty,plan.remaining).label,
            total_po_price=str(line._total(price,plan.ordered)),total_remaining_price=str(line._total(price,plan.remaining)))
    except (ValueError,PermissionError) as exc:
        return _error(str(exc),403 if isinstance(exc,PermissionError) else 400)


@bp.post("/lines/<int:line_id>/transfer-sales")
@login_required
@operations_view_required
def transfer_sales_assignment(line_id: int):
    sales_scope = scope_for_user(current_user)
    if not sales_scope.restricted or sales_scope.sales_role not in {"SALESMAN", "SUPERVISOR"}:
        return _error("Request Transfer is available only to authorized Sales Team users.", 403)
    payload = request.get_json(silent=True) or request.form.to_dict()
    line = db.session.execute(
        select(OperationsOrderLine).where(OperationsOrderLine.id == int(line_id)).with_for_update()
    ).scalar_one_or_none()
    if line is None or not line.is_active:
        return _error("Operations record not found.", 404)
    require_operations_line_access(current_user, line)
    try:
        transfer = transfer_operations_sales_assignment(
            line,
            target_salesman_user_id=payload.get("target_salesman_user_id"),
            actor_user=current_user,
            reason=payload.get("reason"),
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "message": f"Sales assignment transferred to {line.med_rep or 'the selected Salesman'} successfully.",
            "transfer_id": int(transfer.id),
            "line": _serialize_operations_line_for_current_user(line),
        })
    except OperationsValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except Exception:
        db.session.rollback()
        raise


@bp.post("/lines/<int:line_id>/remove")
@login_required
@operations_edit_required
def remove_line(line_id: int):
    payload = request.get_json(silent=True) or request.form.to_dict()
    line = db.session.execute(
        select(OperationsOrderLine).where(OperationsOrderLine.id == int(line_id)).with_for_update()
    ).scalar_one_or_none()
    if line is None or not line.is_active:
        return _error("Operations record not found.", 404)
    require_operations_line_access(current_user, line)
    if str(payload.get("confirm", "")).strip().lower() not in {"1", "true", "yes", "on"}:
        return _error("Confirm Remove Line before continuing.", 400)
    if not verify_current_password(current_user, payload.get("password")):
        return _error("Incorrect password.", 403)
    try:
        remove_operations_line(line, actor_id=current_user.id, reason=str(payload.get("reason", "") or ""))
        db.session.commit()
        return jsonify({"ok": True, "message": "Operations line removed from active Sales Orders.", "id": int(line.id)})
    except OperationsValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except Exception:
        db.session.rollback()
        raise


@bp.get("/export.xlsx")
@login_required
@operations_view_required
def export_excel():
    state = _query_state()
    if request.args.get("scope") == "full":
        state = {key: "" for key in state}
    from SIERRA_HEALTHCARE.app.modules.operations.sales_po_export import HEADERS, iter_sales_po_rows, sales_po_workbook
    from SIERRA_HEALTHCARE.app.modules.operations.sales_po_template_contract import EXPORT_FORMAT
    from SIERRA_HEALTHCARE.app.core.excel import ExcelExportError
    rows = db.session.execute(
        operations_export_statement(state, user=current_user).execution_options(stream_results=True, max_row_buffer=1000)
    ).scalars().yield_per(1000)
    try:
        output = sales_po_workbook(iter_sales_po_rows(rows, financial_visible=not _sales_order_view()))
    except ExcelExportError as exc:
        db.session.rollback()
        return _error(str(exc), 422)
    add_audit_event(
        module="operations",
        action="operations_exported",
        summary="Operations Sales Orders Excel report was exported.",
        entity_type="operations_export",
        metadata={"mode": request.args.get("mode", "visible"), "columns": list(HEADERS), "filters": state,
                  "format": EXPORT_FORMAT, "financial_values_visible": not _sales_order_view()},
        actor_id=current_user.id,
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Sales_Orders"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.get("/template.xlsx")
@login_required
@operations_edit_required
def download_template():
    from SIERRA_HEALTHCARE.app.modules.operations.sales_po_template_contract import (
        TEMPLATE_FILENAME, TEMPLATE_VERSION, template_bytes,
    )
    # Generate and validate the actual response bytes; no deployed XLSX is required.
    try:
        output = template_bytes()
    except Exception:
        current_app.logger.exception("Sales PO template generation/integrity failed: version=%s file=%s", TEMPLATE_VERSION, TEMPLATE_FILENAME)
        return _error("The Sales PO template could not be generated. Please retry; the error has been recorded for your administrator.", 503)
    response = send_file(
        output,
        as_attachment=True,
        download_name=TEMPLATE_FILENAME,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        max_age=0,
        conditional=False,
        etag=False,
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers["X-APEX-Template-Version"] = TEMPLATE_VERSION
    return response


@bp.post("/upload/validate")
@login_required
@operations_edit_required
def validate_upload():
    if scope_for_user(current_user).restricted:
        return _error("Sales accounts cannot use bulk Sales Orders upload. Use the scoped Add/Edit workflow.", 403)
    # Old browser tabs must reload rather than silently entering an incompatible
    # synchronous validation/commit protocol. No workbook is parsed on this route.
    return jsonify(ok=False, error="Sales Orders upload now uses request-driven validation. Reopen Upload Excel to select a fresh workbook; Remaining Quantity is supported as a historical opening input.",
                   redirect=url_for('historical_openings.workspace')), 409


@bp.post("/upload/import")
@login_required
@operations_edit_required
def import_upload():
    return _error("Sales Orders imports now require a saved, paginated preview. Reopen Upload Excel, validate, then confirm that batch.", 409)

# ---------------------------------------------------------------------------
# Operations → Booked Qty
# ---------------------------------------------------------------------------

def _booking_query_state() -> dict:
    keys = (
        "queue_order", "home", "q", "status", "filter_po_number", "filter_line_number", "filter_item", "filter_area", "filter_type",
        "created_from", "created_to", "delivery_from", "delivery_to", "schedule_from", "schedule_to", "no_delivery_date",
        "cf_asn_ref", "cf_operations_id", "cf_po_number", "cf_line_number", "cf_nupco_code", "cf_item_code",
        "cf_product_name", "cf_item", "cf_area", "cf_type", "cf_booked_qty", "cf_batch", "cf_delivery_date", "cf_remarks",
        "cf_created_date", "cf_allocation_status", "cf_transfer_ref", "cf_status",
    )
    state = {key: request.args.get(key, "").strip() for key in keys}
    state["status"] = state["status"].upper()
    state["cf_status"] = state["cf_status"].upper()
    # Delivery Schedule only: migrate old bookmarked/persisted filter sentinels.
    for key in ("status", "cf_status"):
        if state[key] in {"ACTION_REQUIRED", "PENDING"}:
            state[key] = "AWAITING_DELIVERY"
    state["cf_allocation_status"] = state["cf_allocation_status"].upper()
    from .date_ranges import normalize_ranges, DateRangeError
    try:return normalize_ranges(state,booking=True)
    except DateRangeError as exc:abort(400,description=str(exc))


def _allocation_payload(allocation: OperationsBatchAllocation | None) -> dict | None:
    if allocation is None:
        return None
    lines = []
    for row in allocation.lines:
        receipt = row.inventory_receipt
        location = row.location
        lines.append({
            "item_name": allocation.item.item_name if allocation.item else "",
            "id": int(row.id),
            "inventory_receipt_id": int(row.inventory_receipt_id),
            "inventory_allocation_id": int(row.inventory_allocation_id),
            "location_id": int(row.location_id),
            "inventory_ref": receipt.display_reference if receipt else "",
            "batch": receipt.batch if receipt else "",
            "mfg_date": format_business_date(receipt.mfg_date) if receipt else "",
            "exp_date": format_business_date(receipt.exp_date) if receipt else "",
            "main_location": location.main_location if location else "",
            "rack": location.rack if location else "",
            "allocated_qty": int(row.allocated_qty),
        })
    return {
        "id": int(allocation.id),
        "allocation_ref": allocation.allocation_ref,
        "item_id": int(allocation.item_id),
        "item_code": allocation.item.item_code if allocation.item else "",
        "item_name": allocation.item.item_name if allocation.item else "",
        "allocated_qty": int(allocation.allocated_qty),
        "status": allocation.status,
        "status_label": {"ACTIVE": "Batch Allocated", "RELEASED": "Released", "CONSUMED": "Consumed"}.get(allocation.status, allocation.status.title()),
        "created_by": allocation.creator.username if allocation.creator else "System",
        "created_date": format_business_datetime(allocation.created_at),
        "released_by": allocation.releaser.username if allocation.releaser else "",
        "released_date": format_business_datetime(allocation.released_at) if allocation.released_at else "",
        "release_reason": allocation.release_reason or "",
        "transfer_ref": allocation.consumed_transfer_out.transfer_ref if allocation.consumed_transfer_out else "",
        "lines": lines,
    }


def _booking_batch_summary(booking: OperationsBooking) -> dict:
    """Return display/export Batch detail from canonical allocation lineage.

    Location splits for the same InventoryReceipt are combined. Multi-item
    fulfillment prefixes the actual Item so repeated Batch text is unambiguous.
    """
    allocations = list(booking.active_batch_allocations) or list(booking.physical_fulfillment_groups)
    grouped = {}
    distinct_item_ids = {int(row.item_id) for row in allocations if row.item_id}
    for allocation in allocations:
        for line in allocation.lines:
            receipt = line.inventory_receipt
            if receipt is None:
                continue
            key = (int(allocation.item_id), int(receipt.id))
            entry = grouped.setdefault(key, {
                "item_id": int(allocation.item_id),
                "item_name": allocation.item.item_name if allocation.item else "",
                "inventory_receipt_id": int(receipt.id),
                "batch": receipt.batch or "",
                "qty": 0,
            })
            entry["qty"] += int(line.allocated_qty or 0)
    rows = list(grouped.values())
    rows.sort(key=lambda row: (row["item_name"], row["batch"], row["inventory_receipt_id"]))
    multi_item = len(distinct_item_ids) > 1
    for row in rows:
        prefix = f'{row["item_name"]} / ' if multi_item and row["item_name"] else ""
        row["display"] = f'{prefix}{row["batch"] or "—"} — {row["qty"]:,} pcs'
    return {
        "rows": rows,
        "display": "; ".join(row["display"] for row in rows) if rows else "—",
    }


def _booking_payload(booking: OperationsBooking, *, include_line_tracking: bool = True) -> dict:
    from .booking_services import inventory_removal_reallocation_groups
    line = booking.operations_entry
    item = booking.item or line.item
    from .stock_lifecycle import lifecycle as stock_lifecycle
    owned_lines = stock_lifecycle.booking_lines([booking])
    transfer = booking.transfer_out or (booking.fulfillment_owner_booking.transfer_out if booking.fulfillment_owner_booking_id and booking.fulfillment_owner_booking else None)
    transfer = transfer or (owned_lines[0].transfer_out if owned_lines else None)
    collective = booking.replacement_group is not None and booking.replacement_group.mapping_mode == "COLLECTIVE"
    quantities = canonical_quantities(line)
    tracking = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id)) if include_line_tracking else None
    active_allocations = list(booking.active_batch_allocations)
    active_allocation = active_allocations[0] if active_allocations else None
    latest_allocation = booking.latest_batch_allocation
    allocation = active_allocation or latest_allocation
    allocation_data = _allocation_payload(allocation)
    allocation_groups = [_allocation_payload(row) for row in (active_allocations or ([latest_allocation] if latest_allocation else []))]
    replacement_item = booking.replacement_item
    group_items = [row.item for row in (active_allocations or booking.physical_fulfillment_groups) if row.item is not None]
    actual_item = group_items[0] if len(group_items) == 1 else (replacement_item if booking.fulfillment_mode == "REPLACEMENT" else item)
    actual_items_summary = ", ".join(
        f"{row.item.item_name} ({int(row.allocated_qty):,})"
        for row in (active_allocations or booking.physical_fulfillment_groups)
        if row.item is not None
    )
    from .stock_lifecycle import lifecycle as stock_lifecycle
    return_information = stock_lifecycle.history([booking], user=current_user)
    transfer_returns = return_information['entries']
    transferred_qty = sum(int(row.quantity) for row in stock_lifecycle.booking_lines([booking]))
    returned_qty = return_information['returned_qty']
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking, UNSUCCESSFUL
    asn_status = db.session.scalar(select(ASNBooking.status).where(ASNBooking.id == booking.booking_header_id)) if booking.booking_header_id else None
    readonly = asn_status in UNSUCCESSFUL or stock_lifecycle.booking_returned(booking)
    effective_status = booking.effective_status
    effective_status_label = booking.effective_status_label
    batch_summary = _booking_batch_summary(booking)
    from .schedule_queries import source_request
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import finalized_delivery_window
    request_parent = source_request(booking)
    schedule_window = finalized_delivery_window(request_parent) if request_parent is not None else None
    reallocation_owner = booking.fulfillment_owner_booking if booking.fulfillment_owner_booking_id else booking
    reallocation_groups = inventory_removal_reallocation_groups(reallocation_owner) if reallocation_owner else []
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import booking_lifecycle, delivery_lifecycle
    lifecycle = delivery_lifecycle(request_parent) if request_parent is not None else booking_lifecycle(booking)
    return {
        "lifecycle": lifecycle,
        "id": int(booking.id),
        "booking_line_id": int(booking.id),
        "booking_header_id": int(booking.booking_header_id),
        "booking_ref": booking.booking_ref,
        "operations_id": int(line.id),
        "po_number": line.order.external_po_number,
        "hospital_destination": str(line.hospital or '').strip() or 'Not Recorded',
        "delivery_location": str(line.delivery_location or '').strip() or 'Not Recorded',
        "line_number": line.line_number,
        "item_id": int(booking.item_id),
        "nupco_code": item.nupco_code if item else "",
        "item_code": item.item_code if item else (line.item_code or ""),
        "product_name": item.item_name if item else (line.product_description or ""),
        "fulfillment_mode": booking.fulfillment_mode,
        "delivery_type": "Replacement" if booking.fulfillment_mode == "REPLACEMENT" else "Normal",
        "replacement_item_id": int(booking.replacement_item_id) if booking.replacement_item_id else None,
        "replacement_item_code": replacement_item.item_code if replacement_item else "",
        "replacement_nupco_code": replacement_item.nupco_code if replacement_item else "",
        "replacement_item_name": replacement_item.item_name if replacement_item else "",
        "source_delivery_request_id": int(booking.source_delivery_request_line.delivery_request_id) if booking.source_delivery_request_line else None,
        "source_request_ref": booking.source_delivery_request_line.delivery_request.request_ref if booking.source_delivery_request_line and booking.source_delivery_request_line.delivery_request else "",
        "actual_delivery_item_id": int(actual_item.id) if actual_item else int(booking.item_id),
        "actual_delivery_item_name": actual_item.item_name if actual_item else (item.item_name if item else ""),
        "actual_delivery_items_summary": actual_items_summary,
        "is_multi_item_fulfillment": len({int(row.item_id) for row in (active_allocations or booking.physical_fulfillment_groups)}) > 1,
        "fulfillment_groups": [
            {
                "item_id": int(row.item_id),
                "item_code": row.item.item_code if row.item else "",
                "nupco_code": row.item.nupco_code if row.item else "",
                "item_name": row.item.item_name if row.item else "",
                "physical_qty": int(row.allocated_qty),
                "allocation_ref": row.allocation_ref,
                "status": row.status,
            }
            for row in (active_allocations or booking.physical_fulfillment_groups)
        ],
        "area": line.area or "",
        "type": line.type or "",
        "original_quantity": int(line.quantity or 0),
        # Keep the individual Booking quantity separate from the current totals of
        # its linked Operations line. Every Booking Status request recalculates
        # these values from the one canonical Operations quantity service.
        "booked_qty": int(booking.booked_qty),
        "batch": batch_summary["display"],
        "batch_lines": batch_summary["rows"],
        "actual_fulfillment_qty": int(booking.physical_delivery_qty),
        "physical_delivery_qty": int(booking.physical_delivery_qty),
        "collective_fulfillment": collective,
        "fulfillment_owner_booking_id": str(booking.fulfillment_owner_booking_id) if booking.fulfillment_owner_booking_id else None,
        "delivery_action_id": str(booking.fulfillment_owner_booking_id or booking.id),
        "this_booking_qty": int(booking.booked_qty),
        "line_booked_qty": int(tracking.booked_qty if tracking is not None else quantities.booked),
        "line_on_hold_qty": int(tracking.on_hold_qty if tracking is not None else quantities.on_hold),
        "line_invoiced_qty": int(tracking.invoiced_qty if tracking is not None else 0),
        "line_delivered_qty": int(quantities.delivered),
        "remaining_quantity": int(tracking.remaining_qty if tracking is not None else quantities.remaining),
        "line_remaining_qty": int(tracking.remaining_qty if tracking is not None else quantities.remaining),
        "delivery_date": booking.delivery_date.isoformat() if booking.delivery_date else "",
        "delivery_date_display": format_business_date(booking.delivery_date) if booking.delivery_date else "-",
        "delivery_schedule_date_display": (schedule_window["label"] if schedule_window else "Not confirmed") if request_parent is not None
            else (format_business_date(booking.delivery_date) if booking.delivery_date else "Not scheduled"),
        # Backward-compatible per-booking delivered value for older callers.
        # The current Booking Status UI uses line_delivered_qty instead.
        "delivered_qty": int(booking.booked_qty) if booking.status in ("DELIVERED", "RETURNED") else 0,
        "allocated_qty": sum(int(row.allocated_qty) for row in active_allocations),
        "allocation_status": ("Stock reselection required" if reallocation_groups else "Collective allocation" if booking.fulfillment_owner_booking_id else "Batch Allocated" if active_allocations else (allocation_data["status_label"] if allocation_data else "Not Allocated")),
        "allocation": allocation_data,
        "allocations": allocation_groups,
        "remarks": booking.remarks,
        "status": effective_status,
        "persisted_status": booking.status,
        "status_label": effective_status_label,
        "created_by": booking.creator.username if booking.creator else "System",
        "created_date": format_business_datetime(booking.created_at),
        "cancelled_by": booking.canceller.username if booking.canceller else "",
        "cancelled_date": format_business_datetime(booking.cancelled_at) if booking.cancelled_at else "",
        "cancellation_reason": booking.cancellation_reason or "",
        "delivered_by": booking.deliverer.username if booking.deliverer else "",
        "delivered_date": format_business_datetime(booking.delivered_at) if booking.delivered_at else "",
        "transfer_out_id": int(transfer.id) if transfer else None,
        "transfer_ref": transfer.transfer_ref if transfer else "",
        "transferred_qty": transferred_qty,
        "returned_qty": returned_qty,
        "net_delivered_qty": max(0, transferred_qty - returned_qty),
        "return_status": (
            "Returned" if effective_status == "RETURNED" else
            "Partially Returned" if effective_status == "PARTIALLY_RETURNED" else
            "Delivered" if effective_status == "DELIVERED" else ""
        ),
        "return_refs": [row["return_ref"] for row in transfer_returns],
        "returns": transfer_returns,
        "readonly": readonly,
        "return_information": return_information,
        "return_information_html": render_template("components/stock_return_information.html", return_information=return_information),
        "can_allocate": not readonly and booking.status == "AWAITING_DELIVERY" and not booking.batch_allocations and not collective,
        "reallocation_groups": [{
            "allocation_id": str(group.id), "allocation_ref": group.allocation_ref,
            "item_name": group.item.item_name if group.item else "Item",
            "item_code": group.item.item_code if group.item else "",
            "quantity": int(group.allocated_qty),
            "url": url_for("operations.allocate_booking_page", booking_id=group.operations_booking_id,
                           replacement_allocation_id=group.id),
        } for group in reallocation_groups],
        "can_cancel": not readonly and booking.status == "AWAITING_DELIVERY",
        "can_deliver": not readonly and booking.status == "AWAITING_DELIVERY" and not reallocation_groups and module_permissions(current_user, "transfer_out").edit,
    }


def _booking_upload_bytes():
    upload = request.files.get("file")
    if upload is None or not str(upload.filename or "").strip():
        raise BookingImportError("Choose an .xlsx file first.")
    filename = secure_filename(upload.filename or "operations_bookings.xlsx")
    if not filename.lower().endswith(".xlsx"):
        raise BookingImportError("Only .xlsx booking workbooks are supported.")
    if request.content_length and request.content_length > MAX_BOOKING_UPLOAD_BYTES + 1024 * 1024:
        raise BookingImportError("The workbook is too large. Maximum upload size is 8 MB.")
    data = upload.read(MAX_BOOKING_UPLOAD_BYTES + 1)
    if len(data) > MAX_BOOKING_UPLOAD_BYTES:
        raise BookingImportError("The workbook is too large. Maximum upload size is 8 MB.")
    if not data:
        raise BookingImportError("The selected workbook is empty.")
    return filename, data


@bp.get("/booked-qty")
@login_required
@booking_view_required
def booked_qty():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import booking_facets
        return booking_facets(current_user)
    state = _booking_query_state()
    open_id = request.args.get("open_booking", type=int)
    from .schedule_presentation import queue_order, page_size
    from .schedule_queries import schedule_page, source_request
    state["queue_order"] = queue_order(state.get("queue_order"))
    selected = request.args.get("schedule_selected", "") or (str(open_id) if open_id else "")
    # Existing notification/bookmark URLs identify a child Booking. Resolve its
    # canonical parent without changing the underlying child/action endpoint.
    if selected.isdigit() and 0 < int(selected) <= 9223372036854775807:
        selected_child = db.session.scalar(booking_by_id_statement(int(selected), user=current_user))
        parent = source_request(selected_child) if selected_child is not None else None
        if parent is not None:
            selected = f"drq:{parent.id}"
        elif selected_child is not None:
            from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
            if db.session.get(ASNBooking, selected_child.booking_header_id):selected=f"asn:{selected_child.booking_header_id}"
    elif not (selected.startswith(("drq:", "asn:")) and selected[4:].isdigit() and 0 < int(selected[4:]) <= 9223372036854775807):
        selected = ""
    per_page = page_size(state)
    parent_page = schedule_page(state=state, user=current_user, page=request.args.get("page", 1, type=int),
                                per_page=per_page, selected_key=selected if open_id else None)
    children = [booking for record in parent_page.items for booking in record.bookings]
    booking_page = Page(children, parent_page.page, parent_page.per_page, len(children))
    for booking in booking_page.items:
        batch_summary = _booking_batch_summary(booking)
        booking.report_batch_lines = batch_summary["rows"]
        booking.report_batch_summary = batch_summary["display"]
        parent = source_request(booking)
        if parent is not None:
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import finalized_delivery_window
            window = finalized_delivery_window(parent)
            booking.report_delivery_window = window["label"] if window else "Not confirmed"
        else:
            booking.report_delivery_window = format_business_date(booking.delivery_date) if booking.delivery_date else "Not scheduled"
    permissions = module_permissions(current_user, BOOKING_PERMISSION_KEY)
    return render_template(
        "operations/booked_qty.html",
        booking_page=booking_page,
        schedule_page=parent_page,
        state=state,
        booking_permissions=permissions,
        booking_columns=BOOKING_TABLE_COLUMNS,
        booking_chooser_columns=BOOKING_CHOOSER_COLUMNS,
        booking_default_columns=BOOKING_DEFAULT_COLUMN_KEYS,
        selected_booking=selected,
        schedule_query_args={key: value for key, value in request.args.items()
                             if key not in {"schedule_selected", "open_booking"}},
    )


@bp.get("/booked-qty/requests/<int:request_id>/preview")
@login_required
@booking_view_required
def delivery_request_schedule_preview(request_id: int):
    if not 0 < request_id <= 9223372036854775807:
        abort(404)
    from .schedule_queries import request_schedule_record
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import OperationsDeliveryRequestView
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.presentation import delivery_request_presenter
    record = request_schedule_record(request_id, user=current_user)
    if record is None:
        abort(404)
    row = record.request
    warehouse_view = (module_permissions(current_user, "warehouse_delivery_requests").view
                      and not scope_for_user(current_user).restricted)
    scoped = OperationsDeliveryRequestView(row, tuple(record.visible_lines))
    request_summary = delivery_request_presenter(scoped, warehouse=warehouse_view)
    response = current_app.make_response(render_template("operations/_schedule_request_preview.html",
        schedule=record, delivery_request=scoped, comparison_groups=request_summary['comparisons'],
        request_summary=request_summary, requester_view=not warehouse_view, warehouse_view=warehouse_view,
        booking_permissions=module_permissions(current_user, BOOKING_PERMISSION_KEY),
        delivery_actions=__import__("SIERRA_HEALTHCARE.app.modules.operations.delivery_actions",fromlist=["delivery_action_state"]).delivery_action_state(row, current_user)))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-APEX-Preview-Record"] = record.key
    response.headers["X-APEX-Workspace"] = "healthcare"
    response.vary.add("Cookie")
    return response


@bp.get("/booked-qty/book")
@login_required
@booking_edit_required
def booking_add_page():
    return render_template("operations/booking_add.html")


def _draft_allocation_line(operations_entry_id: int) -> OperationsOrderLine:
    line = db.session.execute(
        select(OperationsOrderLine)
        .where(OperationsOrderLine.id == int(operations_entry_id), OperationsOrderLine.is_active.is_(True))
        .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.po_type), joinedload(OperationsOrderLine.facility_type))
    ).scalar_one_or_none()
    if line is None:
        from flask import abort
        abort(404)
    require_operations_line_access(current_user, line)
    return line


@bp.get("/booked-qty/book/allocate/<int:operations_entry_id>")
@login_required
@booking_edit_required
def booking_draft_allocate(operations_entry_id: int):
    line = _draft_allocation_line(operations_entry_id)
    try:
        qty = int(str(request.args.get("qty") or "").strip())
    except ValueError:
        qty = 0
    tracking = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id))
    remaining = int(tracking.remaining_qty if tracking is not None else canonical_quantities(line).remaining)
    if qty <= 0 or qty > remaining:
        return _error("Quantity To Book is no longer valid for this Operations line.", 400)
    return render_template(
        "operations/booking_allocate.html",
        line=booking_line_payload(line),
        target_qty=qty,
        return_url=url_for("operations.booking_add_page"),
    )


@bp.get("/booked-qty/book/allocate/<int:operations_entry_id>/items")
@login_required
@booking_edit_required
def booking_draft_replacement_items(operations_entry_id: int):
    line = _draft_allocation_line(operations_entry_id)
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"ok": True, "results": []})
    pattern = f"%{q}%"
    rows = db.session.execute(
        select(Item)
        .where(
            Item.is_active.is_(True),
            Item.id != int(line.item_id),
            item_cost_visibility_predicate(current_user),
            or_(Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern), Item.item_name.ilike(pattern)),
        )
        .order_by(Item.item_name.asc(), Item.id.asc())
        .limit(20)
    ).scalars().all()
    return jsonify({"ok": True, "results": [{
        "item_id": str(item.id), "item_code": item.item_code, "nupco_code": item.nupco_code,
        "item_name": item.item_name,
    } for item in rows]})


@bp.get("/booked-qty/book/allocate/<int:operations_entry_id>/stock/<int:item_id>")
@login_required
@booking_edit_required
def booking_draft_stock_sources(operations_entry_id: int, item_id: int):
    line = _draft_allocation_line(operations_entry_id)
    item = db.session.get(Item, int(item_id))
    if item is None or not item.is_active:
        return _error("Selected Item is no longer active.", 400)
    if not delivery_cost_allowed(current_user) and is_delivery_cost_item(item):
        return _error("Selected Item is not available to your account.", 403)
    batches = list(db.session.execute(active_batches_for_item_statement(item.id, today=business_today())))
    inventory_ids = [int(row.inventory_id) for row in batches]
    if not inventory_ids:
        return jsonify({"ok": True, "results": []})
    location_rows = list(db.session.execute(
        active_locations_for_inventory_ids_statement(inventory_ids, today=business_today())
    ))
    batch_order = {inventory_id: index for index, inventory_id in enumerate(inventory_ids)}
    location_rows.sort(key=lambda row: (batch_order.get(int(row.inventory_id), 999999), row.warehouse_code or row.main_location or "", row.rack or "", row.level or "", int(row.location_id), int(row.allocation_id)))
    return jsonify({"ok": True, "results": [{
        "allocation_id": int(row.allocation_id), "inventory_id": int(row.inventory_id), "inventory_ref": row.inventory_ref,
        "item_id": int(row.item_id), "item_code": row.item_code, "nupco_code": row.nupco_code, "item_name": row.item_name,
        "batch": row.batch, "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
        "location_id": int(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
        "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)), "available_qty": int(row.available_qty),
    } for row in location_rows]})


@bp.post("/booked-qty/bookings/bulk")
@login_required
@booking_edit_required
def create_bookings_bulk_route():
    payload = request.get_json(silent=True) or {}
    try:
        bookings = create_bookings_bulk(
            po_number=payload.get("po_number"),
            remarks=payload.get("remarks"),
            lines=payload.get("lines") or [],
            actor_id=current_user.id,
        )
        db.session.commit()
        header = bookings[0].booking_header if bookings else None
        return jsonify({
            "ok": True,
            "message": f"{header.booking_ref if header else 'Booking'} created with {len(bookings)} line(s) successfully.",
            "booking_header_id": int(header.id) if header else None,
            "booking_ref": header.booking_ref if header else "",
            "booking_lines": [{"id": int(row.id), "operations_entry_id": int(row.operations_entry_id)} for row in bookings],
            "bookings": [{"id": int(row.id), "booking_ref": row.booking_ref} for row in bookings],
        }), 201
    except BookingValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except IntegrityError:
        db.session.rollback()
        return _error("The booking submission conflicted with a concurrent update. Refresh the line quantities and try again.", 409)
    except Exception:
        db.session.rollback()
        raise


@bp.get("/booked-qty/lookup-pos")
@login_required
@booking_edit_required
def lookup_bookable_pos():
    q = request.args.get("q", "").strip()
    rows = db.session.execute(bookable_operations_pos_statement(q, limit=20, user=current_user)).all()
    return jsonify({
        "ok": True,
        "results": [{"po_number": row.external_po_number, "open_line_count": int(row.open_line_count or 0)} for row in rows],
    })


@bp.get("/booked-qty/lookup-lines")
@login_required
@booking_edit_required
def lookup_bookable_lines():
    po_number = request.args.get("po_number", "").strip()
    if not po_number:
        return _error("Select a PO Number first.", 400)
    q = request.args.get("q", "").strip()
    # Dedicated Book Qty entry treats this as a Line Number lookup. Preserve the
    # stored business code (including leading zeros) while accepting shorthand
    # such as ``10`` for the canonical ``00010`` generated by Add Entry.
    lookup_q = f"{int(q):05d}" if q.isdigit() and 0 < len(q) <= 5 else q
    rows = db.session.execute(
        bookable_operations_lines_statement(lookup_q, po_number=po_number, limit=20, user=current_user)
    ).scalars().unique().all()
    return jsonify({"ok": True, "results": [booking_line_payload(line) for line in rows]})


@bp.get("/booked-qty/po-lines")
@login_required
@booking_edit_required
def bookable_po_lines():
    """Return every currently bookable line for one exact authorized PO."""
    po_number = request.args.get("po_number", "").strip()
    if not po_number:
        return _error("Select a PO Number first.", 400)
    rows = db.session.execute(
        bookable_operations_lines_statement("", po_number=po_number, limit=None, user=current_user)
    ).scalars().unique().all()
    return jsonify({
        "ok": True,
        "po_number": po_number,
        "results": [booking_line_payload(line) for line in rows],
    })


@bp.post("/booked-qty/bookings")
@login_required
@booking_edit_required
def create_booking_route():
    payload = request.get_json(silent=True) or request.form.to_dict()
    try:
        booking = create_booking(
            operations_entry_id=payload.get("operations_entry_id"),
            booked_qty=payload.get("booked_qty"),
            remarks=payload.get("remarks"),
            delivery_date=payload.get("delivery_date"),
            actor_id=current_user.id,
        )
        db.session.commit()
        booking = db.session.execute(booking_by_id_statement(booking.id, user=current_user)).unique().scalar_one()
        return jsonify({"ok": True, "message": "Booking created successfully.", "booking": _booking_payload(booking)}), 201
    except BookingValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except Exception:
        db.session.rollback()
        raise


@bp.get("/booked-qty/bookings/<int:booking_id>/preview")
@login_required
@booking_view_required
def delivery_schedule_preview(booking_id: int):
    if not 0 < booking_id <= 9223372036854775807:
        abort(404)
    booking = db.session.execute(booking_by_id_statement(booking_id, user=current_user)).unique().scalar_one_or_none()
    if booking is None:
        abort(404)
    # Use the same canonical booking serializer as the existing details modal.
    data = _booking_payload(booking)
    response = current_app.make_response(render_template(
        "operations/_schedule_preview.html", booking=booking, detail=data,
        booking_permissions=module_permissions(current_user, BOOKING_PERMISSION_KEY),
        delivery_actions=_standalone_booking_actions(booking)))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-APEX-Preview-Record"] = str(booking.id)
    response.headers["X-APEX-Workspace"] = "healthcare"
    response.vary.add("Cookie")
    return response


@bp.get("/booked-qty/bookings/<int:booking_id>")
@login_required
@booking_view_required
def booking_details(booking_id: int):
    booking = db.session.execute(booking_by_id_statement(booking_id, user=current_user)).scalar_one_or_none()
    if booking is None:
        return _error("Booking not found.", 404)
    data = _booking_payload(booking)
    return jsonify({
        "ok": True,
        "booking": data,
        "can_edit": module_permissions(current_user, BOOKING_PERMISSION_KEY).edit and not data["readonly"],
    })


def _require_booking_scope(booking_id: int) -> OperationsBooking:
    booking = db.session.execute(booking_by_id_statement(booking_id, user=current_user)).unique().scalar_one_or_none()
    if booking is None:
        from flask import abort
        abort(403)
    return booking


@bp.post("/booked-qty/bookings/<int:booking_id>")
@login_required
@booking_edit_required
def update_booking_route(booking_id: int):
    _require_booking_scope(booking_id)
    payload = request.get_json(silent=True) or request.form.to_dict()
    try:
        booking = update_booking(
            booking_id=booking_id,
            booked_qty=payload.get("booked_qty"),
            remarks=payload.get("remarks"),
            delivery_date=payload.get("delivery_date"),
            edit_reason=payload.get("edit_reason"),
            actor_id=current_user.id,
        )
        db.session.commit()
        booking = db.session.execute(booking_by_id_statement(booking.id, user=current_user)).unique().scalar_one()
        return jsonify({
            "ok": True,
            "message": f"{booking.booking_ref} updated successfully.",
            "booking": _booking_payload(booking),
        })
    except BookingValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except Exception:
        db.session.rollback()
        raise


@bp.get("/booked-qty/bookings/<int:booking_id>/allocate")
@login_required
@booking_edit_required
def allocate_booking_page(booking_id: int):
    from .booking_services import inventory_removal_reallocation_groups
    booking = _require_booking_scope(booking_id)
    from .stock_lifecycle import lifecycle as stock_lifecycle
    try:stock_lifecycle.guard_booking(booking)
    except BookingValidationError as exc:return _error(str(exc),409)
    if booking.status != "AWAITING_DELIVERY":
        return render_template("errors/403.html", default_landing_endpoint="operations.booked_qty"), 403
    reallocation_group = None
    requested_group = request.args.get("replacement_allocation_id")
    if requested_group is not None:
        if not requested_group.isascii() or not requested_group.isdigit() or not 0 < int(requested_group) <= 9223372036854775807:
            return _error("Select a valid released allocation to reselect stock.", 400)
        reallocation_group = next((group for group in inventory_removal_reallocation_groups(booking)
                                   if group.id == int(requested_group) and group.operations_booking_id == booking.id), None)
        if reallocation_group is None:
            return _error("This stock allocation no longer requires reselection. Reopen Booking Status for its current state.", 409)
    elif booking.latest_batch_allocation is not None:
        return render_template("errors/403.html", default_landing_endpoint="operations.booked_qty"), 403
    line = booking.operations_entry
    replacement = booking.replacement_item
    return render_template(
        "operations/booking_allocate.html",
        line=booking_line_payload(line),
        target_qty=int(reallocation_group.allocated_qty if reallocation_group else booking.physical_delivery_qty),
        reallocation_group=reallocation_group,
        return_url=url_for("operations.booked_qty", open_booking=booking.id),
        return_label="Booking Status",
        allocation_context="saved",
        booking_id=int(booking.id),
        confirm_url=url_for("operations.allocate_booking_route", booking_id=booking.id),
        initial_fulfillment_mode=booking.fulfillment_mode or "NORMAL",
        initial_replacement_item={
            "item_id": int(replacement.id),
            "item_name": replacement.item_name,
            "item_code": replacement.item_code,
            "nupco_code": replacement.nupco_code,
        } if replacement else None,
    )


@bp.post("/booked-qty/bookings/<int:booking_id>/allocate")
@login_required
@booking_edit_required
def allocate_booking_route(booking_id: int):
    _require_booking_scope(booking_id)
    payload = request.get_json(silent=True) or {}
    try:
        allocation = allocate_booking_stock(
            booking_id=booking_id,
            lines=payload.get("lines") or [],
            actor_id=current_user.id,
            fulfillment_mode=payload.get("fulfillment_mode"),
            replacement_item_id=payload.get("replacement_item_id"),
            replacement_allocation_id=payload.get("replacement_allocation_id"),
        )
        db.session.commit()
        booking = db.session.execute(booking_by_id_statement(booking_id, user=current_user)).unique().scalar_one()
        return jsonify({
            "ok": True,
            "message": f"{allocation.allocation_ref} allocated successfully. Available Inventory was reduced without changing physical On Hand.",
            "booking": _booking_payload(booking),
        }), 201
    except BookingValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except Exception:
        db.session.rollback()
        raise


@bp.post("/booked-qty/bookings/<int:booking_id>/cancel")
@login_required
@booking_edit_required
def cancel_booking_route(booking_id: int):
    booking = _require_booking_scope(booking_id)
    from .schedule_queries import source_request
    parent = source_request(booking)
    if parent is not None:
        return cancel_request_delivery(parent.id)
    payload = request.get_json(silent=True) or request.form.to_dict()
    try:
        booking = cancel_booking(
            booking_id=booking_id,
            reason=payload.get("reason"),
            actor_id=current_user.id,
        )
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import booking_lifecycle
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        asn_header = db.session.get(ASNBooking, booking.booking_header_id) if booking.booking_header_id else None
        response = jsonify({"ok": True, "lifecycle":booking_lifecycle(booking), "message": f"{booking.booking_ref} cancelled. Booked quantity was released."})
        db.session.commit()
        return response
    except BookingValidationError as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except Exception:
        db.session.rollback()
        raise


@bp.get("/booked-qty/template.xlsx")
@login_required
@booking_edit_required
def booking_download_template():
    return send_file(
        booking_template_bytes(),
        as_attachment=True,
        download_name="Operations_ASN_Booked_Qty_Template.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.post("/booked-qty/upload/validate")
@login_required
@booking_edit_required
def booking_upload_validate():
    if scope_for_user(current_user).restricted:
        return _error("Sales accounts cannot use bulk Delivery Schedule upload. Use the scoped Book Quantity page.", 403)
    try:
        filename, data = _booking_upload_bytes()
        validation = validate_booking_workbook(data)
        payload = validation.payload()
        payload.update({
            "file_name": filename,
            "message": "Validation passed. Confirm Import to book all rows atomically." if validation.valid else "Validation found errors. Nothing was imported.",
        })
        return jsonify(payload)
    except BookingImportError as exc:
        return _error(str(exc), 400)


@bp.post("/booked-qty/upload/import")
@login_required
@booking_edit_required
def booking_upload_import():
    if scope_for_user(current_user).restricted:
        return _error("Sales accounts cannot use bulk Delivery Schedule upload. Use the scoped Book Quantity page.", 403)
    try:
        filename, data = _booking_upload_bytes()
        validation = validate_booking_workbook(data)
        if not validation.valid:
            payload = validation.payload()
            payload.update({"ok": False, "error": "The workbook is no longer valid. Nothing was imported."})
            return jsonify(payload), 409
        result = import_booking_rows(validation.rows, actor_id=current_user.id, filename=filename)
        db.session.commit()
        return jsonify({"ok": True, "message": f"Imported {result['rows_imported']} booking(s) successfully.", **result}), 201
    except (BookingImportError, BookingValidationError) as exc:
        db.session.rollback()
        return _error(str(exc), 400)
    except Exception:
        db.session.rollback()
        raise


def _booking_excel_datetime(value):
    """Return an Excel-safe business-time datetime without timezone metadata.

    PostgreSQL DateTime(timezone=True) values are timezone-aware. openpyxl rejects
    timezone-aware datetimes, so Booked Quantity export converts them to the configured
    business timezone first and then strips tzinfo while preserving the local clock
    value. The workbook therefore receives a real Excel datetime, not a formatted
    text snapshot.
    """
    local = to_business_tz(value)
    return local.replace(tzinfo=None) if local else None


def _booking_export_status(status: str) -> str:
    return {
        "AWAITING_DELIVERY": "Pending",
        "DELIVERED": "Delivered",
        "PARTIALLY_RETURNED": "Partially Returned",
        "RETURNED": "Returned",
        "CANCELLED": "Cancelled",
    }.get(str(status or "").upper(), str(status or "").replace("_", " ").title())


@bp.get("/booked-qty/export.xlsx")
@login_required
@booking_view_required
def export_bookings():
    from .schedule_queries import schedule_parent_export_rows, schedule_asn_export_rows, source_request
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import finalized_delivery_window
    state = _booking_query_state()
    bookings = db.session.execute(
        booking_export_statement(state=state, user=current_user).execution_options(stream_results=True, max_row_buffer=1000)
    ).scalars().unique().yield_per(1000)

    headers = [
        "Booking Ref", "Operations ID", "PO Number", "Line Number", "NUPCO Code", "Item Code", "Product Name",
        "Area", "Type", "Booked Quantity", "Batch", "Delivery Date", "Remarks", "Stock Allocation Status", "Status", "Created Date", "Delivered Date", "Cancelled Date",
        "Cancellation Reason", "Transfer Out Ref", "Returned Quantity", "Return Status", "Return Ref(s)",
    ]

    def rows():
        for booking in bookings:
            payload = _booking_payload(booking, include_line_tracking=False)
            parent = source_request(booking)
            window = finalized_delivery_window(parent) if parent is not None else None
            # A DRQ date window stays one window, never daily booking rows. Keep
            # historical child dates stored as-is and ordinary booking exports.
            delivery = window["label"] if window else ("Not confirmed" if parent is not None else booking.delivery_date)
            yield (
                payload["booking_ref"], payload["operations_id"], payload["po_number"], payload["line_number"],
                payload["nupco_code"], payload["item_code"], payload["product_name"], payload["area"], payload["type"],
                payload["booked_qty"], payload["batch"], delivery, payload["remarks"], payload["allocation_status"], _booking_export_status(payload["status"]),
                _booking_excel_datetime(booking.created_at), _booking_excel_datetime(booking.delivered_at), _booking_excel_datetime(booking.cancelled_at),
                payload["cancellation_reason"], payload["transfer_ref"], payload["returned_qty"], payload["return_status"], ", ".join(payload["return_refs"]),
            )

    output = xlsx_response_bytes(
        headers,
        rows(),
        report_name="Delivery Schedule Report",
        sheet_name="Delivery Schedule",
        filters={
            "PO Number": state["filter_po_number"] or state["cf_po_number"] or None,
            "Line Number": state["filter_line_number"] or state["cf_line_number"] or None,
            "Item": state["filter_item"] or state["cf_item"] or None,
            "Area": state["filter_area"] or state["cf_area"] or None,
            "Type": state["filter_type"] or state["cf_type"] or None,
            "Status": state["status"] or state["cf_status"] or None,
            "Created From": state["created_from"] or None,
            "Created To": state["created_to"] or None,
            "Schedule Date From":state["schedule_from"] or None,
            "Schedule Date To":state["schedule_to"] or None,
            "Delivery Date From": state["delivery_from"] or None,
            "Delivery Date To": state["delivery_to"] or None,
            "No Delivery Date": "Yes" if state["no_delivery_date"] else None,
            "Booking Ref": state["cf_asn_ref"] or None,
            "Booked Quantity": state["cf_booked_qty"] or None,
            "Batch": state["cf_batch"] or None,
            "Remarks": state["cf_remarks"] or None,
            "Created Date": state["cf_created_date"] or None,
            "Delivery Date": state["cf_delivery_date"] or None,
            "Stock Allocation Status": state["cf_allocation_status"] or None,
            "Transfer Out Ref": state["cf_transfer_ref"] or None,
        },
        total_columns=["Booked Quantity"],
        extra_sheets=[{
            "name": "Delivery Requests",
            "headers": ["DRQ Reference", "Delivery Type", "Hospital / Destination", "Area", "Number of Meals", "Box Size",
                        "Requested Delivery", "Warehouse Confirmed Delivery", "Status", "Requested Lines",
                        "PO References", "Booking References", "Transfer Out References"],
            "rows": schedule_parent_export_rows(state=state, user=current_user),
            "note": "One row per canonical Delivery Request. The Delivery Schedule sheet preserves its operational booking-line history. Delivery windows are not expanded into daily schedules.",
            "text_columns": ["DRQ Reference", "PO References", "Booking References", "Transfer Out References"],
            "wrap_columns": ["Requested Delivery", "Warehouse Confirmed Delivery", "PO References", "Booking References", "Transfer Out References"],
        },{
            "name": "ASN Booking Parents",
            "headers": ["ASN Number","ASN Status","Delivery Date","Item Count","Line Count","PO References","ASN Quantity","Physical Booked Quantity","Allocated Quantity","Unallocated Quantity"],
            "rows": schedule_asn_export_rows(state=state,user=current_user),
            "text_columns": ["ASN Number","PO References"],
            "note": "One canonical ASN Booking parent; totals and PO references contain only authorized Sales-area lines.",
        }],
    )
    add_audit_event(
        module="operations",
        action="operations_booking_exported",
        summary="Delivery Schedule Excel history was exported.",
        entity_type="operations_booking_export",
        metadata={"filters": {key: value for key, value in state.items() if value}},
        actor_id=current_user.id,
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Operations_Booked_Qty"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def _load_delivery_booking(booking_id: int) -> OperationsBooking:
    booking = db.session.execute(booking_by_id_statement(booking_id, user=current_user)).unique().scalar_one_or_none()
    if booking is None:
        raise BookingValidationError("Booking not found.")
    if booking.fulfillment_owner_booking_id:
        owner = db.session.execute(booking_by_id_statement(booking.fulfillment_owner_booking_id, user=current_user)).unique().scalar_one_or_none()
        if owner is None:
            raise BookingValidationError('The collective stock owner is not available to your account.')
        booking = owner
    from .stock_lifecycle import lifecycle as stock_lifecycle
    stock_lifecycle.guard_booking(booking)
    if booking.status != "AWAITING_DELIVERY":
        raise BookingValidationError("Only an Awaiting Delivery booking can be delivered.")
    return booking


@bp.get("/booked-qty/bookings/<int:booking_id>/delivery")
@login_required
@booking_edit_required
def booking_delivery(booking_id: int):
    booking = _require_booking_scope(booking_id)
    from .schedule_queries import source_request
    parent = source_request(booking)
    if parent is not None:
        return request_delivery(parent.id)
    if not module_permissions(current_user, "transfer_out").edit:
        abort(403)
    try:
        booking = _load_delivery_booking(booking_id)
    except BookingValidationError as exc:
        return _error(str(exc),409)
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line
    collective = booking.replacement_group is not None and booking.replacement_group.mapping_mode == 'COLLECTIVE'
    collective_members = [booking, *booking.fulfillment_members] if collective else [booking]
    # These are existing member rows, fetched in a bounded batch. Recheck every
    # original before displaying the group's complete fulfillment context.
    if any(not can_access_operations_line(current_user, member.operations_entry) for member in collective_members):
        abort(403)
    line = booking.operations_entry
    active_allocations = list(booking.active_batch_allocations)
    try:
        from .booking_services import validate_booking_line
        from .delivery_actions import _stock_context
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        from SIERRA_HEALTHCARE.app.modules.asn_booking.services import guard_booking_action
        asn = db.session.get(ASNBooking, booking.booking_header_id)
        if asn is not None:
            guard_booking_action(booking, current_user, 'deliver')
        validate_booking_line(line, require_descriptive_fields=asn is None)
        if active_allocations:
            _stock_context([booking])
    except PermissionError:
        abort(403)
    except BookingValidationError as exc:
        return _delivery_action_error(exc, page=True)
    actual_replacement = collective or any(int(row.item_id) != int(booking.item_id) for row in active_allocations) if active_allocations else collective or booking.fulfillment_mode == "REPLACEMENT"
    values = {
        "destination_type": "Hospital" if str(line.hospital or "").strip() else "Customer",
        "destination_name": str(line.hospital or f"Operations PO {line.order.external_po_number}").strip(),
        "external_reference": asn.asn_number if asn else booking.booking_ref,
        "transfer_date": business_today().isoformat(),
        "remarks": (f"ASN {asn.asn_number} · " if asn else "") + f"Operations delivery · {booking.booking_ref} · PO {line.order.external_po_number} / Line {line.line_number}",
        "replacement_mode": "replacement" if actual_replacement else "normal",
    }
    return render_template(
        "transfer_out/new.html",
        values=values,
        line_rows=[{
            "allocation_id": int(row.inventory_allocation_id),
            "quantity": str(int(row.allocated_qty)),
            "inventory_id": int(row.inventory_receipt_id),
            "inventory_ref": row.inventory_receipt.display_reference,
            "item_id": int(group.item_id),
            "item_code": group.item.item_code if group.item else "",
            "nupco_code": group.item.nupco_code if group.item else "",
            "item_name": group.item.item_name if group.item else "",
            "batch": row.inventory_receipt.batch,
            "mfg_date": format_business_date(row.inventory_receipt.mfg_date),
            "exp_date": format_business_date(row.inventory_receipt.exp_date),
            "location_id": int(row.location_id),
            "main_location": row.location.main_location,
            "warehouse_code": row.location.warehouse_code,
            "rack": row.location.rack,
            "level": row.location.level,
            "location": __import__("SIERRA_HEALTHCARE.app.modules.locations.display",fromlist=["location_display_name"]).location_display_name(row.location),
            "available_qty": int(row.allocated_qty),
        } for group in active_allocations for row in group.lines],
        replacement_original_rows=([{
            "item_id": str(member.item_id),
            "item_code": member.item.item_code,
            "nupco_code": member.item.nupco_code,
            "item_name": member.item.item_name,
            "reference_qty": int(member.booked_qty),
            "po_ref": f"PO {line.order.external_po_number} / Line {member.operations_entry.line_number}",
        } for member in collective_members] if actual_replacement else []),
        booking_preallocated=bool(active_allocations),
        booking_initial_step=1 if asn else 2,
        asn_booking_context=asn,
        destination_types=("Customer", "Hospital", "Branch", "Other Warehouse", "Other"),
        booking_delivery_mode=True,
        booking=booking,
        booking_context=_booking_payload(booking),
        booking_delivery_action=url_for("operations.confirm_booking_delivery", booking_id=booking.id),
        booking_delivery_back_url=url_for("asn_booking.detail",asn_id=asn.id) if asn else url_for("operations.booked_qty"),
        booking_item_lookup_url=url_for("operations.booking_stock_items", booking_id=booking.id),
        booking_supplier_lookup_url=url_for("operations.booking_stock_suppliers", booking_id=booking.id),
        booking_batch_lookup_url=url_for("operations.booking_stock_batches", booking_id=booking.id, item_id=0),
        booking_location_lookup_url=url_for("operations.booking_stock_locations", booking_id=booking.id, inventory_id=0),
        booking_batch_locations_url=url_for("operations.booking_stock_batch_locations", booking_id=booking.id),
    )


def _submitted_booking_transfer_lines() -> list[dict]:
    source_ids = request.form.getlist("allocation_id")
    quantities = request.form.getlist("transfer_qty")
    size = max(len(source_ids), len(quantities))
    return [
        {"allocation_id": source_ids[i] if i < len(source_ids) else "", "quantity": quantities[i] if i < len(quantities) else ""}
        for i in range(size)
        if (source_ids[i] if i < len(source_ids) else "") or (quantities[i] if i < len(quantities) else "")
    ]


@bp.post("/booked-qty/bookings/<int:booking_id>/delivery")
@login_required
@booking_edit_required
def confirm_booking_delivery(booking_id: int):
    selected_booking = _require_booking_scope(booking_id)
    from .schedule_queries import source_request
    parent = source_request(selected_booking)
    if parent is not None:
        return confirm_request_delivery_route(parent.id)
    if not module_permissions(current_user, "transfer_out").edit:
        return jsonify(ok=False, message="Transfer Out permission is required."), 403
    try:
        booking, transfer = deliver_booking_with_transfer_out(
            booking_id=booking_id,
            actor_id=current_user.id,
            destination_type=request.form.get("destination_type"),
            destination_name=request.form.get("destination_name"),
            external_reference=request.form.get("external_reference"),
            transfer_date=request.form.get("transfer_date"),
            remarks=request.form.get("remarks"),
            lines=_submitted_booking_transfer_lines(),
        )
        already_completed = bool(getattr(booking, "_delivery_already_completed", False))
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import booking_lifecycle
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        asn_header = db.session.get(ASNBooking, booking.booking_header_id) if booking.booking_header_id else None
        response = jsonify({
            "ok": True,
            "lifecycle": booking_lifecycle(booking),
            "message": (
                f"{booking.booking_ref} was already delivered through {transfer.transfer_ref}; no duplicate Transfer Out or Inventory deduction was created."
                if already_completed
                else f"{booking.booking_ref} delivered through {transfer.transfer_ref}. Inventory was deducted successfully."
            ),
            "transfer_ref": transfer.transfer_ref,
            "transfer_id": int(transfer.id),
            "transfer_out_id": int(transfer.id),
            "booking_id": int(booking.id),
            "booking_ref": booking.booking_ref,
            "booking_status": booking.status,
            "already_completed": already_completed,
            "redirect_url": (url_for("asn_booking.detail",asn_id=booking.booking_header_id)
                if asn_header is not None
                else url_for("operations.booked_qty", open_booking=booking.id)),
        })
        db.session.commit()
        return response
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)),403
    except BookingValidationError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Operations Booking Transfer Out confirmation failed for booking_id=%s", booking_id)
        return jsonify({
            "ok": False,
            "message": "Unable to complete this Booking Transfer Out. No additional Inventory deduction was committed.",
        }), 500


# Booking delivery uses the existing canonical Transfer Out stock queries while
# enforcing the booking Item on every endpoint.
def _delivery_booking_and_item(booking_id: int):
    booking = _load_delivery_booking(booking_id)
    return booking, int(booking.actual_delivery_item_id)


@bp.get("/booked-qty/bookings/<int:booking_id>/stock/suppliers")
@login_required
@booking_edit_required
def booking_stock_suppliers(booking_id: int):
    booking, _item_id = _delivery_booking_and_item(booking_id)
    item = booking.item
    q = request.args.get("q", "").strip().casefold()
    supplier = item.supplier
    supplier_name = str(supplier.name if supplier else item.manufacturer or "")
    supplier_email = str(supplier.email if supplier else item.email or "")
    if q and q not in supplier_name.casefold() and q not in supplier_email.casefold():
        return jsonify({"ok": True, "results": []})
    return jsonify({"ok": True, "results": [{"supplier_name": supplier_name, "supplier_email": supplier_email, "item_count": 1}]})


@bp.get("/booked-qty/bookings/<int:booking_id>/stock/items")
@login_required
@booking_edit_required
def booking_stock_items(booking_id: int):
    booking, item_id = _delivery_booking_and_item(booking_id)
    item = booking.item
    q = request.args.get("q", "").strip().casefold()
    if q and not any(q in str(value or "").casefold() for value in (item.item_code, item.nupco_code, item.item_name)):
        return jsonify({"ok": True, "results": [], "page": 1, "per_page": 10, "total": 0, "start": 0, "end": 0, "has_prev": False, "has_next": False})
    batches = list(db.session.execute(active_batches_for_item_statement(item_id, today=business_today())))
    total_available = sum(int(row.available_qty or 0) for row in batches)
    results = [] if total_available <= 0 else [{
        "item_id": item_id, "item_code": item.item_code, "nupco_code": item.nupco_code, "item_name": item.item_name,
        "item_type": item.item_type,
        "supplier_name": item.supplier.name if item.supplier else item.manufacturer,
        "supplier_email": item.supplier.email if item.supplier else (item.email or ""),
        "available_qty": total_available, "batch_count": len(batches),
    }]
    return jsonify({"ok": True, "results": results, "page": 1, "per_page": 10, "total": len(results), "start": 1 if results else 0, "end": len(results), "has_prev": False, "has_next": False})


@bp.get("/booked-qty/bookings/<int:booking_id>/stock/items/<int:item_id>/batches")
@login_required
@booking_edit_required
def booking_stock_batches(booking_id: int, item_id: int):
    booking, required_item_id = _delivery_booking_and_item(booking_id)
    if int(item_id) != required_item_id:
        return _error("Stock Item must match the Operations booking Item.", 400)
    batches = list(db.session.execute(active_batches_for_item_statement(item_id, today=business_today())))
    inventory_ids = [int(row.inventory_id) for row in batches]
    rows = list(db.session.execute(active_locations_for_inventory_ids_statement(inventory_ids, today=business_today()))) if inventory_ids else []
    return jsonify({"ok": True, "results": [{
        "allocation_id": int(row.allocation_id), "inventory_id": int(row.inventory_id), "inventory_ref": row.inventory_ref,
        "item_id": int(row.item_id), "item_code": row.item_code, "nupco_code": row.nupco_code, "item_name": row.item_name,
        "batch": row.batch, "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
        "location_id": int(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
        "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)), "available_qty": int(row.available_qty), "recommended": idx == 0,
    } for idx, row in enumerate(rows) if int(row.item_id) == required_item_id and int(row.available_qty or 0) > 0]})


@bp.get("/booked-qty/bookings/<int:booking_id>/stock/batches/<int:inventory_id>/locations")
@login_required
@booking_edit_required
def booking_stock_locations(booking_id: int, inventory_id: int):
    booking, required_item_id = _delivery_booking_and_item(booking_id)
    rows = list(db.session.execute(active_locations_for_inventory_statement(inventory_id, today=business_today())))
    if any(int(row.item_id) != required_item_id for row in rows):
        return _error("Inventory source does not belong to the Booking Item.", 400)
    return jsonify({"ok": True, "results": [{
        "allocation_id": int(row.allocation_id), "inventory_id": int(row.inventory_id), "inventory_ref": row.inventory_ref,
        "item_id": int(row.item_id), "item_code": row.item_code, "nupco_code": row.nupco_code, "item_name": row.item_name,
        "batch": row.batch, "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
        "location_id": int(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
        "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)), "available_qty": int(row.available_qty),
    } for row in rows]})


@bp.get("/booked-qty/bookings/<int:booking_id>/stock/batch-locations")
@login_required
@booking_edit_required
def booking_stock_batch_locations(booking_id: int):
    booking, required_item_id = _delivery_booking_and_item(booking_id)
    raw_ids = request.args.getlist("inventory_id") or [part.strip() for part in str(request.args.get("inventory_ids") or "").split(",") if part.strip()]
    inventory_ids = []
    for raw in raw_ids[:20]:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in inventory_ids:
            inventory_ids.append(value)
    if not inventory_ids:
        return _error("Select at least one valid Batch.", 400)
    rows = list(db.session.execute(active_locations_for_inventory_ids_statement(inventory_ids, today=business_today())))
    if any(int(row.item_id) != required_item_id for row in rows):
        return _error("One or more selected Inventory sources do not belong to the Booking Item.", 400)
    groups = {str(value): [] for value in inventory_ids}
    for row in rows:
        groups.setdefault(str(int(row.inventory_id)), []).append({
            "allocation_id": int(row.allocation_id), "inventory_id": int(row.inventory_id), "inventory_ref": row.inventory_ref,
            "item_id": int(row.item_id), "item_code": row.item_code, "nupco_code": row.nupco_code, "item_name": row.item_name,
            "batch": row.batch, "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
            "location_id": int(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
            "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)), "available_qty": int(row.available_qty),
        })
    return jsonify({"ok": True, "results": groups})


@bp.post('/upload/errors.xlsx')
@login_required
@operations_edit_required
def upload_errors():
    if scope_for_user(current_user).restricted:
        return _error('Sales accounts cannot use bulk Sales Orders upload.',403)
    return jsonify({"ok":False,"error":"Use the saved import job's validation-error download. Re-uploading a workbook to the legacy errors endpoint is no longer supported.","workspace_url":url_for('historical_openings.workspace')}),409


@bp.get('/approvals')
@login_required
@operations_view_required
def sales_approvals():
    from SIERRA_HEALTHCARE.app.modules.operations.approval_services import approval_statement
    from SIERRA_HEALTHCARE.app.modules.operations.approval_models import SalesOrderApproval
    if request.args.get('_facets') == '1':
        from SIERRA_HEALTHCARE.app.core.facets import Facet,render_facets
        def candidate(a):
            stmt=approval_statement(current_user)
            if a.get('status') in {'PENDING','APPROVED','REJECTED'}: stmt=stmt.where(SalesOrderApproval.status==a['status'])
            return stmt
        return render_facets(candidate,{'status':Facet(SalesOrderApproval.status)})
    state = str(request.args.get('status') or '').upper()
    stmt = approval_statement(current_user)
    if state in {'PENDING','APPROVED','REJECTED'}:
        stmt = stmt.where(SalesOrderApproval.status == state)
    page = paginate(stmt.order_by(SalesOrderApproval.created_at.desc(),SalesOrderApproval.id.desc()),page=request.args.get('page',1,type=int),per_page=10)
    return render_template('operations/approvals.html',approval_page=page,status_filter=state)


@bp.get('/approvals/<int:request_id>')
@login_required
@operations_view_required
def approval_details(request_id):
    from SIERRA_HEALTHCARE.app.modules.operations.approval_services import approval_statement
    from SIERRA_HEALTHCARE.app.modules.operations.approval_models import SalesOrderApproval
    row = db.session.execute(approval_statement(current_user).where(SalesOrderApproval.id==request_id)).scalar_one_or_none()
    if row is None:abort(404)
    return render_template('operations/approval_details.html',approval=row)


@bp.post('/approvals/<int:request_id>/review')
@login_required
def review_sales_approval(request_id):
    if not current_user.is_admin:abort(403)
    from SIERRA_HEALTHCARE.app.modules.operations.approval_services import review_sales_order
    try:
        row=review_sales_order(request_id,request.get_json(silent=True) or {},current_user)
        db.session.commit()
        return jsonify(ok=True,status=row.status,message=f'Sales Order request {row.status.lower()}.')
    except ValueError as exc:
        db.session.rollback();return _error(str(exc),400)
    except IntegrityError:
        db.session.rollback();return _error('The PO or approval changed concurrently. Nothing was partially saved; reload this request.',409)


@bp.post('/lines/<int:line_id>/changes')
@login_required
@operations_view_required
def propose_line_change(line_id):
    from .line_change_services import submit_change, ChangeConflict
    try:
        proposal = submit_change(current_user, line_id, request.get_json(silent=True) or {})
        db.session.commit()
        return jsonify(ok=True, proposal_id=str(proposal.id), message='Changes submitted for Staff approval. Approved PO values are unchanged.')
    except PermissionError as exc:
        db.session.rollback(); return _error(str(exc), 403)
    except ChangeConflict as exc:
        db.session.rollback(); return _error(str(exc), 409)
    except (OperationsValidationError, ValueError) as exc:
        db.session.rollback(); return _error(str(exc), 400)


@bp.post('/lines/<int:line_id>/changes/<int:proposal_id>/review')
@login_required
@operations_view_required
def review_line_change(line_id, proposal_id):
    from .line_change_services import review_change, ChangeConflict
    try:
        proposal = review_change(current_user, line_id, proposal_id, request.get_json(silent=True) or {})
        db.session.commit()
        return jsonify(ok=True, status=proposal.status, message='Sales changes ' + proposal.status.lower() + '.')
    except PermissionError as exc:
        db.session.rollback(); return _error(str(exc), 403)
    except ChangeConflict as exc:
        db.session.rollback(); return _error(str(exc), 409)
    except (OperationsValidationError, ValueError) as exc:
        db.session.rollback(); return _error(str(exc), 400)


# 0202: one canonical parent entry point shared by Warehouse and Delivery Schedule.
@bp.app_template_global()
def delivery_action_state(row, user):
    from .delivery_actions import delivery_action_state as present
    return present(row, user)


@bp.app_template_global()
def canonical_delivery_status(row):
    from .delivery_actions import canonical_delivery_status as present
    return present(getattr(row, "request", row))


def _standalone_booking_actions(booking):
    from .schedule_queries import source_request
    parent = source_request(booking)
    if parent is not None:
        return delivery_action_state(parent, current_user)
    permissions = module_permissions(current_user, BOOKING_PERMISSION_KEY)
    ready = booking.status == "AWAITING_DELIVERY"
    return {"can_deliver": ready and permissions.edit and module_permissions(current_user, "transfer_out").edit,
        "can_cancel": ready and permissions.edit,
        "deliver_url": url_for("operations.booking_delivery", booking_id=booking.id),
        "cancel_url": url_for("operations.cancel_booking_route", booking_id=booking.id),
        "status_label": booking.effective_status_label, "reason": "", "view_request_url": None}


def _delivery_action_error(exc, *, page=False, request_id=None):
    status = getattr(exc, "status_code", 409)
    if page and request.accept_mimetypes.best != "application/json":
        return render_template("transfer_out/delivery_unavailable.html", message=str(exc),
            back_url=(url_for("operations.booked_qty", schedule_selected=f"drq:{request_id}") if module_permissions(current_user, BOOKING_PERMISSION_KEY).view else url_for("delivery_requests.list_requests")),
            back_label="Delivery Schedule" if module_permissions(current_user, BOOKING_PERMISSION_KEY).view else "Warehouse Delivery Requests"), status
    return jsonify(ok=False, message=str(exc), error=str(exc), field_errors=getattr(exc, "field_errors", {})), status


@bp.get("/booked-qty/requests/<int:request_id>/delivery")
@login_required
def request_delivery(request_id: int):
    from types import SimpleNamespace
    from .delivery_actions import DeliveryActionError, prepare_request_delivery, delivery_return_url
    try:
        context = prepare_request_delivery(request_id=request_id, user=current_user)
    except BookingValidationError as exc:
        return _delivery_action_error(exc, page=True, request_id=request_id)
    row = context["request"]
    if context["completed"]:
        if request.accept_mimetypes.best == "application/json":
            return jsonify(ok=True, already_completed=True, request_id=str(row.id), status="DELIVERED",
                message="This delivery is already complete. No additional Transfer Out was created.",
                redirect_url=delivery_return_url(row, current_user))
        return redirect(delivery_return_url(row, current_user))
    bookings = context["bookings"]
    model = SimpleNamespace(id=row.id, physical_delivery_qty=context["quantity"])
    details = {"booking_ref": row.request_ref, "operations_id": "—",
        "po_number": row.order_reference, "line_number": "Multiple lines" if len(row.lines)>1 else row.lines[0].operations_entry.line_number,
        "product_name": f"{len(row.lines)} requested Items", "fulfillment_mode": "REPLACEMENT" if context["values"]["replacement_mode"] == "replacement" else "NORMAL",
        "is_multi_item_fulfillment": len({line['item_id'] for line in context['lines']})>1,
        "actual_delivery_items_summary": ", ".join(dict.fromkeys(line['item_name'] for line in context['lines'])),
        "replacement_item_name": "", "booked_qty": sum(int(b.booked_qty) for b in bookings if b.status=='AWAITING_DELIVERY'),
        "physical_delivery_qty": context["quantity"], "actual_delivery_item_id": context["lines"][0]["item_id"],
        "actual_delivery_item_name": context["lines"][0]["item_name"], "item_code": "", "replacement_item_code": "", "nupco_code": "", "replacement_nupco_code": ""}
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.presentation import canonical_po_references
    delivery_po_numbers = ", ".join(reference["number"] for reference in canonical_po_references(row))
    return render_template("transfer_out/new.html", values=context["values"], line_rows=context["lines"],
        replacement_original_rows=[{"item_id": str(b.item_id), "item_name": b.item.item_name, "item_code": b.item.item_code,
            "nupco_code": b.item.nupco_code, "reference_qty": b.booked_qty,
            "po_ref": b.operations_entry.order.external_po_number} for b in bookings if b.status=='AWAITING_DELIVERY'],
        booking_preallocated=True, booking_initial_step=2 if context["details_complete"] else 1, booking_delivery_mode=True,
        delivery_request_context=row, delivery_context_key=context["context_key"],
        delivery_po_numbers=delivery_po_numbers or ("Awaiting Warehouse Assignment" if row.is_celiac else "Not Applicable"),
        delivery_destination_locked=context["destination_locked"],
        delivery_details_url=url_for("operations.request_delivery_details", request_id=row.id),
        booking=model, booking_context=details, destination_types=("Hospital",),
        booking_delivery_action=url_for("operations.confirm_request_delivery_route", request_id=row.id),
        booking_delivery_back_url=delivery_return_url(row, current_user),
        booking_delivery_back_label="Delivery Schedule" if module_permissions(current_user, BOOKING_PERMISSION_KEY).view else "View Request",
        booking_item_lookup_url="", booking_supplier_lookup_url="", booking_batch_lookup_url="",
        booking_location_lookup_url="", booking_batch_locations_url="")


@bp.post("/booked-qty/requests/<int:request_id>/delivery/details")
@login_required
def request_delivery_details(request_id: int):
    from .delivery_actions import save_request_delivery_details
    try:
        context = save_request_delivery_details(request_id=request_id, user=current_user,
            payload=request.get_json(silent=True) if request.is_json else request.form)
        return jsonify(ok=True, request_id=str(context["request"].id), step=2,
            delivery_context=context["context_key"], values=context["values"],
            message="Transfer Details validated. Review the approved allocated stock.")
    except BookingValidationError as exc:
        db.session.rollback()
        return _delivery_action_error(exc)


@bp.post("/booked-qty/requests/<int:request_id>/delivery")
@login_required
def confirm_request_delivery_route(request_id: int):
    from .delivery_actions import confirm_request_delivery, delivery_return_url, clear_delivery_header_draft, _related_bookings
    try:
        row, transfers, changed = confirm_request_delivery(request_id=request_id, user=current_user,
            payload=request.get_json(silent=True) if request.is_json else request.form)
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import delivery_lifecycle
        response = jsonify(ok=True, request_id=str(row.id), request_ref=row.request_ref, status="DELIVERED",
            lifecycle=delivery_lifecycle(row, bookings=_related_bookings(row)),
            status_label="Delivered", already_completed=not changed, transfer_ids=[str(t.id) for t in transfers],
            message=f"{row.request_ref} delivered." if changed else f"{row.request_ref} was already delivered; no duplicate stock movement was created.",
            redirect_url=delivery_return_url(row, current_user))
        db.session.commit()
    except BookingValidationError as exc:
        db.session.rollback()
        return _delivery_action_error(exc)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Delivery Request Transfer Out confirmation failed request_id=%s", request_id)
        return jsonify(ok=False, message="Delivery could not be saved. No additional Inventory deduction was committed."), 500
    # A non-business session cleanup failure cannot reverse or misreport the
    # committed transaction. Replayed confirmations still resolve its Transfer.
    try:
        clear_delivery_header_draft(request_id)
    except Exception:
        current_app.logger.warning("Committed delivery header cleanup deferred request_id=%s", request_id)
    return response


@bp.post("/booked-qty/requests/<int:request_id>/cancel")
@login_required
def cancel_request_delivery(request_id: int):
    from .delivery_actions import cancel_request
    payload = request.get_json(silent=True) if request.is_json else request.form
    if not hasattr(payload, "get"):
        return jsonify(ok=False, message="A Cancellation Reason is required."), 400
    try:
        row, changed = cancel_request(request_id=request_id, user=current_user, reason=payload.get("reason"))
        from .delivery_actions import clear_delivery_header_draft, _related_bookings
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import delivery_lifecycle
        response = jsonify(ok=True, request_id=str(row.id), request_ref=row.request_ref, status=row.status,
            lifecycle=delivery_lifecycle(row, bookings=_related_bookings(row)),
            status_label="Cancelled", idempotent=not changed, cancellation_reason=row.cancellation_reason,
            cancelled_by=row.cancelled_by.username if row.cancelled_by else None, cancelled_at=row.cancelled_at.isoformat() if row.cancelled_at else None,
            message=f"{row.request_ref} cancelled. Its active stock commitments were released." if changed else f"{row.request_ref} was already cancelled.")
        db.session.commit()
    except BookingValidationError as exc:
        db.session.rollback()
        return _delivery_action_error(exc)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Delivery Request cancellation failed request_id=%s", request_id)
        return jsonify(ok=False, message="Cancellation could not be saved. No stock commitment was released."), 500
    try:
        clear_delivery_header_draft(request_id)
    except Exception:
        current_app.logger.warning("Committed cancellation header cleanup deferred request_id=%s", request_id)
    return response
