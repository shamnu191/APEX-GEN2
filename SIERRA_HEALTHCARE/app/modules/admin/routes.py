from sqlalchemy import String, cast
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding
from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text, metadata_presentation
from SIERRA_HEALTHCARE.app.core.reference_presentation import inventory_search
from datetime import datetime, time, timezone

from flask import Blueprint, abort, current_app, flash, redirect, jsonify, request, send_file, url_for
from flask import render_template
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError, DBAPIError, TimeoutError as PoolTimeout
from sqlalchemy.orm import joinedload, selectinload
from zoneinfo import ZoneInfo

from SIERRA_HEALTHCARE.app.core.database import alembic_revision, database_status
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, SalesProfile, User
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import admin_required, generate_temporary_password, permission_required, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime, utcnow
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, StockActivity
from SIERRA_HEALTHCARE.app.modules.email_connections.models import PasswordResetRequest, UserEmailConnection
from SIERRA_HEALTHCARE.app.modules.email_connections.services import (PasswordResetError, ensure_user_email_unique, reset_user_password_secure, validate_user_email)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import backfill_unambiguous_sales_assignments
from SIERRA_HEALTHCARE.app.modules.admin.sales_accounts import configure_sales_account
from SIERRA_HEALTHCARE.app.modules.admin.account_access import configure_account_access
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, WarehouseReceipt
from SIERRA_HEALTHCARE.app.extensions import db
from apex_runtime.user_access import AccessError, initial_snapshot as initial_access_snapshot, snapshot as access_snapshot, summaries as access_summaries, stage_create, stage_update, complete_update, retry_update, committed_create_operation, recover_commit, _sync_error

bp = Blueprint("admin", __name__, url_prefix="/admin")


def _audit_statement(args=None):
    args = request.args if args is None else args
    stmt = select(AuditEvent).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
    q = args.get("q", "").strip()
    module = args.get("module", "").strip()
    action = args.get("action", "").strip()
    date_from = args.get("date_from", "").strip()
    date_to = args.get("date_to", "").strip()

    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            AuditEvent.summary.ilike(pattern),
            AuditEvent.reference.ilike(pattern),
            AuditEvent.display_reference.ilike(pattern),
            AuditEvent.module.ilike(pattern),
            AuditEvent.action.ilike(pattern),
        ))
    if module:
        stmt = stmt.where(AuditEvent.module == module)
    if action:
        stmt = stmt.where(AuditEvent.action == action)

    business_tz = ZoneInfo(current_app.config["APP_TIMEZONE"])
    if date_from:
        local_start = datetime.combine(datetime.strptime(date_from, "%Y-%m-%d").date(), time.min, business_tz)
        stmt = stmt.where(AuditEvent.created_at >= local_start.astimezone(timezone.utc))
    if date_to:
        local_end = datetime.combine(datetime.strptime(date_to, "%Y-%m-%d").date(), time.max, business_tz)
        stmt = stmt.where(AuditEvent.created_at <= local_end.astimezone(timezone.utc))
    return stmt


def _audit_remarks(event: AuditEvent) -> str:
    """Return the real user-entered reason/remarks when present; never fabricate."""
    metadata = event.event_metadata or {}
    candidate_keys = (
        "remarks", "reason", "edit_reason", "procurement_remarks", "requester_reason",
        "void_reason", "damage_remarks", "cancellation_reason", "removal_reason",
    )
    for key in candidate_keys:
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    # Some multi-line actions store user-entered reasons inside child line metadata.
    lines = metadata.get("lines")
    if isinstance(lines, list):
        values = []
        for row in lines:
            if not isinstance(row, dict):
                continue
            for key in candidate_keys:
                value = row.get(key)
                if isinstance(value, str) and value.strip():
                    values.append(value.strip())
                    break
        if values:
            return "; ".join(dict.fromkeys(values))
    return "—"


def _audit_activity(event: AuditEvent) -> str:
    return (event.action or "activity").replace("_", " ").title()


@bp.get("/")
@login_required
@permission_required("admin_audit", "view")
def dashboard():
    if request.args.get('_facets')=='1':
        from SIERRA_HEALTHCARE.app.core.facets import render_facets,Facet
        return render_facets(_audit_statement,{'module':Facet(AuditEvent.module),'action':Facet(AuditEvent.action)})
    page_number = request.args.get("page", 1, type=int)
    activity_page = paginate(_audit_statement(), page=page_number)
    db_info = database_status()
    admin_count = db.session.execute(
        select(func.count(User.id)).where(User.is_admin.is_(True), User.is_active.is_(True))
    ).scalar_one()
    # Facets provide complete authorized choices on demand; keep URL selections
    # visible without scanning historical audit values during the first page.
    module_options = [request.args['module']] if request.args.get('module') else []
    action_options = [request.args['action']] if request.args.get('action') else []

    return render_template(
        "admin/dashboard.html",
        activity_page=activity_page,
        db_info=db_info,
        admin_count=admin_count,
        migration_revision=alembic_revision(),
        module_options=module_options,
        action_options=action_options,
        audit_activity=_audit_activity,
        audit_remarks=_audit_remarks,
    )


@bp.get("/activity.xlsx")
@login_required
@permission_required("admin_audit", "view")
def export_activity():
    stmt = _audit_statement()
    result = db.session.execute(stmt.execution_options(stream_results=True, max_row_buffer=1000)).scalars().yield_per(1000)
    rows = (
        (
            event.id,
            format_business_datetime(event.created_at),
            event.actor.username if event.actor else "System / Unknown",
            event.module,
            _audit_activity(event),
            event.entity_type or "",
            event.entity_id or "",
            event.display_reference or "",
            event.display_summary,
            _audit_remarks(event),
        )
        for event in result
    )
    output = xlsx_response_bytes(
        ["ID", "Date & Time (Asia/Riyadh)", "Actor", "Module", "Activity", "Entity Type", "Entity ID", "Reference", "Summary", "Remarks"],
        rows,
        report_name="Admin Activity Report",
        sheet_name="Admin Activity",
        filters={
            "Search": request.args.get("q", "").strip() or None,
            "Module": request.args.get("module", "").strip() or None,
            "Action": request.args.get("action", "").strip() or None,
            "Date From": request.args.get("date_from", "").strip() or None,
            "Date To": request.args.get("date_to", "").strip() or None,
        },
    )
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Admin_Activity_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )




def _username_value(raw) -> str:
    return str(raw or "").strip()


def _username_error(username: str, *, exclude_user_id: int | None = None) -> str | None:
    if len(username) < 3:
        return "Username must be at least 3 characters."
    if len(username) > 80:
        return "Username must be 80 characters or fewer."
    stmt = select(User.id).where(func.lower(func.btrim(User.username)) == username.casefold())
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    if db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None:
        return "That username already exists."
    return None


def _matrix_payload(data, *, existing_user=None):
    payload = data.get("access_matrix")
    if not isinstance(payload, dict):
        raise ValueError("Open the unified User Access matrix before saving account permissions.")
    changes = payload.get('changes')
    # Enabling the role and changing ordinary grants remain separate reviewed
    # actions. An existing Administrator, however, may change the explicit Life
    # Quarantine grant; _stage enforces that exact exception under the user lock.
    enabling_admin = data.get('is_admin') is True and not bool(existing_user and existing_user.is_admin)
    if enabling_admin and isinstance(changes, dict) and any(changes.values()):
        raise ValueError('Save or discard the unsaved submodule selections before enabling Administrator. Saved ordinary grants will remain preserved.')
    return payload


def _matrix_save_message(matrix):
    if matrix is None:
        return 'Healthcare account and permission changes were saved. The Sierra Life result could not be verified. Reload Saved Access or retry the original operation; do not create another user.'
    life = matrix.get('workspaces', {}).get('life', {})
    status = life.get('status')
    if status == 'PENDING':
        return 'Healthcare saved — Sierra Life synchronization pending. ' + (life.get('error') or 'Retry the original saved access operation.')
    if status == 'FAILED':
        return 'Healthcare saved — Sierra Life synchronization failed. ' + (life.get('error') or 'Review the saved permissions and correct the rejected change.')
    if status in {'UNAVAILABLE', 'UNVERIFIED'}:
        return 'Healthcare saved. Sierra Life access could not be verified. ' + (life.get('error') or 'Reload Saved Access.')
    return 'Both workspaces saved successfully.'


def _finish_access(result):
    # The local account transaction is already committed. Never turn a delivery
    # or snapshot failure into a response that claims the account was rolled back.
    try:
        matrix = complete_update(result, current_user)
    except Exception as exc:
        current_app.logger.exception('Committed access operation completion failed: operation=%s event=%s', result.get('operation_id'), result.get('event_id'))
        try:
            db.session.rollback()
        except Exception:
            current_app.logger.exception('Unable to release failed post-commit access transaction')
        return {'access_matrix': None, 'save_status': 'UNVERIFIED', 'central_saved': True,
            'operation_id': result.get('operation_id'), 'event_id': result.get('event_id'),
            'message': _matrix_save_message(None) + ' ' + _sync_error(exc)}
    return {'access_matrix': matrix, 'save_status': matrix['workspaces']['life']['status'],
        'central_saved': True, 'operation_id': result.get('operation_id'), 'event_id': result.get('event_id'),
        'message': _matrix_save_message(matrix)}


def _access_save_failure(exc, *, commit_uncertain=False):
    db.session.rollback()
    if commit_uncertain:
        return jsonify(ok=False, save_status='UNVERIFIED', message='The Healthcare commit could not be verified. Retry the same Save Access operation or reload Saved Access before making another change.'), 503
    if isinstance(exc, AccessError):
        message, status = str(exc), exc.status_code
    elif isinstance(exc, PermissionError):
        message, status = str(exc), 403
    elif isinstance(exc, ValueError):
        message, status = str(exc), 400
    elif isinstance(exc, IntegrityError):
        name = str(getattr(getattr(exc.orig, 'diag', None), 'constraint_name', '') or '')
        if name in {'users_username_key', 'users_email_key', 'uq_users_username', 'uq_users_email'}:
            message, status = 'That username or email already exists.', 409
        else:
            message, status = 'A database constraint prevented saving the access operation. Review the user identity, permission definitions and migrations in the server log.', 409
    elif isinstance(exc, (DBAPIError, PoolTimeout)):
        message, status = _sync_error(exc, 'stage'), 503
    else:
        message, status = 'The Healthcare access transaction failed before commit. Inspect the server log and verify the required user-access migrations.', 500
    if status >= 500 or isinstance(exc, IntegrityError):
        current_app.logger.exception('User access transaction failed before confirmed commit')
    return jsonify(ok=False, save_status='VALIDATION_FAILED', central_saved=False,
        message='No changes saved. ' + message), status


def _account_data(user):
    profile = user.sales_profile
    return {
        'id': str(user.id), 'username': user.username, 'email': user.email,
        'is_admin': bool(user.is_admin), 'staff_access': bool(user.staff_access),
        'access_status': user.access_status, 'has_sales_profile': profile is not None,
        'sales_enabled': bool(profile and profile.enabled),
        'display_name': profile.display_name if profile else user.username,
        'sales_role': profile.sales_role if profile else 'SUPERVISOR',
        'role_label': profile.role_label if profile else None,
        'supervisor_user_id': str(profile.supervisor_user_id) if profile and profile.supervisor_user_id else None,
    }


def _created_response(result, username, temporary_password=None):
    target_id = int(result['target_user_id'])
    finish = _finish_access(result)
    if temporary_password is None:
        finish['message'] += ' This is the existing account from the original create request. If its one-time password was lost, use Reset Password on User Details.'
    return jsonify(ok=True, **finish, details_url=url_for('admin.user_details', user_id=target_id),
        user_id=str(target_id), username=username, temporary_password=temporary_password, show_once=temporary_password is not None)


@bp.get('/users/access-matrix/new')
@login_required
@admin_required
def new_user_access_matrix():
    return jsonify(ok=True, access_matrix=access_snapshot(None, current_user))


@bp.get('/users/<int:user_id>/access-matrix')
@login_required
@admin_required
def user_access_matrix(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    return jsonify(ok=True, access_matrix=access_snapshot(user, current_user))


@bp.post('/users/<int:user_id>/access-matrix/retry')
@login_required
@admin_required
def retry_user_access_matrix(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    payload = request.get_json(silent=True) or {}
    try:
        matrix = retry_update(user, current_user, operation_id=payload.get('operation_id'))
        return jsonify(ok=True, central_saved=True, access_matrix=matrix, save_status=matrix['workspaces']['life']['status'], message=_matrix_save_message(matrix))
    except AccessError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), exc.status_code
    except Exception as exc:
        current_app.logger.exception('Saved access retry failed: user=%s', user_id)
        db.session.rollback()
        return jsonify(ok=False, message='The original access operation is still recoverable. ' + _sync_error(exc)), 503


@bp.get("/users")
@login_required
@admin_required
def users():
    q = request.args.get("q", "").strip()
    tab = request.args.get("tab", "staff").strip().lower()
    if tab not in {"staff", "sales", "active"}:
        tab = "staff"
    page_number = request.args.get("page", 1, type=int)
    stmt = select(User).outerjoin(SalesProfile, SalesProfile.user_id == User.id).options(selectinload(User.module_permissions), selectinload(User.sales_profile).selectinload(SalesProfile.supervisor_user).selectinload(User.sales_profile)).order_by(User.is_admin.desc(), User.username.asc(), User.id.asc())
    if request.args.get("action_required") == "admin.access_requests":
        # The registered reset work includes eligible blocked and Sales users;
        # the ordinary initial Staff tab must not hide part of that work set.
        pass
    elif tab == "sales":
        stmt = stmt.where(SalesProfile.id.is_not(None))
    elif tab == "active":
        stmt = stmt.where(User.is_active.is_(True), User.access_status == "ACTIVE")
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(User.username.ilike(pattern), User.email.ilike(pattern), SalesProfile.display_name.ilike(pattern)))
    from apex_runtime.action_registry import destination
    stmt = destination(stmt, "managed_user", User.id, current_user)
    user_page = paginate(stmt, page=page_number)
    summaries = access_summaries(user_page.items, current_user)
    supervisors = list(db.session.execute(
        select(SalesProfile).join(User, User.id == SalesProfile.user_id).options(selectinload(SalesProfile.user)).where(
            SalesProfile.sales_role == "SUPERVISOR", SalesProfile.active.is_(True), User.is_active.is_(True), User.access_status == "ACTIVE"
        ).order_by(SalesProfile.display_name.asc())
    ).scalars())
    active_staff = db.session.execute(select(func.count(User.id)).outerjoin(SalesProfile, SalesProfile.user_id == User.id).where(User.is_active.is_(True), User.access_status == "ACTIVE", User.staff_access.is_(True))).scalar_one()
    active_sales = db.session.execute(select(func.count(User.id)).join(SalesProfile, SalesProfile.user_id == User.id).where(User.is_active.is_(True), User.access_status == "ACTIVE", SalesProfile.active.is_(True))).scalar_one()
    blocked_users = db.session.execute(select(func.count(User.id)).where(User.access_status == "BLOCKED")).scalar_one()
    visible_user_ids = [int(row.id) for row in user_page.items]
    pending_reset_user_ids: set[int] = set()
    email_connection_statuses: dict[int, str] = {}
    if visible_user_ids:
        pending_reset_user_ids = {
            int(value) for value in db.session.execute(
                select(PasswordResetRequest.user_id).where(
                    PasswordResetRequest.user_id.in_(visible_user_ids), PasswordResetRequest.status == "PENDING"
                )
            ).scalars()
        }
        email_connection_statuses = {
            int(user_id): str(status) for user_id, status in db.session.execute(
                select(UserEmailConnection.user_id, UserEmailConnection.connection_status).where(
                    UserEmailConnection.user_id.in_(visible_user_ids)
                )
            ).all()
        }
    return render_template(
        "admin/users.html", user_page=user_page, q=q, tab=tab, summaries=summaries,
        access_matrix=initial_access_snapshot(), supervisors=supervisors,
        active_staff=int(active_staff or 0), active_sales=int(active_sales or 0), blocked_users=int(blocked_users or 0),
        total_enabled=int(db.session.scalar(select(func.count(User.id)).where(User.is_active.is_(True), User.access_status == "ACTIVE")) or 0),
        pending_reset_user_ids=pending_reset_user_ids, email_connection_statuses=email_connection_statuses,
    )


@bp.post("/users")
@login_required
@admin_required
def create_user():
    data = request.get_json(silent=True) or {}
    username = _username_value(data.get("username"))
    try:
        previous = committed_create_operation(current_user, data.get('access_matrix'), username, data.get('email'))
    except Exception as exc:
        return _access_save_failure(exc)
    if previous:
        return _created_response(previous, username)
    error = _username_error(username)
    if error:
        return jsonify(ok=False, message=error), 400
    try:
        email = validate_user_email(data.get("email"))
        ensure_user_email_unique(email)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    temporary_password = generate_temporary_password()
    access_result = None
    commit_started = False
    try:
        user = User(
            username=username,
            email=email,
            is_admin=False,
            is_active=True,
            access_status="ACTIVE",
            must_change_password=True,
            auth_version=1,
        )
        user.set_password(temporary_password)
        db.session.add(user)
        db.session.flush()
        configure_sales_account(user, data, actor_id=current_user.id)
        configure_account_access(user, data, {}, actor=current_user, creating=True)
        access_result = stage_create(user, current_user, _matrix_payload(data))
        add_audit_event(
            module="admin_users", action="staff_login_created",
            summary=f"User {username} created by {current_user.username}.",
            entity_type="user", entity_id=user.id, reference=username,
            metadata={"active": True, "workspace_permissions": True},
        )
        commit_started = True
        db.session.commit()
    except Exception as exc:
        if commit_started:
            if not recover_commit(access_result):
                return _access_save_failure(exc, commit_uncertain=True)
        else:
            # Concurrent duplicate create requests can race the uniqueness
            # check; recover the original committed operation, never create twice.
            db.session.rollback()
            if isinstance(exc, IntegrityError):
                try:
                    previous = committed_create_operation(current_user, data.get('access_matrix'), username, email)
                except AccessError as error:
                    return _access_save_failure(error)
                if previous:
                    return _created_response(previous, username)
            return _access_save_failure(exc)
    return _created_response(access_result, username, temporary_password)


@bp.post("/users/sales")
@login_required
@admin_required
def create_sales_user():
    data = request.get_json(silent=True) or {}
    username = _username_value(data.get("username"))
    try:
        previous = committed_create_operation(current_user, data.get('access_matrix'), username, data.get('email'))
    except Exception as exc:
        return _access_save_failure(exc)
    if previous:
        return _created_response(previous, username)
    display_name = str(data.get("full_name") or "").strip()
    try:
        email = validate_user_email(data.get("email"))
        ensure_user_email_unique(email)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    role = str(data.get("sales_role") or "").strip().upper()
    access_status = str(data.get("status") or "ACTIVE").strip().upper()
    error = _username_error(username)
    if error:
        return jsonify(ok=False, message=error), 400
    if not display_name or len(display_name) > 200:
        return jsonify(ok=False, message="Full Name is required and must be 200 characters or fewer."), 400
    if role not in {"SUPERVISOR", "SALESMAN"}:
        return jsonify(ok=False, message="Sales Role must be Supervisor or Salesman."), 400
    if access_status not in {"ACTIVE", "BLOCKED"}:
        return jsonify(ok=False, message="Status must be Active or Blocked."), 400
    supervisor_user_id = None
    if role == "SALESMAN":
        try:
            supervisor_user_id = int(data.get("supervisor_user_id"))
        except (TypeError, ValueError):
            return jsonify(ok=False, message="Reporting Supervisor is required for a Salesman."), 400
        supervisor = db.session.execute(select(SalesProfile).join(User, User.id == SalesProfile.user_id).where(
            SalesProfile.user_id == supervisor_user_id, SalesProfile.sales_role == "SUPERVISOR", SalesProfile.active.is_(True),
            User.is_active.is_(True), User.access_status == "ACTIVE"
        )).scalar_one_or_none()
        if supervisor is None:
            return jsonify(ok=False, message="Select an active Sales Supervisor."), 400
    temporary_password = generate_temporary_password()
    access_result = None
    commit_started = False
    try:
        enabled = access_status == "ACTIVE"
        user = User(username=username, email=email, is_admin=False, staff_access=False, is_active=enabled, access_status=access_status, must_change_password=True, auth_version=1)
        user.set_password(temporary_password)
        db.session.add(user); db.session.flush()
        profile = SalesProfile(user_id=user.id, display_name=display_name, sales_role=role, supervisor_user_id=supervisor_user_id, active=enabled)
        db.session.add(profile)
        user.sales_profile = profile
        configure_account_access(user, data, {}, actor=current_user, creating=True)
        access_result = stage_create(user, current_user, _matrix_payload(data))
        backfill = backfill_unambiguous_sales_assignments()
        add_audit_event(module="admin_users", action="sales_login_created", summary=f"Sales Login {username} ({display_name}) created by {current_user.username}.", entity_type="user", entity_id=user.id, reference=username, metadata={"account_type":"Sales","sales_role":role,"supervisor_user_id":supervisor_user_id,"status":access_status,"backfill":backfill})
        commit_started = True
        db.session.commit()
    except Exception as exc:
        if commit_started:
            if not recover_commit(access_result):
                return _access_save_failure(exc, commit_uncertain=True)
        else:
            # Concurrent duplicate create requests can race the uniqueness
            # check; recover the original committed operation, never create twice.
            db.session.rollback()
            if isinstance(exc, IntegrityError):
                try:
                    previous = committed_create_operation(current_user, data.get('access_matrix'), username, email)
                except AccessError as error:
                    return _access_save_failure(error)
                if previous:
                    return _created_response(previous, username)
            return _access_save_failure(exc)
    return _created_response(access_result, username, temporary_password)


@bp.get("/users/<int:user_id>")
@login_required
@admin_required
def user_details(user_id: int):
    user = db.session.execute(
        select(User).where(User.id == user_id).options(
            selectinload(User.module_permissions),
            selectinload(User.sales_profile).selectinload(SalesProfile.supervisor_user),
        )
    ).scalar_one_or_none()
    if user is None:
        abort(404)
    supervisors = list(db.session.execute(
        select(SalesProfile).join(User, User.id == SalesProfile.user_id).options(selectinload(SalesProfile.user)).where(
            SalesProfile.sales_role == "SUPERVISOR", SalesProfile.active.is_(True), User.is_active.is_(True),
            User.access_status == "ACTIVE", User.id != user.id
        ).order_by(SalesProfile.display_name.asc())
    ).scalars())
    # Keep an existing historical/current Reporting Supervisor visible even if that
    # supervisor was later blocked/removed. New hierarchy selections still require
    # an active Supervisor, but unrelated edits must not erase or invalidate history.
    if user.sales_profile is not None and user.sales_profile.supervisor_user_id:
        current_supervisor_id = int(user.sales_profile.supervisor_user_id)
        if all(int(profile.user_id) != current_supervisor_id for profile in supervisors):
            current_supervisor = db.session.execute(
                select(SalesProfile).options(selectinload(SalesProfile.user)).where(
                    SalesProfile.user_id == current_supervisor_id,
                    SalesProfile.sales_role == "SUPERVISOR",
                )
            ).scalar_one_or_none()
            if current_supervisor is not None:
                supervisors.append(current_supervisor)
                supervisors.sort(key=lambda profile: (profile.display_name or "").casefold())
    pending_reset = db.session.execute(
        select(PasswordResetRequest).where(PasswordResetRequest.user_id == user.id, PasswordResetRequest.status == "PENDING")
        .order_by(PasswordResetRequest.requested_at.desc(), PasswordResetRequest.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    email_connection = db.session.execute(
        select(UserEmailConnection).where(UserEmailConnection.user_id == user.id)
    ).scalar_one_or_none()
    return render_template(
        "admin/user_details.html", managed_user=user, access_matrix=access_snapshot(user, current_user), supervisors=supervisors,
        pending_reset=pending_reset, email_connection=email_connection,
    )


@bp.post("/users/<int:user_id>")
@login_required
@admin_required
def update_user(user_id: int):
    # Serialize account privilege changes before locking a target User. Existing
    # identity and permissions then change within this same atomic transaction.
    try:
        db.session.execute(text("SELECT pg_advisory_xact_lock(1280128)"))
        user = db.session.execute(
            select(User).where(User.id == user_id).options(selectinload(User.module_permissions)).with_for_update()
        ).scalar_one_or_none()
        if user is None:
            return jsonify(ok=False, message="The selected user no longer exists. No changes saved."), 404
        data = request.get_json(silent=True) or {}
        username = _username_value(data.get("username", user.username))
        error = _username_error(username, exclude_user_id=user.id)
        if error:
            return jsonify(ok=False, message=error), 400
        try:
            requested_email = data.get("email", user.email)
            # Existing legacy accounts may have no email. An entitlement-only edit
            # must not force a new identity value; populated emails remain required.
            email = None if not user.email and requested_email in (None, "") else validate_user_email(requested_email)
            if email is not None:
                ensure_user_email_unique(email, exclude_user_id=user.id)
        except ValueError as exc:
            return jsonify(ok=False, message=str(exc)), 400
        active = bool(user.is_active)  # Block/unblock is handled only by the dedicated audited actions.
        old_username = user.username
        old_email = str(user.email or "").strip().casefold()
        old_active = bool(user.is_active)
        old_role = user.sales_profile.sales_role if user.sales_profile else None
        old_supervisor = user.sales_profile.supervisor_user_id if user.sales_profile else None
    except Exception as exc:
        return _access_save_failure(exc)
    access_result = None
    account = None
    commit_started = False
    try:
        access_result = stage_update(user, current_user, _matrix_payload(data, existing_user=user))
        if access_result.get('replayed'):
            account = _account_data(user)
            db.session.rollback()
            return jsonify(ok=True, account=account, **_finish_access(access_result))
        user.username = username
        user.email = email
        if old_email and old_email != email.casefold():
            email_connection = db.session.execute(
                select(UserEmailConnection).where(UserEmailConnection.user_id == user.id).with_for_update()
            ).scalar_one_or_none()
            if email_connection is not None:
                email_connection.connection_status = "NEEDS_RECONNECT"
                email_connection.encrypted_refresh_token = None
                email_connection.revoked_at = utcnow()
                email_connection.updated_at = utcnow()
                add_audit_event(
                    module="email_connections", action="email_reconnect_required",
                    summary=f"Email connection for user {username} requires reconnection because the ERP email changed.",
                    entity_type="user_email_connection", entity_id=email_connection.id, reference=username,
                    metadata={"reason": "erp_email_changed", "old_email": old_email, "new_email": email},
                )
        user.is_active = active
        if user.access_status != "REMOVED":
            user.access_status = "ACTIVE" if active else "BLOCKED"
        user.updated_at = utcnow()
        configure_sales_account(user, data, actor_id=current_user.id)
        configure_account_access(user, data, {}, actor=current_user)
        if old_active and not active:
            user.auth_version = int(user.auth_version or 1) + 1
            add_audit_event(
                module="admin_users", action="user_deactivated",
                summary=f"User {username} deactivated by {current_user.username}.",
                entity_type="user", entity_id=user.id, reference=username,
            )
        elif not old_active and active:
            add_audit_event(
                module="admin_users", action="user_reactivated",
                summary=f"User {username} reactivated by {current_user.username}.",
                entity_type="user", entity_id=user.id, reference=username,
            )
        if old_username != username:
            add_audit_event(
                module="admin_users", action="username_updated",
                summary=f"Username changed from {old_username} to {username}.",
                entity_type="user", entity_id=user.id, reference=username,
                metadata={"old_username": old_username, "new_username": username},
            )
        if old_role is not None and user.sales_profile is not None and user.sales_profile.enabled and (old_role != user.sales_profile.sales_role or old_supervisor != user.sales_profile.supervisor_user_id):
            # Salesman assignment is authoritative for team visibility. Keep the
            # explicit Operations supervisor BIGINT/readable field synchronized
            # when the current reporting hierarchy changes.
            if user.sales_profile.sales_role == "SALESMAN" and user.sales_profile.supervisor_user_id:
                from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
                new_supervisor_profile = db.session.execute(
                    select(SalesProfile).where(SalesProfile.user_id == user.sales_profile.supervisor_user_id)
                ).scalar_one()
                assigned_lines = db.session.execute(
                    select(OperationsOrderLine).where(OperationsOrderLine.salesman_user_id == user.id)
                ).scalars()
                for operations_line in assigned_lines:
                    operations_line.supervisor_user_id = int(user.sales_profile.supervisor_user_id)
                    operations_line.supervisor = new_supervisor_profile.display_name
            if old_role != user.sales_profile.sales_role:
                add_audit_event(module="admin_users", action="sales_role_changed", summary=f"Sales role changed for {username}.", entity_type="user", entity_id=user.id, reference=username, metadata={"old_role":old_role,"new_role":user.sales_profile.sales_role,"account_type":"Sales"})
            if old_supervisor != user.sales_profile.supervisor_user_id:
                add_audit_event(module="admin_users", action="reporting_supervisor_changed", summary=f"Reporting Supervisor changed for {username}.", entity_type="user", entity_id=user.id, reference=username, metadata={"old_supervisor_user_id":old_supervisor,"new_supervisor_user_id":user.sales_profile.supervisor_user_id,"account_type":"Sales"})
            backfill_unambiguous_sales_assignments()
        db.session.flush()
        account = _account_data(user)
        commit_started = True
        db.session.commit()
    except Exception as exc:
        if not commit_started or not recover_commit(access_result):
            return _access_save_failure(exc, commit_uncertain=commit_started)
    return jsonify(ok=True, account=account, **_finish_access(access_result))


@bp.post("/users/<int:user_id>/reset-password")
@login_required
@admin_required
def reset_user_password(user_id: int):
    user = db.session.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
    if user is None:
        abort(404)
    payload = request.get_json(silent=True) or {}
    reason = str(payload.get("reason") or "").strip()
    admin_password = str(payload.get("admin_password") or payload.get("password") or "")
    if not reason:
        return jsonify(ok=False, message="Reason is required."), 400
    if not admin_password:
        return jsonify(ok=False, message="Admin Current Password is required."), 400
    if not verify_current_password(current_user, admin_password):
        return jsonify(ok=False, message="Admin Current Password is incorrect."), 403
    try:
        temporary_password = reset_user_password_secure(user=user, actor=current_user, reason=reason)
        db.session.commit()
    except PasswordResetError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Password reset failed for user_id=%s", user_id)
        return jsonify(ok=False, message="Unable to reset password. The existing password remains unchanged."), 500
    return jsonify(
        ok=True, message=f"Password reset for {user.username}.", username=user.username,
        temporary_password=temporary_password, show_once=True,
    )


@bp.post("/users/<int:user_id>/block")
@login_required
@admin_required
def block_user(user_id: int):
    user = db.session.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
    if user is None: abort(404)
    if user.is_admin: return jsonify(ok=False, message="The primary Admin account cannot be blocked."), 403
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason") or "").strip()
    if not reason: return jsonify(ok=False, message="Reason is required."), 400
    if user.access_status == "REMOVED": return jsonify(ok=False, message="Removed access cannot be blocked. Restore/recreate access according to policy."), 400
    try:
        user.is_active = False; user.access_status = "BLOCKED"; user.blocked_at = utcnow(); user.blocked_by = current_user.id; user.block_reason = reason
        user.auth_version = int(user.auth_version or 1) + 1
        if user.sales_profile: user.sales_profile.active = False
        add_audit_event(module="admin_users", action="user_blocked", summary=f"User {user.username} blocked by {current_user.username}.", entity_type="user", entity_id=user.id, reference=user.username, metadata={"reason":reason,"sessions_revoked":True,"account_type":"Sales" if user.sales_profile else "Staff"})
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("User block failed for user_id=%s", user_id)
        return jsonify(ok=False, message="Unable to block User access. Nothing was changed."), 500
    return jsonify(ok=True, message=f"Access blocked for {user.username}. Existing sessions were revoked.")


@bp.post("/users/<int:user_id>/unblock")
@login_required
@admin_required
def unblock_user(user_id: int):
    user = db.session.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
    if user is None: abort(404)
    if user.is_admin: return jsonify(ok=False, message="The primary Admin account is already protected and active."), 403
    if user.access_status == "REMOVED": return jsonify(ok=False, message="Removed access cannot be unblocked."), 400
    try:
        user.is_active = True; user.access_status = "ACTIVE"; user.blocked_at = None; user.blocked_by = None; user.block_reason = None
        if user.sales_profile: user.sales_profile.active = bool(user.sales_profile.enabled)
        add_audit_event(module="admin_users", action="user_unblocked", summary=f"User {user.username} unblocked by {current_user.username}.", entity_type="user", entity_id=user.id, reference=user.username)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("User unblock failed for user_id=%s", user_id)
        return jsonify(ok=False, message="Unable to restore User access. Nothing was changed."), 500
    return jsonify(ok=True, message=f"Access restored for {user.username}.")


@bp.post("/users/<int:user_id>/remove")
@login_required
@admin_required
def remove_user_access(user_id: int):
    user = db.session.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
    if user is None: abort(404)
    if user.is_admin: return jsonify(ok=False, message="The primary Admin account cannot be removed."), 403
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason") or "").strip()
    if not reason: return jsonify(ok=False, message="Reason is required."), 400
    if not verify_current_password(current_user, data.get("password")): return jsonify(ok=False, message="Incorrect Admin password."), 403
    try:
        user.is_active = False; user.access_status = "REMOVED"; user.removed_at = utcnow(); user.removed_by = current_user.id; user.remove_reason = reason
        user.auth_version = int(user.auth_version or 1) + 1
        if user.sales_profile: user.sales_profile.active = False
        add_audit_event(module="admin_users", action="user_removed", summary=f"Login access removed for {user.username} by {current_user.username}; historical relationships were preserved.", entity_type="user", entity_id=user.id, reference=user.username, metadata={"reason":reason,"history_preserved":True,"sessions_revoked":True,"account_type":"Sales" if user.sales_profile else "Staff"})
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("User removal failed for user_id=%s", user_id)
        return jsonify(ok=False, message="Unable to remove User access. Nothing was changed."), 500
    return jsonify(ok=True, message=f"Access removed for {user.username}. Historical ERP records were preserved.")


def _stock_activity_statement(args=None):
    args = request.args if args is None else args
    q = args.get("q", "").strip()
    activity_filter = args.get("activity", "all").strip().lower()
    stmt = (
        select(StockActivity)
        .outerjoin(InventoryReceipt, InventoryReceipt.id == StockActivity.inventory_receipt_id)
        .join(Item, Item.id == StockActivity.item_id)
        .outerjoin(User, User.id == StockActivity.performed_by)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == StockActivity.purchase_order_id)
        .outerjoin(Shipment, Shipment.id == StockActivity.shipment_id)
        .outerjoin(PurchaseOrderDispatch, PurchaseOrderDispatch.id == StockActivity.dispatch_id)
        .outerjoin(WarehouseReceipt, WarehouseReceipt.id == StockActivity.warehouse_receipt_id)
        .options(
            joinedload(StockActivity.item),
            joinedload(StockActivity.receipt).joinedload(InventoryReceipt.item),
            joinedload(StockActivity.actor),
            joinedload(StockActivity.purchase_order),
            joinedload(StockActivity.shipment),
            joinedload(StockActivity.dispatch),
            joinedload(StockActivity.warehouse_receipt),
            joinedload(StockActivity.receipt)
            .selectinload(InventoryReceipt.allocations)
            .joinedload(InventoryReceiptLocation.location),
        )
    )
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            StockActivity.activity_ref.ilike(pattern),
            StockActivity.source_reference.ilike(pattern),
            select(WarehouseStockHolding.id).where(
                cast(WarehouseStockHolding.id,String)==StockActivity.activity_metadata["holding_id"].as_string(),
                WarehouseStockHolding.display_reference.ilike(pattern)).correlate(StockActivity).exists(),
            inventory_search(InventoryReceipt.inventory_ref, pattern),
            Item.item_code.ilike(pattern),
            Item.item_name.ilike(pattern),
            InventoryReceipt.batch.ilike(pattern),
            StockActivity.activity_type.ilike(pattern),
            StockActivity.reason.ilike(pattern),
            StockActivity.activity_metadata["item_code"].astext.ilike(pattern),
            StockActivity.activity_metadata["item_name"].astext.ilike(pattern),
            StockActivity.activity_metadata["batch"].astext.ilike(pattern),
            StockActivity.activity_metadata["transfer_ref"].astext.ilike(pattern),
            StockActivity.activity_metadata["destination_name"].astext.ilike(pattern),
            StockActivity.activity_metadata["inbound_receipt_ref"].astext.ilike(pattern),
            StockActivity.activity_metadata["reset_reference"].astext.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern),
            Shipment.shipment_ref.ilike(pattern),
            PurchaseOrderDispatch.dispatch_ref.ilike(pattern),
            WarehouseReceipt.receipt_ref.ilike(pattern),
            User.username.ilike(pattern),
        ))
    if activity_filter == "updated":
        stmt = stmt.where(StockActivity.activity_type.in_(("UPDATED", "RECEIVED", "SFDA_STOCK_CLEARED", "STOCK_ISSUE_FLAGGED", "STOCK_ISSUE_RESOLVED")))
    elif activity_filter == "removed":
        stmt = stmt.where(StockActivity.activity_type == "REMOVED")
    return stmt.order_by(StockActivity.created_at.desc(), StockActivity.id.desc())


def _activity_change_summary(activity: StockActivity) -> str:
    metadata = activity.activity_metadata or {}
    changes = metadata.get("changes") or {}
    parts = []
    labels = {
        "item": "Item",
        "batch": "Batch",
        "received_qty": "Received Quantity",
        "mfg_date": "MFG",
        "exp_date": "EXP",
        "allocations": "Locations",
    }
    for key, change in changes.items():
        if isinstance(change, dict) and "old" in change and "new" in change:
            old = change.get("old")
            new = change.get("new")
            if key == "item" and isinstance(old, dict) and isinstance(new, dict):
                old = old.get("item_code") or old.get("id")
                new = new.get("item_code") or new.get("id")
            elif key == "allocations":
                old = "allocation set changed"
                new = "see details"
            parts.append(f"{labels.get(key, key.replace('_', ' ').title())}: {old} → {new}")
    if activity.activity_type == "REMOVED" and not parts:
        qty = activity.old_quantity or (activity.activity_metadata or {}).get("quantity_removed")
        parts.append(f"Removed Quantity: {qty or 0}")
    if activity.activity_type == "ADMIN_INVENTORY_RESET" and not parts:
        parts.append(f"{metadata.get('reset_reference') or activity.source_reference}: current stock {activity.old_quantity or 0} → 0; historical receiving preserved")
    if activity.activity_type == "TRANSFER_OUT" and not parts:
        qty = metadata.get("quantity") or 0
        destination = metadata.get("destination_name") or "destination"
        transfer_ref = metadata.get("transfer_ref") or "Transfer Out"
        parts.append(f"{transfer_ref}: {qty} transferred to {destination}")
    if activity.activity_type == "SFDA_STOCK_CLEARED" and not parts:
        previous = metadata.get("previous_sfda_status") or "PENDING"
        new = metadata.get("new_sfda_status") or "CLEARED"
        reference = metadata.get("remark_reference") or activity.reason
        parts.append(f"SFDA Status: {previous} → {new}; Reference: {reference}")
    if activity.activity_type == "STOCK_ISSUE_FLAGGED" and not parts:
        previous = metadata.get("previous_stock_issue_status") or "CLEAR"
        new = metadata.get("new_stock_issue_status") or "ACTIVE"
        reason = metadata.get("issue_reason") or activity.reason
        parts.append(f"Stock Issue: {previous} → {new}; Reason: {reason}")
    if activity.activity_type == "STOCK_ISSUE_RESOLVED" and not parts:
        previous = metadata.get("previous_stock_issue_status") or "ACTIVE"
        new = metadata.get("new_stock_issue_status") or "RESOLVED"
        remark = metadata.get("resolution_remark") or activity.reason
        parts.append(f"Stock Issue: {previous} → {new}; Resolution: {remark}")
    return "; ".join(parts) or "Inventory stock activity"


def _stock_activity_payload(activity: StockActivity) -> dict:
    receipt = activity.receipt
    metadata = activity.activity_metadata or {}
    return {
        "activity_ref": activity.activity_ref,
        "activity_type": activity.activity_type,
        "activity_label": {"REMOVED": "Stock Removed", "RECEIVED": "Stock Received", "UPDATED": "Inventory Updated", "SFDA_STOCK_CLEARED": "SFDA STOCK CLEARED", "STOCK_ISSUE_FLAGGED": "STOCK ISSUE FLAGGED", "STOCK_ISSUE_RESOLVED": "STOCK ISSUE RESOLVED"}.get(activity.activity_type, activity.activity_type.replace("_", " ").title()),
        "created_at": format_business_datetime(activity.created_at),
        "inventory_ref": receipt.display_reference if receipt is not None else (metadata.get("inbound_receipt_ref") or "Pending Allocation"),
        "inventory_id": receipt.id if receipt is not None else None,
        "po_ref": activity.purchase_order.po_ref if activity.purchase_order else None,
        "shipment_ref": activity.shipment.shipment_ref if activity.shipment else None,
        "dispatch_ref": activity.dispatch.dispatch_ref if activity.dispatch else None,
        "warehouse_receipt_ref": activity.warehouse_receipt.receipt_ref if activity.warehouse_receipt else None,
        "damage_report_ref": metadata.get("damage_report_ref"),
        "damage_qty": int(metadata.get("damage_qty") or 0),
        "item_code": metadata.get("item_code") or activity.item.item_code,
        "item_name": metadata.get("item_name") or activity.item.item_name,
        "batch": metadata.get("batch") or (receipt.batch if receipt is not None else ""),
        "old_quantity": activity.old_quantity,
        "new_quantity": activity.new_quantity,
        "reason": linked_text(activity, activity.reason),
        "performed_by": activity.actor.username if activity.actor else "System / former user",
        "change_summary": _activity_change_summary(activity),
        "changes": metadata.get("changes") or {},
        "metadata": metadata_presentation(metadata),
        "allocations": metadata.get("allocations") or [
            {
                "location": f"{row.location.main_location} — {row.location.rack}",
                "quantity": int(row.quantity),
            }
            for row in (receipt.allocations if receipt is not None else [])
        ],
        "password_verified": bool(metadata.get("password_verified")) if activity.activity_type == "REMOVED" else None,
    }


@bp.get("/stock-activity")
@login_required
@permission_required("admin_stock_activity", "view")
def stock_activity():
    if request.args.get('_facets')=='1':
        from SIERRA_HEALTHCARE.app.core.facets import render_facets,enum
        return render_facets(_stock_activity_statement,{'activity':enum('updated','removed',clear_value='all')})
    page_number = request.args.get("page", 1, type=int)
    activity_page = paginate(_stock_activity_statement(), page=page_number)
    return render_template(
        "admin/stock_activity.html",
        stock_activity_page=activity_page,
        q=request.args.get("q", "").strip(),
        activity_filter=request.args.get("activity", "all").strip().lower(),
    )


@bp.get("/stock-activity/<int:activity_id>/details")
@login_required
@permission_required("admin_stock_activity", "view")
def stock_activity_details(activity_id: int):
    stmt = (
        select(StockActivity)
        .where(StockActivity.id == activity_id)
        .options(
            joinedload(StockActivity.item),
            joinedload(StockActivity.receipt).joinedload(InventoryReceipt.item),
            joinedload(StockActivity.actor),
            joinedload(StockActivity.purchase_order),
            joinedload(StockActivity.shipment),
            joinedload(StockActivity.dispatch),
            joinedload(StockActivity.warehouse_receipt),
            joinedload(StockActivity.receipt)
            .selectinload(InventoryReceipt.allocations)
            .joinedload(InventoryReceiptLocation.location),
        )
        .limit(1)
    )
    activity = db.session.execute(stmt).scalar_one_or_none()
    if activity is None:
        from flask import abort
        abort(404)
    return {"ok": True, "activity": _stock_activity_payload(activity)}


@bp.get("/stock-activity.xlsx")
@login_required
@permission_required("admin_stock_activity", "view")
def export_stock_activity():
    result = db.session.execute(_stock_activity_statement().execution_options(stream_results=True, max_row_buffer=1000)).scalars().yield_per(1000)
    rows = (
        (
            activity.activity_ref,
            format_business_datetime(activity.created_at),
            activity.receipt.display_reference if activity.receipt is not None else ((activity.activity_metadata or {}).get("inbound_receipt_ref") or "Pending Allocation"),
            activity.purchase_order.po_ref if activity.purchase_order else "",
            activity.shipment.shipment_ref if activity.shipment else "",
            activity.dispatch.dispatch_ref if activity.dispatch else "",
            activity.warehouse_receipt.receipt_ref if activity.warehouse_receipt else "",
            (activity.activity_metadata or {}).get("damage_report_ref") or "",
            int((activity.activity_metadata or {}).get("damage_qty") or 0),
            (activity.activity_metadata or {}).get("item_code") or activity.item.item_code,
            (activity.activity_metadata or {}).get("item_name") or activity.item.item_name,
            (activity.activity_metadata or {}).get("batch") or (activity.receipt.batch if activity.receipt is not None else ""),
            {"REMOVED": "Stock Removed", "RECEIVED": "Stock Received", "UPDATED": "Updated", "SFDA_STOCK_CLEARED": "SFDA STOCK CLEARED", "STOCK_ISSUE_FLAGGED": "STOCK ISSUE FLAGGED", "STOCK_ISSUE_RESOLVED": "STOCK ISSUE RESOLVED"}.get(activity.activity_type, activity.activity_type.replace("_", " ").title()),
            activity.old_quantity if activity.old_quantity is not None else "",
            activity.new_quantity if activity.new_quantity is not None else "",
            linked_text(activity, activity.reason),
            activity.actor.username if activity.actor else "System / former user",
            _activity_change_summary(activity),
        )
        for activity in result
    )
    output = xlsx_response_bytes(
        [
            "Activity ID", "Date & Time (Asia/Riyadh)", "Inventory ID", "PO ID", "Shipment ID", "Dispatch ID", "Warehouse Receipt ID", "Damage Report ID", "Damage Quantity", "Item Code", "Item Name",
            "Batch", "Activity Type", "Old Quantity", "New Quantity", "Reason", "Performed By", "Change Details",
        ],
        rows,
        report_name="Stock Activity Report",
        sheet_name="Stock Activity",
        filters={
            "Search": request.args.get("q", "").strip() or None,
            "Activity": request.args.get("activity", "all").strip().replace("_", " ").title() if request.args.get("activity", "all").strip().lower() != "all" else None,
        },
        total_columns=["Damage Quantity"],
    )
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Stock_Activity_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# Navigation customization changes only presentation metadata. Routes and permissions
# remain immutable in app.core.navigation.MODULE_REGISTRY.
@bp.get("/modify-modules")
@login_required
@admin_required
def modify_modules():
    from SIERRA_HEALTHCARE.app.core.navigation import workspace_module_definitions, authorized_navigation
    from SIERRA_HEALTHCARE.app.core.navigation_models import NavigationMainOverride, NavigationSubOverride
    definitions = workspace_module_definitions()
    nav = authorized_navigation(current_user)
    selected_key = request.args.get("module", "inventory")
    module_keys = {m.key for m in definitions}
    if selected_key not in module_keys:
        selected_key = "inventory" if "inventory" in module_keys else definitions[0].key
    main_rows = db.session.execute(select(NavigationMainOverride)).scalars().all()
    child_rows = db.session.execute(select(NavigationSubOverride)).scalars().all()
    main_overrides = {row.module_key: row for row in main_rows}
    sub_overrides = {row.submodule_key: row for row in child_rows}
    by_key = {row["key"]: row for row in nav}
    sections = []
    for definition in sorted(definitions, key=lambda m: (by_key.get(m.key) or {}).get("launcher_order", m.launcher_order)):
        module = by_key.get(definition.key)
        sections.append({
            "key": definition.key, "default_name": definition.name,
            "name": module["name"] if module else (main_overrides.get(definition.key).display_name_override if definition.key in main_overrides else None) or definition.name,
            "children": len(module["links"]) if module else 0,
            "customized": definition.key in main_overrides,
        })
    current = by_key.get(selected_key)
    return render_template("admin/modify_modules.html", modules=sections,
        selected_key=selected_key, selected_module=current,
        module_definitions=definitions, sub_overrides=sub_overrides)


def _navigation_new_label(value):
    import re
    name = str(value or "").strip()
    if not name or len(name) > 80 or any(ord(ch) < 32 for ch in name) or re.search(r"[<>]", name):
        raise ValueError("Display name must contain 1–80 safe characters without HTML markup.")
    return name


@bp.post("/modify-modules")
@login_required
@admin_required
def update_modules():
    from SIERRA_HEALTHCARE.app.core.navigation import module_workspace_keys, workspace_module_definitions
    from SIERRA_HEALTHCARE.app.core.workspaces import workspace_url_for
    from SIERRA_HEALTHCARE.app.core.navigation_models import NavigationMainOverride, NavigationSubOverride
    definitions = workspace_module_definitions()
    action = request.form.get("action", "").strip()
    key = request.form.get("key", "").strip()
    main_defs = {m.key: m for m in definitions}
    # The internal shortcut key is generated only from immutable registry metadata.
    sub_defs = {f"{m.key}::{l.key or l.candidates[0][1]}": (m, l) for m in definitions for l in m.links}
    selected = request.form.get("selected_module", "inventory")
    def back():
        return redirect(workspace_url_for("admin.modify_modules", module=selected if selected in main_defs else next(iter(main_defs))))
    try:
        # Serialize competing Admin edits; PostgreSQL transaction-scoped advisory lock.
        db.session.execute(text("SELECT pg_advisory_xact_lock(2026101601)"))
        if action in {"reorder_main", "reset_main_order"}:
            base_order = [definition.key for definition in sorted(definitions, key=lambda m:m.launcher_order)]
            if action == "reorder_main":
                ordered = request.form.getlist("ordered_main_keys")
                if len(ordered) != len(base_order) or len(set(ordered)) != len(base_order) or set(ordered) != set(base_order):
                    raise ValueError("Main Module selection changed. Reload and retry.")
            else:
                ordered = base_order
            previous = [r.module_key for r in db.session.execute(select(NavigationMainOverride).where(
                NavigationMainOverride.sort_order_override.is_not(None)).order_by(NavigationMainOverride.sort_order_override)).scalars()]
            for position, module_key in enumerate(ordered, 1):
                existing = db.session.execute(select(NavigationMainOverride).where(
                    NavigationMainOverride.module_key == module_key).with_for_update()).scalar_one_or_none()
                if existing is None and action == "reorder_main":
                    existing = NavigationMainOverride(module_key=module_key, updated_by_user_id=current_user.id)
                    db.session.add(existing)
                if existing is not None:
                    existing.sort_order_override = position * 10 if action == "reorder_main" else None
                    existing.updated_by_user_id = current_user.id
                    if action == "reset_main_order" and not existing.display_name_override:
                        db.session.delete(existing)
            key = "main_module_order"
            new = ordered if action == "reorder_main" else None
        elif action == "reorder_children":
            from SIERRA_HEALTHCARE.app.core.navigation import authorized_navigation
            if selected not in main_defs:
                raise ValueError("Unknown main module.")
            current = next((m for m in authorized_navigation(current_user) if m["key"] == selected), None)
            existing_keys = [l["key"] for l in (current["links"] if current else ()) if not l.get("protected")]
            ordered = request.form.getlist("ordered_keys")
            if len(ordered) != len(existing_keys) or len(ordered) != len(set(ordered)) or set(ordered) != set(existing_keys):
                raise ValueError("Submodule selection changed. Reload the page and retry.")
            previous = existing_keys
            new = ordered
            for position, child_key in enumerate(ordered, 1):
                override = db.session.execute(select(NavigationSubOverride).where(NavigationSubOverride.submodule_key == child_key).with_for_update()).scalar_one_or_none()
                if override is None:
                    override = NavigationSubOverride(submodule_key=child_key, updated_by_user_id=current_user.id)
                    db.session.add(override)
                override.sort_order_override = position * 10
                override.updated_by_user_id = current_user.id
            key = selected
        elif action in {"rename_main", "reset_main"}:
            if key not in main_defs:
                raise ValueError("Unknown main module.")
            existing = db.session.execute(select(NavigationMainOverride).where(NavigationMainOverride.module_key == key).with_for_update()).scalar_one_or_none()
            previous = existing.display_name_override if existing else None
            if action == "reset_main":
                if existing:
                    if existing.sort_order_override is None: db.session.delete(existing)
                    else: existing.display_name_override = None
                new = None
            else:
                new = _navigation_new_label(request.form.get("display_name"))
                if new == main_defs[key].name:
                    if existing:
                        if existing.sort_order_override is None: db.session.delete(existing)
                        else: existing.display_name_override = None
                    new = None
                elif existing:
                    existing.display_name_override = new
                    existing.updated_by_user_id = current_user.id
                else:
                    db.session.add(NavigationMainOverride(module_key=key, display_name_override=new, updated_by_user_id=current_user.id))
        elif action in {"rename_child", "move_child", "reset_child"}:
            if key not in sub_defs:
                raise ValueError("Unknown submodule.")
            module, link = sub_defs[key]
            existing = db.session.execute(select(NavigationSubOverride).where(NavigationSubOverride.submodule_key == key).with_for_update()).scalar_one_or_none()
            previous = {"label": existing.display_name_override, "parent": existing.parent_module_key_override} if existing else None
            if action == "reset_child":
                if existing:
                    db.session.delete(existing)
                new = None
            else:
                display = existing.display_name_override if existing else None
                parent = existing.parent_module_key_override if existing else None
                if action == "rename_child":
                    display = _navigation_new_label(request.form.get("display_name"))
                    if display == link.label:
                        display = None
                else:
                    from SIERRA_HEALTHCARE.app.core.navigation import authorized_navigation
                    destination = request.form.get("parent_key", "").strip()
                    if destination not in main_defs:
                        raise ValueError("Unknown destination main module.")
                    if frozenset(main_defs[destination].workspaces) != module_workspace_keys(key):
                        raise ValueError("Pages must stay within their original workspace scope.")
                    dest_nav = next((m for m in authorized_navigation(current_user) if m["key"] == destination), None)
                    dest_orders = [int(child.get("sort_order", 0)) for child in (dest_nav["links"] if dest_nav else ()) if child["key"] != key]
                    appended_order = max([0] + dest_orders) + 10
                    parent = destination
                    if parent == ("shipments" if key == "procurement::shipments.upcoming_shipments" else module.key):
                        parent = None
                order = (appended_order if action == "move_child" else (existing.sort_order_override if existing else None))
                new = {"label": display, "parent": parent, "sort_order": order}
                if not display and not parent and order is None:
                    if existing:
                        db.session.delete(existing)
                elif existing:
                    existing.display_name_override = display
                    existing.parent_module_key_override = parent
                    existing.sort_order_override = order
                    existing.updated_by_user_id = current_user.id
                else:
                    db.session.add(NavigationSubOverride(submodule_key=key, display_name_override=display,
                        parent_module_key_override=parent, sort_order_override=order, updated_by_user_id=current_user.id))
        else:
            raise ValueError("Unknown navigation modification.")
        add_audit_event(module="admin", action="navigation_" + action,
            summary=f"Navigation {action.replace('_', ' ')}: {key}", actor_id=current_user.id,
            entity_type="navigation_configuration", metadata={"stable_key": key, "before": previous, "after": new})
        db.session.commit()
        flash("Navigation saved. The change is visible on the next page load.", "success")
    except (ValueError, IntegrityError) as exc:
        db.session.rollback()
        flash(str(exc) if isinstance(exc, ValueError) else "Navigation was changed by another administrator. Reload and try again.", "error")
    return back()
