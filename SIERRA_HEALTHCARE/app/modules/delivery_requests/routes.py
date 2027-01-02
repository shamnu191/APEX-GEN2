from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

import json
from uuid import uuid4
from io import BytesIO
from datetime import date

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, operations_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import operations_delivery_request_view
from .listing import request_card_rows
from . import po_submission
from .facilities import display as request_facility
from SIERRA_HEALTHCARE.app.modules.delivery_requests.comparison import proposal_comparison, requester_comparison
from SIERRA_HEALTHCARE.app.modules.delivery_requests.suggestions import current_suggestions
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DELIVERY_REQUEST_REVISION, OFFER_STATUS_CHANGES_REQUESTED,
    DELIVERY_REQUEST_AWAITING_RESPONSE, DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DELIVERY_REQUEST_CANCELLED, DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED,
    DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE,
    DELIVERY_REQUEST_STATUS_LABELS, OFFER_STATUS_AWAITING_RESPONSE, OFFER_STATUS_ACCEPTED, OFFER_STATUS_REJECTED,
    OFFER_STATUS_UNABLE_TO_SUPPLY, REQUEST_MODE_ORIGINAL_ONLY,
    REQUEST_MODE_REPLACEMENT_ALLOWED, REQUEST_TYPE_PO_DELIVERY, REQUEST_TYPE_PRIVATE, REQUEST_TYPE_CELIAC,
    DeliveryRequest, DeliveryRequestLine, current_cycle_offer,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import (
    available_delivery_request_pos_statement,
    delivery_request_by_id_statement,
    operations_delivery_request_by_id_statement,
    operations_delivery_request_statement,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import DeliveryRequestValidationError, create_delivery_request, create_private_delivery_request, delivery_line_availability
from SIERRA_HEALTHCARE.app.modules.delivery_requests.pdf import build_delivery_request_summary_pdf, delivery_request_summary_filename
from SIERRA_HEALTHCARE.app.modules.delivery_requests.offer_services import (
    can_respond_to_warehouse_request, request_warehouse_changes, DeliveryRequestOfferError, cancel_delivery_request, create_warehouse_offer, expire_delivery_request_offers, respond_to_warehouse_offer,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.delivery_requests.workflow_notifications import emit_event, emit_permission_event, warnings as communication_warnings
from SIERRA_HEALTHCARE.app.modules.delivery_requests.warehouse_rejection import can_warehouse_reject
from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import (
    active_batches_for_item_statement,
    active_item_lookup_statement,
    active_locations_for_inventory_ids_statement,
    transferable_supplier_lookup_statement,
)
from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import bookable_operations_lines_statement
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine, SalesArea
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from .stock_visibility import can_view_request_stock

bp = Blueprint("delivery_requests", __name__, url_prefix="/delivery-requests", template_folder="templates")


@bp.before_request
def returned_request_read_only():
    # Scope and module access precede status disclosure. The canonical mutation
    # services recheck under their locks; this also covers stale auxiliary forms.
    identity=(request.view_args or {}).get('request_id')
    if request.method not in ('POST','PUT','PATCH','DELETE') or not identity or not current_user.is_authenticated:return
    if request.endpoint in ('delivery_requests.warehouse_draft_summary_pdf', 'delivery_requests.preparation_summary_pdf'):return
    warehouse=module_permissions(current_user,'warehouse_delivery_requests')
    requester=module_permissions(current_user,'operations_delivery_request')
    if not (warehouse.view or requester.view):return
    query=delivery_request_by_id_statement(identity,user=current_user) if warehouse.view else operations_delivery_request_by_id_statement(identity,user=current_user)
    row=db.session.scalars(query).unique().one_or_none()
    if row is not None:
        from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle, RETURNED_MESSAGE
        if lifecycle.request_returned(row):
            db.session.rollback()
            return jsonify(ok=False,error=RETURNED_MESSAGE,message=RETURNED_MESSAGE),409


@bp.after_request
def private_request_preview_response(response):
    if request.endpoint in {
        'delivery_requests.request_from_sales_po', 'delivery_requests.po_request_page',
        'delivery_requests.create_request', 'delivery_requests.lookup_operations_po_lines',
        'delivery_requests.lookup_operations_pos', 'delivery_requests.asn_request_page',
        'delivery_requests.asn_direct', 'delivery_requests.asn_coordinator', 'delivery_requests.asn_forward',
        'delivery_requests.asn_queue', 'delivery_requests.asn_detail', 'delivery_requests.asn_stock',
        'delivery_requests.asn_lookup', 'delivery_requests.asn_gl', 'delivery_requests.asn_excel', 'delivery_requests.asn_submit',
        'delivery_requests.private_request_page', 'delivery_requests.create_private_request',
        'delivery_requests.celiac_request_page', 'delivery_requests.lookup_intake_hospitals',
        'delivery_requests.lookup_intake_orders',
        'delivery_requests.lookup_private_items',
        'delivery_requests.edit_stock_response', 'delivery_requests.stock_response_data',
        'delivery_requests.stock_response_stock', 'delivery_requests.validate_replacement_stock', 'delivery_requests.lookup_celiac_pos',
        'delivery_requests.preparation_summary_pdf',
        'delivery_requests.lookup_celiac_po_lines', 'delivery_requests.select_celiac_po',
    }:
        response.headers['Cache-Control'] = 'private, no-store'
        response.vary.add('Cookie')
    if request.endpoint in {"delivery_requests.request_details", "delivery_requests.operations_request_details"}:
        response.headers["Cache-Control"] = "private, no-store"
        response.vary.add("Cookie")
        if request.headers.get("X-APEX-Preview") == "record" and response.status_code == 200:
            response.headers["X-APEX-Preview-Record"] = f"drq:{request.view_args['request_id']}"
            response.headers["X-APEX-Workspace"] = "healthcare"
    return response


from .delivery_timing import requested_delivery_input, delivery_timing_payload, finalized_delivery_window
from .coverage import delivery_response_coverage
from .presentation import delivery_request_presenter, response_is_public, public_request_comparison
from .lifecycle import delivery_lifecycle, delivery_status_presentation, request_status_options


@bp.app_context_processor
def delivery_timing_template_context():
    from flask import g
    if getattr(g, "rendering_launcher", False):
        # The standalone launcher has no delivery timer or operational alert controls.
        return {}
    from .attention import client_config
    return {"request_stock_visible": can_view_request_stock,
            "delivery_attention_config": client_config(current_user),
            "current_cycle_offer": current_cycle_offer,
            "delivery_timing_payload": delivery_timing_payload,
            "finalized_delivery_window": finalized_delivery_window,
            "delivery_response_coverage": delivery_response_coverage,
            "request_facility": request_facility,
            "delivery_request_presenter": delivery_request_presenter,
            "delivery_lifecycle": delivery_lifecycle, "delivery_status_presentation": delivery_status_presentation}


def _require_order_tracking_edit() -> None:
    """Authorize Request for Delivery without weakening Sales Orders row scope.

    Legacy Staff/Admin access through Sales Orders Edit remains valid. Sales
    accounts may use the dedicated Operations Delivery Request Edit capability,
    but they must still have Sales Orders View so the workflow cannot grant
    access to Operations data by itself.
    """
    order_permissions = module_permissions(current_user, "operations_order_tracking")
    request_permissions = module_permissions(current_user, "operations_delivery_request")
    if not order_permissions.view or not (order_permissions.edit or request_permissions.edit):
        abort(403)


def _expire_due_offers(*, request_id: int | None = None) -> int:
    """Finalize only an explicitly opened response; the scheduler drains due work.

    List/search reads use deadline-aware reservation predicates and never run a
    global maintenance batch. Selected-response actions keep their atomic guard.
    """
    if request_id is None:
        return 0
    try:
        count = expire_delivery_request_offers(request_id=request_id, limit=1)
        if count:
            db.session.commit()
        return count
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Delivery Request hold expiry failed request_id=%s", request_id)
        raise


def _warehouse_edit_required() -> None:
    from SIERRA_HEALTHCARE.app.independent.database import target
    permissions = module_permissions(current_user, "warehouse_delivery_requests")
    if (target() != "healthcare" or not current_user.is_active or current_user.access_status != "ACTIVE"
            or not permissions.view or not permissions.edit):
        abort(403)


def _offer_line_map(row) -> dict[int, object]:
    if row is None or current_cycle_offer(row) is None:
        return {}
    return {int(line.delivery_request_line_id): line for line in row.offer.lines}


@bp.app_template_global()
def delivery_po_context(row):
    from .po_context import delivery_po_context as build_context
    return build_context(row)


@bp.get("/operations/new")
@login_required
def request_page():
    """Request-for-Delivery type landing page."""
    _require_order_tracking_edit()
    # A form restored after an older server validation error lives here.
    if po_submission.CHECK in request.headers:
        return po_submission.receipt()
    return render_template("delivery_requests/request_type.html", return_url=url_for("operations.order_tracking"))


@bp.get("/operations/po/new")
@login_required
def po_request_page():
    _require_order_tracking_edit()
    if po_submission.CHECK in request.headers:
        return po_submission.receipt()
    return render_template(
        "delivery_requests/request.html", submission_key=str(uuid4()),
        return_url=url_for("delivery_requests.request_page"),
    )


@bp.route('/operations/po/<int:po_id>/request', methods=['GET','POST'])
@login_required
def request_from_sales_po(po_id):
    """Infer the type from canonical PO lines; never trust a browser type/PO label."""
    _require_order_tracking_edit()
    if request.method == 'GET' and po_submission.CHECK in request.headers:
        return po_submission.receipt(po_id)
    from .direct_po import direct_po_context, resolve_sales_po
    from .services import _normalize_requested_lines
    order, lines, is_celiac = resolve_sales_po(po_id, current_user)
    from .return_navigation import sales_return_url
    return_url = sales_return_url(po_id)
    if is_celiac:
        # The dedicated intake owns Celiac fields and optional item selection.
        # Old links are safe; forged ordinary POSTs never create a request.
        target = url_for("delivery_requests.celiac_request_page")
        areas = {line.area_id for line in lines if line.area_id}
        if len(areas) == 1:
            target = url_for("delivery_requests.celiac_request_page", area_id=next(iter(areas)))
        if request.method == "POST":
            abort(409, description="Celiac POs must use the dedicated Celiac Delivery Request workflow.")
        return redirect(target)
    if request.method == 'POST':
        if 'request_key' in request.form:
            return po_submission.submit(order)
        try:
            mode = str(request.form.get('request_mode') or '')
            if mode not in (REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED):
                raise DeliveryRequestValidationError('Choose Yes or No for Replacement Allowed.')
            selected = request.form.getlist('line_ids')
            if len(set(selected)) != len(selected):
                raise DeliveryRequestValidationError('Select each PO line only once.')
            wanted = _normalize_requested_lines({key:request.form.get('required_qty_'+key,'') for key in selected})
            created = create_delivery_request(requested_lines=wanted,requested_by_user=current_user,
                po_number=order.external_po_number,operations_order_id=po_id,request_mode=mode,remarks=request.form.get('remarks'),
                delivery_location=request.form.get('delivery_location'),
                requested_delivery=requested_delivery_input(request.form))
            flash(f'Delivery Request {created.request_ref} submitted for Delivery Request Approval.','success')
            return redirect(return_url)
        except DeliveryRequestValidationError as exc:
            db.session.rollback()
            flash(str(exc),'error')
            form_values = dict(request.form)
            form_values['line_ids'] = request.form.getlist('line_ids')
            form_values['restored_po_number'] = order.external_po_number
            return render_template('delivery_requests/request.html', submission_key=str(uuid4()), direct_po=direct_po_context(po_id,current_user),
                form_values=form_values, return_url=return_url, sales_return_url=return_url), 400
        except Exception:
            db.session.rollback()
            raise
    context = direct_po_context(po_id,current_user)
    return render_template('delivery_requests/request.html', submission_key=str(uuid4()),direct_po=context,
        return_url=return_url, sales_return_url=return_url)


def _celiac_form_token():
    return URLSafeTimedSerializer(business_signing_key(), salt="celiac-intake").dumps(
        {"user_id": str(current_user.id), "key": str(uuid4())})


@bp.get("/operations/celiac/new")
@login_required
def celiac_request_page():
    _require_order_tracking_edit()
    from .celiac import authorized_area_statement
    from apex_runtime.overlap import stage
    if stage() != "bridge":
        return render_template("delivery_requests/celiac_request.html", form_token=_celiac_form_token(),
            hospital_first=True, return_url=url_for("delivery_requests.request_page"))
    has_areas = db.session.scalar(authorized_area_statement(current_user).limit(1)) is not None
    from SIERRA_HEALTHCARE.app.modules.operations.models import SalesArea
    initial_area = None
    selected = request.args.get('area_id', type=int)
    if selected:
        area = db.session.scalar(authorized_area_statement(current_user).where(SalesArea.id == selected))
        if area:
            initial_area = {'id': str(area.id), 'name': area.name}
    return render_template("delivery_requests/celiac_request.html", form_token=_celiac_form_token(),
        has_areas=has_areas, initial_area=initial_area, return_url=url_for("delivery_requests.request_page"))


@bp.get("/operations/celiac/areas")
@login_required
def lookup_celiac_areas():
    _require_order_tracking_edit()
    from .celiac import authorized_area_statement
    page_obj = paginate(authorized_area_statement(current_user, search=request.args.get("q", "")),
                        request.args.get("page", 1, type=int))
    return jsonify(ok=True, items=[{"id": str(row.id), "text": row.name} for row in page_obj.items],
                   page=page_obj.page, pages=page_obj.pages, total=page_obj.total, has_more=page_obj.has_next)


@bp.get("/operations/celiac/hospitals")
@login_required
def lookup_intake_hospitals():
    _require_order_tracking_edit()
    from apex_runtime.overlap import stage
    from .celiac_selection import hospitals
    if stage() == "bridge":
        abort(404)
    page = paginate(hospitals(current_user, request.args.get('q', '')), request.args.get('page', 1, type=int))
    return jsonify(ok=True, items=[{'id': str(h.id), 'text': h.name, 'area_id': str(h.area_id),
        'area_name': h.area.name} for h in page.items],
        page=page.page, pages=page.pages, total=page.total, has_more=page.has_next)


@bp.get("/operations/celiac/sales-pos")
@login_required
def lookup_intake_orders():
    _require_order_tracking_edit()
    from apex_runtime.overlap import stage
    from .celiac_selection import hospital_for, choices
    if stage() == "bridge":
        abort(404)
    try:
        hospital = hospital_for(current_user, request.args.get('hospital_id'))
    except DeliveryRequestValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, **choices(current_user, hospital, request.args.get('q', ''),
                                       request.args.get('page', 1, type=int)))


@bp.post("/operations/celiac/new")
@login_required
def create_celiac_request():
    _require_order_tracking_edit()
    from .celiac import create_celiac_request as create_intake
    payload = (request.get_json(silent=True) or {}) if request.is_json else request.form
    try:
        try:
            token = URLSafeTimedSerializer(business_signing_key(), salt="celiac-intake").loads(
                str(payload.get("form_token", "")), max_age=86400)
            if not isinstance(token, dict) or token.get("user_id") != str(current_user.id):
                raise BadSignature("Wrong requester")
        except (BadSignature, SignatureExpired):
            raise DeliveryRequestValidationError("This request form expired or is invalid. Reload the Celiac form and try again.") from None
        row = create_intake(requested_by_user=current_user, area_id=payload.get("area_id"),
            delivery_source=payload.get("delivery_source"), hospital_id=payload.get("hospital_id"), po_id=payload.get("po_id"), po_choice=payload.get("po_choice"),
            hospital_name=payload.get("hospital_name"), number_of_breads=payload.get("number_of_breads"),
            number_of_meals=payload.get("number_of_meals"),
            replacement_allowed=payload.get("replacement_allowed"), box_size=payload.get("box_size"), submission_key=token.get("key"),
            remarks=payload.get("remarks"), delivery_location=payload.get("delivery_location"), requested_delivery=requested_delivery_input(payload))
        db.session.commit()
    except DeliveryRequestValidationError as exc:
        db.session.rollback()
        if request.is_json:
            return jsonify(ok=False, error=str(exc)), 400
        flash(str(exc), "error")
        from apex_runtime.overlap import stage
        if stage() != "bridge":
            return render_template("delivery_requests/celiac_request.html", form_token=_celiac_form_token(),
                hospital_first=True, form_values=dict(payload), return_url=url_for("delivery_requests.request_page")), 400
        from .celiac import authorized_area_statement
        areas = authorized_area_statement(current_user)
        has_areas = db.session.scalar(areas.limit(1)) is not None
        initial_area = None
        area_id = str(payload.get('area_id') or '')
        if area_id.isdigit() and len(area_id) <= 19 and 0 < int(area_id) <= 9223372036854775807:
            area = db.session.scalar(areas.where(SalesArea.id == int(area_id)))
            if area is not None:
                initial_area = {'id': str(area.id), 'name': area.name}
        return render_template("delivery_requests/celiac_request.html", form_token=_celiac_form_token(),
            has_areas=has_areas, initial_area=initial_area, form_values=dict(payload),
            return_url=url_for("delivery_requests.request_page")), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Celiac request creation failed user_id=%s", current_user.id)
        if request.is_json:
            return jsonify(ok=False, error="Unable to save the Celiac request. Please refresh before retrying."), 500
        flash("Unable to save the Celiac request. Please refresh before retrying.", "error")
        return redirect(url_for("delivery_requests.celiac_request_page"))
    target = url_for("delivery_requests.operations_request_details", request_id=row.id)
    if request.is_json:
        return jsonify(ok=True, request_id=str(row.id), request_ref=row.request_ref, redirect=target)
    flash(f"Celiac Delivery Request {row.request_ref} submitted for Delivery Request Approval.", "success")
    return redirect(target if module_permissions(current_user, "operations_delivery_request").view else url_for("operations.order_tracking"))


def _celiac_warehouse_request(request_id):
    _warehouse_edit_required()
    row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if row is None or not row.is_celiac:
        abort(404)
    if row.delivery_source=='NOTE':
        abort(409,description='Use Warehouse Delivery Note selection.')
    return row


def _celiac_po_dict(value, area_name):
    return {"id": str(value["id"]), "text": value["po_number"], "po_number": value["po_number"],
            "po_date": value["po_date"].isoformat() if value["po_date"] else None,
            "status": "Eligible", "area_name": area_name, "line_count": int(value["line_count"])}


@bp.get("/<int:request_id>/celiac/pos")
@login_required
def lookup_celiac_pos(request_id):
    row = _celiac_warehouse_request(request_id)
    from .celiac import eligible_celiac_pos_statement
    stmt = eligible_celiac_pos_statement(row, search=request.args.get("q", "")).where(operations_cost_visibility_predicate(current_user))
    total = int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    pages = max(1, (total + 9) // 10)
    page = max(1, request.args.get("page", 1, type=int) or 1)
    page = page if page <= pages else 1
    items = [_celiac_po_dict(p, row.celiac_area_name) for p in db.session.execute(stmt.limit(10).offset((page-1)*10)).mappings()]
    return jsonify(ok=True, items=items,
        results=[{"id": value["id"], "po_number": value["po_number"], "label": value["text"]} for value in items],
        total=total, page=page, pages=pages, has_more=page < pages)


@bp.get("/<int:request_id>/celiac/po-lines")
@login_required
def lookup_celiac_po_lines(request_id):
    row = _celiac_warehouse_request(request_id)
    from .celiac import celiac_po_plan
    from .group_rules import positive_int64
    try:
        po_id = positive_int64(request.args.get("po_id"), "Purchase Order")
        plan = celiac_po_plan(row, po_id, actor_user=current_user)
    except (ValueError, DeliveryRequestValidationError) as exc:
        return jsonify(ok=False, error=str(exc)), 400
    # A DRQ's requested lines are a single continuous collection. Search is a
    # client-side find/highlight action and never excludes invalid or zero stock.
    items = [{key: value for key, value in line.items() if key != "entry"} for line in plan]
    response = jsonify(ok=True, items=items, page=1, pages=1, total=len(items), has_more=False,
        invalid_count=sum(bool(line.get("error")) for line in items), box_size=row.box_size,
        number_of_meals=str(row.number_of_meals or 0),
        number_of_breads=str(row.number_of_breads) if row.number_of_breads is not None else None)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.route("/<int:request_id>/celiac/select-po", methods=["GET", "POST"])
@login_required
def select_celiac_po(request_id):
    _warehouse_edit_required()
    if request.method=='POST' and request.form.get('bind_note')=='1':
        from ..celiac_notes.assignment import assign
        try:
            assign(request_id,current_user,request.form)
            db.session.commit()
        except (ValueError,DeliveryRequestOfferError,IntegrityError) as exc:
            db.session.rollback()
            return jsonify(ok=False,error='The request changed. Review the note again.' if isinstance(exc,IntegrityError) else str(exc)),409
        return jsonify(ok=True,redirect=url_for('delivery_requests.edit_stock_response',request_id=request_id))

    _celiac_warehouse_request(request_id)
    if request.method == "POST":
        # Previously open clients cannot persist preparation through the former
        # intermediate selector. The canonical selection service is still used
        # within the final response transaction.
        return jsonify(ok=False, error="Select the Celiac PO in Stock Response preparation. It is saved only when Send Warehouse Response succeeds."), 409
    return redirect(url_for("delivery_requests.edit_stock_response", request_id=request_id,
        return_to=_warehouse_return_url()))


@bp.get("/operations/private/new")
@login_required
def private_request_page():
    _require_order_tracking_edit()
    return _private_request_form()


def _private_request_form(form_values=None):
    """Restore only visible canonical Item labels after a controlled form error."""
    show_stock = can_view_request_stock(current_user)
    supplier_rows = db.session.execute(
        select(Supplier).where(Supplier.is_active.is_(True)).order_by(Supplier.name.asc(), Supplier.id.asc())
    ).scalars().all()
    item_type_rows = db.session.execute(
        select(ItemType).where(ItemType.is_active.is_(True)).order_by(ItemType.name.asc(), ItemType.id.asc())
    ).scalars().all()
    initial_items = []
    if form_values:
        try:
            posted = json.loads(form_values.get('request_items_json', '[]'))
        except (TypeError, ValueError):
            posted = []
        requested = {}
        if isinstance(posted, list):
            for value in posted[:100]:
                if not isinstance(value, dict):
                    continue
                key = str(value.get('item_id') or '')
                if key.isdigit() and len(key) <= 19 and 0 < int(key) <= 9223372036854775807:
                    requested.setdefault(int(key), str(value.get('quantity') or value.get('requested_qty') or ''))
        if requested:
            rows = db.session.execute(select(Item, Supplier.name).join(Supplier, Supplier.id == Item.supplier_id)
                .join(ItemType, ItemType.id == Item.item_type_id)
                .where(Item.id.in_(requested), Item.is_active.is_(True), Supplier.is_active.is_(True),
                    ItemType.is_active.is_(True), item_cost_visibility_predicate(current_user))).all()
            by_id = {int(item.id): (item, supplier) for item, supplier in rows}
            from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
            available = {int(stock.item_id): str(stock.available_qty or 0)
                         for stock in db.session.execute(available_by_item_statement(by_id))} if by_id else {}
            for key, quantity in requested.items():
                if key not in by_id:
                    continue
                item, supplier = by_id[key]
                initial_items.append({'item_id': str(key), 'id': str(key), 'item_code': item.item_code,
                    'nupco_code': item.nupco_code or '', 'nupco_shared_code': item.nupco_shared_code or '', 'item_name': item.item_name,
                    'supplier_name': supplier, 'requested_qty': quantity, 'quantity': quantity,
                    **({'eligible_available_qty': available.get(key, '0')} if show_stock else {})})
    return render_template(
        "delivery_requests/private_request.html", suppliers=supplier_rows, item_types=item_type_rows,
        form_values=form_values or {}, initial_private_items=initial_items,
        return_url=url_for("delivery_requests.request_page"),
    )


@bp.get("/operations/private/items")
@login_required
def lookup_private_items():
    """Committed Item Master search for PRIVATE requests; never preloads all Items."""
    _require_order_tracking_edit()
    q = str(request.args.get("q", "") or "").strip()
    supplier_id = request.args.get("supplier_id", type=int)
    item_type_id = request.args.get("item_type_id", type=int)
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = 10
    if not (q or supplier_id or item_type_id):
        return jsonify({"ok": True, "search_required": True, "results": [], "page": 1, "pages": 1, "total": 0})
    stmt = (
        select(
            Item.id, Item.item_code, Item.nupco_code, Item.nupco_shared_code, Item.item_name, Item.item_type, Item.item_type_id,
            Supplier.id.label("supplier_id"), Supplier.name.label("supplier_name"),
            func.count().over().label("total_count"),
        )
        .join(Supplier, Supplier.id == Item.supplier_id)
        .join(ItemType, ItemType.id == Item.item_type_id)
        .where(Item.is_active.is_(True), Supplier.is_active.is_(True), ItemType.is_active.is_(True), item_cost_visibility_predicate(current_user))
    )
    if supplier_id:
        stmt = stmt.where(Item.supplier_id == int(supplier_id))
    if item_type_id:
        stmt = stmt.where(Item.item_type_id == int(item_type_id))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))
    rows = db.session.execute(
        stmt.order_by(Item.item_name.asc(), Item.item_code.asc(), Item.id.asc())
        .limit(per_page).offset((page - 1) * per_page)
    ).all()
    if not rows and page > 1:
        page = 1
        rows = db.session.execute(
            stmt.order_by(Item.item_name.asc(), Item.item_code.asc(), Item.id.asc()).limit(per_page)
        ).all()
    total = int(rows[0].total_count or 0) if rows else 0
    pages = max(1, (total + per_page - 1) // per_page)
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
    available = {int(stock.item_id): str(stock.available_qty or 0)
                 for stock in db.session.execute(available_by_item_statement([row.id for row in rows]))} if rows else {}
    show_stock = can_view_request_stock(current_user)
    return jsonify({
        "ok": True, "page": page, "pages": pages, "per_page": per_page, "total": total,
        "results": [{
            "item_id": str(row.id), "item_code": row.item_code, "nupco_code": row.nupco_code or "", "nupco_shared_code": row.nupco_shared_code or "",
            "item_name": row.item_name, "item_type": row.item_type, "item_type_id": str(row.item_type_id),
            "supplier_id": str(row.supplier_id), "supplier_name": row.supplier_name,
            **({'eligible_available_qty': available.get(int(row.id), '0')} if show_stock else {}),
        } for row in rows],
    })


@bp.post("/operations/private/new")
@login_required
def create_private_request():
    _require_order_tracking_edit()
    try:
        raw_items = request.form.get("request_items_json", "")
        try:
            requested_items = json.loads(raw_items)
        except (TypeError, ValueError, json.JSONDecodeError):
            raise DeliveryRequestValidationError("Private / Cash request Items are invalid. Refresh and try again.") from None
        created = create_private_delivery_request(
            requested_by_user=current_user,
            requested_items=requested_items,
            replacement_allowed=request.form.get("replacement_allowed"),
            remarks=request.form.get("remarks"),
            delivery_location=request.form.get("delivery_location"),
            requested_delivery=requested_delivery_input(request.form),
        )
    except DeliveryRequestValidationError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return _private_request_form(dict(request.form)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Private Delivery Request creation failed user_id=%s", current_user.id)
        flash("Unable to create Private Delivery Request. Nothing was saved.", "error")
        return redirect(url_for("delivery_requests.private_request_page"))
    flash(f"Private Delivery Request {created.request_ref} submitted for Delivery Request Approval.", "success")
    return redirect(url_for("delivery_requests.operations_request_details", request_id=int(created.id)))


@bp.get("/operations/lookup-pos")
@login_required
def lookup_operations_pos():
    """Paginated Available Purchase Orders selector within exact Operations scope.

    Search is committed by the caller (Enter/Search); this endpoint performs no
    client-side preload/filtering and returns at most ten summarized POs.
    """
    _require_order_tracking_edit()
    _expire_due_offers()
    q = str(request.args.get("q", "") or "").strip()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = 10
    stmt = available_delivery_request_pos_statement(user=current_user, search=q)
    from .queries import selector_page
    rows = db.session.execute(selector_page(stmt,page,per_page)).mappings().all()
    total = int(rows[0]['total']) if rows else 0
    pages = max(1,(total+per_page-1)//per_page)
    if page>pages:
        page=1

    def summary_value(value, count, *, kind: str):
        distinct_count = int(count or 0)
        if distinct_count <= 0:
            return "—"
        if distinct_count > 1:
            return f"{distinct_count} Hospitals" if kind == "hospital" else "Multiple"
        text = str(value or "").strip()
        return text or "—"

    results = [{
        "operations_order_id": int(row["operations_order_id"]),
        "po_number": str(row["po_number"] or ""),
        "area": summary_value(row["area_value"], row["area_count"], kind="area"),
        "hospital": summary_value(row["hospital_value"], row["hospital_count"], kind="hospital"),
        "type": summary_value(row["type_value"], row["type_count"], kind="type"),
        "total_qty": int(row["total_qty"] or 0),
        "remaining_qty": int(row["remaining_qty"] or 0),
        "requestable_qty": int(row["requestable_qty"] or 0),
    } for row in rows]
    return {
        "ok": True,
        "results": results,
        "pagination": {
            "page": page,
            "pages": pages,
            "per_page": per_page,
            "total": total,
            "has_prev": page > 1,
            "has_next": page < pages,
        },
        "search": q,
    }


@bp.get("/operations/lookup-po-lines")
@login_required
def lookup_operations_po_lines():
    """Load every remaining Operations line for one exact authorized PO."""
    _require_order_tracking_edit()
    _expire_due_offers()
    po_number = str(request.args.get("po_number", "") or "").strip()
    if not po_number:
        return {"ok": False, "error": "Select a PO Number first."}, 400
    from ..operations.models import OperationsOrder
    from ..operations.line_ordering import po_line_ordering
    from .queries import ordinary_request_lines
    from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids
    from .direct_po import request_line_projection
    from .po_context import context_for_entries
    lines = db.session.scalars(ordinary_request_lines(current_user).where(
        OperationsOrder.external_po_number==po_number).options(
        joinedload(OperationsOrderLine.order),joinedload(OperationsOrderLine.item))
        .order_by(*po_line_ordering())).unique().all()
    snapshots = preparation_quantity_snapshots_by_line_ids([line.id for line in lines]) if lines else {}
    lines = [line for line in lines if line.id in snapshots and snapshots[line.id].canonical_bookable_qty>0]
    results = request_line_projection(lines,current_user, snapshots=snapshots)
    if not results:
        return {"ok": False, "error": "This PO has no requestable Lines available to your account."}, 404
    return {"ok": True, "po_number": po_number, "results": results, "po_summary": context_for_entries(line.id for line in lines)}


@bp.post("/operations/new")
@login_required
def create_request():
    _require_order_tracking_edit()
    if 'request_key' in request.form:
        return po_submission.submit()
    selected_po = str(request.form.get("po_number", "") or "").strip()
    selected = request.form.getlist("line_ids")
    requested_lines = {
        raw_id: request.form.get(f"required_qty_{raw_id}", "")
        for raw_id in selected
    }
    try:
        created = create_delivery_request(
            requested_lines=requested_lines,
            requested_by_user=current_user,
            remarks=request.form.get("remarks"),
            po_number=selected_po,
            request_mode=request.form.get("request_mode"),
            delivery_location=request.form.get("delivery_location"),
            requested_delivery=requested_delivery_input(request.form),
        )
    except DeliveryRequestValidationError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        form_values = dict(request.form)
        form_values['line_ids'] = request.form.getlist('line_ids')
        form_values['restored_po_number'] = selected_po
        return render_template('delivery_requests/request.html', submission_key=str(uuid4()), form_values=form_values,
            return_url=url_for('delivery_requests.request_page')), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Delivery Request creation failed for PO-first Operations selection user_id=%s po=%s line_ids=%s",
            current_user.id,
            selected_po,
            selected,
        )
        flash("Unable to create Delivery Request. Nothing was saved. The server error was logged for diagnosis.", "error")
        return redirect(url_for("delivery_requests.po_request_page"))
    flash(f"Delivery Request {created.request_ref} submitted for Delivery Request Approval.", "success")
    if module_permissions(current_user, "operations_delivery_request").view:
        return redirect(url_for("delivery_requests.operations_requests"))
    return redirect(url_for("operations.order_tracking"))


def _requested_date_end():
    raw=str(request.args.get('requested_date_to') or request.args.get('requested_date') or '').strip()
    if not raw:return None
    try:return date.fromisoformat(raw)
    except ValueError:abort(400,description='Choose a valid requested date range.')


def _operations_request_filters():
    raw_date = str(request.args.get("requested_date") or request.args.get("requested_date_to") or "").strip()
    try:
        requested_date = date.fromisoformat(raw_date) if raw_date else None
        if date.max in (requested_date, _requested_date_end()):
            abort(400, description="Choose a valid requested date range.")
    except ValueError:
        abort(400, description="Choose a valid requested date range.")
    return {
        "q": str(request.args.get("q", "") or "").strip(),
        "request_ref": str(request.args.get("request_ref", "") or "").strip(),
        "order_ref": str(request.args.get("order_ref", "") or "").strip(),
        "requester": str(request.args.get("requester", "") or "").strip(),
        "salesman": str(request.args.get("salesman", "") or "").strip(),
        "supervisor": str(request.args.get("supervisor", "") or "").strip(),
        "status": str(request.args.get("status", "") or "").strip().upper(),
        "request_type": str(request.args.get("request_type", "") or "").strip().upper(),
        "requested_date": raw_date,
        "requested_date_to": request.args.get("requested_date_to",raw_date),
        "requested_date_value": requested_date,
    }


@bp.get("/operations/status")
@login_required
def operations_requests():
    if not module_permissions(current_user, "operations_delivery_request").view:
        abort(403)
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import delivery_facets
        return delivery_facets(current_user, warehouse=False)
    if '_choice' not in request.args:
        _expire_due_offers()
    page = request.args.get("page", 1, type=int)
    filters = _operations_request_filters()
    stmt = operations_delivery_request_statement(
        user=current_user,
        q=filters["q"],
        request_ref=filters["request_ref"],
        order_ref=filters["order_ref"],
        requester=filters["requester"],
        salesman=filters["salesman"],
        supervisor=filters["supervisor"],
        status=filters["status"] if "_choice" in request.args else "",
        request_type=filters["request_type"],
        requested_date=filters["requested_date_value"],
        requested_date_to=_requested_date_end(),
        timezone_name=current_app.config["APP_TIMEZONE"],
        include_details=False,
    )
    if request.args.get('attention') == 'sales':
        from .attention import actionable_predicate
        stmt = stmt.where(actionable_predicate(current_user, 'sales'))
    from . import facilities
    if '_choice' in request.args:
        if request.args['_choice'] != 'facility_name':
            abort(400)
        from .stages import staged
        return facilities.choices(staged(stmt), current_user, request.args, requester=True)
    filters['facility_name'] = facilities.selections(request.args, 'facility_name')
    stmt = facilities.filter_requests(stmt, current_user, filters, requester=True)
    from .register_page import register_page
    page_obj, retained = register_page(stmt, filters, page)
    rows = request_card_rows(current_user, page_obj.items, projected=True)
    return render_template(
        "delivery_requests/operations_list.html",
        retained_request=retained,
        request_page=page_obj,
        rows=rows,
        filters={key: value for key, value in filters.items() if key != "requested_date_value"},
        status_options=request_status_options(),
        delivery_request_permissions=module_permissions(current_user, "operations_delivery_request"),
    )


@bp.get("/operations/status/<int:request_id>")
@login_required
def operations_request_details(request_id: int):
    if not module_permissions(current_user, "operations_delivery_request").view:
        abort(403)
    if not 0 < request_id <= 9223372036854775807:
        abort(404)
    _expire_due_offers(request_id=request_id)
    row = db.session.execute(
        operations_delivery_request_by_id_statement(request_id, user=current_user)
    ).scalar_one_or_none()
    if row is None:
        abort(404)
    scoped = operations_delivery_request_view(current_user, row, scope=scope_for_user(current_user))
    if not scoped.lines and not (row.is_celiac and not row.lines):
        abort(404)
    offer_map = _offer_line_map(row) if response_is_public(row) else {}
    request_permissions = module_permissions(current_user, "operations_delivery_request")
    is_requester_or_admin = (int(row.requested_by_user_id) == int(current_user.id) or bool(current_user.is_admin)) and len(scoped.lines) == len(row.lines)
    can_respond = bool(
        row.offer is not None
        and row.status == DELIVERY_REQUEST_AWAITING_RESPONSE
        and row.offer.status == OFFER_STATUS_AWAITING_RESPONSE
        and (row.offer.expires_at is None or row.offer.expires_at > utcnow())
        and can_respond_to_warehouse_request(current_user, row)
    )
    from .schedule_lifecycle import current_bookings
    has_current_bookings = bool(current_bookings(row)) if row.booking_header is not None else False
    can_cancel = bool(
        row.status in {"PENDING_ASN_BOOKING", DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_AWAITING_RESPONSE, DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED}
        and not has_current_bookings
        and is_requester_or_admin
        and request_permissions.edit
    )
    suggestions = current_suggestions(row.offer, [line.id for line in scoped.lines]) if response_is_public(row) else ()
    from .approval_services import approval_history_for_user, approval_permissions, requester_edit_allowed
    can_edit_returned = requester_edit_allowed(current_user, row)
    from .response_policy import requester_review_summary, original_requester_identity
    comparisons = requester_comparison(public_request_comparison(scoped, suggestions=suggestions))
    from .reopening import can_reopen_request, rejection_reason, reopening_timing, reopen_history
    reopen_allowed = can_reopen_request(current_user, row)
    from .asn_reply import details as asn_details
    from ..operations.booking_amendments import pending_reviews
    return render_template(
        "delivery_requests/operations_details.html",
        quantity_reviews=pending_reviews(current_user,row),
        coordinator_rows=coordinator.requester_rows(row,scoped.lines),
        coordinator_requested=coordinator.requested_rows(row, scoped.lines),
        coordinator_pending=row.status=='PENDING_ASN_BOOKING',
        asn_reply=asn_details(row, scoped.lines) if response_is_public(row) else None,
        return_to=_request_return_url(warehouse=False),
        requester_review_summary=requester_review_summary(comparisons, has_response=response_is_public(row)),
        original_requester=original_requester_identity(row),
        can_reopen=reopen_allowed, reopening_reason_previous=rejection_reason(row) if reopen_allowed else None,
        reopening_timing=reopening_timing(row) if reopen_allowed else None,
        reopen_history=reopen_history(row, current_user),
        approval=row.approval, approval_history=approval_history_for_user(current_user, row),
        approval_permissions=approval_permissions(current_user), can_edit_returned=can_edit_returned,
        requester_edit_url=url_for('delivery_requests.requester_edit', request_id=row.id) if can_edit_returned else None,
        delivery_request=scoped, offer_by_line=offer_map, comparison_groups=comparisons, has_suggestions=bool(suggestions), can_respond=can_respond, can_cancel=can_cancel,
        can_request_changes=bool(row.offer and row.offer.status in {OFFER_STATUS_AWAITING_RESPONSE,OFFER_STATUS_UNABLE_TO_SUPPLY} and can_respond_to_warehouse_request(current_user, row) and not has_current_bookings and (row.offer.expires_at is None or row.offer.expires_at > utcnow())),
        revisions=__import__('SIERRA_HEALTHCARE.app.modules.delivery_requests.revisions',fromlist=['revision_history']).revision_history(row.offer,request_line_ids=[line.id for line in scoped.lines],public_only=True,request_id=row.id),
    )


@bp.get("/operations/<int:request_id>/po-summary.pdf")
@login_required
def operations_request_po_summary_pdf(request_id: int):
    if not module_permissions(current_user, "operations_delivery_request").view:
        abort(403)
    _expire_due_offers(request_id=request_id)
    row = db.session.execute(
        operations_delivery_request_by_id_statement(request_id, user=current_user)
    ).scalar_one_or_none()
    if row is None:
        abort(404)
    scoped = operations_delivery_request_view(current_user, row, scope=scope_for_user(current_user))
    if not scoped.lines:
        abort(404)
    if not response_is_public(row):
        abort(404)
    try:
        content = build_delivery_request_summary_pdf(scoped, current_suggestions(row.offer, [line.id for line in scoped.lines]))
    except ValueError as exc:
        abort(409, description=str(exc))
    return send_file(
        BytesIO(content),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=delivery_request_summary_filename(row.request_ref, scoped.order_reference, revision=row.offer.version),
        max_age=0,
    )


@bp.post("/<int:request_id>/draft-summary.pdf")
@login_required
def warehouse_draft_summary_pdf(request_id: int):
    """Preview one UNSENT Warehouse draft; no offer, hold, booking or audit write.

    Source IDs are resolved and checked against authorized original lines and
    currently eligible canonical Inventory locations in batched SQL queries.
    The real submission independently revalidates and commits under locks.
    """
    _warehouse_edit_required()
    request_row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if request_row is None:
        abort(404)
    if request_row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION}:
        abort(409, description='This request is no longer accepting a Warehouse draft.')
    if request_row.is_celiac:
        from .celiac import validate_celiac_response_lineage
        try:
            validate_celiac_response_lineage(request_row)
        except DeliveryRequestValidationError as exc:
            abort(409, description=str(exc))
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400, description='A valid Warehouse draft is required.')
    from .stock_response_rules import clear_unable_draft_selections
    try:
        payload, _cleanup = clear_unable_draft_selections(payload, request_row.lines)
    except ValueError as exc:
        abort(409, description=str(exc))
    if request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY and payload.get('suggestions'):
        abort(409, description='Select replacement batches before downloading the stock response draft.')
    if int(payload.get('version') or 0) != int(request_row.offer.version if request_row.offer else 0):
        abort(409, description='The Warehouse response has changed; refresh before downloading the draft.')
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.draft_pdf import draft_pdf_comparisons
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.pdf import render_delivery_response_pdf
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation, InventoryReceipt, STOCK_ISSUE_ACTIVE
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
    from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from .group_rules import positive_int64
    try:
        stock_items = list(payload.get('original_stock') or [])
        for group in payload.get('groups') or []:
            stock_items.extend(group.get('items') or [])
        if request_row.is_private and payload.get('workflow') != 'STOCK_RESPONSE_V2':
            canonical = {int(line.id): line for line in request_row.lines}
            for decision in payload.get('lines') or []:
                rid = positive_int64(decision.get('request_line_id'), 'Original request line')
                if rid not in canonical:
                    raise ValueError('The Private draft line does not belong to this request.')
                children = decision.get('fulfillments') or []
                if not request_row.effective_replacement_allowed and any(
                    positive_int64(child.get('item_id'), 'Stock Item') != int(canonical[rid].item_id)
                    for child in children
                ):
                    raise ValueError('Replacement Allowed is No for this Private / Cash request.')
                stock_items.extend(children)
        if len(stock_items) > 2000:
            raise ValueError('The draft contains too many stock items.')
        sources = set()
        items = set()
        for item in stock_items:
            items.add(positive_int64(item.get('item_id'),'Stock Item'))
            for allocation in item.get('allocations') or []:
                sources.add(positive_int64(allocation.get('allocation_id'),'Selected stock source'))
        for suggestion in payload.get('suggestions') or []:
            items.add(positive_int64(suggestion.get('item_id'),'Suggested Item'))
        if len(sources) > 20000:
            raise ValueError('Too many batch selections in this draft.')
        rows = {int(source.id):source for source in db.session.execute(
            select(InventoryReceiptLocation).where(InventoryReceiptLocation.id.in_(sources))
            .options(joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
                     joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))
        ).scalars().unique()} if sources else {}
        item_rows = {int(row.id):row for row in db.session.execute(
            select(Item).where(Item.id.in_(items),Item.is_active.is_(True),
                item_cost_visibility_predicate(current_user), item_cost_visibility_predicate(request_row.requested_by))
        ).scalars()} if items else {}
        comparisons, selected_qty = draft_pdf_comparisons(request_row.lines, payload, rows, item_rows, is_private=request_row.is_private)
        if set(selected_qty) != sources:
            raise ValueError('The selected Batch/Location sources could not be verified.')
        if selected_qty:
            balances = inventory_location_balance_subquery('dr_draft_pdf_eligible')
            available = {int(row.allocation_id):int(row.available_qty or 0) for row in db.session.execute(
                select(balances.c.allocation_id,balances.c.available_qty).where(balances.c.allocation_id.in_(sources)))}
            for source_id, quantity in selected_qty.items():
                source = rows[source_id]
                receipt = source.receipt
                if receipt.stock_removal is not None or getattr(receipt,'stock_issue_status',None)==STOCK_ISSUE_ACTIVE:
                    raise ValueError('The selected draft batch is no longer eligible.')
                ensure_receipt_eligible(receipt,source.location,error_type=ValueError)
                if receipt.exp_date < business_today() or quantity > max(0,available.get(source_id,0)):
                    raise ValueError('Selected draft stock is expired or exceeds current Available Quantity.')
        if not request_row.effective_replacement_allowed and payload.get('groups'):
            raise ValueError('Replacement groups are not authorized by the original Sales request.')
        from .delivery_timing import validate_delivery_confirmation, confirmation_timing_payload
        draft_timing = confirmation_timing_payload(validate_delivery_confirmation(request_row, payload))
        po_ref = request_row.order_reference
        pdf = render_delivery_response_pdf(request_ref=request_row.request_ref,po_ref=po_ref,
            requester=getattr(request_row.requested_by,'username','—'),request_date=request_row.created_at,
            request_type=request_row.request_type_label,status=request_row.status_label,
            request_type_code=request_row.request_type,
            po_context_rows=delivery_po_context(request_row),
            response_ref=request_row.offer.offer_ref if request_row.offer else None,response_date=None,
            remarks=str(payload.get('warehouse_reply_remarks') or ''),comparisons=comparisons,
            draft=True,include_internal_details=True,revision=(request_row.offer.version+1 if request_row.offer else 1),
            delivery_timing=draft_timing,
            requester_remarks=request_row.remarks,
            hospital=request_row.hospital_name if request_row.is_celiac else ', '.join(dict.fromkeys(str(line.operations_entry.hospital).strip() for line in request_row.lines
                      if line.operations_entry is not None and line.operations_entry.hospital)) or None,
            delivery_location=None if not request_row.is_po_delivery else ', '.join(dict.fromkeys(str(line.operations_entry.delivery_location).strip() for line in request_row.lines
                      if line.operations_entry is not None and getattr(line.operations_entry, 'delivery_location', None))) or None,
            celiac_area=request_row.celiac_area_name if request_row.is_celiac else None,
            number_of_meals=request_row.number_of_meals if request_row.is_celiac else None,
            number_of_breads=request_row.number_of_breads if request_row.is_celiac else None,
            box_size=getattr(request_row, "box_size", None) if request_row.is_celiac else None,
            replacement_allowed=request_row.effective_replacement_allowed if not (request_row.is_private and request_row.replacement_allowed is None) else None)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        abort(409, description=str(exc))
    return send_file(BytesIO(pdf),mimetype='application/pdf',as_attachment=True,
        download_name=delivery_request_summary_filename(request_row.request_ref,po_ref).replace('_Summary','_DRAFT_Summary'),
        max_age=0)


@bp.get("/")
@login_required
def list_requests():
    if not module_permissions(current_user, "warehouse_delivery_requests").view:
        abort(403)
    from .warehouse_queue import queue_filters, queue_statement, queue_facets, pending_download, download_url
    if 'download' in request.args:
        return pending_download(current_user)
    if request.args.get("_facets") == "1":
        return queue_facets(current_user)
    if '_choice' not in request.args:
        _expire_due_offers()
    page = request.args.get("page", 1, type=int)
    filters = queue_filters(request.args)
    if '_choice' in request.args:
        if request.args['_choice'] != 'facility_name':
            abort(400)
        from .facilities import choices
        filters.pop('facility_name', None)
        return choices(queue_statement(current_user, filters), current_user, request.args)
    from .register_page import register_page
    stmt = queue_statement(current_user, filters, candidates_only=True)
    request_page_obj, retained = register_page(stmt, filters, page, warehouse=True)
    from .warehouse_reads import visible_unread
    unread_ids = visible_unread(current_user, request_page_obj.items)
    request_page_obj = Page(request_card_rows(current_user, request_page_obj.items, warehouse=True, projected=True),
        request_page_obj.page, request_page_obj.per_page, request_page_obj.total)
    return render_template(
        "delivery_requests/list.html",
        warehouse_unread=unread_ids,
        retained_request=retained,
        request_page=request_page_obj,
        filters=filters,
        pending_celiac_url=download_url(filters) if request_page_obj.total else None,
        status_options=request_status_options(warehouse=True),
        delivery_request_permissions=module_permissions(current_user, "warehouse_delivery_requests"),
        can_warehouse_reject=can_warehouse_reject,
    )


def _remaining_for_request(row):
    from .models import retained_offer_edit_id
    entries = [line.operations_entry for line in row.lines if line.operations_entry is not None]
    if row.is_celiac:
        from .preparation import _remaining_snapshots
        from .reopening_connections import reopening_invoice_credit
        snapshots = _remaining_snapshots(row, [entry.id for entry in entries])
        credits = reopening_invoice_credit(row)
        return {line.id: max(0, int(snapshots[line.operations_entry_id].bookable_qty) + credits.get(line.id, 0))
                if line.operations_entry_id in snapshots else 0 for line in row.lines}
    snapshots = tracking_quantity_snapshots_by_line_ids((int(entry.id) for entry in entries), exclude_offer_id=retained_offer_edit_id(row)) if entries else {}
    return {int(line.id): (
        int(line.requested_qty) if row.request_type == REQUEST_TYPE_PRIVATE else
        int(snapshots[int(line.operations_entry_id)].bookable_qty) if line.operations_entry_id and int(line.operations_entry_id) in snapshots else
        int(line.operations_entry.quantity or 0) if line.operations_entry is not None else 0
    ) for line in row.lines}


def _request_return_url(*, warehouse=True):
    from urllib.parse import urlsplit
    fallback = url_for('delivery_requests.list_requests' if warehouse else 'delivery_requests.operations_requests')
    allowed = {fallback}
    # Navigation is scoped to existing local register routes. It conveys no
    # record authority and cannot redirect to another host/workspace.
    from SIERRA_HEALTHCARE.app.modules.operations.routes import BOOKING_PERMISSION_KEY
    if module_permissions(current_user, BOOKING_PERMISSION_KEY).view:
        allowed.add(url_for('operations.booked_qty'))
    value = str(request.args.get('return_to') or request.form.get('return_to') or ((request.get_json(silent=True) or {}).get('return_to') if request.is_json else '') or '').strip()
    try:
        parsed = urlsplit(value)
        if not parsed.scheme and not parsed.netloc and parsed.path in allowed and not any(c in value for c in ('\\','\r','\n')):
            return parsed.path + ('?' + parsed.query if parsed.query else '')
    except ValueError:
        pass
    return fallback


def _warehouse_return_url():
    return _request_return_url(warehouse=True)


@bp.get("/<int:request_id>")
@login_required
def request_details(request_id: int):
    if not module_permissions(current_user, "warehouse_delivery_requests").view:
        abort(403)
    if not 0 < request_id <= 9223372036854775807:
        abort(404)
    if scope_for_user(current_user).restricted:
        # An explicit legacy Warehouse view grant does not turn a Sales-scoped
        # identity into an internal stock-location viewer. The requester route
        # still performs its own canonical line/customer access checks.
        if not module_permissions(current_user, "operations_delivery_request").view:
            abort(403)
        return redirect(url_for("delivery_requests.operations_request_details", request_id=request_id,
                                return_to=_request_return_url(warehouse=False), origin_workspace="healthcare"))
    _expire_due_offers(request_id=request_id)
    row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if row is None:
        abort(404)
    from .reopening import can_reopen_request, rejection_reason, reopening_timing, reopen_history
    reopen_allowed = can_reopen_request(current_user, row)
    from .asn_reply import details as asn_details
    return render_template(
        "delivery_requests/details.html", delivery_request=row, offer_by_line=_offer_line_map(row),
        asn_reply=asn_details(row, row.lines),
        can_reopen=reopen_allowed, reopening_reason_previous=rejection_reason(row) if reopen_allowed else None,
        reopening_timing=reopening_timing(row) if reopen_allowed else None,
        reopen_history=reopen_history(row, current_user),
        celiac_po_locked=__import__("SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac",fromlist=["requester_bound_celiac"]).requester_bound_celiac(row),
        remaining_by_line=_remaining_for_request(row),
        comparison_groups=proposal_comparison(row.lines, _offer_line_map(row), current_suggestions(current_cycle_offer(row))),
        return_to=_warehouse_return_url(),
        delivery_request_permissions=module_permissions(current_user, "warehouse_delivery_requests"),
        can_warehouse_reject=can_warehouse_reject(row, current_user),
        revisions=__import__("SIERRA_HEALTHCARE.app.modules.delivery_requests.revisions",fromlist=["revision_history"]).revision_history(row.offer,request_id=row.id),
    )


@bp.post("/<int:request_id>/warehouse-opened")
@login_required
def warehouse_opened(request_id):
    # Personal reading requires only scoped view permission, never edit.
    if not module_permissions(current_user, "warehouse_delivery_requests").view:
        abort(403)
    if not request.is_json or request.get_json(silent=True) != {"opened": str(request_id)}:
        abort(400)
    from .warehouse_reads import mark_open
    return mark_open(current_user, request_id)


@bp.post("/<int:request_id>/warehouse-reject")
@login_required
def reject_warehouse_request(request_id: int):
    """Both Warehouse buttons use this one authenticated, CSRF-protected action."""
    permissions = module_permissions(current_user, "warehouse_delivery_requests")
    if not (permissions.view and permissions.edit):
        return jsonify(ok=False, error="Warehouse rejection permission is required."), 403
    if not request.is_json or not isinstance(request.get_json(silent=True), dict):
        return jsonify(ok=False, error="A JSON Rejection Reason is required."), 400
    from .warehouse_rejection import (
        reject_warehouse_delivery_request, WarehouseRejectionError,
        WarehouseRejectionConflict, WarehouseRejectionNotFound,
    )
    try:
        values = request.get_json()
        if values.get('action') == 'delivered':
            from .warehouse_rejection import confirm_delivered
            if set(values) - {'action','workflow_cycle','invoice_number','remarks','delivery_date'}:
                raise WarehouseRejectionError('Send only delivery confirmation fields.')
            row, changed = confirm_delivered(request_id=request_id,actor_user=current_user,values=values)
            result = dict(ok=True, request_id=str(row.id), request_ref=row.request_ref,
                request_type=row.request_type, status=row.status, status_label='Delivered',
                lifecycle=delivery_status_presentation('DELIVERED'), idempotent=not changed,
                message=f'Delivery Request {row.request_ref} confirmed delivered.', warnings=communication_warnings())
            db.session.commit()
            return jsonify(result)
        if values.get('action','reject') != 'reject' or any(k in values for k in ('invoice_number','delivery_date','remarks')):
            raise WarehouseRejectionError('Check the selected Warehouse action.')
        row, changed = reject_warehouse_delivery_request(
            request_id=request_id, actor_user=current_user,
            reason=request.get_json().get("rejection_reason"),
            expected_cycle=request.get_json().get("workflow_cycle", 1),
        )
        db.session.commit()
        return jsonify(ok=True, request_id=str(row.id), request_ref=row.request_ref,
            request_type=row.request_type, status=row.status, status_label=row.status_label, lifecycle=delivery_status_presentation(row.status),
            rejection_reason=row.warehouse_rejection_reason,
            rejected_by=row.warehouse_rejected_by.username if row.warehouse_rejected_by else None,
            rejected_at=row.warehouse_rejected_at.isoformat() if row.warehouse_rejected_at else None,
            idempotent=not changed,
            message=f"Delivery Request {row.request_ref} rejected by Warehouse."
                if changed else f"Delivery Request {row.request_ref} was already rejected by Warehouse.",
            warnings=communication_warnings())
    except WarehouseRejectionNotFound as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 404
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 403
    except WarehouseRejectionConflict as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 409
    except WarehouseRejectionError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Warehouse Delivery Request rejection failed request_id=%s", request_id)
        return jsonify(ok=False, error="Unable to save the Warehouse response. Check the current status and try again."), 500


@bp.get("/<int:request_id>/warehouse-rejection.pdf")
@login_required
def warehouse_rejection_pdf(request_id: int):
    """Restricted historical summary for either authorized Workspace view."""
    warehouse_access = module_permissions(current_user, "warehouse_delivery_requests").view
    operations_access = module_permissions(current_user, "operations_delivery_request").view
    if not warehouse_access and not operations_access:
        abort(403)
    if warehouse_access:
        row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
        visible_lines = None
    else:
        row = db.session.execute(operations_delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
        visible_lines = operations_delivery_request_view(current_user, row, scope=scope_for_user(current_user)).lines if row else None
        if row is not None and not visible_lines and not (row.is_celiac and not row.lines):
            abort(404)
    if row is None or row.status != DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE:
        abort(404)
    from .pdf import render_warehouse_rejection_pdf
    content = render_warehouse_rejection_pdf(row, visible_lines=visible_lines)
    return send_file(BytesIO(content), mimetype="application/pdf", as_attachment=True,
        download_name=f"{row.request_ref}_Warehouse_Rejection.pdf", max_age=0)


@bp.get("/<int:request_id>/prepare-stock-response")
@login_required
def prepare_offer(request_id: int):
    """Stable list/task/deep-link entry point: always review the request first."""
    _warehouse_edit_required()
    return redirect(url_for("delivery_requests.request_details", request_id=request_id))


@bp.get("/<int:request_id>/stock-response")
@login_required
def edit_stock_response(request_id: int):
    _warehouse_edit_required()
    from .preparation import _authorized_request
    try:
        row = _authorized_request(request_id, current_user)
    except DeliveryRequestOfferError as exc:
        if exc.status_code in {403, 404}:
            abort(exc.status_code, description=str(exc))
        flash(str(exc), "warning")
        return redirect(url_for("delivery_requests.request_details", request_id=request_id))
    if row.delivery_source=='NOTE' and (not row.celiac_note_id or request.args.get('review_note')):
        from .celiac_preparation import _prep
        if row.celiac_note_id and (_prep(row) or row.offer):
            return render_template('delivery_requests/assigned_note.html',row=row)
        from ..celiac_notes.assignment import screen
        return screen(row,current_user,request.args)
    from .celiac_preparation import uses_holding_workflow
    if uses_holding_workflow(row):
        return render_template("delivery_requests/celiac_stock_response.html", delivery_request=row,
            response_config={"urls": _celiac_preparation_urls(row.id), "request_id": str(row.id),
                "celiac_holding_workflow": True}, return_to=_warehouse_return_url())
    from ..asn_booking.models import INITIAL_STATUSES
    return render_template("delivery_requests/stock_response.html", delivery_request=row, statuses=INITIAL_STATUSES,
        response_config={"urls": _preparation_urls(row.id)}, return_to=_warehouse_return_url())


def _preparation_urls(request_id):
    return {"data": url_for("delivery_requests.stock_response_data", request_id=request_id),
        "stock": url_for("delivery_requests.stock_response_stock", request_id=request_id),
        "validate_stock": url_for("delivery_requests.validate_replacement_stock", request_id=request_id),
        "send": url_for("delivery_requests.send_offer", request_id=request_id),
        "summary_pdf": url_for("delivery_requests.preparation_summary_pdf", request_id=request_id),
        "po_search": url_for("delivery_requests.lookup_celiac_pos", request_id=request_id),
        "details": url_for("delivery_requests.request_details", request_id=request_id)}


def _preparation_error(exc):
    return jsonify(ok=False, error=str(exc), line_errors=getattr(exc, "line_errors", [])), getattr(exc, "status_code", 400)


@bp.post("/<int:request_id>/preparation-summary.pdf")
@login_required
def preparation_summary_pdf(request_id):
    """Download the current temporary preparation; no response or stock writes."""
    _warehouse_edit_required()
    from .draft_pdf import build_preparation_summary_pdf
    try:
        content, filename = build_preparation_summary_pdf(request_id, request.get_json(silent=True), current_user)
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        return _preparation_error(exc)
    return send_file(BytesIO(content), mimetype="application/pdf", as_attachment=True,
        download_name=filename, max_age=0)


@bp.get("/<int:request_id>/stock-response-data")
@login_required
def stock_response_data(request_id):
    _warehouse_edit_required()
    from .preparation import preparation_data
    try:
        result = preparation_data(request_id, current_user, po_id=request.args.get("po_id"))
        return jsonify({**result, "urls": _preparation_urls(request_id)})
    except (DeliveryRequestOfferError, DeliveryRequestValidationError) as exc:
        return _preparation_error(exc)


@bp.get("/<int:request_id>/stock-response-stock")
@login_required
def stock_response_stock(request_id):
    _warehouse_edit_required()
    from .preparation import preparation_stock
    try:
        if request.args.get('method') == 'asn':
            from .preparation import _authorized_request
            from .asn_reply import stock_source_page
            try:
                return jsonify(stock_source_page(_authorized_request(request_id, current_user), current_user,
                    request.args.get('line_keys'), request.args.get('warehouse_id'), request.args.get('page', '1')))
            except ValueError as exc:
                return _preparation_error(exc)
        return jsonify(preparation_stock(request_id, current_user,
            line_keys=request.args.get("line_keys"), method=request.args.get("method"),
            po_id=request.args.get("po_id"), search=request.args.get("q", ""),
            warehouse_id=request.args.get("warehouse_id"), page=request.args.get("page", "1"),
            item_id=request.args.get("item_id"), items_only=request.args.get("items_only") == "1"))
    except (DeliveryRequestOfferError, DeliveryRequestValidationError) as exc:
        return _preparation_error(exc)


@bp.post("/<int:request_id>/stock-response-validate")
@login_required
def validate_replacement_stock(request_id):
    """Explicit Add check; no offer, reservation, booking or stock movement."""
    _warehouse_edit_required()
    from .preparation import validate_replacement_preparation
    try:
        data = request.get_json(silent=True)
        if isinstance(data, dict) and data.get('method') == 'asn-existing':
            from .preparation import _authorized_request
            from .shared_asn import lookup
            return jsonify(lookup(_authorized_request(request_id, current_user), current_user, data))
        return jsonify(validate_replacement_preparation(request_id, data, current_user))
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        return _preparation_error(exc)


def _stock_response_context(row):
    """Fresh read-only validation for every row; no inventory reservation."""
    from .celiac import celiac_request_validation
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
    from .models import retained_offer_edit_id
    remaining = _remaining_for_request(row)
    items = {line.item_id for line in row.lines if line.item_id}
    stock = {int(value.item_id): int(value.available_qty or 0)
             for value in db.session.execute(available_by_item_statement(items, exclude_offer_id=retained_offer_edit_id(row)))} if items else {}
    validations = celiac_request_validation(row, actor_user=current_user) if row.is_celiac else {}
    errors = [{"request_line_id": str(key), **value} for key, value in validations.items() if value.get("error")]
    return {"celiac_validation": validations, "line_errors": errors,
        "remaining_by_line": {str(key): str(value) for key, value in remaining.items()},
        "original_availability": {str(line.id): str(stock.get(line.item_id, 0)) for line in row.lines}}


@bp.get("/<int:request_id>/stock-response-context")
@login_required
def validate_stock_response_context(request_id):
    _warehouse_edit_required()
    row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if row is None:
        return jsonify(ok=False, error="Delivery Request not found."), 404
    if row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION}:
        return jsonify(ok=False, error="This request no longer accepts a Warehouse stock response."), 409
    result = _stock_response_context(row)
    response = jsonify(ok=not result["line_errors"], **result)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/<int:request_id>/offer-suppliers")
@login_required
def lookup_offer_suppliers(request_id: int):
    _warehouse_edit_required()
    q = str(request.args.get("q", "") or "").strip()
    request_row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if request_row is None:
        return jsonify({"ok": False, "error": "Delivery Request not found."}), 404
    if not request_row.effective_replacement_allowed:
        return jsonify({"ok": True, "results": []})
    rows = db.session.execute(
        transferable_supplier_lookup_statement(q, today=business_today(), limit=10, allow_expired=False,
            authorized_item_ids=select(Item.id).where(item_cost_visibility_predicate(current_user), item_cost_visibility_predicate(request_row.requested_by)))
    ).all()
    return jsonify({
        "ok": True,
        "results": [{
            "supplier_id": int(row.supplier_id),
            "supplier_name": row.supplier_name,
            "supplier_email": row.supplier_email or "",
            "item_count": int(row.item_count or 0),
        } for row in rows],
    })


@bp.get("/<int:request_id>/offer-items")
@login_required
def lookup_offer_items(request_id: int):
    _warehouse_edit_required()
    q = str(request.args.get("q", "") or "").strip()
    supplier_id = request.args.get("supplier_id", type=int)
    item_type_id = request.args.get("item_type_id", type=int)
    request_line_id = request.args.get("request_line_id", type=int)
    page = max(1, request.args.get("page", 1, type=int) or 1)
    if not request_line_id:
        return jsonify({"ok": False, "error": "Delivery Request Line is required."}), 400
    if supplier_id is not None:
        if supplier_id <= 0:
            return jsonify({"ok": False, "error": "Selected Supplier is invalid."}), 400
        supplier_row = db.session.get(Supplier, int(supplier_id))
        if supplier_row is None or not supplier_row.is_active:
            return jsonify({"ok": False, "error": "Selected Supplier is no longer active."}), 400
    if item_type_id is not None:
        if item_type_id <= 0:
            return jsonify({"ok": False, "error": "Item Type filter is invalid."}), 400
        item_type_row = db.session.get(ItemType, int(item_type_id))
        if item_type_row is None or not item_type_row.is_active:
            return jsonify({"ok": False, "error": "Selected Item Type is no longer active."}), 400

    request_row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if request_row is None:
        return jsonify({"ok": False, "error": "Delivery Request not found."}), 404
    if request_row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION}:
        return jsonify(ok=False, error="This request no longer accepts Warehouse stock selections."), 409
    request_line = next((line for line in request_row.lines if int(line.id) == int(request_line_id)), None)
    if request_line is None:
        return jsonify({"ok": False, "error": "Delivery Request Line not found."}), 404

    if request.args.get('suggestion') == '1':
        if request_row.request_type == REQUEST_TYPE_PRIVATE or request_row.request_mode not in {REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED}:
            return jsonify({'ok':False,'error':'Replacement suggestions are not permitted for this request.'}),403
        if not request_row.effective_replacement_allowed:
            return jsonify(ok=False, error="Replacement is not allowed by the original Sales request."), 403
        if len(q) < 2:
            return jsonify({'ok':True,'results':[],'page':1,'pages':1,'total':0,'per_page':10,'has_next':False,'has_prev':False,'search_required':True})
        pattern = '%' + q[:160].replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        query = select(Item.id,Item.item_code,Item.nupco_code,Item.nupco_shared_code,Item.item_name).where(
            Item.is_active.is_(True),Item.id != request_line.item_id,
            item_cost_visibility_predicate(current_user), item_cost_visibility_predicate(request_row.requested_by),
            or_(Item.item_name.ilike(pattern,escape='\\'),Item.item_code.ilike(pattern,escape='\\'),(Item.nupco_code.ilike(pattern,escape='\\') | Item.nupco_shared_code.ilike(pattern,escape='\\'))))
        if request_row.is_celiac:
            from .celiac import celiac_tender_item_predicate
            query = query.where(celiac_tender_item_predicate())
        total=int(db.session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0)
        pages=max(1,(total+9)//10)
        if page>pages:page=1
        rows = db.session.execute(query.order_by(Item.item_code,Item.id).offset((page-1)*10).limit(10)).all()
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
        visible = rows[:10]
        available = {int(stock.item_id): int(stock.available_qty or 0)
                     for stock in db.session.execute(available_by_item_statement([r.id for r in visible]))} if visible else {}
        return jsonify({'ok':True,'results':[{'id':str(r.id),'item_id':str(r.id),'item_code':r.item_code,
            'nupco_code':r.nupco_code or '','nupco_shared_code':r.nupco_shared_code or '','item_name':r.item_name,'suggestion_only':True,
            'available_qty':str(available.get(r.id,0))} for r in visible],
            'page':page,'pages':pages,'total':total,'per_page':10,'has_next':page<pages,'has_prev':page>1})

    if not request_row.effective_replacement_allowed:
        item = request_line.item
        return jsonify({
            "ok": True,
            "results": [{
                "id": int(item.id), "item_id": int(item.id), "item_code": item.item_code,
                "item_name": item.item_name, "nupco_code": item.nupco_code,
                "supplier_id": int(item.supplier_id), "supplier_name": item.supplier.name if item.supplier else "",
                "item_type": item.item_type or "NA", "item_type_id": int(item.item_type_id),
            }],
            "page": 1, "per_page": 10, "total": 1, "start": 1, "end": 1,
            "has_prev": False, "has_next": False,
        })

    if not (q or supplier_id is not None or item_type_id is not None):
        return jsonify({
            "ok": True, "search_required": True, "results": [], "page": 1, "per_page": 10,
            "total": 0, "start": 0, "end": 0, "has_prev": False, "has_next": False,
        })

    authorized_items = select(Item.id).where(item_cost_visibility_predicate(current_user), item_cost_visibility_predicate(request_row.requested_by))
    if request_row.is_celiac:
        from .celiac import celiac_tender_item_predicate
        authorized_items = authorized_items.where(celiac_tender_item_predicate())
    kwargs = dict(
        today=business_today(), supplier_id=supplier_id, item_type_id=item_type_id,
        exclude_item_ids=(int(request_line.item_id),), page=page, limit=10, allow_expired=False,
        authorized_item_ids=authorized_items,
    )
    rows = list(db.session.execute(active_item_lookup_statement(q, **kwargs)))
    if not rows and page > 1:
        page = 1
        kwargs["page"] = page
        rows = list(db.session.execute(active_item_lookup_statement(q, **kwargs)))
    total = int(rows[0].total_count) if rows else 0
    results = [{
        "id": str(row.item_id), "item_id": str(row.item_id),
        "item_code": row.item_code, "nupco_code": row.nupco_code, "item_name": row.item_name,
        "item_type": row.item_type, "item_type_id": str(row.item_type_id),
        "supplier_id": str(row.supplier_id), "supplier_name": row.supplier_name,
        "supplier_email": row.supplier_email or "", "available_qty": str(row.available_qty),
        "batch_count": int(row.batch_count),
    } for row in rows]
    per_page = 10
    start_index = ((page - 1) * per_page + 1) if total else 0
    end_index = min((page - 1) * per_page + len(results), total) if total else 0
    return jsonify({
        "ok": True, "results": results, "page": page, "per_page": per_page, "total": total,
        "start": start_index, "end": end_index, "has_prev": page > 1, "has_next": page * per_page < total,
    })


@bp.get("/<int:request_id>/offer-stock")
@login_required
def lookup_offer_stock(request_id: int):
    _warehouse_edit_required()
    from .models import retained_offer_edit_id
    request_line_id = request.args.get("request_line_id", type=int)
    item_id = request.args.get("item_id", type=int)
    if not request_line_id or not item_id:
        return jsonify({"ok": False, "error": "Request Line and Item are required."}), 400
    request_row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if request_row is None:
        return jsonify({"ok": False, "error": "Delivery Request not found."}), 404
    if request_row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION}:
        return jsonify(ok=False, error="This request no longer accepts Warehouse stock selections."), 409
    request_line = next((line for line in request_row.lines if int(line.id) == int(request_line_id)), None)
    if request_line is None:
        return jsonify({"ok": False, "error": "Delivery Request Line not found."}), 404
    from ..items.stock_match import expand
    originals = expand([request_line.item_id]) if not request_row.is_private else {request_line.item_id}
    if int(item_id) in originals:
        item_id = request_line.item_id
    if not request_row.effective_replacement_allowed and int(item_id) != int(request_line.item_id):
        return jsonify({"ok": False, "error": "Replacement is not allowed by the original Sales request."}), 403
    actual_item_statement = select(Item).where(Item.id == int(item_id),
        item_cost_visibility_predicate(current_user), item_cost_visibility_predicate(request_row.requested_by))
    if request_row.is_celiac:
        from .celiac import celiac_tender_item_predicate
        actual_item_statement = actual_item_statement.where(celiac_tender_item_predicate())
    actual_item = db.session.scalar(actual_item_statement)
    if actual_item is None or not actual_item.is_active:
        return jsonify({"ok": False, "error": "Select an active Celiac Tender Item." if request_row.is_celiac else "Select an active Item."}), 400
    from ..transfer_out.queries import _active_source_statement, product_source_scope
    permitted = sorted(originals if int(item_id) == request_line.item_id else [int(item_id)])
    stmt = product_source_scope(_active_source_statement(today=business_today(),
        exclude_offer_id=retained_offer_edit_id(request_row), item_ids=permitted), current_user)
    stmt = stmt.where(Item.id.in_(permitted), item_cost_visibility_predicate(request_row.requested_by))
    if request_row.is_celiac:
        stmt = stmt.where(celiac_tender_item_predicate())
    locations = db.session.execute(stmt.add_columns(Item.stock_uom.label('source_unit')).order_by(
        stmt.selected_columns.exp_date, stmt.selected_columns.inventory_id, stmt.selected_columns.allocation_id)).all()
    results = [{
        "allocation_id": str(row.allocation_id), "inventory_id": str(row.inventory_id),
        "inventory_ref": row.inventory_ref, "item_id": str(row.item_id), "item_code": row.item_code,
        "eligible_item_ids": [str(item_id)], "uom": "PCS" if row.source_unit == "H87" else row.source_unit,
        "item_name": row.item_name, "batch": row.batch, "flavour":getattr(row, "flavour", None),
        "mfg_date": row.mfg_date.isoformat() if row.mfg_date else None,
        "expiry": row.exp_date.isoformat() if row.exp_date else None,
        "location_id": str(row.location_id), "warehouse_code": row.warehouse_code, "main_location": row.main_location,
        "rack": row.rack, "level": row.level, "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)),
        "available_qty": str(row.available_qty or 0),
    } for row in locations]
    response = jsonify({"ok": True, "item": {"id": str(actual_item.id), "item_code": actual_item.item_code,
        "nupco_code": actual_item.nupco_code, "item_name": actual_item.item_name}, "results": results})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/<int:request_id>/approval-policy")
@login_required
def preview_approval_policy(request_id: int):
    """Read-only second-stage policy for the current complete Warehouse draft."""
    _warehouse_edit_required()
    row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
    if row is None:
        return jsonify(ok=False, error='This Delivery Request is outside your Warehouse scope.'), 404
    if row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION}:
        return jsonify(ok=False, error='This request no longer accepts a Warehouse stock response.'), 409
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, error='A complete Warehouse response is required.'), 400
    try:
        from .response_policy import preview_response_policy
        with db.session.no_autoflush:
            policy = preview_response_policy(row, payload, current_user)
        response = jsonify(ok=True, **policy)
        response.headers['Cache-Control'] = 'no-store'
        return response
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify(ok=False, error=str(exc), line_errors=getattr(exc, "line_errors", [])), getattr(exc, "status_code", 409)


@bp.post("/<int:request_id>/offer")
@login_required
def send_offer(request_id: int):
    _warehouse_edit_required()
    committing = False
    try:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(ok=False, error="A complete Warehouse response is required."), 400
        if ('response_method' in payload or 'asn' in payload) and payload.get("workflow") != "STOCK_RESPONSE_V3":
            return jsonify(ok=False, error="Use the PO response screen for ASN replies."), 400
        if payload.get("workflow") == "STOCK_RESPONSE_V3":
            from .preparation import submit_preparation
            offer = submit_preparation(request_id, payload, current_user)
        else:
            offer = create_warehouse_offer(request_id=request_id, payload=payload, actor_id=int(current_user.id))
        request_row = offer.delivery_request
        replayed = bool(getattr(offer, "_submission_replayed", False))
        unable_only = offer.status == OFFER_STATUS_UNABLE_TO_SUPPLY
        approval_required = offer.status == OFFER_STATUS_AWAITING_RESPONSE and not offer.is_auto_approved
        if approval_required and not replayed:
            emit_event(
                event_code="DELIVERY_REQUEST_REVISED" if offer.version > 1 else "DELIVERY_REQUEST_RESPONSE",
                user_ids=(request_row.requested_by_user_id,), permission_key="operations_delivery_request",
                message=f"Warehouse response for {request_row.request_ref} is awaiting your explicit approval. Review the items, batches and expiry dates.",
                source_type="DELIVERY_REQUEST", source_id=request_row.id, target_action="DELIVERY_REQUESTER_REVIEW",
                event_key=f"delivery-request-response:{offer.id}:{offer.version}", reference=request_row.request_ref,
            )
        response = {
            "ok": True, "message": (f"Warehouse response {offer.offer_ref}: Unable to Supply recorded. No requester acceptance is required." if unable_only else f"Warehouse response {offer.offer_ref} automatically approved: exact original items and quantities." if offer.is_auto_approved else f"Warehouse response {offer.offer_ref} sent for original requester approval."),
            "request_id": str(request_row.id), "offer_id": str(offer.id), "request_status": request_row.status,
            "offer_status": offer.status, "idempotent": replayed,
            "offer_ref": offer.offer_ref, "version": offer.version,
            "delivery_timing": delivery_timing_payload(request_row),
            "coverage": delivery_response_coverage(request_row, warehouse=True),
            "auto_approved": offer.is_auto_approved, "booking_ref": request_row.booking_header.booking_ref if request_row.booking_header else None,
            "unable_recorded": unable_only,
            "approval_required": approval_required,
            "approver_user_id": str(request_row.requested_by_user_id) if approval_required else None,
            "warnings": communication_warnings(),
        }
        if offer.shared_asn:
            snapshot = offer.shared_asn
            response.update(asn_number=snapshot['asn_number'], asn_id=snapshot['id'], response_method='ASN',
                booking_mode='existing', message='Existing ASN shared · ' + snapshot['asn_number'])
        elif payload.get("response_method") == "ASN":
            from ..asn_booking.models import ASNBooking
            linked = db.session.get(ASNBooking, request_row.booking_header.id)
            response.update(asn_number=linked.asn_number, asn_id=str(linked.id), response_method="ASN",
                message=f"Warehouse response {offer.offer_ref} saved with ASN {linked.asn_number}.")
        if replayed:
            response["message"] = f"Warehouse response {offer.offer_ref} is already saved. Current status: {request_row.status_label}."
        committing = True
        db.session.commit()
        return jsonify(response)
    except (DeliveryRequestOfferError, DeliveryRequestValidationError) as exc:
        db.session.rollback()
        conflict = any(text in str(exc) for text in ("another session", "already has Warehouse response", "Only a Delivery Request pending", "changed", "denomination", "Remaining Eligible"))
        details = {}
        # Return current errors without discarding selections on the open page.
        # Re-read only after rollback, through the same whole-request scope.
        row = db.session.execute(delivery_request_by_id_statement(request_id, user=current_user)).scalar_one_or_none()
        if row is not None and row.is_celiac:
            details = _stock_response_context(row)
        extra_errors = getattr(exc, "line_errors", [])
        if extra_errors:
            details["line_errors"] = details.get("line_errors", []) + extra_errors
        status = getattr(exc, "status_code", 400)
        return jsonify({"ok": False, "error": str(exc), **details}), 409 if conflict and status == 400 else status
    except IntegrityError:
        db.session.rollback()
        current_app.logger.exception("Warehouse response integrity failure request_id=%s", request_id)
        return jsonify({"ok": False, "error": "A database constraint rejected this response. The previous reply remains unchanged. Your edits are still on this page; check the server log for this request."}), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Warehouse Delivery Request response failed request_id=%s", request_id)
        message = ("The save could not be confirmed. Open the request summary in another tab before retrying; your edits remain on this page."
                   if committing else "Unable to save the stock response. The previous reply is unchanged and your edits remain on this page. Check the server log for this request.")
        return jsonify({"ok": False, "error": message}), 500


@bp.post("/operations/status/<int:request_id>/cancel")
@login_required
def cancel_requester_delivery_request(request_id: int):
    if not module_permissions(current_user, "operations_delivery_request").edit:
        abort(403)
    payload = request.get_json(silent=True) or request.form.to_dict()
    try:
        # Deadline transition wins before a late cancellation, matching Accept /
        # Reject concurrency semantics and preventing a double stock release.
        expired = expire_delivery_request_offers(request_id=request_id, limit=1)
        if expired:
            db.session.commit()
            return jsonify({"ok": False, "error": "The 3-day response window expired. The temporary stock hold was released."}), 409
        row = cancel_delivery_request(
            request_id=request_id,
            actor_user=current_user,
            cancellation_reason=payload.get("cancellation_reason"),
            expected_cycle=payload.get("workflow_cycle", 1),
        )
        reference = row.request_ref
        from apex_runtime.notification_changes import signal_cancelled_request
        signal_cancelled_request(db.session, request_id)
        db.session.commit()
        return jsonify(ok=True, request_id=str(request_id), status="CANCELLED",
                       status_label="Cancelled", message=f"Delivery Request {reference} cancelled successfully.")
    except DeliveryRequestOfferError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc)}), getattr(exc, 'status_code', 400)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Delivery Request cancellation failed request_id=%s", request_id)
        return jsonify({"ok": False, "error": "Unable to cancel the Delivery Request. Nothing was changed."}), 500


@bp.post("/operations/status/<int:request_id>/respond")
@login_required
def respond_offer(request_id: int):
    if not module_permissions(current_user, "operations_delivery_request").edit:
        abort(403)
    original = db.session.get(DeliveryRequest, request_id)
    if original is None:
        abort(404)
    if not can_respond_to_warehouse_request(current_user, original):
        return jsonify(ok=False, error="Only the original Delivery Request requester may Accept or Reject the Warehouse response."), 403
    payload = request.get_json(silent=True) or request.form.to_dict()
    if not isinstance(payload,dict) or payload.get('version') is None:
        return jsonify(ok=False,error='Reload the current Warehouse reply before responding.'),400
    try:
        # If the deadline has passed, expiry wins and is committed before a late
        # requester response can be attempted. This preserves the released stock.
        expired = expire_delivery_request_offers(request_id=request_id, limit=1)
        if expired:
            db.session.commit()
            return jsonify({"ok": False, "error": "The 3-day response window expired. The temporary stock hold was released."}), 409
        offer = respond_to_warehouse_offer(
            request_id=request_id, actor_user=current_user, action=payload.get("action"),
            rejection_reason=payload.get("rejection_reason"), expected_version=payload.get("version"),
            expected_cycle=payload.get("workflow_cycle", 1),
        )
        response_data = {"ok": True, "offer_id": str(offer.id), "request_id": str(offer.delivery_request_id),
            "status": offer.status, "request_status": offer.delivery_request.status, "version": offer.version,
            "idempotent": bool(getattr(offer, '_decision_replayed', False)),
            "delivery_timing": delivery_timing_payload(offer.delivery_request),
            "message": f"Warehouse proposal {offer.status_label.lower()} successfully."}
        if response_data["idempotent"]:
            db.session.commit()
            return jsonify(response_data)
        decision_event = "DELIVERY_REQUEST_ACCEPTED" if offer.status in {OFFER_STATUS_ACCEPTED, "CONVERTED_TO_BOOKING"} else "DELIVERY_REQUEST_REJECTED"
        decision_word = "accepted" if offer.status in {OFFER_STATUS_ACCEPTED, "CONVERTED_TO_BOOKING"} else "rejected"
        warehouse_recipients = tuple(sorted({
            int(value) for value in (offer.created_by_user_id, offer.responded_by_user_id)
            if value is not None and int(value) != int(current_user.id)
        }))
        event_kwargs = dict(
            event_code=decision_event, message=f"The requester {decision_word} the warehouse response for {offer.delivery_request.request_ref}.",
            source_type="DELIVERY_REQUEST", source_id=int(offer.delivery_request_id), target_action="DELIVERY_WAREHOUSE_REVIEW",
            event_key=f"delivery-request-decision:{offer.id}:{offer.status.lower()}", reference=offer.delivery_request.request_ref,
        )
        if warehouse_recipients:
            emit_event(
                user_ids=warehouse_recipients, permission_key="warehouse_delivery_requests", capability="edit",
                exclude_user_ids=(current_user.id,), **event_kwargs,
            )
        else:
            emit_permission_event(
                permission_key="warehouse_delivery_requests", capability="edit", exclude_user_ids=(current_user.id,),
                **event_kwargs,
            )
        db.session.commit()
        return jsonify(response_data)
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 403
    except DeliveryRequestOfferError as exc:
        message = str(exc)
        db.session.rollback()
        # Cover the boundary where the 3-day deadline passes after the defensive
        # pre-check but before the locked response transition. Re-run expiry after
        # rollback so an overdue hold is released immediately instead of waiting
        # for the next page read or scheduler tick.
        if "3-day response window has expired" in message:
            try:
                expired = expire_delivery_request_offers(request_id=request_id, limit=1)
                db.session.commit()
                if expired:
                    return jsonify({"ok": False, "error": "The 3-day response window expired. The temporary stock hold was released."}), 409
            except Exception:
                db.session.rollback()
                current_app.logger.exception("Late requester response expiry failed request_id=%s", request_id)
                return jsonify({"ok": False, "error": "The response deadline has passed, but the hold release could not be finalized. Refresh and try again."}), 500
        return jsonify({"ok": False, "error": message}), getattr(exc, 'status_code', 400)
    except IntegrityError as exc:
        # Preserve the original PostgreSQL diagnostics before rollback so an
        # integrity failure can be identified by its real SQLSTATE/table/column/
        # constraint instead of being hidden behind a generic UI message.
        orig = exc.orig
        diag = getattr(orig, "diag", None)
        sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
        constraint_name = getattr(diag, "constraint_name", None)
        table_name = getattr(diag, "table_name", None)
        column_name = getattr(diag, "column_name", None)
        schema_name = getattr(diag, "schema_name", None)
        message_primary = getattr(diag, "message_primary", None)
        message_detail = getattr(diag, "message_detail", None)
        exception_type = type(orig).__name__
        statement = getattr(exc, "statement", None)
        params = getattr(exc, "params", None)
        db.session.rollback()
        current_app.logger.exception(
            "Requester response integrity failure request_id=%s exception=%s sqlstate=%s "
            "schema=%s table=%s column=%s constraint=%s primary=%s detail=%s statement=%r params=%r",
            request_id, exception_type, sqlstate, schema_name, table_name, column_name,
            constraint_name, message_primary, message_detail, statement, params,
        )
        if constraint_name in {
            "uq_operations_batch_allocations_booking",
            "ck_operations_bookings_replacement_identity",
        }:
            return jsonify({
                "ok": False,
                "error": "The database still has a legacy single-replacement constraint. Run python -m flask db upgrade, then retry Accept. Nothing was changed.",
            }), 409
        if constraint_name in {
            "uq_operations_booking_headers_source_delivery_request",
            "uq_operations_bookings_source_delivery_request_line",
        }:
            return jsonify({
                "ok": False,
                "error": "This Delivery Request already has Booking lineage. Reload Request Details to view the accepted Booking instead of creating another one.",
            }), 409
        if constraint_name in {
            "fk_operations_batch_allocation_lines_inventory_allocation",
            "fk_operations_batch_allocation_lines_inventory_receipt",
            "fk_operations_batch_allocation_lines_location",
        }:
            return jsonify({
                "ok": False,
                "error": "One Warehouse stock allocation changed after the response was sent. Reload the request to view the latest Batch/Location allocation.",
            }), 409
        if constraint_name == "ck_delivery_request_offers_status":
            return jsonify({
                "ok": False,
                "error": "The Warehouse response status could not be finalized by the database. No Booking or stock change was committed.",
            }), 409
        return jsonify({
            "ok": False,
            "error": "A database integrity rule rejected this response. No Booking or stock change was committed; reload Request Details before retrying.",
        }), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Requester response failed request_id=%s", request_id)
        return jsonify({"ok": False, "error": "Unable to save the response. Nothing was changed."}), 500


@bp.post('/operations/status/<int:request_id>/request-changes')
@login_required
def request_changes(request_id):
    if not module_permissions(current_user,'operations_delivery_request').edit:abort(403)
    data=request.get_json(silent=True) or {}
    try:
        offer=request_warehouse_changes(request_id=request_id,actor_user=current_user,remarks=data.get('remarks'),expected_version=data.get('version'),expected_cycle=data.get('workflow_cycle',1))
        values=dict(event_code='DELIVERY_REQUEST_CHANGES',message=f'{offer.delivery_request.request_ref}: {offer.change_request_remarks}',
            source_type='DELIVERY_REQUEST',source_id=request_id,target_action='DELIVERY_WAREHOUSE_REVISION',
            event_key=f'delivery-changes:{offer.id}:{offer.version}',reference=offer.delivery_request.request_ref)
        if offer.created_by_user_id:
            emit_event(user_ids=(offer.created_by_user_id,),permission_key='warehouse_delivery_requests',capability='edit',**values)
        else:
            emit_permission_event(permission_key='warehouse_delivery_requests',capability='edit',**values)
        response = dict(ok=True,version=offer.version,warnings=communication_warnings(),message='Returned to Warehouse for revision. The previous submitted response remains in history; Warehouse starts fresh and stock is revalidated on final submission.')
        db.session.commit()
        return jsonify(response)
    except DeliveryRequestOfferError as exc:
        db.session.rollback();return jsonify(ok=False,error=str(exc)),409 if 'another session' in str(exc) else getattr(exc,'status_code',400)


@bp.post('/operations/status/<int:request_id>/reopen')
@login_required
def reopen_request(request_id):
    from .reopening import reopen_request as reopen
    from .approval_services import ApprovalConflict, ApprovalNotFound, ApprovalPermissionError
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) - {'reason', 'cycle', 'requested_delivery'}:
        return jsonify(ok=False, error='Submit only the current request cycle, Reopening Reason and any required delivery date.'), 400
    try:
        row, event = reopen(request_id=request_id, actor_user=current_user,
            reason=payload.get('reason'), expected_cycle=payload.get('cycle'),
            requested_delivery=payload.get('requested_delivery'))
        result = {'ok': True, 'id': str(row.id), 'reference': row.request_ref,
            'status': row.status, 'status_label': row.status_label, 'cycle': row.workflow_cycle,
            'reopen_reference': event.reopen_ref,
            'redirect': url_for('delivery_requests.operations_request_details', request_id=row.id),
            'message': (f'{row.request_ref} reopened and sent to ASN Booking Request.' if row.status == 'PENDING_ASN_BOOKING'
                        else f'{row.request_ref} reopened for fresh Delivery Request Approval.')}
        db.session.commit()
        return jsonify(result)
    except (ApprovalConflict, ApprovalNotFound, ApprovalPermissionError, DeliveryRequestValidationError) as exc:
        db.session.rollback()
        status = 403 if isinstance(exc, ApprovalPermissionError) else 404 if isinstance(exc, ApprovalNotFound) else 409 if isinstance(exc, ApprovalConflict) else 400
        return jsonify(ok=False, error=str(exc)), status
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Delivery Request reopening failed request_id=%s', request_id)
        return jsonify(ok=False, error='The Delivery Request could not be reopened. Its rejected record was kept unchanged.'), 500


@bp.get('/attention-required')
@login_required
def attention_required():
    from SIERRA_HEALTHCARE.app.independent.database import target
    from .attention import attention_payload
    if target() != 'healthcare' or not current_user.is_active or current_user.access_status != 'ACTIVE' or current_user.must_change_password:
        abort(403)
    response = jsonify(attention_payload(current_user))
    response.headers['Cache-Control'] = 'private, no-store'
    response.vary.add('Cookie')
    return response


from .approval_routes import register_approval_routes
register_approval_routes(bp)


# Celiac pool response endpoints. Each write is one existing Healthcare session
# transaction; read endpoints never create a preparation or reserve inventory.
def _celiac_preparation_urls(request_id):
    return {**_preparation_urls(request_id),
        'data': url_for('delivery_requests.celiac_preparation_data', request_id=request_id),
        'selection': url_for('delivery_requests.celiac_preparation_selection', request_id=request_id),
        'timing': url_for('delivery_requests.celiac_preparation_timing', request_id=request_id),
        'shortage': url_for('delivery_requests.celiac_preparation_shortage', request_id=request_id),
        'items': url_for('delivery_requests.celiac_preparation_items', request_id=request_id),
        'batches': url_for('delivery_requests.celiac_preparation_batches', request_id=request_id),
        'allocations': url_for('delivery_requests.celiac_preparation_add', request_id=request_id),
        'allocation_action': url_for('delivery_requests.celiac_preparation_allocation', request_id=request_id, allocation_id=0).replace('/0/details', '/0'),
        'summary_pdf': url_for('delivery_requests.celiac_preparation_pdf', request_id=request_id),
        'send': url_for('delivery_requests.celiac_preparation_submit', request_id=request_id)}


def _celiac_result(result, request_id):
    if isinstance(result, dict) and 'preparation' in result:
        result = {**result, 'urls': _celiac_preparation_urls(request_id)}
    return jsonify(result)


def _celiac_mutation(request_id, callback, *args):
    try:
        result = callback(request_id, current_user, *args, request.get_json(silent=True))
        response = _celiac_result(result, request_id)
        db.session.commit()
        return response
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        db.session.rollback()
        return _preparation_error(exc)
    except IntegrityError:
        db.session.rollback()
        current_app.logger.exception('Celiac preparation integrity failure request_id=%s', request_id)
        return jsonify(ok=False, error='The stock or response changed concurrently. Reload the saved preparation before continuing.'), 409


@bp.get('/<int:request_id>/celiac-preparation/data')
@login_required
def celiac_preparation_data(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import data
    try:
        return _celiac_result(data(request_id, current_user, po_id=request.args.get('po_id')), request_id)
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        return _preparation_error(exc)


@bp.post('/<int:request_id>/celiac-preparation/selection')
@login_required
def celiac_preparation_selection(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import save_selection
    return _celiac_mutation(request_id, save_selection)


@bp.post('/<int:request_id>/celiac-preparation/timing')
@login_required
def celiac_preparation_timing(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import save_timing
    return _celiac_mutation(request_id, save_timing)


@bp.post('/<int:request_id>/celiac-preparation/shortage')
@login_required
def celiac_preparation_shortage(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import save_shortage
    return _celiac_mutation(request_id, save_shortage)


@bp.get('/<int:request_id>/celiac-preparation/items')
@login_required
def celiac_preparation_items(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import items
    try:
        return jsonify(items(request_id, current_user, request_line_id=request.args.get('request_line_id'),
            query=request.args.get('q', ''), page=request.args.get('page', '1'),
            editing_allocation_id=request.args.get('editing_allocation_id')))
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        return _preparation_error(exc)


@bp.get('/<int:request_id>/celiac-preparation/batches')
@login_required
def celiac_preparation_batches(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import batches
    try:
        return jsonify(batches(request_id, current_user, request_line_id=request.args.get('request_line_id'),
            item_id=request.args.get('item_id'), page=request.args.get('page', '1'),
            editing_allocation_id=request.args.get('editing_allocation_id')))
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        return _preparation_error(exc)


@bp.post('/<int:request_id>/celiac-preparation/allocations')
@login_required
def celiac_preparation_add(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import add_allocation
    return _celiac_mutation(request_id, add_allocation)


@bp.get('/<int:request_id>/celiac-preparation/allocations/<int:allocation_id>')
@bp.get('/<int:request_id>/celiac-preparation/allocations/<int:allocation_id>/details')
@login_required
def celiac_preparation_allocation(request_id, allocation_id):
    _warehouse_edit_required()
    from .celiac_preparation import details
    try:
        return jsonify(details(request_id, current_user, allocation_id))
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        return _preparation_error(exc)


@bp.post('/<int:request_id>/celiac-preparation/allocations/<int:allocation_id>/remove')
@login_required
def celiac_preparation_remove(request_id, allocation_id):
    _warehouse_edit_required()
    from .celiac_preparation import remove_allocation
    return _celiac_mutation(request_id, remove_allocation, allocation_id)


@bp.post('/<int:request_id>/celiac-preparation/allocations/<int:allocation_id>/update')
@login_required
def celiac_preparation_update(request_id, allocation_id):
    _warehouse_edit_required()
    from .celiac_preparation import update_allocation
    return _celiac_mutation(request_id, update_allocation, allocation_id)


@bp.post('/<int:request_id>/celiac-preparation/summary.pdf')
@login_required
def celiac_preparation_pdf(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import summary_pdf
    try:
        content, filename = summary_pdf(request_id, current_user, request.get_json(silent=True))
        return send_file(BytesIO(content), mimetype='application/pdf', as_attachment=True, download_name=filename, max_age=0)
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        return _preparation_error(exc)


@bp.post('/<int:request_id>/celiac-preparation/submit')
@login_required
def celiac_preparation_submit(request_id):
    _warehouse_edit_required()
    from .celiac_preparation import submit
    try:
        offer = submit(request_id, current_user, request.get_json(silent=True))
        row = offer.delivery_request
        replayed = bool(getattr(offer, '_submission_replayed', False))
        approval_required = offer.status == OFFER_STATUS_AWAITING_RESPONSE
        if approval_required and not replayed:
            emit_event(event_code='DELIVERY_REQUEST_REVISED' if offer.version > 1 else 'DELIVERY_REQUEST_RESPONSE',
                user_ids=(row.requested_by_user_id,), permission_key='operations_delivery_request',
                message=f'Warehouse response for {row.request_ref} is awaiting your explicit approval. Review the items, batches and expiry dates.',
                source_type='DELIVERY_REQUEST', source_id=row.id, target_action='DELIVERY_REQUESTER_REVIEW',
                event_key=f'delivery-request-response:{offer.id}:{offer.version}', reference=row.request_ref)
        result = {'ok': True, 'offer_id': str(offer.id), 'request_id': str(row.id),
            'offer_status': offer.status, 'request_status': row.status, 'version': int(offer.version),
            'idempotent': replayed, 'approval_required': approval_required, 'auto_approved': False,
            'redirect_url': url_for('delivery_requests.request_details', request_id=row.id)}
        db.session.commit()
        return jsonify(result)
    except (DeliveryRequestOfferError, DeliveryRequestValidationError, ValueError) as exc:
        db.session.rollback()
        return _preparation_error(exc)
    except IntegrityError:
        db.session.rollback()
        current_app.logger.exception('Celiac response submission integrity failure request_id=%s', request_id)
        return jsonify(ok=False, error='The response or stock changed concurrently. Reload its current saved state.'), 409

# Keep the canonical Healthcare Delivery Request blueprint and its request guards.
from . import coordinator, asn_intake
