"""First approval screens on the existing Delivery Requests blueprint."""
from apex_runtime.action_registry import destination as action_destination
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import abort, current_app, flash, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_, select

from SIERRA_HEALTHCARE.app.core.pagination import paginate, Page
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, SalesArea
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from .approval_models import DeliveryRequestApproval
from .approval_services import (
    ApprovalConflict, ApprovalNotFound, ApprovalPermissionError, DeliveryRequestValidationError,
    approval_history_for_user, approval_information, approval_load_options, approval_permissions, decide_request_approval,
    edit_original_request, full_request_scope_predicate, get_approval_request,
    requester_edit_allowed, resubmit_original_request,
)
from .models import DeliveryRequest, DeliveryRequestLine, DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED, current_cycle_offer


def _load(request_id):
    try:
        return get_approval_request(request_id, user=current_user)
    except ApprovalNotFound:
        abort(404)


def _editable(row, *, requester):
    if requester:
        if not requester_edit_allowed(current_user, row):
            abort(403)
    elif not approval_permissions(current_user)['edit']:
        abort(403)
    if row.approval.status not in ('PENDING', 'RETURNED') or row.status not in (
            DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED) or current_cycle_offer(row) or row.booking_header:
        abort(409, description='Only an original request awaiting approval or correction can be edited.')


def editor_config(row, *, requester=False):
    from .delivery_timing import requested_delivery_payload
    initial = {'requested_delivery': requested_delivery_payload(row), 'remarks': row.remarks or '', 'po_number': row.po_references[0] if len(row.po_references) == 1 else '',
        'request_mode': row.request_mode, 'area_id': str(row.celiac_area_id or ''), 'area_name': row.celiac_area_name,
        'hospital_name': row.hospital_name or '', 'delivery_location': row.delivery_location or '',
        'number_of_breads': str(row.number_of_breads) if row.number_of_breads is not None else None,
        'number_of_meals': str(row.number_of_meals) if row.number_of_meals is not None else '', 'box_size': getattr(row, 'box_size', None) or '',
        'replacement_allowed': '' if row.is_private and row.replacement_allowed is None else 'yes' if row.effective_replacement_allowed else 'no',
        'lines': [{'id': str(line.id), 'operations_entry_id': str(line.operations_entry_id or ''),
            'item_id': str(line.item_id), 'item_code': line.item.item_code, 'nupco_code': line.item.nupco_code or '',
            'item_name': line.item.item_name, 'line_number': line.operations_entry.line_number if line.operations_entry else '',
            'requested_qty': str(line.requested_qty)} for line in row.lines]}
    return {'requestId': str(row.id), 'requestType': row.request_type, 'boundPo': bool(row.celiac_note_id), 'noteBased': bool(row.celiac_note_id), 'version': str(row.approval.version),
        'mode': 'requester' if requester else 'approver', 'initial': initial,
        'saveUrl': url_for('delivery_requests.requester_edit' if requester else 'delivery_requests.approval_edit', request_id=row.id),
        'resubmitUrl': url_for('delivery_requests.requester_resubmit', request_id=row.id) if requester else None,
        'celiacPreviewUrl': url_for('delivery_requests.requester_celiac_preview' if requester else 'delivery_requests.approval_celiac_preview', request_id=row.id) if row.is_celiac else None,
        'backUrl': url_for('delivery_requests.operations_request_details' if requester else 'delivery_requests.approval_details', request_id=row.id),
        'candidatesUrl': url_for('delivery_requests.approval_editor_candidates', request_id=row.id)}


def _payload():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise DeliveryRequestValidationError('Submit a valid JSON request.')
    return payload


def _error(exc):
    db.session.rollback()
    status = 403 if isinstance(exc, ApprovalPermissionError) else 404 if isinstance(exc, ApprovalNotFound) else 409 if isinstance(exc, ApprovalConflict) else 400
    return jsonify(ok=False, error=str(exc)), status


def _paged_mappings(stmt):
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    from SIERRA_HEALTHCARE.app.core.queue_sort import chronological
    stmt = chronological(stmt, DeliveryRequest.created_at, DeliveryRequest.id)
    total = db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, request.args.get('page', 1, type=int) or 1)
    if page > pages:
        page = 1
    rows = list(db.session.execute(stmt.limit(per_page).offset((page - 1) * per_page)).mappings())
    return rows, Page(items=rows, page=page, per_page=per_page, total=total)


def approval_filtered_statement(user, filters, *, candidates_only=False):
    from .facilities import filter_requests
    stmt = select(DeliveryRequest).join(DeliveryRequestApproval).where(
        DeliveryRequest.approval_required.is_(True), full_request_scope_predicate(user)).options(*approval_load_options())
    if filters.get('status', ''):
        stmt = stmt.where(DeliveryRequestApproval.status == filters.get('status', ''))
    if filters.get('request_type', ''):
        from .coordinator_models import AsnTask
        kind = filters['request_type']
        if kind in ('ASN_REQUEST', 'PO_DELIVERY'):
            native = DeliveryRequest.asn_task.has(AsnTask.source == 'REQUEST')
            stmt = stmt.where(DeliveryRequest.request_type == 'PO_DELIVERY', native if kind == 'ASN_REQUEST' else ~native)
        else:
            stmt = stmt.where(DeliveryRequest.request_type == kind)
    if filters.get('q', ''):
        pattern = '%' + filters.get('q', '') + '%'
        from SIERRA_HEALTHCARE.app.core.models import User
        stmt = stmt.where(or_(DeliveryRequest.request_ref.ilike(pattern),
            DeliveryRequest.requested_by.has(User.username.ilike(pattern)),
            DeliveryRequest.operations_order.has(OperationsOrder.external_po_number.ilike(pattern)),
            DeliveryRequest.lines.any(DeliveryRequestLine.operations_entry.has(
                OperationsOrderLine.order.has(OperationsOrder.external_po_number.ilike(pattern)))),
            DeliveryRequest.lines.any(DeliveryRequestLine.item.has(or_(Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)))))))
    if filters.get('requested_date', ''):
        try:
            day = date.fromisoformat(filters.get('requested_date', ''))
            last=date.fromisoformat(filters.get('requested_date_to') or filters['requested_date'])
            day,last=sorted((day,last))
        except ValueError:
            abort(400, description='Use a valid request date.')
        start = datetime.combine(day, time.min, tzinfo=ZoneInfo(current_app.config.get('APP_TIMEZONE', 'Asia/Riyadh')))
        stmt = stmt.where(DeliveryRequest.created_at >= start.astimezone(timezone.utc),
            DeliveryRequest.created_at < (start + timedelta(days=(last-day).days+1)).astimezone(timezone.utc))
    stmt = stmt.order_by(case((DeliveryRequest.status == DELIVERY_REQUEST_PENDING_APPROVAL, 0), else_=1),
        DeliveryRequest.created_at.desc(), DeliveryRequest.id.desc())
    stmt = filter_requests(stmt, user, filters)
    from .stages import staged
    return action_destination(stmt if candidates_only else staged(stmt), 'delivery_request', DeliveryRequest.id, user=user)


def register_approval_routes(bp):
    @bp.get('/approval')
    @login_required
    def approval_list():
        if not approval_permissions(current_user)['view']:
            abort(403)
        filters = {key: str(request.args.get(key, '') or '').strip()[:200]
                   for key in ('q', 'status', 'request_type', 'requested_date', 'requested_date_to')}
        if request.args.get('_facets') == '1':
            from SIERRA_HEALTHCARE.app.core.facets import delivery_approval_facets
            return delivery_approval_facets(current_user)
        from . import facilities
        if '_choice' not in request.args:
            filters['facility_name'] = facilities.selections(request.args, 'facility_name')
        stmt = approval_filtered_statement(current_user, filters, candidates_only='_choice' not in request.args)
        if request.args.get('attention') == 'approval':
            from .attention import actionable_predicate
            stmt = stmt.where(actionable_predicate(current_user, 'approval'))
        if '_choice' in request.args:
            if request.args['_choice'] != 'facility_name':
                abort(400)
            return facilities.choices(stmt, current_user, request.args)
        from .register_page import register_page
        page, retained = register_page(stmt, filters, request.args.get('page', 1, type=int), approval=True)
        return render_template('delivery_requests/approval_list.html', request_page=page,
            rows=page.items, filters=filters, retained_request=retained)

    @bp.get('/approval/<int:request_id>')
    @login_required
    def approval_details(request_id):
        permissions = approval_permissions(current_user)
        if not permissions['view']:
            abort(403)
        row = _load(request_id)
        # A cancelled request retains its approval history, but no live actions.
        if row.status not in (DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED):
            permissions = {**permissions, 'approve': False, 'reject': False, 'return_for_edit': False, 'edit': False}
        if request.headers.get('X-APEX-Preview') == 'record':
            # The compact preview replaces the complete temporary loading shell.
            # History stays available in the existing full detail view and does
            # not delay the data needed for this first-approval decision.
            actions = [action for action, key in (('APPROVE', 'approve'), ('REJECT', 'reject'), ('RETURN', 'return_for_edit'))
                       if row.approval.status == 'PENDING' and permissions[key]]
            return render_template('delivery_requests/_approval_preview.html', delivery_request=row, approval=row.approval,
                approval_permissions=permissions, approval_information=approval_information(row),
                approval_preview_config={'requestId': str(row.id), 'version': str(row.approval.version),
                    'url': url_for('delivery_requests.approval_action', request_id=row.id), 'actions': actions})
        return render_template('delivery_requests/approval_details.html', delivery_request=row, approval=row.approval,
            approval_history=approval_history_for_user(current_user, row), approval_permissions=permissions,
            can_edit_returned=requester_edit_allowed(current_user, row), requester_edit_url=None)

    @bp.post('/approval/<int:request_id>/action')
    @login_required
    def approval_action(request_id):
        try:
            payload = _payload()
            if set(payload) - {'version', 'action', 'remarks'}:
                raise DeliveryRequestValidationError('Submit only the decision, version and remarks.')
            row = decide_request_approval(request_id=request_id, actor_user=current_user,
                expected_version=payload.get('version'), action=payload.get('action'), remarks=payload.get('remarks'))
            db.session.commit()
            from .lifecycle import delivery_status_presentation
            return jsonify(ok=True, version=str(row.approval.version), status=row.status,
                request_id=str(row.id), approval_status=row.approval.status,
                approval_presentation=delivery_status_presentation(row.approval.status, row.approval.status_label),
                redirect_url=url_for('delivery_requests.approval_details', request_id=row.id))
        except DeliveryRequestValidationError as exc:
            return _error(exc)
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Original Delivery Request decision failed request_id=%s', request_id)
            return jsonify(ok=False, error='The decision was not saved. Reload the request before retrying.'), 500

    def _edit(request_id, *, requester):
        if request.method == 'POST':
            try:
                payload = _payload()
                row = edit_original_request(request_id=request_id, actor_user=current_user,
                    expected_version=payload.get('version'), payload=payload, requester=requester)
                db.session.commit()
                return jsonify(ok=True, version=str(row.approval.version), message='Changes saved to the same Delivery Request.')
            except DeliveryRequestValidationError as exc:
                return _error(exc)
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Original Delivery Request edit failed request_id=%s', request_id)
                return jsonify(ok=False, error='Changes were not saved. Reload the request before retrying.'), 500
        row = _load(request_id)
        _editable(row, requester=requester)
        from .approval_services import _native_asn
        if row.is_po_delivery and _native_asn(row):
            from .asn_intake import render_intake
            return render_intake(row, requester=requester)
        return render_template('delivery_requests/approval_edit.html', delivery_request=row, approval=row.approval,
            approval_permissions=approval_permissions(current_user), editor_config=editor_config(row, requester=requester))

    @bp.route('/approval/<int:request_id>/edit', methods=['GET', 'POST'])
    @login_required
    def approval_edit(request_id):
        return _edit(request_id, requester=False)

    def _celiac_preview(request_id, *, requester):
        from .celiac_snapshots import preview_celiac_correction
        try:
            payload = _payload()
            result = preview_celiac_correction(request_id=request_id, actor_user=current_user,
                expected_version=payload.get('version'), payload=payload, requester=requester)
            return jsonify(ok=True, **result)
        except DeliveryRequestValidationError as exc:
            return _error(exc)
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Celiac correction preview failed request_id=%s', request_id)
            return jsonify(ok=False, error='The quantity review could not be prepared. Reload the request before retrying.'), 500

    @bp.post('/approval/<int:request_id>/celiac-preview')
    @login_required
    def approval_celiac_preview(request_id):
        return _celiac_preview(request_id, requester=False)

    @bp.post('/operations/status/<int:request_id>/celiac-preview')
    @login_required
    def requester_celiac_preview(request_id):
        return _celiac_preview(request_id, requester=True)

    @bp.route('/operations/status/<int:request_id>/edit', methods=['GET', 'POST'])
    @login_required
    def requester_edit(request_id):
        return _edit(request_id, requester=True)

    @bp.post('/operations/status/<int:request_id>/resubmit')
    @login_required
    def requester_resubmit(request_id):
        try:
            payload = _payload()
            if set(payload) - {'version', 'remarks', 'corrections'}:
                raise DeliveryRequestValidationError('Submit only the version, resubmission remarks and permitted ASN corrections.')
            row = resubmit_original_request(request_id=request_id, actor_user=current_user,
                expected_version=payload.get('version'), remarks=payload.get('remarks'), corrections=payload.get('corrections'))
            result = dict(ok=True, version=str(row.approval.version), status=row.status,
                redirect_url=url_for('delivery_requests.operations_request_details', request_id=row.id))
            if row.status == 'PENDING_ASN_BOOKING':
                result.update(reference=row.request_ref, message=f'{row.request_ref} resubmitted to ASN Booking Request.')
            db.session.commit()
            if result.get('message'):
                flash(result['message'], 'success')
            return jsonify(result)
        except DeliveryRequestValidationError as exc:
            return _error(exc)
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Delivery Request resubmission failed request_id=%s', request_id)
            return jsonify(ok=False, error='Resubmission was not saved. Reload the request before retrying.'), 500

    @bp.get('/approval/<int:request_id>/candidates')
    @login_required
    def approval_editor_candidates(request_id):
        row = _load(request_id)
        own_returned = requester_edit_allowed(current_user, row)
        _editable(row, requester=own_returned)
        kind = request.args.get('kind', '')
        q = str(request.args.get('q', '') or '').strip()[:180]
        permitted_kinds = {'pos', 'lines'} if row.is_po_delivery else {'items'} if row.is_private else {'areas'}
        if kind not in permitted_kinds:
            abort(400, description='Select the appropriate request candidate type.')
        if kind in ('pos', 'lines'):
            from .celiac import ordinary_po_predicate
            from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import bookable_operations_lines_statement
            from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
            actor_scope = operations_line_scope_predicate(current_user)
            owner_scope = operations_line_scope_predicate(row.requested_by)
            if kind == 'pos':
                stmt = select(OperationsOrder.external_po_number.label('po_number'),
                    func.min(OperationsOrderLine.area).label('area'), func.min(OperationsOrderLine.hospital).label('hospital')).join(
                    OperationsOrderLine, OperationsOrderLine.operations_order_id == OperationsOrder.id).where(
                    OperationsOrderLine.is_active.is_(True), OperationsOrderLine.item_id.is_not(None), ordinary_po_predicate())
                for predicate in (actor_scope, owner_scope):
                    if predicate is not None:
                        stmt = stmt.where(predicate)
                if q:
                    pattern = '%' + q + '%'
                    stmt = stmt.where(or_(OperationsOrder.external_po_number.ilike(pattern),
                        OperationsOrderLine.area.ilike(pattern), OperationsOrderLine.hospital.ilike(pattern)))
                stmt = stmt.group_by(OperationsOrder.external_po_number).order_by(OperationsOrder.external_po_number)
                values, page = _paged_mappings(stmt)
                items = [dict(value) for value in values]
            else:
                po = str(request.args.get('po_number', '') or '').strip()[:190]
                if not po:
                    return jsonify(ok=True, items=[], total=0, page=1, pages=1, has_more=False)
                stmt = bookable_operations_lines_statement(q, po_number=po, limit=None, user=row.requested_by)
                if row.is_celiac:
                    from .celiac import celiac_line_predicate
                    stmt = stmt.where(celiac_line_predicate(), OperationsOrderLine.operations_order_id == row.operations_order_id,
                        OperationsOrderLine.area_id == row.celiac_area_id, item_cost_visibility_predicate(current_user))
                else:
                    stmt = stmt.where(ordinary_po_predicate(), item_cost_visibility_predicate(current_user))
                if actor_scope is not None:
                    stmt = stmt.where(actor_scope)
                page = paginate(stmt, request.args.get('page', 1, type=int))
                snapshots = tracking_quantity_snapshots_by_line_ids([line.id for line in page.items])
                from .services import active_requested_qty_by_entry
                active = active_requested_qty_by_entry([line.id for line in page.items], exclude_request_id=row.id)
                items = [{'operations_entry_id': str(line.id), 'line_number': line.line_number,
                    'item_id': str(line.item_id), 'item_code': line.item.item_code, 'nupco_code': line.item.nupco_code or '',
                    'item_name': line.item.item_name, 'requestable_qty': str(max(0, snapshots[line.id].remaining_qty))}
                    for line in page.items if not active.get(line.id)]
        elif kind == 'items':
            stmt = select(Item).where(Item.is_active.is_(True), item_cost_visibility_predicate(current_user),
                item_cost_visibility_predicate(row.requested_by))
            if q:
                pattern = '%' + q + '%'
                stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))
            page = paginate(stmt.order_by(Item.item_name, Item.id), request.args.get('page', 1, type=int))
            items = [{'item_id': str(item.id), 'item_code': item.item_code, 'nupco_code': item.nupco_code or '',
                      'item_name': item.item_name} for item in page.items]
        else:
            from .celiac import authorized_area_statement
            own_areas = authorized_area_statement(row.requested_by).with_only_columns(SalesArea.id).order_by(None)
            stmt = authorized_area_statement(current_user, search=q).where(SalesArea.id.in_(own_areas))
            page = paginate(stmt, request.args.get('page', 1, type=int))
            items = [{'area_id': str(area.id), 'area_name': area.name} for area in page.items]
        return jsonify(ok=True, items=items, page=page.page, pages=page.pages, total=page.total, has_more=page.has_next)
