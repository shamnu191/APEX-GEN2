import click
import base64
import re
from flask import Flask, abort, make_response, redirect, render_template, request, session, url_for
from flask_login import current_user
from sqlalchemy import select
from werkzeug.middleware.proxy_fix import ProxyFix

from app.core.config import Config
from app.core.excel import ExcelExportError
from app.core.models import AuditEvent, ReferenceCounter, User, UserModulePermission
from app.core.permissions import endpoint_policy
from app.core.security import ModulePermissions, default_landing_endpoint, has_any_permission, module_permissions
from app.core.timezone import format_business_date, format_business_datetime
from app.extensions import csrf, db, login_manager, migrate
from app.modules.suppliers.models import Supplier  # noqa: F401 - registers metadata
from app.modules.item_types.models import ItemType  # noqa: F401 - registers metadata
from app.modules.items.models import Item  # noqa: F401 - registers metadata
from app.modules.warehouses.models import Warehouse  # noqa: F401 - registers metadata
from app.modules.email_connections.models import PasswordResetRequest, UserEmailConnection  # noqa: F401 - registers metadata
from app.modules.tasks.models import Task, TaskMessage  # noqa: F401 - registers metadata
from app.modules.tasks.presentation import task_status_class, task_status_from_event_key, task_status_label
from app.modules.notifications.models import Notification  # noqa: F401 - registers metadata
from app.modules.locations.models import Location  # noqa: F401 - registers metadata
from app.modules.procurement.models import (  # noqa: F401
    PurchaseOrder,
    PurchaseOrderCancellationAction,
    PurchaseOrderCancellationRequest,
    PurchaseOrderCancellationRequestLine,
    PurchaseOrderDispatch,
    PurchaseOrderDispatchLine,
    PurchaseOrderEmailAttempt,
    PurchaseOrderLine,
    SupplierResponse,
)
from app.modules.shipments.models import Shipment, ShipmentActivity, ShipmentLine, WarehouseReceipt  # noqa: F401
from app.modules.inventory.models import InventoryReceipt, StockActivity  # noqa: F401 - registers metadata
from app.modules.damage_reports.models import WarehouseDamageReport  # noqa: F401 - registers metadata
from app.modules.shortage_reports.models import WarehouseShortageReport  # noqa: F401 - registers metadata
from app.modules.transfer_out.models import (  # noqa: F401 - registers metadata
    TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine, TransferOutReturnLocation,
)
from app.modules.operations.models import (  # noqa: F401 - registers metadata
    OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking, OperationsOrder, OperationsOrderLine,
)
from app.modules.delivery_requests.models import (  # noqa: F401 - registers metadata
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine,
)


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    # DigitalOcean App Platform terminates TLS at its reverse proxy. Trust the
    # single platform proxy hop so request.is_secure, host-aware URLs and secure
    # download cookies reflect the original HTTPS request correctly.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to continue."
    login_manager.login_message_category = "warning"

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            user = db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None
        if user is None or not user.is_active:
            return None
        try:
            session_version = int(session.get("auth_version", 0))
        except (TypeError, ValueError):
            return None
        if session_version != int(user.auth_version or 1):
            return None
        return user

    from app.modules.auth.routes import bp as auth_bp
    from app.modules.email_connections.routes import bp as email_connections_bp
    from app.modules.admin.routes import bp as admin_bp
    from app.modules.items.routes import bp as items_bp
    from app.modules.suppliers.routes import bp as suppliers_bp
    from app.modules.item_types.routes import bp as item_types_bp
    from app.modules.warehouses.routes import bp as warehouses_bp
    from app.modules.locations.routes import bp as locations_bp
    from app.modules.inventory.routes import bp as inventory_bp
    from app.modules.procurement.routes import bp as procurement_bp
    from app.modules.shipments.routes import bp as shipments_bp
    from app.modules.warehouse_receipts.routes import bp as warehouse_receipts_bp
    from app.modules.delivery_requests.routes import bp as delivery_requests_bp
    from app.modules.damage_reports.routes import bp as damage_reports_bp
    from app.modules.shortage_reports.routes import bp as shortage_reports_bp
    from app.modules.transfer_out.routes import bp as transfer_out_bp
    from app.modules.warehouse_map.routes import bp as warehouse_map_bp
    from app.modules.operations.routes import bp as operations_bp
    from app.modules.tasks.routes import bp as tasks_bp
    from app.modules.notifications.routes import bp as notifications_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(email_connections_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(items_bp)
    app.register_blueprint(suppliers_bp)
    app.register_blueprint(item_types_bp)
    app.register_blueprint(warehouses_bp)
    app.register_blueprint(locations_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(procurement_bp)
    app.register_blueprint(shipments_bp)
    app.register_blueprint(warehouse_receipts_bp)
    app.register_blueprint(delivery_requests_bp)
    app.register_blueprint(damage_reports_bp)
    app.register_blueprint(shortage_reports_bp)
    app.register_blueprint(transfer_out_bp)
    app.register_blueprint(warehouse_map_bp)
    app.register_blueprint(operations_bp)
    app.register_blueprint(tasks_bp)
    app.register_blueprint(notifications_bp)

    @app.before_request
    def enforce_current_access():
        endpoint = request.endpoint or ""
        if endpoint == "static" or endpoint.startswith("auth."):
            return None
        if not current_user.is_authenticated:
            return None
        if current_user.must_change_password:
            return redirect(url_for("auth.change_password"))
        rules = endpoint_policy(endpoint, request.method)
        if rules is not None and rules and not has_any_permission(current_user, rules):
            abort(403)
        return None

    @app.get("/")
    def index():
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if current_user.must_change_password:
            return redirect(url_for("auth.change_password"))
        return redirect(url_for(default_landing_endpoint(current_user)))


    @app.errorhandler(403)
    def handle_forbidden(exc):
        landing = default_landing_endpoint(current_user) if current_user.is_authenticated else "auth.login"
        return render_template("errors/403.html", default_landing_endpoint=landing), 403

    @app.errorhandler(ExcelExportError)
    def handle_excel_export_error(exc):
        message = str(exc) or "Unable to generate Excel report."
        response = make_response(render_template("errors/excel_export.html", message=message), 500)
        response.headers["X-ERP-Download-Error"] = message[:220]
        return response

    @app.after_request
    def signal_native_file_download(response):
        """Signal native/iframe downloads without buffering the XLSX in browser JavaScript."""
        token = str(request.args.get("_erp_download_token", "") or "").strip()
        if not token or not re.fullmatch(r"[A-Za-z0-9_-]{12,80}", token):
            return response
        cookie_name = f"erp_dl_{token}"
        if 200 <= int(response.status_code) < 400:
            value = "ok"
        else:
            message = str(response.headers.pop("X-ERP-Download-Error", "") or f"Excel export failed (HTTP {response.status_code}).")[:220]
            encoded = base64.urlsafe_b64encode(message.encode("utf-8")).decode("ascii").rstrip("=")
            value = f"error.{encoded}"
        response.set_cookie(cookie_name, value, max_age=900, path="/", secure=bool(request.is_secure), httponly=False, samesite="Lax")
        return response

    @app.template_filter("business_datetime")
    def business_datetime_filter(value):
        return format_business_datetime(value)

    @app.template_filter("business_date")
    def business_date_filter(value):
        return format_business_date(value)

    @app.template_filter("task_status_class")
    def task_status_class_filter(value):
        return task_status_class(value)

    @app.template_filter("task_status_label")
    def task_status_label_filter(value):
        return task_status_label(value)

    @app.template_filter("task_status_from_event_key")
    def task_status_from_event_key_filter(value):
        return task_status_from_event_key(value)

    @app.template_filter("delivery_status_class")
    def delivery_status_class_filter(value):
        code = str(value or "").strip().upper()
        if code in {"ACCEPTED", "AUTO_APPROVED", "CONVERTED_TO_BOOKING"}:
            return "status-tone-success"
        if code in {"PENDING", "PENDING_WAREHOUSE_REVIEW", "AWAITING_REQUESTER_RESPONSE", "AWAITING_RESPONSE", "PENDING_WAREHOUSE", "PENDING_RESPONSE"}:
            return "status-tone-warning"
        if code in {"REJECTED"}:
            return "status-tone-danger"
        if code in {"UNABLE_TO_SUPPLY"}:
            return "status-tone-unable"
        if code in {"CANCELLED", "EXPIRED", "CLOSED", "RELEASED"}:
            return "status-tone-neutral"
        return "status-tone-info"

    @app.context_processor
    def inject_app_context():
        if current_user.is_authenticated:
            perms = {
                key: module_permissions(current_user, key)
                for key in (
                    "admin_audit", "admin_stock_activity", "items", "suppliers", "item_types", "warehouses", "locations", "inventory",
                    "direct_stock_entry", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests", "damage_reports",
                    "shortage_reports", "transfer_out", "transfer_return", "warehouse_3d",
                    "procurement_my_orders", "procurement_create_po", "procurement_pending_orders",
                    "procurement_open_orders", "procurement_shortfall_orders",
                    "procurement_upcoming_shipments", "procurement_purchase_orders", "operations_order_tracking", "operations_booked_qty", "operations_delivery_request", "tasks_team",
                )
            }
        else:
            perms = {key: ModulePermissions() for key in (
                "admin_audit", "admin_stock_activity", "items", "suppliers", "item_types", "warehouses", "locations", "inventory",
                "direct_stock_entry", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests", "damage_reports",
                "shortage_reports", "transfer_out", "transfer_return", "warehouse_3d",
                "procurement_my_orders", "procurement_create_po", "procurement_pending_orders",
                "procurement_open_orders", "procurement_shortfall_orders",
                "procurement_upcoming_shipments", "procurement_purchase_orders", "operations_order_tracking", "operations_booked_qty", "operations_delivery_request", "tasks_team",
            )}
        if perms["items"].view:
            master_start_endpoint = "items.list_items"
        elif perms["warehouses"].view:
            master_start_endpoint = "warehouses.list_warehouses"
        elif perms["locations"].view:
            master_start_endpoint = "locations.list_locations"
        elif perms["suppliers"].view:
            master_start_endpoint = "suppliers.list_suppliers"
        else:
            master_start_endpoint = "item_types.list_item_types"
        admin_nav_visible = bool(current_user.is_authenticated and (current_user.is_admin or perms["admin_audit"].view or perms["admin_stock_activity"].view))
        warehouse_nav_visible = any(perms[key].view for key in ("inventory", "direct_stock_entry", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests", "damage_reports", "shortage_reports", "transfer_out", "transfer_return", "warehouse_3d"))
        transfer_workspace_nav_visible = bool(perms["transfer_out"].view or perms["transfer_return"].view)
        procurement_nav_visible = any(perms[key].view for key in ("procurement_my_orders", "procurement_create_po", "procurement_pending_orders", "procurement_open_orders", "procurement_shortfall_orders", "procurement_upcoming_shipments", "procurement_purchase_orders"))
        operations_nav_visible = bool(perms["operations_order_tracking"].view or perms["operations_booked_qty"].view or perms["operations_delivery_request"].view)
        return {
            "app_name": "APEX Gen2",
            "app_timezone": app.config["APP_TIMEZONE"],
            "default_landing_endpoint": default_landing_endpoint(current_user) if current_user.is_authenticated else "auth.login",
            "admin_nav_visible": admin_nav_visible,
            "admin_audit_nav_permissions": perms["admin_audit"],
            "admin_stock_activity_nav_permissions": perms["admin_stock_activity"],
            "item_nav_permissions": perms["items"],
            "supplier_nav_permissions": perms["suppliers"],
            "item_type_nav_permissions": perms["item_types"],
            "warehouse_master_nav_permissions": perms["warehouses"],
            "location_nav_permissions": perms["locations"],
            "inventory_nav_permissions": perms["inventory"],
            "direct_stock_entry_nav_permissions": perms["direct_stock_entry"],
            "pending_allocation_nav_permissions": perms["pending_allocation"],
            "warehouse_receipt_nav_permissions": perms["warehouse_receipt"],
            "delivery_request_nav_permissions": perms["warehouse_delivery_requests"],
            "damage_report_nav_permissions": perms["damage_reports"],
            "shortage_report_nav_permissions": perms["shortage_reports"],
            "transfer_out_nav_permissions": perms["transfer_out"],
            "transfer_return_nav_permissions": perms["transfer_return"],
            "transfer_workspace_nav_visible": transfer_workspace_nav_visible,
            "warehouse_map_nav_permissions": perms["warehouse_3d"],
            "my_orders_nav_permissions": perms["procurement_my_orders"],
            "create_po_nav_permissions": perms["procurement_create_po"],
            "pending_orders_nav_permissions": perms["procurement_pending_orders"],
            "open_orders_nav_permissions": perms["procurement_open_orders"],
            "shortfall_orders_nav_permissions": perms["procurement_shortfall_orders"],
            "shipment_nav_permissions": perms["procurement_upcoming_shipments"],
            "purchase_orders_nav_permissions": perms["procurement_purchase_orders"],
            "warehouse_nav_visible": warehouse_nav_visible,
            "stock_master_nav_visible": warehouse_nav_visible,
            "procurement_nav_visible": procurement_nav_visible,
            "operations_nav_visible": operations_nav_visible,
            "operations_order_tracking_nav_permissions": perms["operations_order_tracking"],
            "operations_booked_qty_nav_permissions": perms["operations_booked_qty"],
            "operations_delivery_request_nav_permissions": perms["operations_delivery_request"],
            "tasks_team_nav_permissions": perms["tasks_team"],
            "master_nav_visible": bool(perms["items"].view or perms["suppliers"].view or perms["item_types"].view or perms["warehouses"].view or perms["locations"].view),
            "master_start_endpoint": master_start_endpoint,
        }

    register_cli(app)
    return app


def register_cli(app: Flask):
    @app.cli.command("create-admin")
    @click.option("--username", prompt=True, help="Administrator username")
    @click.option("--email", prompt=True, help="Administrator company email")
    @click.password_option(confirmation_prompt=True)
    def create_admin(username: str, email: str, password: str):
        """Create the initial administrator without hardcoded credentials."""
        username = username.strip()
        if len(username) < 3:
            raise click.ClickException("Username must be at least 3 characters.")
        if len(password) < 10:
            raise click.ClickException("Password must be at least 10 characters.")
        from sqlalchemy import func
        from app.modules.email_connections.services import ensure_user_email_unique, validate_user_email
        existing = db.session.execute(select(User).where(func.lower(func.btrim(User.username)) == username.casefold())).scalar_one_or_none()
        if existing:
            raise click.ClickException("That username already exists.")
        try:
            normalized_email = validate_user_email(email)
            ensure_user_email_unique(normalized_email)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        user = User(username=username, email=normalized_email, is_admin=True, is_active=True)
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        from app.core.audit import add_audit_event
        add_audit_event(
            module="auth",
            action="admin_created",
            summary=f"Administrator {username} was created through the bootstrap CLI.",
            entity_type="user",
            entity_id=user.id,
        )
        db.session.commit()
        click.echo(f"Administrator '{username}' created successfully.")


    @app.cli.command("delivery-request-expire-holds")
    @click.option("--limit", default=100, type=click.IntRange(1, 500), show_default=True)
    def delivery_request_expire_holds(limit: int):
        """Release expired unanswered Warehouse Delivery Request stock holds."""
        from app.modules.delivery_requests.offer_services import expire_delivery_request_offers
        try:
            count = expire_delivery_request_offers(limit=limit)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(str(exc)) from exc
        click.echo(f"Expired Delivery Request offers released: {count}")
