from __future__ import annotations

from dataclasses import dataclass, replace
from apex_runtime.overlap import stage as rollout_stage
from typing import Iterable

from flask import current_app, g, has_app_context, has_request_context, request
from sqlalchemy import select
from werkzeug.routing import BuildError

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.navigation_models import NavigationMainOverride, NavigationSubOverride

from SIERRA_HEALTHCARE.app.core.security import module_permissions

NAV_MODE_SIDEBAR = "SIDEBAR"
NAV_MODE_LAUNCHER = "MODULE_LAUNCHER"
NAVIGATION_MODES = frozenset({NAV_MODE_SIDEBAR, NAV_MODE_LAUNCHER})
SIDEBAR_STRUCTURES = frozenset({"MAIN_ONLY", "EXPANDABLE"})

INVOICING_DESTINATION_KEY = 'invoices::invoices.list_invoices'
# These were separate navigation destinations before Invoicing became one
# Operations submodule. Keep stored shortcut identities readable without
# registering the internal views as new module cards.
LEGACY_INVOICING_DESTINATIONS = {
    'invoices': 'invoices.list_invoices',
    **{f'invoices::invoices.{key}': f'invoices.{key}' for key in (
        'bags_tender', 'direct_purchase', 'formula_tender', 'celiac_tender',
        'low_protein_tender', 'gluten_free_tender', 'marketplace', 'hospital_po',
        'add_invoice', 'bulk_entry',
    )},
}

def normalize_sidebar_structure(value: str | None) -> str:
    raw = str(value or "MAIN_ONLY").strip().upper()
    return raw if raw in SIDEBAR_STRUCTURES else "MAIN_ONLY"


@dataclass(frozen=True)
class NavigationLink:
    label: str
    icon: str
    candidates: tuple[tuple[str | None, str], ...]
    active_prefixes: tuple[str, ...] = ()
    active_endpoints: tuple[str, ...] = ()
    admin_only: bool = False
    self_service: bool = False
    css_class: str = "nav-child"
    fragment: str = ""
    description: str = ""
    # Registration identity is independent of its current route or label. Existing
    # values retain the original endpoint so saved navigation/preferences survive.
    key: str = ""
    enabled: bool = True
    widget_eligible: bool = True
    widget_types: tuple[str, ...] = ("SHORTCUT",)
    workspaces: tuple[str, ...] = ()  # Empty means inherit the parent workspace.


@dataclass(frozen=True)
class ModuleDefinition:
    key: str
    name: str
    icon: str
    description: str
    group: str
    launcher_order: int
    sidebar_section: str
    sidebar_section_icon: str
    sidebar_order: int
    links: tuple[NavigationLink, ...]
    active_prefixes: tuple[str, ...] = ()
    active_endpoints: tuple[str, ...] = ()
    # Immutable code-level ownership; presentation overrides cannot move a
    # business module across an authorized workspace boundary.
    workspaces: tuple[str, ...] = ("healthcare",)
    enabled: bool = True
    widget_eligible: bool = True
    widget_types: tuple[str, ...] = ("SHORTCUT",)
    # A module with its own viewer can enter that existing authorized page
    # directly while retaining its stable main/submodule preference identities.
    direct_endpoint: str = ""


def _link(label: str, icon: str, permission_key: str | None, endpoint: str, **kwargs) -> NavigationLink:
    return NavigationLink(label=label, icon=icon, candidates=((permission_key, endpoint),), **kwargs)


MODULE_REGISTRY: tuple[ModuleDefinition, ...] = (
    ModuleDefinition(
        key="delivery_request_approval", name="Delivery Request Approval", icon="tasks",
        description="Approve original delivery requests before Warehouse review", group="OPERATIONS",
        launcher_order=15, sidebar_section="Operations", sidebar_section_icon="workflow", sidebar_order=15,
        links=(_link("Delivery Request Approval", "tasks", "delivery_request_approval", "delivery_requests.approval_list",
                     active_prefixes=("delivery_requests.approval_",), key='delivery_requests.approval_list'),),
        active_prefixes=("delivery_requests.approval_",),
    ),
    ModuleDefinition(
        key="factory", name="Factory", icon="building", description="Sierra local Purchase Order requests and responses", group="PROCUREMENT",
        launcher_order=25, sidebar_section="Factory", sidebar_section_icon="building", sidebar_order=10,
        links=(
            _link("Order Request", "procurement", "factory_order_requests", "factory.order_requests", active_endpoints=("factory.order_requests", "factory.order_details"), key='factory.order_requests'),
            _link("Confirmed Orders", "procurement", "factory_confirmed_orders", "factory.confirmed_orders", active_endpoints=("factory.confirmed_orders", "factory.confirmed_order_details"), active_prefixes=("factory_dispatch.",), key='factory.confirmed_orders'),
        ),
        active_prefixes=("factory.", "factory_dispatch.", "factory_documents."),
        workspaces=("life",),
    ),
    ModuleDefinition(
        key="tasks", name="Tasks", icon="tasks", description="Tasks, assignments and team work", group="MANAGEMENT",
        launcher_order=90, sidebar_section="Work", sidebar_section_icon="tasks", sidebar_order=10,
        links=(NavigationLink("Tasks", "tasks", ((None, "tasks.list_tasks"),), active_prefixes=("tasks.",), self_service=True, key='tasks.list_tasks'),),
        active_prefixes=("tasks.",),
        workspaces=("healthcare", "life"),
    ),
    ModuleDefinition(
        key="notifications", name="Notifications", icon="bell", description="Alerts and recent ERP activity", group="MANAGEMENT",
        launcher_order=100, sidebar_section="Work", sidebar_section_icon="tasks", sidebar_order=20,
        links=(NavigationLink("Notifications", "bell", ((None, "notifications.list_notifications"),), active_prefixes=("notifications.",), self_service=True, key='notifications.list_notifications'),),
        active_prefixes=("notifications.",),
        workspaces=("healthcare", "life"),
    ),
    ModuleDefinition(
        key="admin", name="Admin Control", icon="users", description="Users, audit and stock activity", group="ADMINISTRATION",
        launcher_order=120, sidebar_section="Admin", sidebar_section_icon="users", sidebar_order=10,
        links=(
            NavigationLink("Workspace Access", "users", ((None, "independent.life_permissions"),), admin_only=True, active_endpoints=("independent.life_permissions",), key='independent.life_permissions'),
            NavigationLink("Intercompany Delivery", "workflow", ((None, "independent.integration_status"),), admin_only=True, active_endpoints=("independent.integration_status",), key='independent.integration_status'),
            NavigationLink("Document Storage Settings", "settings", ((None, "documents.settings_page"),), active_prefixes=("documents.",), admin_only=True, key="documents.settings_page"),
            NavigationLink("Dashboard / Audit", "audit", (("admin_audit", "admin.dashboard"),), active_endpoints=("admin.dashboard",), fragment="activity", key='admin.dashboard'),
            NavigationLink("Users", "users", ((None, "admin.users"),), active_prefixes=("admin.user",), admin_only=True, key='admin.users'),
            NavigationLink("Stock Activity", "movement", (("admin_stock_activity", "admin.stock_activity"),), active_prefixes=("admin.stock_activity",), key='admin.stock_activity'),
            NavigationLink("Remove Items from Inventory", "package", ((None, "admin_inventory_removal.index"),), admin_only=True, active_prefixes=("admin_inventory_removal.",), description="Remove selected items' current stock across Healthcare batches and locations", key='admin_inventory_removal.index'),
            NavigationLink("Data Reset", "settings", ((None, "inventory_reset.index"),), admin_only=True, active_prefixes=("inventory_reset.",), description="Clear Healthcare business transactions while preserving Master and Admin data", key='inventory_reset.index'),
        ),
        active_prefixes=("admin.", "inventory_reset.", "admin_inventory_removal."),
        workspaces=("healthcare", "life"),
    ),
    ModuleDefinition(
        key="master_data", name="Master Data", icon="package", description="Items, suppliers, warehouses and locations", group="ADMINISTRATION",
        launcher_order=110, sidebar_section="Master Data", sidebar_section_icon="package", sidebar_order=10,
        links=(
            _link("Item Celiac Denomination", "package", "celiac_denominations", "celiac_denominations.index", active_prefixes=("celiac_denominations.",), key='celiac_denominations.index'),
            _link("Minimum Stock Levels", "package", "minimum_stock", "minimum_stock.list_levels", active_prefixes=("minimum_stock.",), key='minimum_stock.list_levels'),
            _link("Item Master", "package", "items", "items.list_items", active_prefixes=("items.",), key='items.list_items'),
            _link("Supplier Master", "building", "suppliers", "suppliers.list_suppliers", active_prefixes=("suppliers.",), key='suppliers.list_suppliers'),
            _link("PO Type", "tag", "po_types", "po_types.list_types", active_prefixes=("po_types.",), key='po_types.list_types'),
            _link("Facility Types", "tag", "facility_types", "facility_types.list_types", active_prefixes=("facility_types.",), key='facility_types.list_types'),
            _link("Item Type Master", "tag", "item_types", "item_types.list_item_types", active_prefixes=("item_types.",), key='item_types.list_item_types'),
            _link("Celiac Hospital", "building", "celiac_hospitals", "celiac_hospitals.index", active_prefixes=("celiac_hospitals.",), key='celiac_hospitals.index', enabled=rollout_stage()=="release"),
            _link("Hospital List", "building", "hospital_list", "hospitals.list_hospitals", active_prefixes=("hospitals.",), key='hospitals.list_hospitals'),
            _link("Hospital Codes", "tag", "hospital_codes", "hospital_codes.list_codes", active_prefixes=("hospital_codes.",), key='hospital_codes.list_codes'),
            _link("Warehouse Master", "warehouse", "warehouses", "warehouses.list_warehouses", active_prefixes=("warehouses.",), key='warehouses.list_warehouses'),
            _link("Location Master", "pin", "locations", "locations.list_locations", active_prefixes=("locations.",), key='locations.list_locations'),
        ),
        active_prefixes=("celiac_hospitals.", "celiac_denominations.", "minimum_stock.", "items.", "suppliers.", "item_types.", "po_types.", "facility_types.", "hospitals.", "hospital_codes.", "warehouses.", "locations."),
    ),
    ModuleDefinition(
        key="inventory", name="Inventory", icon="inventory", description="Stock, batches, locations and movement history", group="OPERATIONS",
        launcher_order=60, sidebar_section="Warehouse", sidebar_section_icon="warehouse", sidebar_order=10,
        links=(
            _link("Inventory", "inventory", "inventory", "inventory.list_inventory", description="Current stock by item, batch and location", active_endpoints=("inventory.list_inventory", "inventory.inventory_details"), key='inventory.list_inventory'),
            _link("Stock Adjustment", "movement", "stock_adjustment", "stock_adjustment.index", description="Request and review warehouse quantity corrections", active_prefixes=("stock_adjustment.",), key="stock_adjustment.index", enabled=rollout_stage()=="release"),
            _link("Damage and Samples", "movement", "damage_samples", "damage_samples.index", description="Record damage and request or approve samples", active_prefixes=("damage_samples.",), key="damage_samples.index", enabled=rollout_stage()=="release"),
            _link("Inventory Summary", "reports", "inventory", "inventory.inventory_summary", description="View consolidated stock quantities", active_endpoints=("inventory.inventory_summary", "inventory.inventory_summary_details", "inventory.export_inventory_summary"), key='inventory.inventory_summary'),
            _link("Hospital Return", "inventory", "inventory_hospital_return", "hospital_return.index", active_prefixes=("hospital_return.",), description="Review hospital returns and allocate returned batches", key='hospital_return.index'),
            _link("Expired Return", "inventory", "inventory_expired_return", "expired_return.index", active_prefixes=("expired_return.",), description="Receive expired customer returns into physical Warehouse locations", key='expired_return.index'),
            _link("Expired Stock", "inventory", "inventory_expired_stock", "expired_stock.index", active_prefixes=("expired_stock.",), description="Review expired lots and verified physical clearance", key='expired_stock.index'),
            _link("Item Booked/Hold Report", "inventory", "inventory_booked_hold_report", "item_commitments.index", active_prefixes=("item_commitments.",), description="Active Booking and Holding references by Item", key='item_commitments.index'),
            _link("Item Analysis", "analytics", "inventory", "inventory.item_analysis", description="Item-level stock and demand analysis", active_endpoints=("inventory.item_analysis", "inventory.item_analysis_details", "inventory.export_item_analysis"), key='inventory.item_analysis'),
            _link("Movement History", "movement", "inventory", "inventory.movement_history", description="Track all stock movements", active_endpoints=("inventory.movement_history", "inventory.movement_history_details", "inventory.export_movement_history"), key='inventory.movement_history'),
            _link("Entry List", "inventory", "inventory_entry_list", "inventory_entry_list.index", description="Original Direct Stock Entry items, batches and placement history", active_prefixes=("inventory_entry_list.",), key="inventory_entry_list.index"),
            _link("Direct Inventory Entry", "box-plus", "direct_stock_entry", "inventory.add_receipt", description="Receive stock without a shipment", active_endpoints=("inventory.add_receipt",), key='inventory.add_receipt'),
            _link("Pending Allocation", "allocation", "pending_allocation", "inventory.pending_allocation", description="Place unallocated stock in warehouse locations", active_prefixes=("inventory.pending_allocation",), active_endpoints=("inventory.allocate_pending_batch", "inventory.allocate_pending_line", "inventory.allocate_direct_batch_route"), key='inventory.pending_allocation'),
        ),
        active_prefixes=("inventory.", "inventory_entry_list."),
    ),
    ModuleDefinition(
        key="warehouse", name="Warehouse", icon="warehouse", description="Receiving, allocation, delivery and transfers", group="OPERATIONS",
        launcher_order=50, sidebar_section="Warehouse", sidebar_section_icon="warehouse", sidebar_order=20,
        links=(
            _link("GL", "file", "warehouse_gl", "guarantee_letters.index", active_prefixes=("guarantee_letters.",), key="guarantee_letters.index"),
            _link("Warehouse Receipt", "receiving", "warehouse_receipt", "warehouse_receipts.list_receipts", description="Confirm receipt of incoming shipments", active_prefixes=("warehouse_receipts.", "local_factory_receiving."), key='warehouse_receipts.list_receipts'),
            _link("Raw Material Request", "delivery", "raw_material_request", "raw.requests", description="Sierra Healthcare to Sierra Life raw material transfers", active_endpoints=('raw.detail',), key="raw.requests"),
            _link("Delivery Requests", "delivery", "warehouse_delivery_requests", "delivery_requests.list_requests", active_endpoints=("delivery_requests.list_requests", "delivery_requests.request_details", "delivery_requests.prepare_offer"), key='delivery_requests.list_requests'),
            _link("Damage Reports", "warning", "damage_reports", "damage_reports.list_reports", active_prefixes=("damage_reports.",), key='damage_reports.list_reports'),
            _link("Shortage Report", "shortage", "shortage_reports", "shortage_reports.list_reports", active_prefixes=("shortage_reports.",), key='shortage_reports.list_reports'),
            _link("Celiac Holding", "warehouse", "warehouse_stock_holdings", "warehouse_stock_holdings.list_holdings", description="Reserve stock in place for Celiac responses", active_prefixes=("warehouse_stock_holdings.",), key='warehouse_stock_holdings.list_holdings'),
            NavigationLink("Transfer Out", "transfer-out", (("transfer_out", "transfer_out.list_transfers"), ("transfer_return", "transfer_out.list_transfers")), active_prefixes=("transfer_out.", "customer_delivery."), key='transfer_out.list_transfers'),
        ),
        active_prefixes=("warehouse_receipts.", "local_factory_receiving.", "damage_reports.", "shortage_reports.", "transfer_out.", "warehouse_stock_holdings."),
        active_endpoints=("delivery_requests.list_requests", "delivery_requests.request_details", "delivery_requests.prepare_offer"),
    ),
    ModuleDefinition(
        key="procurement", name="Procurement", icon="procurement", description="Orders, purchase orders and shipments", group="PROCUREMENT",
        launcher_order=20, sidebar_section="Procurement", sidebar_section_icon="procurement", sidebar_order=10,
        links=(
            _link("Order Request", "order-request", "procurement_my_orders", "procurement.my_orders", active_prefixes=("procurement.my_orders", "procurement_update.",), active_endpoints=("procurement.request_cancellation_page", "procurement.my_order_details"), key='procurement.my_orders'),
            _link("Create PO", "file-plus", "procurement_create_po", "procurement.new_order_request", active_endpoints=("procurement.new_order_request", "procurement.prepare_order_preview"), key='procurement.new_order_request'),
            _link("Pending Orders", "clock-file", "procurement_pending_orders", "procurement.pending_orders", active_endpoints=("procurement.pending_orders", "procurement.po_email", "procurement.email_preview"), key='procurement.pending_orders'),
            _link("Open Orders", "open-file", "procurement_open_orders", "procurement.open_orders", active_endpoints=("procurement.open_orders",), key='procurement.open_orders'),
            _link("Ready to Ship", "shipment", "procurement_ready_to_ship", "ready_to_ship.list_ready", active_prefixes=("ready_to_ship.",), active_endpoints=("procurement.multi_po_dispatch_page",), key='ready_to_ship.list_ready'),
            _link("Shortfall Orders", "shortage", "procurement_shortfall_orders", "procurement.shortfall_orders", active_endpoints=("procurement.shortfall_orders",), key='procurement.shortfall_orders'),
            _link("Shipments", "shipment", "procurement_upcoming_shipments", "shipments.upcoming_shipments", description="Track shipment progress", active_prefixes=("shipments.",), key='shipments.upcoming_shipments'),
            _link("Purchase Orders", "purchase-order", "procurement_purchase_orders", "procurement.purchase_orders", active_endpoints=("procurement.purchase_orders",), key='procurement.purchase_orders'),
        ),
        active_prefixes=("procurement.", "shipments.", "ready_to_ship."),
    ),
    ModuleDefinition(
        key="operations", name="Operations", icon="workflow", description="Sales orders, bookings, delivery requests and invoicing", group="OPERATIONS",
        launcher_order=10, sidebar_section="Operations", sidebar_section_icon="workflow", sidebar_order=10,
        links=(
            _link("Sales Orders", "tracking", "operations_order_tracking", "operations.order_tracking", active_prefixes=("operations.order_tracking", "operations.full_view", "operations.line_details"), key='operations.order_tracking'),
            _link("Request for Delivery", "delivery", "operations_delivery_request", "delivery_requests.request_page",
                  active_endpoints=("delivery_requests.request_page","delivery_requests.create_request","delivery_requests.po_request_page","delivery_requests.asn_request_page","delivery_requests.celiac_request_page","delivery_requests.private_request_page"),
                  workspaces=("healthcare",), key='delivery_requests.request_page'),
            _link("ASN Booking", "calendar", "operations_asn", "asn_booking.index", active_prefixes=("asn_booking.",), description="Book, allocate and schedule ASN deliveries", key='asn_booking.index'),
            _link("ASN Booking Request", "delivery", "operations_asn_requests", "delivery_requests.asn_coordinator", description="Respond to pending ASN requests by PO line", workspaces=("healthcare",), key='delivery_requests.asn_coordinator'),
            _link("Stock Holding", "warehouse", "operations_stock_holdings", "operations_stock_holdings.list_holdings", active_prefixes=("operations_stock_holdings.",), description="Reserve Inventory with quantity-first FEFO stock selection", key='operations_stock_holdings.list_holdings'),
            _link("Auto Allocation", "booked", "operations_booked_qty", "auto_allocation.hub", active_prefixes=("auto_allocation.",), description="Propose FEFO stock and review bookings; drafts never reserve stock", key='auto_allocation.hub'),
            _link("Delivery Schedule", "booked", "operations_booked_qty", "operations.booked_qty", active_prefixes=("operations.booking_",), active_endpoints=("operations.booked_qty", "operations.lookup_bookable_lines", "operations.create_bookings_bulk_route", "operations.create_booking_route", "operations.cancel_booking_route", "operations.confirm_booking_delivery"), key='operations.booked_qty'),
            _link("My Delivery Requests", "delivery", "operations_delivery_request", "delivery_requests.operations_requests", active_endpoints=("delivery_requests.operations_requests", "delivery_requests.operations_request_details", "delivery_requests.asn_direct", "delivery_requests.requester_edit"), key='delivery_requests.operations_requests'),
            _link("Delivery Notes", "delivery", "delivery_notes", "delivery_notes.list_notes", active_prefixes=("delivery_notes.",), description="Create delivery documents and reconcile delivered stock with Sales POs and invoices", key="delivery_notes.list_notes"),
            _link("Celiac Delivery Notes", "delivery", "celiac_notes", "celiac_notes.index", active_prefixes=("celiac_notes.",), description="Track invoiced Celiac deliveries by hospital and internal PO", key="celiac_notes.index", enabled=rollout_stage()=="release"),
            _link("Request Report", "audit", "operations_request_report", "request_report.index", active_prefixes=("request_report.",), description="Trace request lines, original requesters, repeat requests and physical deliveries", key="request_report.index", workspaces=("healthcare",)),
        ),
        active_prefixes=("operations.", "operations_stock_holdings.", "request_report."),
        active_endpoints=("delivery_requests.request_page", "delivery_requests.create_request", "delivery_requests.operations_requests", "delivery_requests.operations_request_details"),
    ),
    ModuleDefinition(
        key="invoices", name="Invoicing", icon="invoice", description="Individual invoice monitoring and operation-specific processing", group="OPERATIONS",
        launcher_order=30, sidebar_section="Operations", sidebar_section_icon="workflow", sidebar_order=20,
        links=(
            _link("Invoicing", "invoice", "invoices", "invoices.list_invoices",
                  active_prefixes=("invoices.",), key='invoices.list_invoices',
                  description="All invoices and operation-specific workflows"),
        ),
        active_prefixes=("invoices.",),
    ),
    ModuleDefinition(
        key="shipments", name="Shipments", icon="shipment", description="Shipment tracking and delivery timelines", group="PROCUREMENT",
        launcher_order=40, sidebar_section="Shipments", sidebar_section_icon="shipment", sidebar_order=10, links=(),
    ),
    ModuleDefinition(
        key="analytics", name="Analytics", icon="analytics", description="Operational analytics and exports", group="OPERATIONS",
        launcher_order=80, sidebar_section="Analytics", sidebar_section_icon="analytics", sidebar_order=10,
        links=(
            _link("Procurement Analytics", "analytics", "procurement", "procurement.procurement_analytics", description="Analyze supply pipeline and purchase orders", active_endpoints=("procurement.procurement_analytics", "procurement.procurement_analytics_excel"), key='procurement.procurement_analytics'),
        ),
    ),
    ModuleDefinition(
        key="warehouse_3d", name="3D Warehouse", icon="cube", description="Visual warehouse, stock search and relocation", group="OPERATIONS",
        launcher_order=70, sidebar_section="Warehouse", sidebar_section_icon="warehouse", sidebar_order=30,
        links=(_link("3D Warehouse Map", "cube", "warehouse_3d", "warehouse_map.warehouse_map", active_prefixes=("warehouse_map.",), key='warehouse_map.warehouse_map'),),
        active_prefixes=("warehouse_map.",),
        direct_endpoint="warehouse_map.warehouse_map",
    ),
)


PAGE_TITLE_OVERRIDES: dict[str, str] = {
    "independent.life_permissions": "Sierra Life Record Scope",
    "workspaces.life_home": "Home",
    "workspaces.healthcare_home": "Home",
    "ready_to_ship.list_ready": "Ready to Ship",
    "ready_to_ship.ready_details": "Ready to Ship Details",
    "ready_to_ship.stage_page": "Add to Ready to Ship",
    "ready_to_ship.dispatch_page": "Ready to Ship · Dispatch",
    "table_layouts.personal_manager": "Table Customization",
    "historical_openings.workspace": "Sales Orders Import",
    "delivery_requests.asn_request_page": "ASN Request",
    "delivery_requests.asn_direct": "Edit Direct Delivery",
    "delivery_requests.celiac_request_page": "Celiac Delivery Request",
    "delivery_requests.select_celiac_po": "Select Celiac Purchase Order",
    "home.dashboard": "Home",
    "home.analytics": "Analytics",
    "auth.my_profile": "My Profile",
    "auth.quick_modules_page": "Quick Modules",
    "auth.notification_preferences_page": "Notifications",
    "auth.update_notification_preferences": "Notifications",
    "auth.update_quick_modules": "Quick Modules",
    "auth.modules_page": "Modules",
    "auth.change_password": "Change Password",
    "admin.user_details": "User Details",
    "admin.dashboard": "Audit / Activity",
    "admin_reversals.history": "Action History & Revert",
    "admin_reversals.view_event": "Review Action",
    "celiac_notes.index": "Celiac Delivery Notes",
    "delivery_notes.list_notes": "Delivery Notes",
    "customer_delivery.prepare": "Prepare Customer Delivery",
    "invoices.list_invoices": "Invoices",
    "invoices.full_view": "Invoice List · Full View",
    "invoices.invoice_full_detail": "Invoice Full View",
    "invoices.invoice_details": "Invoice View",
    "invoices.invoice_quick_view": "Invoices",
}


def current_page_title(user, current_endpoint: str | None = None) -> str:
    """Return the current APEX header label from the canonical navigation metadata.

    Direct navigation pages reuse the same link labels as Sidebar / Launcher /
    All Modules. Deep routes inherit the active parent link through that link's
    existing endpoint/prefix metadata. Small shell-only pages use the explicit
    overrides above rather than a second URL-to-title JavaScript map.
    """
    endpoint = str(current_endpoint or "")
    if endpoint in {"home.dashboard", "auth.my_profile", "auth.modules_page", "auth.quick_modules_page", "admin.modify_modules"}:
        return PAGE_TITLE_OVERRIDES.get(endpoint, "Home")
    if getattr(user, "is_authenticated", False):
        for module in authorized_navigation(user, endpoint):
            if module["single"] and endpoint == module["landing_endpoint"]:
                return module["name"]
            for link in module["links"]:
                if link.get("active"):
                    return str(link.get("label") or module.get("name") or "Home")
            if module.get("active"):
                return str(module.get("name") or "Home")
    if endpoint in PAGE_TITLE_OVERRIDES:
        return PAGE_TITLE_OVERRIDES[endpoint]
    # Safe readable fallback for authenticated utility/detail pages that are not
    # intentional Sidebar destinations. Avoid showing the stale hardcoded Home.
    leaf = endpoint.split(".")[-1].replace("_", " ").strip()
    return leaf.title() if leaf else "Home"


def normalize_navigation_mode(value: str | None) -> str:
    raw = str(value or NAV_MODE_SIDEBAR).strip().upper()
    return raw if raw in NAVIGATION_MODES else NAV_MODE_SIDEBAR


def _candidate_endpoint(user, link: NavigationLink, *, workspace=None) -> str | None:
    if not link.enabled or (link.workspaces and workspace not in link.workspaces):
        return None
    candidates = tuple((permission, endpoint) for permission, endpoint in link.candidates
                       if not has_app_context() or endpoint in current_app.view_functions)
    if not candidates:
        return None
    if link.admin_only:
        from SIERRA_HEALTHCARE.app.core.workspaces import access_state
        return candidates[0][1] if access_state(user)["admin"] else None
    if link.self_service:
        return candidates[0][1] if getattr(user, "is_authenticated", False) and getattr(user, "is_active", False) else None
    for permission_key, endpoint in candidates:
        if permission_key is None:
            if getattr(user, "is_authenticated", False) and getattr(user, "is_active", False):
                return endpoint
            continue
        from SIERRA_HEALTHCARE.app.independent.database import target
        if workspace == 'life' and target() != 'life':
            from SIERRA_HEALTHCARE.app.independent.identity import identity_life_grants
            visible = identity_life_grants(user).get(permission_key, False)
        else:
            from apex_runtime.submodule_access import submodule_permissions, endpoint_access
            row_key = link.key or endpoint
            if endpoint == 'delivery_requests.request_page':
                orders = module_permissions(user, 'operations_order_tracking')
                if (orders.view and (orders.edit or module_permissions(user,'operations_delivery_request').edit)
                        and endpoint_access(user, workspace, endpoint, method='GET')):
                    return endpoint
                continue
            visible = (submodule_permissions(user, workspace, row_key)['view']
                       and endpoint_access(user, workspace, endpoint, method='GET'))
        if visible:
            return endpoint
    return None


def _endpoint_active(endpoint: str | None, prefixes: Iterable[str], exact: Iterable[str]) -> bool:
    current = str(endpoint or "")
    if current in set(exact):
        return True
    return any(current.startswith(prefix) for prefix in prefixes)


def _submodule_destination_key(module_key: str, endpoint: str) -> str:
    """Stable shortcut key compatible with already-saved Quick Modules."""
    return f"{module_key}::{endpoint}"


def _nav_overrides():
    """One bounded pair of PostgreSQL reads per request, never per card/link."""
    if not has_app_context():
        return {}, {}
    if has_request_context() and hasattr(g, "_apex_navigation_overrides"):
        return g._apex_navigation_overrides
    mains = {r.module_key: (r.display_name_override, r.sort_order_override) for r in db.session.execute(select(NavigationMainOverride)).scalars()}
    children = {r.submodule_key: (r.display_name_override, r.parent_module_key_override, r.sort_order_override) for r in db.session.execute(select(NavigationSubOverride)).scalars()}
    if has_request_context():
        g._apex_navigation_overrides = (mains, children)
    return mains, children


def _launcher_definitions(modules):
    # Keep the permission registry for independent procurement reports intact.
    # The personal dashboard inherits the former destination key so old shortcuts
    # and display settings continue to resolve, even without procurement access.
    return tuple(replace(module, direct_endpoint="home.analytics", links=(
        _link("Analytics", "analytics", None, "home.analytics", self_service=True,
              key="procurement.procurement_analytics", description=module.description,
              active_endpoints=("home.attention_queue", "home.analytics")),))
        if module.key == "analytics" else module for module in modules)


def workspace_module_definitions(workspace: str | None = None) -> tuple[ModuleDefinition, ...]:
    """Static, extensible registry for one workspace, never a permission grant."""
    from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, endpoint_workspace
    key = workspace or current_workspace()
    if key == "life":
        from SIERRA_HEALTHCARE.app.independent.registry import life_definitions
        return _launcher_definitions(life_definitions())
    return _launcher_definitions(replace(module, links=tuple(link for link in module.links
        if any(endpoint_workspace(endpoint) in (None, key) for _, endpoint in link.candidates)))
        for module in MODULE_REGISTRY if key in module.workspaces)


def module_workspace_keys(destination_key: str) -> frozenset[str]:
    """Locate a saved shortcut's original workspace without rewriting its key."""
    from SIERRA_HEALTHCARE.app.core.workspaces import endpoint_workspace
    parts = str(destination_key or "").split("::", 1)
    module = next((module for module in MODULE_REGISTRY if module.key == parts[0]), None)
    if module is None:
        return frozenset()
    ownership = endpoint_workspace(parts[1]) if len(parts) == 2 else None
    return frozenset(module.workspaces) if ownership is None else frozenset(module.workspaces).intersection((ownership,))


def _build_effective_module_catalog(user, current_endpoint: str | None = None, *, workspace: str | None = None) -> tuple[dict, ...]:
    """Resolve all seven consumers from the same immutable route/permission registry.

    An Admin moves only a view grouping, never any endpoint, permission, or
    saved submodule identity. No business tables are queried.
    """
    from SIERRA_HEALTHCARE.app.core.workspaces import access_state, current_workspace, endpoint_workspace, workspace_entitled
    workspace_key = workspace or current_workspace()
    if not workspace_entitled(user, workspace_key):
        return tuple()
    definitions = tuple(module for module in workspace_module_definitions(workspace_key) if module.enabled)
    definitions_by_key = {module.key: module for module in definitions}
    main_overrides, sub_overrides = _nav_overrides()
    # Home follows the registry's original visual grouping. An explicit
    # administration order takes precedence for the entire affected group.
    ordered_groups = {m.group for m in definitions
                      if (main_overrides.get(m.key) or (None, None))[1] is not None}
    visual_order = {m.key: i for i, m in enumerate(definitions)}
    names = {m.key: ((main_overrides.get(m.key) or (None, None))[0] or m.name) for m in definitions}
    if names.get("analytics", "").strip().casefold() == "procurement analytics":
        names["analytics"] = "Analytics"
    modules = {m.key: {
        "key": m.key, "name": names[m.key], "icon": m.icon,
        "description": "Users and workspace settings" if m.key == "admin" and workspace_key == "life" else m.description,
        "home_order": None if m.group in ordered_groups else visual_order[m.key],
        "group": m.group, "launcher_order": int((main_overrides.get(m.key) or (None, None))[1]) if (main_overrides.get(m.key) or (None, None))[1] is not None else m.launcher_order,
        "sidebar_section": m.sidebar_section, "sidebar_section_icon": m.sidebar_section_icon,
        "sidebar_order": m.sidebar_order, "landing_endpoint": "auth.module_hub",
        "landing_kwargs": {"module_key": m.key, "workspace": workspace_key}, "fragment": "", "links": [], "active": False,
        "workspace": workspace_key, "enabled": m.enabled,
        "widget_eligible": m.widget_eligible, "widget_types": m.widget_types,
    } for m in definitions}
    endpoint = str(current_endpoint or "")
    for m in definitions:
        for link_index, link in enumerate(m.links):
            destination = _candidate_endpoint(user, link, workspace=workspace_key)
            if not destination or (workspace_key != "life" and endpoint_workspace(destination) not in (None, workspace_key)):
                continue
            key = _submodule_destination_key(m.key, link.key or link.candidates[0][1])
            display_override, parent_override, order_override = sub_overrides.get(key, (None, None, None))
            # Old default labels may have been saved through module customization.
            # Resolve those labels to the current name without rewriting the
            # stable submodule identity, saved placement, or a custom user name.
            if (key == 'warehouse::warehouse_stock_holdings.list_holdings'
                    and str(display_override or '').strip().casefold() in {
                        'warehouse holding', 'warehouse holdings', 'stock holdings',
                        'warehouse stock holdings'}):
                display_override = None
            # Shipments is now a distinct hub without changing its legacy pinned key.
            default_parent = ("operations" if m.key == "invoices" and "operations" in modules else
                              "shipments" if key == "procurement::shipments.upcoming_shipments" and "shipments" in modules else m.key)
            valid_parent = (parent_override in modules and
                            frozenset(definitions_by_key[parent_override].workspaces) == module_workspace_keys(key))
            # Invoicing belongs to Operations; retain its stable legacy keys for
            # saved shortcuts without resurrecting a duplicate top-level module.
            effective_parent = default_parent if m.key == "invoices" else parent_override if valid_parent else default_parent
            if destination == "home.analytics":
                # Keep the single direct entry present even if a discontinued
                # procurement report used to be assigned to a different hub.
                effective_parent = "analytics"
                if str(display_override or "").strip().casefold() == "procurement analytics":
                    display_override = None
            # The launcher groups by section unless the administrator explicitly
            # sequenced the links. Reuse this request's resolved overrides.
            if order_override is not None:
                modules[effective_parent]["launcher_custom_order"] = True
            modules[effective_parent]["links"].append({
                "key": key, "label": display_override or link.label, "icon": link.icon,
                "description": link.description or f"Open {display_override or link.label}",
                "endpoint": destination, "fragment": link.fragment, "css_class": link.css_class,
                "active": (endpoint != "home.dashboard" or m.key != "analytics") and (_endpoint_active(endpoint, link.active_prefixes, link.active_endpoints) or endpoint == destination),
                "original_parent": m.key, "parent_key": effective_parent,
                "enabled": link.enabled, "widget_eligible": link.widget_eligible,
                "widget_types": link.widget_types, "workspace": workspace_key,
                "permission_keys": tuple(permission for permission, _ in link.candidates if permission),
                "admin_only": link.admin_only, "self_service": link.self_service,
                "sort_order": int(order_override) if order_override is not None else (link_index * 10 if effective_parent == default_parent else 10000 + m.launcher_order * 100 + link_index),
            })
    # Admin configuration is intentionally fixed under Admin so it is always recoverable.
    if access_state(user)["admin"] and "admin" in modules:
        modules["admin"]["links"].append({
            "key": "admin::admin.modify_modules", "label": "Modify Modules", "icon": "settings",
            "description": "Organize visible module names and groups", "endpoint": "admin.modify_modules",
            "fragment": "", "active": endpoint == "admin.modify_modules", "original_parent": "admin", "parent_key": "admin",
            "protected": True, "sort_order": 1000000,
        })
        from SIERRA_HEALTHCARE.app.modules.table_layouts.services import can_manage
        if can_manage(user):
            modules["admin"]["links"].append({
                "key": "admin::table_layouts.manager", "label": "Table Layout Manager", "icon": "settings",
                "description": "Manage global display defaults for this workspace", "endpoint": "table_layouts.manager",
                "fragment": "", "active": endpoint == "table_layouts.manager", "original_parent": "admin", "parent_key": "admin",
                "protected": True, "sort_order": 1000010,
            })
    from SIERRA_HEALTHCARE.app.core.workspaces import workspace_url_for
    from apex_runtime.submodule_access import endpoint_access
    local = has_request_context() and workspace_key == current_workspace()
    # One canonical order is shared by hubs, expandable sidebar, All Modules and Quick configuration.
    for configured in modules.values():
        configured["links"].sort(key=lambda row: (row["sort_order"], row["key"]))
    result = []
    for m in definitions:
        row = modules[m.key]
        # Resolve only after applying access and parent/order overrides. Keep
        # legacy keys for preferences, but count a URL (including its anchor)
        # once, before any client-side filtering.
        distinct = {}
        allowed = []
        for link in row["links"]:
            target = link["endpoint"]
            if target == "auth.module_hub":
                continue
            if local:
                if (target not in current_app.view_functions
                        or not any("GET" in rule.methods for rule in current_app.url_map.iter_rules(target))
                        or not endpoint_access(user, workspace_key, target, method="GET")):
                    continue
                try:
                    link["url"] = workspace_url_for(target, _anchor=link.get("fragment") or None)
                except BuildError:
                    continue
            identity = link.get("url") or (target, link.get("fragment"))
            canonical = distinct.setdefault(identity, link)
            if canonical is not link:
                link["alias_for"] = canonical["key"]
                canonical["active"] |= link["active"]
            allowed.append(link)
        if not distinct:
            continue
        row["links"] = tuple(distinct.values())
        row["shortcut_links"] = tuple(allowed)
        row["single"] = len(distinct) == 1
        if row["single"]:
            direct = row["links"][0]
            row["landing_endpoint"] = direct["endpoint"]
            row["landing_kwargs"] = {}
            row["fragment"] = direct.get("fragment", "")
            row["landing_url"] = direct.get("url")
        elif local:
            row["landing_url"] = workspace_url_for("auth.module_hub", **row["landing_kwargs"])
        row["active"] = (endpoint == "auth.module_hub" and has_request_context() and (request.view_args or {}).get("module_key") == row["key"]) or any(child["active"] for child in row["links"])
        result.append(row)
    # An exact registered page wins over a broad family prefix after a move.
    if any(child["endpoint"] == endpoint for row in result for child in row["links"]):
        for row in result:
            for child in row["shortcut_links"]:
                child["active"] = child["endpoint"] == endpoint
            row["active"] = any(child["active"] for child in row["shortcut_links"])
    return tuple(sorted(result, key=lambda row: (row["launcher_order"], row["name"])))


def effective_module_catalog(user, current_endpoint: str | None = None, *, workspace: str | None = None) -> tuple[dict, ...]:
    if not has_request_context():
        return _build_effective_module_catalog(user, current_endpoint, workspace=workspace)
    from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
    key = (str(getattr(user, "id", "")), current_endpoint, workspace or current_workspace())
    cache = getattr(g, "_apex_content_navigation_catalog", None)
    if cache is None:
        cache = g._apex_content_navigation_catalog = {}
    if key not in cache:
        cache[key] = _build_effective_module_catalog(user, current_endpoint, workspace=workspace)
    return cache[key]


def authorized_navigation(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    return effective_module_catalog(user, current_endpoint)



def widget_destinations(user) -> tuple[dict, ...]:
    """Discover Home destinations from the current authorized navigation registry.

    No visited-page registration, second module catalog or business-record scan
    is involved. Disabled/removed routes and unauthorized links never enter the
    effective catalog; labels, icons and parent overrides are resolved once.
    """
    result = []
    for module in effective_module_catalog(user):
        common = {"module_id": module["key"], "module_name": module["name"],
                  "workspace": module["workspace"]}
        if module.get("widget_eligible", True) and "SHORTCUT" in module.get("widget_types", ("SHORTCUT",)):
            result.append({**common, "key": module["key"], "name": module["name"],
                "icon": module["icon"], "description": module["description"],
                "endpoint": module["landing_endpoint"], "kwargs": dict(module["landing_kwargs"]),
                "fragment": module.get("fragment", ""), "kind": "module", "submodule_id": None})
        for link in module["shortcut_links"]:
            if not link.get("widget_eligible", True) or "SHORTCUT" not in link.get("widget_types", ("SHORTCUT",)):
                continue
            if has_app_context() and link["endpoint"] not in current_app.view_functions:
                continue
            result.append({**common, "key": link["key"], "name": module["name"] if module["single"] else link["label"],
                "icon": link["icon"], "description": link["description"],
                "endpoint": link["endpoint"], "kwargs": {}, "fragment": link.get("fragment", ""),
                "kind": "submodule", "submodule_id": link["key"]})
    return tuple(result)

def launcher_modules(user, current_endpoint: str | None = None, *, limit: int | None = None) -> tuple[dict, ...]:
    modules = sorted(authorized_navigation(user, current_endpoint), key=lambda row: (row["launcher_order"], row["name"]))
    return tuple(modules[:max(0, limit)] if limit is not None else modules)


def quick_destination_groups(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    groups: list[dict] = []
    for module in launcher_modules(user, current_endpoint):
        destinations = [{
            "key": module["key"], "name": module["name"], "icon": module["icon"],
            "description": module["description"], "landing_endpoint": module["landing_endpoint"],
            "landing_kwargs": dict(module["landing_kwargs"]), "fragment": module.get("fragment", ""),
            "active": bool(module["active"]), "kind": "module",
            "parent_key": module["key"], "parent_name": module["name"],
        }]
        for link in module["shortcut_links"]:
            destinations.append({
                "key": link["key"], "name": module["name"] if module["single"] else link["label"], "icon": link["icon"],
                "description": f"{module['name']} · direct page", "landing_endpoint": link["endpoint"],
                "landing_kwargs": {"workspace": module["workspace"]} if len(module_workspace_keys(link["key"])) > 1 else {}, "fragment": link.get("fragment", ""),
                "active": bool(link.get("active")), "kind": "submodule",
                "parent_key": module["key"], "parent_name": module["name"],
            })
        groups.append({"single": module["single"], "key": module["key"], "name": module["name"], "icon": module["icon"],
                       "description": module["description"], "destinations": tuple(destinations)})
    return tuple(groups)


def authorized_quick_destinations(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    return tuple(dest for group in quick_destination_groups(user, current_endpoint) for dest in group["destinations"])


def canonical_quick_destination_key(value) -> str:
    """Resolve old invoice shortcuts to the single authorized Invoicing entry."""
    key = str(value or '')
    return INVOICING_DESTINATION_KEY if key in LEGACY_INVOICING_DESTINATIONS else key


def quick_launcher_modules(user, current_endpoint: str | None = None, *, limit: int | None = None) -> tuple[dict, ...]:
    """One saved, ordered shortcut list for the nine-dot launcher and Home.

    No implicit main-module fallback after the user clears the list. The full
    authorized catalog remains accessible through View All Modules.
    """
    rows = {r["key"]: r for r in authorized_quick_destinations(user, current_endpoint)}
    try:
        n = int(limit or getattr(user, "quick_module_limit", 5) or 5)
    except (TypeError, ValueError):
        n = 5
    n = max(1, min(n, max(1, len(rows)), 500))
    saved = sorted(getattr(user, "quick_modules", ()) or (), key=lambda r: (int(r.position), int(r.id or 0)))
    if not saved:
        return tuple()
    result = []; seen = set()
    for pref in saved:
        key = canonical_quick_destination_key(pref.module_key)
        if key in rows:
            row = rows[key]
            # A legacy main pin and its page pin may now open the same page.
            # Display it once without rewriting either saved identity.
            identity = (row["landing_endpoint"], row.get("fragment", ""),
                        row["landing_kwargs"].get("module_key"))
            if identity not in seen:
                result.append(row)
                seen.add(identity)
        if len(result) >= n:
            break
    return tuple(result)


def sidebar_sections(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    """Only main modules; no second-level submodule tree in the Sidebar."""
    modules = sorted(authorized_navigation(user, current_endpoint), key=lambda r: (r["launcher_order"], r["name"]))
    return ({"name": "Modules", "icon": "section", "modules": tuple(modules)},) if modules else ()


def all_modules_navigation(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    return tuple(m for section in sidebar_sections(user, current_endpoint) for m in section["modules"])
