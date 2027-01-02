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
    booking_by_id_statement, bookings_by_ids_statement, booking_export_statement, booking_list_statement, bookable_operations_lines_statement,
    bookable_operations_pos_statement,
)
from SIERRA_HEALTHCARE.app.modules.operations.booking_services import (
    BookingValidationError, allocate_booking_stock, booking_line_payload, booking_line_payloads, cancel_booking, create_booking, create_bookings_bulk,
    deliver_booking_with_transfer_out, update_booking,
)
from SIERRA_HEALTHCARE.app.modules.operations.booking_quantities import canonical_quantities
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.po_types.services import type_options
from SIERRA_HEALTHCARE.app.modules.facility_types.services import facility_options
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import assignment_candidates_statement, _active_profiles_by_ids, _optional_user_id, assignment_options_for_user, require_operations_line_access, can_access_operations_line, sales_transfer_targets_for_user, scope_for_user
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


@bp.context_processor
def sales_order_access_context():
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    from apex_runtime.submodule_access import endpoint_access
    return {'sales_order_request_allowed': endpoint_access(current_user, WORKSPACE,
        'operations.create_order_tracking_entry', method='POST')}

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
    from ..invoices.destination import line_destination
    data.update(operations_order_id=str(line.operations_order_id),
        po_editor_url=url_for('operations.order_tracking_add_entry', po_id=line.operations_order_id),
        marketplace_asn_po=line_destination(line)=="nupco",
        order_updated_at=line.order.updated_at.isoformat() if line.order.updated_at else '')
    data["stock_status"] = line_value(line, "stock_availability_qty", quantity_snapshot=quantities[int(line.id)])
    if include_opening and (request.args.get('history') == '1' or request.args.get('popup') == '1' or request.method == 'POST'):
        from ..items.routes import stock_label
        for field in ("id", "po_type_id", "item_id", "supervisor_user_id", "salesman_user_id"):
            if data.get(field) is not None:
                data[field] = str(data[field])
        unit = line.item.stock_uom if line.item else None
        data["stock_unit"] = stock_label(unit) if unit else ""
        if line.item_id and not _sales_order_view() and module_permissions(current_user,"inventory").view:
            from ..items.stock_match import conflicts
            data["eligible_stock_qty"] = str(int(line.stock_availability_qty or 0))
            data["other_stock_units"] = line.item_id in conflicts([line.item_id])
        if not scope_for_user(current_user).restricted:
            data["currency"] = line.order.currency
    if include_opening:
        data.pop("delivered",None)
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry
        data["requested_qty"] = active_requested_qty_by_entry([line.id]).get(int(line.id), 0)
        from .fulfillment_services import line_history
        history=line_history(current_user,line.id, pending=data['requested_qty'])
        data['doe_details']={'summary':history['line'],'entries':history['doe_entries'],'financial_visible':history['permissions']['view_doe_money'],
                             'post_url':url_for('sales_fulfillment.post_doe', line_id=line.id)
                             if history['permissions']['post_doe'] else None}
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
        "home_filter", "q", "po_status", "line_status", "item_type", "area", "facility_name", "type", "po_type_id", "marketplace_asn_po", "hospital", "delivery_location", "schedule_from", "schedule_to", "delivery_from", "delivery_to",
        "supervisor", "med_rep", "update_from", "update_to", "sort", "dir",
    )
    from SIERRA_HEALTHCARE.app.core.register_choices import multivalues
    state = {key: request.args.get(key, "").strip() for key in keys}
    state.update(multivalues(request.args))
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
    # SQL eligibility excludes elapsed temporary holds immediately; the existing
    # bounded scheduler performs their audited terminal transitions.
    state = _query_state()
    if not full_view and request.args.get("_folio") in ("related", "bills"):
        from apex_runtime.mobile_documents import linked_documents
        return linked_documents("healthcare", request.args["_folio"])
    if not full_view and request.args.get("_folio") == "order":
        from apex_runtime.mobile_documents import order_view
        return order_view("healthcare", state, _sales_order_view())
    if '_choice' in request.args:
        from SIERRA_HEALTHCARE.app.core.register_choices import FIELDS, choice_response
        from .queries import FILTER_COLUMNS
        from .register_queries import line_statement
        key = request.args['_choice']
        if key not in FIELDS:
            abort(400)
        state.pop(key, None)
        query, _ = line_statement(state, user=current_user, include_sort=False)
        return choice_response(query, FILTER_COLUMNS[key], key, request.args)
    if not full_view and request.headers.get("X-APEX-Preview") == "record":
        from SIERRA_HEALTHCARE.app.core.aurora_workspace import sales_workspace, workspace_url
        workspace = sales_workspace(state, current_user, preview_only=True)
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
    else:
        from .register_queries import full_line_page
        line_page = full_line_page(state, current_user, open_line=open_line)
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability
    from .register_queries import prepare_display_quantities
    quantity_snapshots = prepare_display_quantities(line_page.items) if full_view else {}
    if full_view:
        attach_stock_availability(line_page.items)
    summary = None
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
    workspace = None if full_view else sales_workspace(state, current_user)
    if workspace:
        summary = {"po_count":workspace["cards"].total}
    visible_lines = [*line_page.items, *(workspace["lines"].items if workspace else [])]
    if workspace:
        quantity_snapshots = workspace["quantities"]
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


@bp.get("/summary")
@login_required
@operations_view_required
def tracking_summary():
    from .register_summary import summary_data
    summary = summary_data(_query_state(), current_user)
    return render_template("operations/_summary.html", summary=summary), 200, {"Cache-Control":"no-store, private"}


@bp.get("/full-view")
@login_required
@operations_view_required
def full_view():
    return _render_tracking(full_view=True)


def _entry_existing_line_payload(line: OperationsOrderLine, *, snapshot=None, compact=False) -> dict:
    from .po_classification import is_marketplace_type
    item = line.item
    payload = {
        "operations_entry_id": str(line.id),
        "line_cancelled": bool(line.is_cancelled),
        "line_type": line.line_type,
        "po_type_id": str(line.po_type_id) if line.po_type_id is not None else None,
        "po_type": line.po_type.name if line.po_type else None,
        "po_type_active": bool(line.po_type.is_active) if line.po_type else None,
        "po_type_is_marketplace": is_marketplace_type(line.po_type),
        "area": line.area,
        "facility_name": line.facility_name,
        "facility_type_id": str(line.facility_type_id) if line.facility_type_id else None,
        "facility_type": line.facility_type.name if line.facility_type else None,
        "facility_type_active": bool(line.facility_type.is_active) if line.facility_type else None,
        "delivery_mode": line.delivery_mode,
        "line_number": line.line_number,
        "item_id": str(line.item_id) if line.item_id else None,
        "nupco_code": (item.nupco_code or "") if item else "", "nupco_shared_code": (item.nupco_shared_code or "") if item else "",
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
    if not _sales_order_view():
        payload.update({
            "price_wo_vat": str(line.price_wo_vat) if line.price_wo_vat is not None else "",
            "vat_rate": int(line.vat_rate) if line.vat_rate is not None else None,
            "price_w_vat": str(line.price_w_vat) if line.price_w_vat is not None else "",
        })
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
    po_type_options = type_options()
    from .po_classification import is_marketplace_type
    return render_template(
        "operations/order_tracking_add.html",
        po_type_options=po_type_options,
        marketplace_po_type_ids=[str(row.id) for row in po_type_options if is_marketplace_type(row)],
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
        from .po_classification import header_classification
        classification = header_classification(all_active)
        common.update(classification)
        return jsonify({
            "ok": True,
            "exists": True,
            "mode": "existing",
            "po_number": po_number,
            "operations_order_id": str(order.id),
            "message": "Existing PO Loaded",
            "po_closed": order.is_closed, "closed_version": str(order.closed_version),
            "order_updated_at": order.updated_at.isoformat() if order.updated_at else "",
            **classification,
            "common": common,
            "lines": [_entry_existing_line_payload(line, snapshot=quantities.get(int(line.id)), compact=compact) for line in all_active],
        })
    except OperationsValidationError as exc:
        return _error(str(exc), 400)


@bp.post("/add-entry/classification-preview")
@login_required
@operations_edit_required
def order_classification_preview():
    from .po_classification import prepare_existing_classification, preview_classification
    from .line_change_services import can_review
    if not can_review(current_user):
        return _error("PO Type changes require authorized Staff access.", 403)
    payload = request.get_json(silent=True) or {}
    try:
        po_number = str(payload.get("po_number") or "").strip()
        order = db.session.scalar(select(OperationsOrder).where(
            OperationsOrder.external_po_number == po_number).with_for_update())
        if order is None:
            return _error("PO not found or not available to your account.", 404)
        lines = list(db.session.scalars(select(OperationsOrderLine).where(
            OperationsOrderLine.operations_order_id == order.id,
            OperationsOrderLine.is_active.is_(True))
            .options(joinedload(OperationsOrderLine.po_type))
            .order_by(OperationsOrderLine.id).with_for_update(of=OperationsOrderLine)).unique())
        if not lines or any(not can_access_operations_line(current_user, line) for line in lines):
            return _error("PO not found or not available to your account.", 404)
        plan = prepare_existing_classification(order, lines, payload, actor=current_user)
        impact = preview_classification(plan, actor=current_user)
        response = jsonify(ok=True, classification_impact=impact,
            classification_confirmation_token=impact.get("confirmation_token"))
        response.headers["Cache-Control"] = "no-store, private"
        db.session.rollback()
        return response
    except OperationsEditConflict as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), code="edit_conflict"), 409
    except PermissionError as exc:
        db.session.rollback()
        return _error(str(exc), 403)
    except ValueError as exc:
        db.session.rollback()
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
        if _sales_order_view() and ("po_type_change" in payload or any(
            isinstance(row, dict) and "po_type_id" in (row.get("changes") or {})
            for row in payload.get("existing_lines") or [])):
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
            "created_line_ids": [str(line.id) for line in created],
            "updated_line_ids": [str(line.id) for line in updated],
            "line_numbers": [line.line_number for line in (*updated, *created)],
        }
        from .po_classification import header_classification
        current_lines = result["classification_header_lines"]
        response_payload.update(header_classification(current_lines))
        response_payload["classification_impact"] = result.get("classification_impact")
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
        from .po_classification import ClassificationConfirmationRequired
        if isinstance(exc, ClassificationConfirmationRequired):
            return jsonify(ok=False, error=str(exc), code="confirmation_required",
                classification_impact=exc.impact,
                classification_confirmation_token=exc.impact.get("confirmation_token")), 409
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
    if request.args.get("editor_classifications") == "1":
        from sqlalchemy import literal, union_all
        from .sales_scope import operations_line_scope_predicate
        from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
        from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
        scope_predicate = operations_line_scope_predicate(current_user)
        cost_predicate = operations_cost_visibility_predicate(current_user)
        parts = []
        for key, column in (("area", OperationsOrderLine.area), ("facility_name", OperationsOrderLine.facility_name)):
            values = (select(column.label("value")).select_from(OperationsOrderLine)
                .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
                .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
                .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
                .where(OperationsOrderLine.is_active.is_(True), column.is_not(None), func.btrim(column) != "", cost_predicate)
                .distinct().order_by(column).limit(300))
            scoped = (values.where(scope_predicate) if scope_predicate is not None else values).subquery()
            parts.append(select(literal(key).label("kind"), scoped.c.value))
        result = {"area": [], "facility_name": []}
        for key, value in db.session.execute(union_all(*parts)):
            result[key].append(value)
        response = jsonify(ok=True, options=result)
        response.headers["Cache-Control"] = "no-store, private"
        return response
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
        predicate = (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))
        ordering = (case((or_(func.lower(Item.nupco_code) == exact,func.lower(Item.nupco_shared_code)==exact), 0), else_=1), Item.nupco_code.asc(), Item.id.asc())
    else:
        predicate = or_(Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)))
        ordering = (case((func.lower(Item.item_name) == exact, 0), else_=1), Item.item_name.asc(), Item.id.asc())
    rows = db.session.execute(
        select(Item).where(Item.is_active.is_(True), predicate, item_cost_visibility_predicate(current_user)).order_by(*ordering).limit(20)
    ).scalars().all()
    return jsonify({"ok": True, "results": [{
        "id": str(item.id), "nupco_code": item.nupco_code or "", "nupco_shared_code": item.nupco_shared_code or "", "item_code": item.item_code,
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
    kind = request.args.get('history')
    if kind in ('invoices', 'bookings', 'all'):
        from .line_documents import documents_for_line
        docs = documents_for_line(current_user, line, kind)
        if kind == 'all':
            for doc in docs.get('invoices') or ():
                doc['api'] = url_for('invoices.api_detail', invoice_id=doc['id'])
        response = jsonify(ok=True, line_id=str(line.id), documents=docs)
        response.headers['Cache-Control'] = 'private, no-store'
        return response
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
    details = _serialize_operations_line_for_current_user(line, include_opening=True)
    extra = {}
    if request.args.get("history") == "1":
        from .line_documents import documents_for_line
        extra["documents"] = documents_for_line(current_user, line)
    response = jsonify({
        "ok": True,
        "line": details,
        "document_order_id": str(line.operations_order_id),
        **extra,
        "can_edit": can_edit,
        "can_transfer": can_transfer,
        "can_propose": proposal_allowed,
        "proposal_fields": list(FIELDS) if proposal_allowed else [],
        "proposal_url": url_for('operations.propose_line_change', line_id=line.id) if proposal_allowed else None,
        "proposals": [{**row, 'review_url': url_for('operations.review_line_change', line_id=line.id, proposal_id=int(row['id']))}
                      for row in change_history(current_user, line.id)],
        "delivery_url": delivery_url,
    })
    response.cache_control.no_store = True
    return response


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
    except ValueError as exc:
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
    except ValueError as exc:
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
    from .closure import lock_order_for_line
    lock_order_for_line(line_id)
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


@bp.get("/export.xlsx")  # Retain bookmarked routes, with the new CSV response.
@bp.route("/export.csv", methods=["GET", "POST"])
@login_required
@operations_view_required
def export_excel():
    from SIERRA_HEALTHCARE.app.core.csv_reports import csv_control, csv_download
    from SIERRA_HEALTHCARE.app.core.queue_sort import preference
    from .line_ordering import po_line_ordering
    from .models import OperationsOrder as Order
    from .register_queries import line_statement
    from .sales_po_export import HEADERS, csv_projection, iter_sales_po_rows

    control = csv_control()
    if control is not None:
        return control
    from apex_runtime.report_filters import validate
    state = _query_state()
    validate(ids=('open_line',), repeated=('area', 'facility_name'), choices={'scope': ('filtered', 'full')},
             fields=(*state, 'action_required', 'csv_job', 'view', 'mode', 'columns',
                     'origin_workspace', 'po_id', 'po_page', 'item_page', 'line_page', 'page_size'))
    scope = "full" if request.args.get("scope") == "full" else "filtered"
    line_ids = None
    if scope == "full":
        state = {k: v if k in ("sort", "dir") else "" for k, v in state.items()}
    elif request.args.get("open_line") and request.args.get("view") == "full":
        # Match full_line_page's direct-link restriction even if that line is
        # no longer visible. A missing line must never expand into every PO.
        line_ids = [int(request.args['open_line'])]
        state = {}
    money = not _sales_order_view()
    statement, _ = line_statement(state, user=current_user, line_ids=line_ids)
    statement = csv_projection(statement)
    queue = request.args.get("queue_order")
    if request.args.get("view") == "full":
        queue = None
    elif queue not in ("newest", "oldest"):
        queue = state.get("sort")
        if request.args.get("view") == "split" and not queue:
            queue = preference("operations.order_tracking").get("order", "newest")
    if queue in ("newest", "oldest"):
        parents = ((Order.created_at.asc().nullslast(), Order.id.asc()) if queue == "oldest"
                   else (Order.created_at.desc().nullslast(), Order.id.desc()))
        statement = statement.order_by(None).order_by(*parents, *po_line_ordering())

    # The CSV writer releases the request session before consuming its
    # iterator. Capture the authorized predicates while the user is attached.
    from ..inventory.product_scope import item_scope, warehouse_scope
    stock_scope = (warehouse_scope(current_user), item_scope(current_user))

    def rows():
        with db.session.execute(statement.execution_options(yield_per=500)) as result:
            yield from iter_sales_po_rows(result.scalars(), financial_visible=money, chunk_size=500, access_criteria=stock_scope)

    add_audit_event(
        module="operations", action="operations_exported",
        summary="Sales Orders CSV download requested.", entity_type="operations_export",
        metadata={"mode": request.args.get("mode", "visible"), "columns": list(HEADERS),
                  "filters": state, "queue_order": queue, "scope": scope, "line_ids": line_ids,
                  "action_required": request.args.get("action_required"),
                  "format": "CSV", "financial_values_visible": money},
        actor_id=current_user.id,
    )
    return csv_download("APEX_Sales_Orders", HEADERS, rows(), permission="operations_order_tracking")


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
        "queue_order", "home", "q", "tab", "status", "filter_po_number", "filter_line_number", "filter_item", "filter_area", "filter_type",
        "created_from", "created_to", "delivery_from", "delivery_to", "schedule_from", "schedule_to", "no_delivery_date",
        "cf_asn_ref", "cf_operations_id", "cf_po_number", "cf_line_number", "cf_nupco_code", "cf_item_code",
        "cf_product_name", "cf_item", "cf_area", "cf_type", "cf_booked_qty", "cf_batch", "cf_delivery_date", "cf_remarks",
        "cf_created_date", "cf_allocation_status", "cf_transfer_ref", "cf_invoice_number", "cf_status",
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
    from .delivery_progress import remaining_allocation
    if allocation is None:
        return None
    lines = []
    for row in allocation.lines:
        current_qty = remaining_allocation(row) if allocation.status == 'ACTIVE' else int(row.allocated_qty)
        if current_qty <= 0:
            continue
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
            "level": location.level if location else "",
            "location": location.display_name if location else "",
            "allocated_qty": current_qty,
            "original_allocated_qty": int(row.allocated_qty),
            "issued_qty": int(row.issued_qty or 0),
        })
    return {
        "id": int(allocation.id),
        "allocation_ref": allocation.allocation_ref,
        "item_id": int(allocation.item_id),
        "item_code": allocation.item.item_code if allocation.item else "",
        "item_name": allocation.item.item_name if allocation.item else "",
        "allocated_qty": sum(remaining_allocation(row) for row in allocation.lines) if allocation.status == 'ACTIVE' else int(allocation.allocated_qty),
        "original_allocated_qty": int(allocation.allocated_qty),
        "issued_qty": sum(int(row.issued_qty or 0) for row in allocation.lines),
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
    from .delivery_progress import remaining_allocation
    allocations = list(booking.active_batch_allocations) or list(booking.physical_fulfillment_groups)
    grouped = {}
    distinct_item_ids = {int(row.item_id) for row in allocations if row.item_id}
    for allocation in allocations:
        for line in allocation.lines:
            quantity = remaining_allocation(line) if allocation.status == 'ACTIVE' else int(line.allocated_qty or 0)
            if quantity <= 0:
                continue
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
            entry["qty"] += quantity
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


def _booking_payload(booking: OperationsBooking, *, include_line_tracking: bool = True, invoice_summary=None) -> dict:
    from .delivery_progress import remaining_allocation, booking_delivered, booking_outstanding, booking_physical_outstanding
    linked_request = booking.source_delivery_request_line.delivery_request if booking.source_delivery_request_line else None
    def physical_group_qty(row):
        return sum(remaining_allocation(child) for child in row.lines) if row.status == 'ACTIVE' else int(row.allocated_qty)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries,reference_summary
    if invoice_summary is None:
        invoice_summary=invoice_reference_summaries(current_user,booking_ids=[booking.id])['bookings'].get(booking.id,reference_summary([]))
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
        f"{row.item.item_name} ({physical_group_qty(row):,})"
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
        **invoice_summary,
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
        "nupco_code": (item.nupco_code or "") if item else "", "nupco_shared_code": (item.nupco_shared_code or "") if item else "",
        "item_code": item.item_code if item else (line.item_code or ""),
        "product_name": item.item_name if item else (line.product_description or ""),
        "fulfillment_mode": booking.fulfillment_mode,
        "delivery_type": "Replacement" if booking.fulfillment_mode == "REPLACEMENT" else "Normal",
        "replacement_item_id": int(booking.replacement_item_id) if booking.replacement_item_id else None,
        "replacement_item_code": replacement_item.item_code if replacement_item else "",
        "replacement_nupco_code": replacement_item.nupco_code if replacement_item else "",
        "replacement_item_name": replacement_item.item_name if replacement_item else "",
        "source_delivery_request_id": int(booking.source_delivery_request_line.delivery_request_id) if booking.source_delivery_request_line else None,
        "source_request_ref": linked_request.request_ref if linked_request else "",
        "celiac_note_id": str(linked_request.celiac_note_id) if linked_request and linked_request.celiac_note_id else None,
        "celiac_note_reference": linked_request.celiac_note_reference if linked_request else None,
        "celiac_internal_po": linked_request.celiac_internal_po if linked_request and linked_request.celiac_note_id else None,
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
                "physical_qty": physical_group_qty(row),
                "original_physical_qty": int(row.allocated_qty),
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
        "physical_pending_qty": booking_physical_outstanding(booking),
        "booked_pending_qty": booking_outstanding(booking),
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
        "delivered_qty": booking_delivered(booking),
        "allocated_qty": sum(remaining_allocation(child) for row in active_allocations for child in row.lines),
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
            "quantity": max(0,int(group.allocated_qty)-sum(int(child.issued_qty or 0) for child in group.lines)),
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
    from .schedule_queries import (schedule_page_with_counts, source_request, normalize_schedule_tab,
                                   schedule_record_tab, schedule_register_page)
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
    requested_tab = normalize_schedule_tab(state)
    state["tab"] = schedule_record_tab(selected, user=current_user) if selected else requested_tab
    state["tab"] = state["tab"] or requested_tab
    # A direct source-record link takes precedence over a stale outcome filter
    # from another lifecycle tab. Preserve all unrelated explicit filters.
    if selected and state["tab"] != requested_tab:
        state["status"] = state["cf_status"] = ""
    per_page = page_size(state)
    register_open = request.args.get('_schedule_register') == '1'
    parent_page, tab_counts = schedule_page_with_counts(state=state, user=current_user,
        page=request.args.get("page", 1, type=int), per_page=per_page,
        selected_key=selected or None, identities_only=register_open)
    query_args = {key: value for key, value in request.args.items()
                  if key not in {"schedule_selected", "open_booking"}}
    query_args["tab"] = state["tab"]
    for status_key in ("status", "cf_status"):
        if not state[status_key]:
            query_args.pop(status_key, None)
    tab_labels = (("pending", "Pending Delivery"), ("delivered", "Delivered / Partial"),
                  ("returned", "Returned / Partial"), ("closed", "Cancelled / Not Delivered / Review"))
    schedule_tabs = []
    for key, label in tab_labels:
        args = {name: value for name, value in query_args.items()
                if name not in {"page", "status", "cf_status", "action_required"}}
        args["tab"] = key
        schedule_tabs.append({"key": key, "label": label, "count": tab_counts.get(key, 0),
                              "url": url_for("operations.booked_qty", **args)})
    booking_page = Page([], 1, 100, 0)
    if register_open:
        booking_page = schedule_register_page(parent_page.items, user=current_user,
            page=request.args.get('register_page', 1, type=int) or 1)
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries, reference_summary
        invoice_summaries = invoice_reference_summaries(current_user,
            booking_ids=[booking.id for booking in booking_page.items])
        for booking in booking_page.items:
            booking.report_invoice_summary=invoice_summaries['bookings'].get(booking.id,reference_summary([]))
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
        "operations/_schedule_register.html" if register_open else "operations/booked_qty.html",
        booking_page=booking_page,
        schedule_page=parent_page,
        state=state,
        schedule_tabs=schedule_tabs,
        booking_permissions=permissions,
        booking_columns=BOOKING_TABLE_COLUMNS,
        booking_chooser_columns=BOOKING_CHOOSER_COLUMNS,
        booking_default_columns=BOOKING_DEFAULT_COLUMN_KEYS,
        selected_booking=selected,
        schedule_query_args=query_args,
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
    from SIERRA_HEALTHCARE.app.modules.transfer_out.navigation import source_transfer_navigation
    transfer_navigation = source_transfer_navigation(current_user, 'REQUEST', request_id)
    from .schedule_lifecycle_projection import schedule_history
    history = schedule_history(current_user, 'REQUEST', request_id)
    from .booking_amendments import available_lines
    response = current_app.make_response(render_template("operations/_schedule_request_preview.html",
        quantity_lines=available_lines(current_user,record.bookings,parent=row),
        schedule=record, delivery_request=scoped, comparison_groups=request_summary['comparisons'],
        schedule_history=history, schedule_history_key=record.key,
        transfer_navigation=transfer_navigation,
        request_summary=request_summary, requester_view=not warehouse_view, warehouse_view=warehouse_view,
        booking_permissions=module_permissions(current_user, BOOKING_PERMISSION_KEY),
        delivery_actions=__import__("SIERRA_HEALTHCARE.app.modules.operations.delivery_actions",fromlist=["delivery_action_state"]).delivery_action_state(row, current_user)))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-APEX-Preview-Record"] = record.key
    response.headers["X-APEX-Workspace"] = "healthcare"
    response.vary.add("Cookie")
    return response


def _delivery_schedule_correction(request_id, *, review=False):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.schedule_lifecycle import (
        ScheduleLifecycleError, confirm_not_delivered, reschedule_request, schedule_controls)
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import delivery_lifecycle
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import finalized_delivery_window
    payload = request.get_json(silent=True)
    allowed = {'cycle', 'version', 'remarks'} if review else {'cycle', 'version', 'delivery', 'reason'}
    if not isinstance(payload, dict) or set(payload) - allowed:
        return jsonify(ok=False, error='Submit the current delivery version and the requested correction fields.'), 400
    try:
        shared = dict(request_id=request_id, actor_user=current_user,
            expected_cycle=payload.get('cycle'), expected_version=payload.get('version'))
        row = (confirm_not_delivered(**shared, remarks=payload.get('remarks')) if review else
            reschedule_request(**shared, delivery=payload.get('delivery'), reason=payload.get('reason')))
        controls = schedule_controls(row, current_user)
        status = delivery_lifecycle(row)
        result = {'ok': True, 'id': str(row.id), 'request_id': str(row.id),
            'status': row.status, 'status_code': status['code'], 'status_label': status['label'],
            'css_class': status['css_class'], 'version': controls['version'], 'cycle': controls['cycle'],
            'timing': finalized_delivery_window(row),
            'controls_html': render_template('delivery_requests/_schedule_controls_0270.html',
                delivery_request=row, schedule_controls=controls),
            'message': 'Not Delivered confirmed. Your remarks were recorded.' if review else 'Delivery date updated.'}
        db.session.commit()
        return jsonify(result)
    except ScheduleLifecycleError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), exc.status_code
    except ValueError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Delivery Request schedule correction failed request_id=%s', request_id)
        return jsonify(ok=False, error='The delivery update could not be saved. All existing records were preserved.'), 500


@bp.post('/booked-qty/requests/<int:request_id>/delivery-date')
@login_required
def update_request_delivery_date(request_id):
    return _delivery_schedule_correction(request_id)


@bp.post('/booked-qty/requests/<int:request_id>/not-delivered')
@login_required
def confirm_request_not_delivered(request_id):
    return _delivery_schedule_correction(request_id, review=True)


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
    context = booking_line_payload(line)
    if qty <= 0 or qty > context["open"]:
        return _error("Quantity To Book is no longer valid for this Operations line.", 400)
    return render_template(
        "operations/booking_allocate.html",
        line=context,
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
    from ..items.stock_match import pairs
    compatible = pairs([line.item_id]).subquery()
    rows = db.session.execute(
        select(Item)
        .where(
            Item.is_active.is_(True),
            Item.id.notin_(select(compatible.c.source_id)),
            item_cost_visibility_predicate(current_user),
            or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)),
        )
        .order_by(Item.item_name.asc(), Item.id.asc())
        .limit(20)
    ).scalars().all()
    return jsonify({"ok": True, "results": [{
        "item_id": str(item.id), "item_code": item.item_code, "nupco_code": item.nupco_code or "", "nupco_shared_code": item.nupco_shared_code or "",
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
    batches = list(db.session.execute(active_batches_for_item_statement(item.id, today=business_today(), match_product=item.id == line.item_id, actor=current_user)))
    inventory_ids = [int(row.inventory_id) for row in batches]
    if not inventory_ids:
        return jsonify({"ok": True, "results": []})
    location_rows = list(db.session.execute(
        active_locations_for_inventory_ids_statement(inventory_ids, today=business_today(), actor=current_user)
    ))
    batch_order = {inventory_id: index for index, inventory_id in enumerate(inventory_ids)}
    location_rows.sort(key=lambda row: (batch_order.get(int(row.inventory_id), 999999), row.warehouse_code or row.main_location or "", row.rack or "", row.level or "", int(row.location_id), int(row.allocation_id)))
    return jsonify({"ok": True, "results": [{
        "allocation_id": str(row.allocation_id), "inventory_id": str(row.inventory_id), "inventory_ref": row.inventory_ref,
        "item_id": str(row.item_id), "item_code": row.item_code, "uom": "PCS" if row.source_unit == "H87" else row.source_unit, "nupco_code": row.nupco_code, "item_name": row.item_name,
        "batch": row.batch, "flavour":getattr(row, "flavour", None), "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
        "location_id": str(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
        "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)), "available_qty": int(row.available_qty),
    } for row in location_rows]})


def _booking_submission(payload, *, bulk):
    """Claim a user action in the booking transaction. Keep older open forms usable."""
    from SIERRA_HEALTHCARE.app.core.workflow_actions import begin_action
    if not isinstance(payload, dict):
        raise BookingValidationError("Invalid booking data.")
    if "request_key" not in payload:
        return None, None
    try:
        action, replay = begin_action(current_user, "booking_bulk" if bulk else "booking_single", payload)
    except ValueError as exc:
        raise BookingValidationError(str(exc)) from exc
    if not replay:
        return action, None
    # A retry may arrive after revocation or transfer of the Sales scope.
    ids = [int(key) for key in action.result["booking_ids"]]
    rows = db.session.execute(bookings_by_ids_statement(ids, user=current_user)).unique().scalars()
    visible = {row.id: row for row in rows}
    if not ids or len(ids) != len(visible):
        abort(403)
    return action, [visible[key] for key in ids]


@bp.post("/booked-qty/bookings/bulk")
@login_required
@booking_edit_required
def create_bookings_bulk_route():
    payload = request.get_json(silent=True) or {}
    try:
        action, bookings = _booking_submission(payload, bulk=True)
        if bookings is None:
            bookings = create_bookings_bulk(
                po_number=payload.get("po_number"),
                remarks=payload.get("remarks"),
                lines=payload.get("lines") or [],
                actor_id=current_user.id,
            )
            if action is not None:
                action.result = {"booking_ids": [str(row.id) for row in bookings]}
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
    return jsonify({"ok": True, "results": booking_line_payloads(rows)})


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
        "results": booking_line_payloads(rows),
    })


@bp.post("/booked-qty/bookings")
@login_required
@booking_edit_required
def create_booking_route():
    payload = request.get_json(silent=True) or request.form.to_dict()
    try:
        action, replay = _booking_submission(payload, bulk=False)
        if replay:
            booking = replay[0]
        else:
            booking = create_booking(
                operations_entry_id=payload.get("operations_entry_id"),
                booked_qty=payload.get("booked_qty"),
                remarks=payload.get("remarks"),
                delivery_date=payload.get("delivery_date"),
                actor_id=current_user.id,
            )
            if action is not None:
                action.result = {"booking_ids": [str(booking.id)]}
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
    from SIERRA_HEALTHCARE.app.modules.transfer_out.navigation import source_transfer_navigation
    transfer_navigation = source_transfer_navigation(current_user, 'BOOKING', booking.id)
    from .schedule_lifecycle_projection import schedule_history
    history = schedule_history(current_user, 'BOOKING', booking.id)
    response = current_app.make_response(render_template(
        "operations/_schedule_preview.html", booking=booking, detail=data,
        schedule_history=history, schedule_history_key=str(booking.id),
        transfer_navigation=transfer_navigation,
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
        "AWAITING_DELIVERY": "Pending Delivery",
        "DELIVERED": "Delivered",
        "PARTIALLY_RETURNED": "Partially Returned",
        "RETURNED": "Returned",
        "CANCELLED": "Cancelled",
    }.get(str(status or "").upper(), str(status or "").replace("_", " ").title())


@bp.get("/booked-qty/export.xlsx")
@login_required
@booking_view_required
def export_bookings():
    from sqlalchemy import text
    # Reuse the list's execution strategy for all three workbook sheets.
    db.session.execute(text('SET LOCAL jit = off'))
    from apex_runtime.report_filters import validate
    validate(dates=('created_from', 'created_to', 'delivery_from', 'delivery_to', 'schedule_from', 'schedule_to'))
    from .schedule_queries import (schedule_parent_export_rows, schedule_asn_export_rows,
                                   schedule_booking_export_statement, source_request, normalize_schedule_tab)
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import finalized_delivery_window
    from .schedule_queries import SCHEDULE_TABS, SCHEDULE_STATUS_LABELS, normalized_schedule_status
    state = _booking_query_state()
    validate(choices={'tab': dict(SCHEDULE_TABS),
                      'no_delivery_date': ('1','true','TRUE','yes','YES','0','false','FALSE','no','NO')},
             fields=(*state, 'action_required', 'origin_workspace', 'register_page', '_schedule_register',
                     'open_booking', 'schedule_selected', 'sort', 'view', 'page_size'))
    for field in ('status', 'cf_status'):
        code = normalized_schedule_status(state.get(field))
        if code and code != 'ALL' and code not in SCHEDULE_STATUS_LABELS:
            abort(400, description='Choose a valid Delivery Schedule status.')
    state['tab'] = normalize_schedule_tab(state)
    # Weakly held ORM instances can be collected between partitions. Uniquify
    # by permanent key so reusing an object address never drops a later line.
    bookings = db.session.execute(
        schedule_booking_export_statement(state=state, user=current_user).execution_options(stream_results=True, max_row_buffer=1000)
    ).scalars().unique(lambda booking: booking.id).yield_per(1000)

    headers = [
        "Booking Ref", "Operations ID", "PO Number", "Line Number", "NUPCO Code", "Item Code", "Product Name",
        "Area", "Type", "Booked Quantity", "Batch", "Delivery Date", "Remarks", "Stock Allocation Status", "Status", "Created Date", "Delivered Date", "Cancelled Date",
        "Cancellation Reason", "Transfer Out Ref", "Returned Quantity", "Return Status", "Return Ref(s)", "Invoice Number",
    ]

    def rows():
      from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries,reference_summary
      from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
      from .schedule_lifecycle_projection import evidence_by_keys
      for batch in bookings.partitions(100):
        summaries=invoice_reference_summaries(current_user,booking_ids=[booking.id for booking in batch])
        asn_ids = set(db.session.scalars(select(ASNBooking.id).where(
            ASNBooking.id.in_([booking.booking_header_id for booking in batch]))))
        schedule_keys = {}
        for booking in batch:
            parent = source_request(booking)
            schedule_keys[booking.id] = ('drq', parent.id) if parent is not None else (
                ('asn', booking.booking_header_id) if booking.booking_header_id in asn_ids else ('booking', booking.id))
        schedule_states = evidence_by_keys(list(set(schedule_keys.values())), user=current_user)
        # Establish the absence of physical activity as a set. Only pristine
        # lines can skip the stock/returns detail renderer. Transfer evidence,
        # replacements, booked batches and partial deliveries keep the entire
        # existing lineage and return calculation.
        from .stock_lifecycle import lifecycle
        fresh = {b.id:b for b in batch if b.status=='AWAITING_DELIVERY'
            and not b.transfer_out_id and not b.fulfillment_owner_booking_id
            and b.fulfillment_mode=='NORMAL' and not b.delivered_coverage_qty
            and not b.batch_allocations and not b.replacement_group}
        for movement in lifecycle.booking_lines(fresh.values()):
            owner = movement.operations_booking_id or (
                movement.replacement_pair.operations_booking_id if movement.replacement_pair else None)
            fresh.pop(owner, None)
        for booking in batch:
            invoices = summaries['bookings'].get(booking.id,reference_summary([]))
            if booking.id in fresh:
                line = booking.operations_entry
                item = booking.item or line.item
                payload = dict(invoices, booking_ref=booking.booking_ref, operations_id=line.id,
                    po_number=line.order.external_po_number, line_number=line.line_number,
                    nupco_code=item.nupco_code if item else '', item_code=item.item_code if item else line.item_code or '',
                    product_name=item.item_name if item else line.product_description or '',
                    area=line.area or '', type=line.type or '', booked_qty=int(booking.booked_qty), batch='—',
                    remarks=booking.remarks, allocation_status='Not Allocated', status=booking.status,
                    cancellation_reason=booking.cancellation_reason or '', transfer_ref='', returned_qty=0,
                    return_status='', return_refs=[])
            else:
                payload = _booking_payload(booking, include_line_tracking=False, invoice_summary=invoices)
            parent = source_request(booking)
            window = finalized_delivery_window(parent) if parent is not None else None
            # A DRQ date window stays one window, never daily booking rows. Keep
            # historical child dates stored as-is and ordinary booking exports.
            delivery = window["label"] if window else ("Not confirmed" if parent is not None else booking.delivery_date)
            yield (
                payload["booking_ref"], payload["operations_id"], payload["po_number"], payload["line_number"],
                payload["nupco_code"], payload["item_code"], payload["product_name"], payload["area"], payload["type"],
                payload["booked_qty"], payload["batch"], delivery, payload["remarks"], payload["allocation_status"],
                schedule_states.get(schedule_keys[booking.id], {}).get('status_label', _booking_export_status(payload["status"])),
                _booking_excel_datetime(booking.created_at), _booking_excel_datetime(booking.delivered_at), _booking_excel_datetime(booking.cancelled_at),
                payload["cancellation_reason"], payload["transfer_ref"], payload["returned_qty"], payload["return_status"], ", ".join(payload["return_refs"]), payload['invoice_numbers'],
            )

    output = xlsx_response_bytes(
        headers,
        rows(),
        report_name="Delivery Schedule Report",
        sheet_name="Delivery Schedule",
        filters={
            "Delivery Schedule View": {"pending": "Pending Delivery", "delivered": "Delivered / Partial",
                                       "returned": "Returned / Partial", "closed": "Cancelled / Not Delivered / Review"}[state['tab']],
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
            "Invoice Number": state["cf_invoice_number"] or None,
        },
        total_columns=["Booked Quantity"],
        extra_sheets=[{
            "name": "Delivery Requests",
            "headers": ["DRQ Reference", "Delivery Type", "Hospital / Destination", "Area", "Number of Breads", "Number of Meals", "Box Size",
                        "Requested Delivery", "Warehouse Confirmed Delivery", "Status", "Requested Lines",
                        "PO References", "Booking References", "Transfer Out References", "Invoice Number"],
            "rows": schedule_parent_export_rows(state=state, user=current_user),
            "note": "One row per canonical Delivery Request. The Delivery Schedule sheet preserves its operational booking-line history. Delivery windows are not expanded into daily schedules.",
            "text_columns": ["DRQ Reference", "PO References", "Booking References", "Transfer Out References", "Invoice Number"],
            "wrap_columns": ["Requested Delivery", "Warehouse Confirmed Delivery", "PO References", "Booking References", "Transfer Out References", "Invoice Number"],
        },{
            "name": "ASN Booking Parents",
            "headers": ["ASN Number","ASN Status","Delivery Date","Item Count","Line Count","PO References","ASN Quantity","Physical Booked Quantity","Allocated Quantity","Unallocated Quantity","Invoice Number"],
            "rows": schedule_asn_export_rows(state=state,user=current_user),
            "text_columns": ["ASN Number","PO References","Invoice Number"],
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
            guard_booking_action(booking, current_user, 'deliver', preparing=True)
        validate_booking_line(line, require_descriptive_fields=asn is None)
    except PermissionError:
        abort(403)
    except BookingValidationError as exc:
        return _delivery_action_error(exc, page=True)
    return redirect(url_for('customer_delivery.prepare', booking_header_id=booking.booking_header_id,
        booking_id=booking.id))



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
    if q and not any(q in str(value or "").casefold() for value in (item.item_code, item.nupco_code, item.nupco_shared_code, item.item_name)):
        return jsonify({"ok": True, "results": [], "page": 1, "per_page": 10, "total": 0, "start": 0, "end": 0, "has_prev": False, "has_next": False})
    batches = list(db.session.execute(active_batches_for_item_statement(item_id, today=business_today(), match_product=booking.fulfillment_mode=="NORMAL", actor=current_user)))
    total_available = sum(int(row.available_qty or 0) for row in batches)
    results = [] if total_available <= 0 else [{
        "item_id": str(item_id), "item_code": item.item_code, "nupco_code": item.nupco_code or "", "nupco_shared_code": item.nupco_shared_code or "", "item_name": item.item_name,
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
    batches = list(db.session.execute(active_batches_for_item_statement(item_id, today=business_today(), match_product=booking.fulfillment_mode=="NORMAL", actor=current_user)))
    inventory_ids = [int(row.inventory_id) for row in batches]
    rows = list(db.session.execute(active_locations_for_inventory_ids_statement(inventory_ids, today=business_today(), actor=current_user))) if inventory_ids else []
    return jsonify({"ok": True, "results": [{
        "allocation_id": str(row.allocation_id), "inventory_id": str(row.inventory_id), "inventory_ref": row.inventory_ref,
        "item_id": str(row.item_id), "item_code": row.item_code, "uom": "PCS" if row.source_unit == "H87" else row.source_unit, "nupco_code": row.nupco_code, "item_name": row.item_name,
        "batch": row.batch, "flavour":getattr(row, "flavour", None), "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
        "location_id": str(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
        "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)), "available_qty": int(row.available_qty), "recommended": idx == 0,
    } for idx, row in enumerate(rows) if int(row.available_qty or 0) > 0]})


@bp.get("/booked-qty/bookings/<int:booking_id>/stock/batches/<int:inventory_id>/locations")
@login_required
@booking_edit_required
def booking_stock_locations(booking_id: int, inventory_id: int):
    booking, required_item_id = _delivery_booking_and_item(booking_id)
    rows = list(db.session.execute(active_locations_for_inventory_ids_statement([inventory_id], today=business_today(), actor=current_user)))
    from ..items.stock_match import expand
    allowed = expand([required_item_id]) if booking.fulfillment_mode=="NORMAL" else {required_item_id}
    if any(int(row.item_id) not in allowed for row in rows):
        return _error("Inventory source does not belong to the Booking Item.", 400)
    return jsonify({"ok": True, "results": [{
        "allocation_id": str(row.allocation_id), "inventory_id": str(row.inventory_id), "inventory_ref": row.inventory_ref,
        "item_id": str(row.item_id), "item_code": row.item_code, "uom": "PCS" if row.source_unit == "H87" else row.source_unit, "nupco_code": row.nupco_code, "item_name": row.item_name,
        "batch": row.batch, "flavour":getattr(row, "flavour", None), "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
        "location_id": str(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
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
    rows = list(db.session.execute(active_locations_for_inventory_ids_statement(inventory_ids, today=business_today(), actor=current_user)))
    from ..items.stock_match import expand
    allowed = expand([required_item_id]) if booking.fulfillment_mode=="NORMAL" else {required_item_id}
    if any(int(row.item_id) not in allowed for row in rows):
        return _error("One or more selected Inventory sources do not belong to the Booking Item.", 400)
    groups = {str(value): [] for value in inventory_ids}
    for row in rows:
        groups.setdefault(str(int(row.inventory_id)), []).append({
            "allocation_id": str(row.allocation_id), "inventory_id": str(row.inventory_id), "inventory_ref": row.inventory_ref,
            "item_id": str(row.item_id), "item_code": row.item_code, "uom": "PCS" if row.source_unit == "H87" else row.source_unit, "nupco_code": row.nupco_code, "item_name": row.item_name,
            "batch": row.batch, "flavour":getattr(row, "flavour", None), "mfg_date": format_business_date(row.mfg_date), "exp_date": format_business_date(row.exp_date),
            "location_id": str(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location, "rack": row.rack, "level": row.level,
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
def delivery_schedule_controls(row, user):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.schedule_lifecycle import schedule_controls
    return schedule_controls(row, user)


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
    # The shared source-first preparation page performs the canonical request
    # scope checks. No header draft or physical action is created by this GET.
    return redirect(url_for('customer_delivery.prepare', request_id=request_id))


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


@bp.route('/booked-qty/bookings/<int:booking_id>/quantity', methods=['GET','POST'])
@login_required
def booking_quantity(booking_id):
    from . import booking_amendments
    if not 0 < booking_id <= 9223372036854775807:
        abort(404)
    try:
        if request.method == 'POST':
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                raise ValueError('Submit a booking correction.')
            result = booking_amendments.save(current_user,booking_id,payload)
            db.session.commit()
        else:
            result = booking_amendments.preview(current_user,booking_id)
        response=jsonify(ok=True,result=result)
        response.headers['Cache-Control']='private, no-store'
        return response
    except (ValueError, PermissionError, IntegrityError) as exc:
        db.session.rollback()
        if isinstance(exc, IntegrityError):
            return _error('The saved booking changed. Refresh and review the current quantities.',409)
        return _error(str(exc),403 if isinstance(exc,PermissionError) else 409)


@bp.post('/booked-qty/reviews/<int:review_id>')
@login_required
def booking_quantity_decision(review_id):
    from . import booking_amendments
    if not 0 < review_id <= 9223372036854775807:
        abort(404)
    try:
        payload=request.get_json(silent=True)
        decision=payload.get('decision') if isinstance(payload,dict) else None
        result=booking_amendments.decide(current_user,review_id,decision)
        db.session.commit()
        return jsonify(ok=True,result=result)
    except (ValueError, PermissionError, IntegrityError) as exc:
        db.session.rollback()
        if isinstance(exc, IntegrityError):
            return _error('The saved booking changed. Reload the request.',409)
        return _error(str(exc),403 if isinstance(exc,PermissionError) else 409)

