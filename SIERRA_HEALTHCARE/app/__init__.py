import click
import base64
import re
from flask import Flask, abort, g, make_response, redirect, render_template, request, session, url_for
from flask_login import current_user
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.config import Config
from SIERRA_HEALTHCARE.app.core.asset_cache import VersionedAssetFlask, install_asset_cache
from SIERRA_HEALTHCARE.app.core.excel import ExcelExportError
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, ReferenceCounter, User, UserModulePermission
from SIERRA_HEALTHCARE.app.modules.table_layouts.models import TableLayout, TableLayoutColumn, UserTableLayout, UserTableLayoutColumn  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.admin_reversals.models import AdminActionReversal  # noqa: F401
from SIERRA_HEALTHCARE.app.core.navigation_models import NavigationMainOverride, NavigationSubOverride  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.core.quick_module_models import UserQuickModulesPreference, UserQuickModuleShortcut  # noqa: F401 - registers metadata
from apex_runtime.overlap import stage as rollout_stage
from SIERRA_HEALTHCARE.app.core.permissions import endpoint_policy
from SIERRA_HEALTHCARE.app.core.navigation import NAV_MODE_SIDEBAR, all_modules_navigation, current_page_title, launcher_modules, normalize_navigation_mode, quick_launcher_modules, sidebar_sections
from SIERRA_HEALTHCARE.app.core.preferences import APPEARANCE_LIGHT, normalize_appearance_theme
from SIERRA_HEALTHCARE.app.core.icons import render_icon
from SIERRA_HEALTHCARE.app.core.security import ModulePermissions, default_landing_endpoint, has_any_permission, module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import csrf, db, login_manager, migrate
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.facility_types.models import FacilityType  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.operations import fulfillment_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.hospitals.models import Hospital, HospitalItemCode  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.minimum_stock import models as minimum_stock_models
from SIERRA_HEALTHCARE.app.modules.celiac_denominations import models as celiac_denomination_models
from SIERRA_HEALTHCARE.app.modules.items.models import Item  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.procurement import comments_models  # canonical PO/line history
from SIERRA_HEALTHCARE.app.modules.expired_return import models as expired_return_models
from SIERRA_HEALTHCARE.app.modules.auto_allocation import direct_models
from SIERRA_HEALTHCARE.app.modules.auto_allocation import exclusion_models  # Healthcare Sales PO exclusions
from SIERRA_HEALTHCARE.app.modules.procurement import confirmation_models  # normalized confirmation history
from SIERRA_HEALTHCARE.app.modules.procurement import amendment_models  # normalized, same-PO amendments
from SIERRA_HEALTHCARE.app.modules.procurement import ready_models  # normalized staging and canonical Dispatch allocations
from SIERRA_HEALTHCARE.app.modules.factory import models as factory_models  # supplier scope and response drafts
from SIERRA_HEALTHCARE.app.modules.factory import lifecycle_models as factory_lifecycle_models  # canonical PO review state
from SIERRA_HEALTHCARE.app.modules.factory import document_models as factory_document_models  # immutable internal PO versions
from SIERRA_HEALTHCARE.app.modules.factory import dispatch_models as factory_dispatch_models  # canonical Dispatch idempotency
from SIERRA_HEALTHCARE.app.modules.factory import proposal_models as factory_proposal_models  # requester approval of quantity differences
from SIERRA_HEALTHCARE.app.modules.procurement import update_models
from SIERRA_HEALTHCARE.app.modules.procurement import correction_models  # same-PO returned editing history
from SIERRA_HEALTHCARE.app.modules.delivery_requests import suggestion_models
from SIERRA_HEALTHCARE.app.modules.email_connections import erp_models  # noqa: F401 - centralized mail metadata
from SIERRA_HEALTHCARE.app.modules.email_connections.models import PasswordResetRequest, UserEmailConnection  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.tasks.models import Task, TaskAssignment, TaskMessage  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.tasks.presentation import task_status_class, task_status_from_event_key, task_status_label
from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification, NotificationEmailDelivery, UserNotificationPreference  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.locations.models import Location  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.procurement.models import (  # noqa: F401
    PurchaseOrder,
    PurchaseOrderCancellationAction,
    PurchaseOrderCancellationRequest,
    PurchaseOrderCancellationRequestLine,
    PurchaseOrderDispatch,
    PurchaseOrderDispatchLine,
    PurchaseOrderEmailAttempt,
    PurchaseOrderLine,
    PurchaseOrderReadyEvent,
    SupplierResponse,
)
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentActivity, ShipmentComment, ShipmentLine, WarehouseReceipt  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts import intercompany_models  # noqa: F401 - destination-owned receiving lineage
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, StockActivity  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.shortage_reports.models import WarehouseShortageReport  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (  # noqa: F401 - registers metadata
    TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine, TransferOutReturnLocation,
)
from SIERRA_HEALTHCARE.app.modules.operations.models import (  # noqa: F401 - registers metadata
    OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking, OperationsOrder, OperationsOrderLine,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (  # noqa: F401 - registers metadata
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine,
)
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.customer_delivery import models as customer_delivery_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.delivery_notes import models as delivery_note_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.celiac_notes import models as celiac_note_models
from SIERRA_HEALTHCARE.app.modules.historical_openings import models as historical_opening_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings import models as warehouse_stock_holding_models  # noqa: F401
from SIERRA_HEALTHCARE.app.core import workflow_actions  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.asn_booking import models as asn_booking_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings import models as operations_stock_holding_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.delivery_requests import revision_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.delivery_requests import approval_models as delivery_approval_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.operations import approval_models  # noqa: F401
from SIERRA_HEALTHCARE.app.modules.home.models import UserDashboardLayout, UserDashboardWidget  # noqa: F401 - registers metadata
from SIERRA_HEALTHCARE.app.modules.inventory_reset import models as inventory_reset_models  # noqa: F401 - permanent Healthcare maintenance evidence
from SIERRA_HEALTHCARE.app.modules.admin_inventory_removal import models as admin_inventory_removal_models  # noqa: F401 - item removal audit/idempotency


def create_app(config_class=Config):
    app = VersionedAssetFlask(__name__)
    app.config.from_object(config_class)
    install_asset_cache(app)

    db.init_app(app)
    from SIERRA_HEALTHCARE.app.modules.invoices.asn_links import install as install_invoice_asn_updates
    install_invoice_asn_updates()
    from apex_runtime.request_observability import install_request_observability
    install_request_observability(app, db)
    from SIERRA_HEALTHCARE.app.modules.notifications.email_service import install_immediate_email
    install_immediate_email(app)
    from apex_runtime.notification_state import install_pending_notifications
    install_pending_notifications(app)
    from SIERRA_HEALTHCARE.app.independent.database import init_databases
    from SIERRA_HEALTHCARE.app.independent import models as independent_models
    init_databases(app)
    from SIERRA_HEALTHCARE.app.independent.integration import register_capture
    register_capture()
    from SIERRA_HEALTHCARE.app.modules.notifications.new_pos import init_new_po_notifications
    init_new_po_notifications(app)
    from SIERRA_HEALTHCARE.app.independent.ownership import register_ownership
    register_ownership()
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    from SIERRA_HEALTHCARE.app.federation import models as federation_models
    migrate.init_app(app, db, directory="migrations_life" if WORKSPACE == "life" else "migrations")
    login_manager.init_app(app)
    csrf.init_app(app)
    from SIERRA_HEALTHCARE.app.federation.api import bp as federation_api_bp
    from SIERRA_HEALTHCARE.app.core.queue_sort import install_queue_sort
    install_queue_sort(app)
    app.register_blueprint(federation_api_bp)

    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to continue."
    login_manager.login_message_category = "warning"

    @login_manager.user_loader
    def load_user(user_id: str):
        if WORKSPACE == "life":
            from SIERRA_HEALTHCARE.app.federation.identity import load_life_user
            return load_life_user(user_id)
        from SIERRA_HEALTHCARE.app.federation.sessions import load_healthcare_user
        return load_healthcare_user(user_id)

    from SIERRA_HEALTHCARE.app.modules.auth.routes import bp as auth_bp
    from SIERRA_HEALTHCARE.app.modules.home.routes import bp as home_bp
    from SIERRA_HEALTHCARE.app.modules.email_connections.routes import bp as email_connections_bp
    from SIERRA_HEALTHCARE.app.modules.admin.routes import bp as admin_bp
    from SIERRA_HEALTHCARE.app.modules.admin_reversals.routes import bp as admin_reversals_bp
    from SIERRA_HEALTHCARE.app.modules.inventory_reset.routes import bp as inventory_reset_bp
    from SIERRA_HEALTHCARE.app.modules.admin_inventory_removal.routes import bp as admin_inventory_removal_bp
    from SIERRA_HEALTHCARE.app.modules.items.routes import bp as items_bp
    from SIERRA_HEALTHCARE.app.modules.suppliers.routes import bp as suppliers_bp
    from SIERRA_HEALTHCARE.app.modules.hospitals.routes import hospital_list_bp, hospital_codes_bp
    from SIERRA_HEALTHCARE.app.modules.po_types.routes import bp as po_types_bp
    from SIERRA_HEALTHCARE.app.modules.facility_types.routes import bp as facility_types_bp
    from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_routes import bp as sales_fulfillment_bp
    from SIERRA_HEALTHCARE.app.modules.po_types.presentation import row_style
    app.jinja_env.globals["po_type_style"] = row_style
    from SIERRA_HEALTHCARE.app.modules.item_types.routes import bp as item_types_bp
    from SIERRA_HEALTHCARE.app.modules.warehouses.routes import bp as warehouses_bp
    from SIERRA_HEALTHCARE.app.modules.locations.routes import bp as locations_bp
    from SIERRA_HEALTHCARE.app.modules.inventory.routes import bp as inventory_bp
    from SIERRA_HEALTHCARE.app.modules.inventory_entry_list.routes import bp as inventory_entry_list_bp
    from SIERRA_HEALTHCARE.app.modules.procurement.routes import bp as procurement_bp
    from SIERRA_HEALTHCARE.app.modules.procurement.ready_routes import bp as ready_to_ship_bp
    from SIERRA_HEALTHCARE.app.modules.shipments.routes import bp as shipments_bp
    from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.routes import bp as warehouse_receipts_bp
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.routes import bp as delivery_requests_bp
    from SIERRA_HEALTHCARE.app.modules.damage_reports.routes import bp as damage_reports_bp
    from SIERRA_HEALTHCARE.app.modules.shortage_reports.routes import bp as shortage_reports_bp
    from SIERRA_HEALTHCARE.app.modules.transfer_out.routes import bp as transfer_out_bp
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.routes import bp as warehouse_map_bp
    from SIERRA_HEALTHCARE.app.modules.operations.routes import bp as operations_bp
    from SIERRA_HEALTHCARE.app.modules.request_report.routes import bp as request_report_bp
    from SIERRA_HEALTHCARE.app.modules.tasks.routes import bp as tasks_bp
    from SIERRA_HEALTHCARE.app.modules.notifications.routes import bp as notifications_bp
    from SIERRA_HEALTHCARE.app.modules.invoices.routes import bp as invoices_bp
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.routes import bp as warehouse_stock_holdings_bp

    app.register_blueprint(auth_bp)
    from .core.list_pagination import install as install_list_pagination
    install_list_pagination(app)
    from apex_runtime.page_info import PageInfo
    page_info = PageInfo('SIERRA_HEALTHCARE')
    # The stock picker has its own heading and is not a paginated register.
    page_info.EXTRA = page_info.EXTRA | {'expired_stock.add'}
    page_info.install(app)
    app.register_blueprint(home_bp)
    app.register_blueprint(email_connections_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(admin_reversals_bp)
    app.register_blueprint(inventory_reset_bp)
    app.register_blueprint(admin_inventory_removal_bp)
    from SIERRA_HEALTHCARE.app.modules.inventory_reset.runtime_guard import register_runtime_guards
    register_runtime_guards()
    app.register_blueprint(items_bp)
    app.register_blueprint(suppliers_bp)
    app.register_blueprint(item_types_bp)
    app.register_blueprint(po_types_bp)
    app.register_blueprint(facility_types_bp)
    app.register_blueprint(sales_fulfillment_bp)
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.hospital_master import bp as celiac_hospitals_bp
    app.register_blueprint(celiac_hospitals_bp)
    app.register_blueprint(hospital_list_bp)
    app.register_blueprint(hospital_codes_bp)
    app.register_blueprint(warehouses_bp)
    app.register_blueprint(locations_bp)
    from .modules.stock_adjustment.routes import bp as adjustment_bp
    app.register_blueprint(adjustment_bp)
    from .modules.damage_samples.routes import bp as damage_samples_bp
    app.register_blueprint(damage_samples_bp)
    app.register_blueprint(inventory_bp)
    from SIERRA_HEALTHCARE.app.modules.guarantee_letters.routes import bp as guarantee_letters_bp
    app.register_blueprint(guarantee_letters_bp)
    app.register_blueprint(inventory_entry_list_bp)
    app.register_blueprint(procurement_bp)
    from SIERRA_HEALTHCARE.app.modules.procurement.comments_routes import bp as po_comments_bp
    app.register_blueprint(po_comments_bp)
    app.register_blueprint(ready_to_ship_bp)
    from SIERRA_HEALTHCARE.app.modules.procurement.amendment_routes import bp as amendments_bp
    from SIERRA_HEALTHCARE.app.modules.procurement.email_routes import bp as procurement_email_bp
    from SIERRA_HEALTHCARE.app.modules.factory.routes import bp as factory_bp
    from SIERRA_HEALTHCARE.app.modules.factory.access_admin import bp as factory_access_bp
    from SIERRA_HEALTHCARE.app.modules.factory.document_routes import bp as factory_documents_bp
    from SIERRA_HEALTHCARE.app.modules.factory.dispatch_routes import bp as factory_dispatch_bp
    app.register_blueprint(amendments_bp)
    app.register_blueprint(procurement_email_bp)
    app.register_blueprint(factory_bp)
    app.register_blueprint(factory_access_bp)
    app.register_blueprint(factory_documents_bp)
    app.register_blueprint(factory_dispatch_bp)
    from SIERRA_HEALTHCARE.app.modules.factory.proposal_routes import bp as factory_proposals_bp
    app.register_blueprint(factory_proposals_bp)
    from SIERRA_HEALTHCARE.app.modules.procurement.returned_routes import bp as returned_po_bp
    app.register_blueprint(returned_po_bp)
    from SIERRA_HEALTHCARE.app.modules.procurement.update_routes import bp as update_po_bp
    app.register_blueprint(update_po_bp)
    from SIERRA_HEALTHCARE.app.modules.minimum_stock.routes import bp as minimum_stock_bp
    app.register_blueprint(minimum_stock_bp)
    from SIERRA_HEALTHCARE.app.modules.celiac_denominations.routes import bp as celiac_denominations_bp
    app.register_blueprint(celiac_denominations_bp)
    app.register_blueprint(shipments_bp)
    app.register_blueprint(warehouse_receipts_bp)
    from apex_runtime.raw_transfer import install as install_raw_transfer
    install_raw_transfer(app, 'healthcare')
    from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.local_factory_routes import bp as local_factory_receiving_bp
    app.register_blueprint(local_factory_receiving_bp)
    app.register_blueprint(delivery_requests_bp)
    app.register_blueprint(damage_reports_bp)
    app.register_blueprint(shortage_reports_bp)
    app.register_blueprint(transfer_out_bp)
    app.register_blueprint(warehouse_map_bp)
    app.register_blueprint(operations_bp)
    app.register_blueprint(request_report_bp)
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.routes import bp as auto_allocation_bp
    app.register_blueprint(auto_allocation_bp)
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.exclusion_routes import bp as excluded_po_bp
    app.register_blueprint(excluded_po_bp)
    from SIERRA_HEALTHCARE.app.modules.historical_openings.routes import bp as historical_openings_bp
    app.register_blueprint(historical_openings_bp)
    app.register_blueprint(tasks_bp)
    app.register_blueprint(notifications_bp)
    from SIERRA_HEALTHCARE.app.modules.compat_0102.routes import bp as compat_0102_bp
    app.register_blueprint(compat_0102_bp)
    app.register_blueprint(invoices_bp)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.routes import bp as customer_delivery_bp
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.routes import bp as delivery_notes_bp
    app.register_blueprint(customer_delivery_bp)
    app.register_blueprint(delivery_notes_bp)
    from .modules.celiac_notes.routes import bp as celiac_notes_bp
    app.register_blueprint(celiac_notes_bp)
    app.register_blueprint(warehouse_stock_holdings_bp)
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.routes import bp as operations_stock_holdings_bp
    app.register_blueprint(operations_stock_holdings_bp)
    from SIERRA_HEALTHCARE.app.modules.expired_stock.routes import bp as expired_stock_bp
    from SIERRA_HEALTHCARE.app.modules.asn_booking.routes import bp as asn_booking_bp
    app.register_blueprint(expired_stock_bp)
    from SIERRA_HEALTHCARE.app.modules.expired_return.routes import bp as expired_return_bp
    app.register_blueprint(expired_return_bp)
    from SIERRA_HEALTHCARE.app.modules.hospital_return.routes import bp as hospital_return_bp
    app.register_blueprint(hospital_return_bp)
    app.register_blueprint(asn_booking_bp)
    from SIERRA_HEALTHCARE.app.modules.item_commitments.routes import bp as item_commitments_bp
    app.register_blueprint(item_commitments_bp)
    from SIERRA_HEALTHCARE.app.modules.table_layouts.routes import bp as table_layouts_bp
    app.register_blueprint(table_layouts_bp)
    from SIERRA_HEALTHCARE.app.modules.browser_cache.routes import bp as browser_cache_bp
    app.register_blueprint(browser_cache_bp)
    from SIERRA_HEALTHCARE.app.modules.workspaces import init_workspaces
    init_workspaces(app)
    from SIERRA_HEALTHCARE.app.independent.http import init_http
    init_http(app)
    from SIERRA_HEALTHCARE.app.independent.routes import bp as independent_bp
    app.register_blueprint(independent_bp)
    from SIERRA_HEALTHCARE.app.federation.sso import init_sso
    init_sso(app)
    from SIERRA_HEALTHCARE.app.independent.worker import init_worker
    init_worker(app)
    from SIERRA_HEALTHCARE.app.core.module_loading import register_module_loading
    register_module_loading(app)
    from SIERRA_HEALTHCARE.app.core.layout_sections import install as install_layout_sections
    install_layout_sections(app)
    from SIERRA_HEALTHCARE.app.core.workflow_tracker import install as install_workflow_tracker
    install_workflow_tracker(app)

    @app.context_processor
    def stock_return_context():
        def stock_return_information(row):
            from flask_login import current_user
            from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
            return lifecycle.request_history(row, current_user)
        return {'stock_return_information': stock_return_information}

    @app.context_processor
    def inject_table_layout_permissions():
        from SIERRA_HEALTHCARE.app.modules.table_layouts.services import can_manage
        return {"can_manage_table_layouts": can_manage(current_user)}

    @app.before_request
    def enforce_current_access():
        endpoint = request.endpoint or ""
        if endpoint in {"static", "versioned_static"} or endpoint.startswith(("auth.", "federation.", "federation_api.")):
            return None
        if not current_user.is_authenticated:
            return None
        if current_user.must_change_password:
            if endpoint == "workspaces.prepare_switch" or request.headers.get("X-APEX-Entry-User"):
                from flask import jsonify
                return jsonify(ok=False, message="Change your password before switching workspaces.",
                               login_url=url_for("auth.change_password")), 401
            return redirect(url_for("auth.change_password"))
        from apex_runtime.submodule_access import endpoint_access
        if not endpoint_access(current_user, "healthcare", endpoint, method=request.method):
            abort(403)
        rules = endpoint_policy(endpoint, request.method)
        if rules is not None and rules and not has_any_permission(current_user, rules):
            abort(403)
        return None

    @app.before_request
    def persist_inflight_sidebar_preference():
        if (request.method != "GET" or request.endpoint in {"static", "versioned_static"}
                or (request.endpoint or "").startswith(("federation.", "federation_api.", "workspaces."))
                or not current_user.is_authenticated):
            return None
        cookie = request.cookies.get(f"apex_sidebar_{current_user.id}")
        if not cookie:
            return None
        from SIERRA_HEALTHCARE.app.core.sidebar_preferences import parse_sidebar_preference, save_sidebar_preference
        try:
            version, collapsed = parse_sidebar_preference(cookie)
            if version > int(current_user.sidebar_preference_version or 0):
                save_sidebar_preference(current_user._get_current_object(), version, collapsed)
        except ValueError:
            pass  # Invalid UI-only cookies cannot change business state.
        except Exception:
            db.session.rollback()
            app.logger.warning("Sidebar preference persistence failed for user_id=%s", current_user.id)
        return None

    @app.get("/")
    def index():
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if current_user.must_change_password:
            return redirect(url_for("auth.change_password"))
        from SIERRA_HEALTHCARE.app.modules.auth.routes import authenticated_landing_url
        return redirect(authenticated_landing_url(current_user))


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
    def protect_record_preview_response(response):
        if request.endpoint in {"operations.order_tracking", "invoices.list_invoices"}:
            response.vary.add("X-APEX-Preview")
        if request.headers.get("X-APEX-Preview") == "record":
            response.headers["Cache-Control"] = "no-store, private"
            response.vary.add("X-APEX-Preview")
            response.vary.add("Cookie")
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
        from apex_runtime.date_formats import ui_date
        from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
        return ui_date(value, to_business_tz, with_time=True)

    @app.template_filter("upload_date")
    def upload_date_filter(value):
        from apex_runtime.date_formats import display_date
        return display_date(value)

    @app.template_filter("business_date")
    def business_date_filter(value):
        from apex_runtime.date_formats import ui_date
        from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
        return ui_date(value, to_business_tz, with_time=False)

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
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import delivery_status_presentation
        return delivery_status_presentation(value)["css_class"]

    @app.context_processor
    def inject_app_context():
        if request.endpoint == "auth.choose_workspace":
            # The chooser uses the independent login shell and the verified
            # shared identity. It has no dashboard, shortcuts or navigation.
            return {}
        # 0158: selected-record fragments receive their explicit permission and
        # record contexts from the guarded route, not another global nav build.
        if request.method == "GET" and request.headers.get("X-APEX-Preview") == "record" and request.endpoint in {"operations.order_tracking", "invoices.list_invoices"}:
            return {}
        from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_context
        workspace = workspace_context(current_user)
        if current_user.is_authenticated:
            perms = {
                key: module_permissions(current_user, key)
                for key in (
                    "admin_audit", "admin_stock_activity", "items", "suppliers", "item_types", "po_types", "facility_types", "celiac_hospitals", "hospital_list", "hospital_codes", "hospital_codes_import", "hospital_codes_export", "warehouses", "locations", "inventory", "inventory_entry_list",
                    "direct_stock_entry", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests", "damage_reports",
                    "shortage_reports", "transfer_out", "transfer_return", "warehouse_3d",
                    "procurement_my_orders", "procurement_create_po", "procurement_pending_orders",
                    "procurement_open_orders", "procurement_ready_to_ship", "procurement_shortfall_orders",
                    "procurement_upcoming_shipments", "procurement_purchase_orders", "operations_order_tracking", "operations_booked_qty", "operations_delivery_request", "operations_request_report", "tasks_team",
                )
            }
        else:
            perms = {key: ModulePermissions() for key in (
                "admin_audit", "admin_stock_activity", "items", "suppliers", "item_types", "po_types", "facility_types", "celiac_hospitals", "hospital_list", "hospital_codes", "hospital_codes_import", "hospital_codes_export", "warehouses", "locations", "inventory", "inventory_entry_list",
                "direct_stock_entry", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests", "damage_reports",
                "shortage_reports", "transfer_out", "transfer_return", "warehouse_3d",
                "procurement_my_orders", "procurement_create_po", "procurement_pending_orders",
                "procurement_open_orders", "procurement_ready_to_ship", "procurement_shortfall_orders",
                "procurement_upcoming_shipments", "procurement_purchase_orders", "operations_order_tracking", "operations_booked_qty", "operations_delivery_request", "operations_request_report", "tasks_team",
            )}
        if perms["items"].view:
            master_start_endpoint = "items.list_items"
        elif perms["warehouses"].view:
            master_start_endpoint = "warehouses.list_warehouses"
        elif perms["locations"].view:
            master_start_endpoint = "locations.list_locations"
        elif perms["suppliers"].view:
            master_start_endpoint = "suppliers.list_suppliers"
        elif perms["po_types"].view:
            master_start_endpoint = "po_types.list_types"
        elif perms["facility_types"].view:
            master_start_endpoint = "facility_types.list_types"
        elif rollout_stage() == "release" and perms["celiac_hospitals"].view:
            master_start_endpoint = "celiac_hospitals.index"
        elif perms["hospital_list"].view:
            master_start_endpoint = "hospitals.list_hospitals"
        elif perms["hospital_codes"].view:
            master_start_endpoint = "hospital_codes.list_codes"
        else:
            master_start_endpoint = "item_types.list_item_types"
        admin_nav_visible = bool(current_user.is_authenticated and (current_user.is_admin or perms["admin_audit"].view or perms["admin_stock_activity"].view))
        warehouse_nav_visible = any(perms[key].view for key in ("inventory", "inventory_entry_list", "direct_stock_entry", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests", "damage_reports", "shortage_reports", "transfer_out", "transfer_return", "warehouse_3d"))
        transfer_workspace_nav_visible = bool(perms["transfer_out"].view or perms["transfer_return"].view)
        procurement_nav_visible = any(perms[key].view for key in ("procurement_my_orders", "procurement_create_po", "procurement_pending_orders", "procurement_open_orders", "procurement_ready_to_ship", "procurement_shortfall_orders", "procurement_upcoming_shipments", "procurement_purchase_orders"))
        operations_nav_visible = bool(perms["operations_order_tracking"].view or perms["operations_booked_qty"].view or perms["operations_delivery_request"].view or perms["operations_request_report"].view)
        nav_mode = normalize_navigation_mode(getattr(current_user, "navigation_mode", NAV_MODE_SIDEBAR)) if current_user.is_authenticated else NAV_MODE_SIDEBAR
        appearance_theme = normalize_appearance_theme(getattr(current_user, "appearance_theme", APPEARANCE_LIGHT)) if current_user.is_authenticated else APPEARANCE_LIGHT
        nav_modules = launcher_modules(current_user, request.endpoint) if current_user.is_authenticated else tuple()
        # Home obtains saved shortcuts from its independent widget and
        # Quick Modules endpoints. Avoid a second synchronous preference read.
        quick_nav_modules = (quick_launcher_modules(current_user, request.endpoint)
                             if current_user.is_authenticated and request.endpoint != "home.dashboard" else tuple())
        sidebar_nav_sections = sidebar_sections(current_user, request.endpoint) if current_user.is_authenticated else tuple()
        all_nav_modules = all_modules_navigation(current_user, request.endpoint) if current_user.is_authenticated else tuple()
        page_title = current_page_title(current_user, request.endpoint) if current_user.is_authenticated else "Home"
        from SIERRA_HEALTHCARE.app.core.page_navigation import page_navigation, compact_page_content
        content_navigation = page_navigation(nav_modules) if current_user.is_authenticated else None
        from SIERRA_HEALTHCARE.app.core.side_cards import CATALOG, authorized_catalog, configuration as card_configuration
        card_spec = authorized_catalog(current_user,nav_modules).get(request.endpoint) if current_user.is_authenticated and request.endpoint in CATALOG else None
        side_card_configuration = card_configuration(current_user,card_spec) if card_spec else None
        from SIERRA_HEALTHCARE.app.core.module_loading import loading_context
        module_loading = loading_context(nav_modules, page_title) if current_user.is_authenticated else None
        from SIERRA_HEALTHCARE.app.core.launcher_preferences import settings as launcher_settings
        launcher_preference = launcher_settings(current_user) if current_user.is_authenticated else {"position": "CENTER", "design": "MODERN", "version": 0}
        from SIERRA_HEALTHCARE.app.core.quick_modules import bootstrap as quick_modules_settings
        quick_modules_preference = quick_modules_settings(current_user, request.endpoint, modules=nav_modules) if current_user.is_authenticated and not current_user.must_change_password else None
        from apex_runtime.aurora_home import launcher_cards
        home_cards = (launcher_cards(nav_modules, quick_modules_preference)
                      if getattr(g, "rendering_launcher", False) and quick_modules_preference else ())
        # HTML consumers share one copy of each authorized destination.
        # JSON endpoints still return their full public group representation.
        if quick_modules_preference:
            quick_modules_preference = dict(quick_modules_preference, groups=[
                {"key": group["key"], "name": group["name"], "icon": group["icon"]}
                for group in quick_modules_preference["groups"]
            ])
        return {
            "app_name": workspace["workspace_name"] if current_user.is_authenticated else "APEX Gen2",
            "nav_icon": render_icon,
            "navigation_mode": nav_mode,
            "appearance_theme": appearance_theme,
            "navigation_launcher_mode": nav_mode == "MODULE_LAUNCHER",
            "launcher_preference": launcher_preference,
            "quick_modules_state": quick_modules_preference, "home_cards": home_cards,
            "navigation_modules": nav_modules,
            "quick_navigation_modules": quick_nav_modules,
            "sidebar_navigation_sections": sidebar_nav_sections,
            "all_navigation_modules": all_nav_modules,
            "current_page_title": page_title,
            "module_loading": module_loading,
            "page_navigation": content_navigation,
            "compact_page_content": compact_page_content,
            "compact_module_navigation": content_navigation,
            "side_card_configuration": side_card_configuration,
            "app_timezone": app.config["APP_TIMEZONE"],
            "default_landing_endpoint": default_landing_endpoint(current_user) if current_user.is_authenticated else "auth.login",
            "admin_nav_visible": admin_nav_visible,
            "admin_audit_nav_permissions": perms["admin_audit"],
            "admin_stock_activity_nav_permissions": perms["admin_stock_activity"],
            "minimum_stock_nav_permissions": module_permissions(current_user, "minimum_stock"),
            "celiac_denomination_nav_permissions": module_permissions(current_user, "celiac_denominations"),
            "item_nav_permissions": perms["items"],
            "supplier_nav_permissions": perms["suppliers"],
            "item_type_nav_permissions": perms["item_types"],
            "celiac_hospital_nav_permissions": perms["celiac_hospitals"] if rollout_stage()=="release" else None,
            "hospital_list_nav_permissions": perms["hospital_list"],
            "hospital_codes_nav_permissions": perms["hospital_codes"],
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
            "ready_to_ship_nav_permissions": perms["procurement_ready_to_ship"],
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
            "master_nav_visible": bool(perms["items"].view or perms["suppliers"].view or perms["item_types"].view or perms["po_types"].view or perms["facility_types"].view or perms["warehouses"].view or perms["locations"].view),
            "master_start_endpoint": master_start_endpoint,
        }

    register_cli(app)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reconciliation import register_reconciliation_cli
    register_reconciliation_cli(app)
    from apex_runtime.business_cache import install as install_business_cache
    from .modules.procurement.factory_progress import install_progress_sources
    install_progress_sources()
    from apex_runtime.release_0321 import install_healthcare_datasets
    install_healthcare_datasets(app)
    install_business_cache(app, db, 'SIERRA_HEALTHCARE', 'healthcare')
    from apex_runtime.quick_jump import install as install_quick_jump
    install_quick_jump(app, 'healthcare')
    return app


def register_cli(app: Flask):
    @app.cli.command("create-admin")
    @click.option("--username", prompt=True, help="Administrator username")
    @click.option("--email", prompt=True, help="Administrator company email")
    @click.password_option(confirmation_prompt=True)
    def create_admin(username: str, email: str, password: str):
        if WORKSPACE != "healthcare":
            raise click.ClickException("Manage users only in Sierra Healthcare Admin.")
        """Create the initial administrator without hardcoded credentials."""
        username = username.strip()
        if len(username) < 3:
            raise click.ClickException("Username must be at least 3 characters.")
        from SIERRA_HEALTHCARE.app.core.security import password_strength_error
        password_error = password_strength_error(password)
        if password_error:
            raise click.ClickException(password_error)
        from sqlalchemy import func
        from SIERRA_HEALTHCARE.app.modules.email_connections.services import ensure_user_email_unique, validate_user_email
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
        from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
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
    @click.option("--workspace", type=click.Choice(["healthcare"]), default="healthcare", show_default=True)
    def delivery_request_expire_holds(limit: int, workspace: str):
        """Release expired unanswered Warehouse Delivery Request stock holds."""
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.offer_services import expire_delivery_request_offers
        from SIERRA_HEALTHCARE.app.independent.database import business_context, verify_pair
        try:
            with business_context(workspace):
                count = expire_delivery_request_offers(limit=limit)
                db.session.commit()
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(str(exc)) from exc
        click.echo(f"Expired Delivery Request offers released: {count}")

    @app.cli.command("email-outbox-dispatch")
    @click.option("--limit", default=20, type=click.IntRange(1, 100), show_default=True)
    @click.option("--workspace", type=click.Choice(["healthcare"]), default="healthcare", show_default=True)
    def email_outbox_dispatch(limit: int, workspace: str):
        """Compatibility command: historical email delivery is disabled."""
        click.echo("Email queue processing is disabled. Historical queued emails were not sent. "
                   "New notification emails are submitted immediately after business commit.")
