from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from app.core.security import module_permissions

NAV_MODE_SIDEBAR = "SIDEBAR"
NAV_MODE_LAUNCHER = "MODULE_LAUNCHER"
NAVIGATION_MODES = frozenset({NAV_MODE_SIDEBAR, NAV_MODE_LAUNCHER})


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


def _link(label: str, icon: str, permission_key: str | None, endpoint: str, **kwargs) -> NavigationLink:
    return NavigationLink(label=label, icon=icon, candidates=((permission_key, endpoint),), **kwargs)


MODULE_REGISTRY: tuple[ModuleDefinition, ...] = (
    ModuleDefinition(
        key="tasks", name="Tasks", icon="tasks", description="Tasks, assignments and team work", group="MANAGEMENT",
        launcher_order=50, sidebar_section="Work", sidebar_section_icon="tasks", sidebar_order=10,
        links=(NavigationLink("Tasks", "tasks", ((None, "tasks.list_tasks"),), active_prefixes=("tasks.",), self_service=True),),
        active_prefixes=("tasks.",),
    ),
    ModuleDefinition(
        key="notifications", name="Notifications", icon="bell", description="Alerts and recent ERP activity", group="MANAGEMENT",
        launcher_order=60, sidebar_section="Work", sidebar_section_icon="tasks", sidebar_order=20,
        links=(NavigationLink("Notifications", "bell", ((None, "notifications.list_notifications"),), active_prefixes=("notifications.",), self_service=True),),
        active_prefixes=("notifications.",),
    ),
    ModuleDefinition(
        key="admin", name="Admin", icon="users", description="Users, audit and stock activity", group="ADMINISTRATION",
        launcher_order=90, sidebar_section="Admin", sidebar_section_icon="users", sidebar_order=10,
        links=(
            NavigationLink("Dashboard / Audit", "audit", (("admin_audit", "admin.dashboard"),), active_endpoints=("admin.dashboard",), fragment="activity"),
            NavigationLink("Users", "users", ((None, "admin.users"),), active_prefixes=("admin.user",), admin_only=True),
            NavigationLink("Stock Activity", "movement", (("admin_stock_activity", "admin.stock_activity"),), active_prefixes=("admin.stock_activity",)),
        ),
        active_prefixes=("admin.",),
    ),
    ModuleDefinition(
        key="master_data", name="Master Data", icon="package", description="Items, suppliers, warehouses and locations", group="ADMINISTRATION",
        launcher_order=80, sidebar_section="Master Data", sidebar_section_icon="package", sidebar_order=10,
        links=(
            _link("Item Master", "package", "items", "items.list_items", active_prefixes=("items.",)),
            _link("Supplier Master", "building", "suppliers", "suppliers.list_suppliers", active_prefixes=("suppliers.",)),
            _link("Item Type Master", "tag", "item_types", "item_types.list_item_types", active_prefixes=("item_types.",)),
            _link("Warehouse Master", "warehouse", "warehouses", "warehouses.list_warehouses", active_prefixes=("warehouses.",)),
            _link("Location Master", "pin", "locations", "locations.list_locations", active_prefixes=("locations.",)),
        ),
        active_prefixes=("items.", "suppliers.", "item_types.", "warehouses.", "locations."),
    ),
    ModuleDefinition(
        key="inventory", name="Inventory", icon="inventory", description="Stock, batches, locations and movement history", group="OPERATIONS",
        launcher_order=10, sidebar_section="Warehouse", sidebar_section_icon="warehouse", sidebar_order=10,
        links=(
            _link("Inventory", "inventory", "inventory", "inventory.list_inventory", active_endpoints=("inventory.list_inventory", "inventory.inventory_details")),
            _link("Inventory Summary", "reports", "inventory", "inventory.inventory_summary", active_endpoints=("inventory.inventory_summary", "inventory.inventory_summary_details")),
            _link("Item Analysis", "analytics", "inventory", "inventory.item_analysis", active_endpoints=("inventory.item_analysis", "inventory.item_analysis_details", "inventory.export_item_analysis")),
            _link("Inventory Movement", "movement", "inventory", "inventory.movement_history", active_endpoints=("inventory.movement_history", "inventory.movement_history_details", "inventory.export_movement_history")),
            _link("Direct Stock Entry", "box-plus", "direct_stock_entry", "inventory.add_receipt", active_endpoints=("inventory.add_receipt",)),
            _link("Pending Allocation", "allocation", "pending_allocation", "inventory.pending_allocation", active_prefixes=("inventory.pending_allocation",), active_endpoints=("inventory.allocate_pending_batch", "inventory.allocate_pending_line", "inventory.allocate_direct_batch_route")),
        ),
        active_prefixes=("inventory.",),
    ),
    ModuleDefinition(
        key="warehouse", name="Warehouse", icon="warehouse", description="Receiving, allocation, delivery and transfers", group="OPERATIONS",
        launcher_order=30, sidebar_section="Warehouse", sidebar_section_icon="warehouse", sidebar_order=20,
        links=(
            _link("Warehouse Receipt", "receiving", "warehouse_receipt", "warehouse_receipts.list_receipts", active_prefixes=("warehouse_receipts.",)),
            _link("Delivery Requests", "delivery", "warehouse_delivery_requests", "delivery_requests.list_requests", active_endpoints=("delivery_requests.list_requests", "delivery_requests.request_details", "delivery_requests.prepare_offer")),
            _link("Damage Reports", "warning", "damage_reports", "damage_reports.list_reports", active_prefixes=("damage_reports.",)),
            _link("Shortage Report", "shortage", "shortage_reports", "shortage_reports.list_reports", active_prefixes=("shortage_reports.",)),
            NavigationLink("Transfer Out", "transfer-out", (("transfer_out", "transfer_out.list_transfers"), ("transfer_return", "transfer_out.list_transfers")), active_prefixes=("transfer_out.",)),
        ),
        active_prefixes=("warehouse_receipts.", "damage_reports.", "shortage_reports.", "transfer_out."),
        active_endpoints=("delivery_requests.list_requests", "delivery_requests.request_details", "delivery_requests.prepare_offer"),
    ),
    ModuleDefinition(
        key="procurement", name="Procurement", icon="procurement", description="Orders, purchase orders and shipments", group="PROCUREMENT",
        launcher_order=20, sidebar_section="Procurement", sidebar_section_icon="procurement", sidebar_order=10,
        links=(
            _link("Order Request", "order-request", "procurement_my_orders", "procurement.my_orders", active_prefixes=("procurement.my_orders",), active_endpoints=("procurement.request_cancellation_page",)),
            _link("Create PO", "file-plus", "procurement_create_po", "procurement.new_order_request", active_endpoints=("procurement.new_order_request", "procurement.prepare_order_preview")),
            _link("Pending Orders", "clock-file", "procurement_pending_orders", "procurement.pending_orders", active_endpoints=("procurement.pending_orders", "procurement.po_email", "procurement.email_preview")),
            _link("Open Orders", "open-file", "procurement_open_orders", "procurement.open_orders", active_endpoints=("procurement.open_orders", "procurement.multi_po_dispatch_page")),
            _link("Shortfall Orders", "shortage", "procurement_shortfall_orders", "procurement.shortfall_orders", active_endpoints=("procurement.shortfall_orders",)),
            _link("Shipments", "shipment", "procurement_upcoming_shipments", "shipments.upcoming_shipments", active_prefixes=("shipments.",)),
            _link("Purchase Orders", "purchase-order", "procurement_purchase_orders", "procurement.purchase_orders", active_endpoints=("procurement.purchase_orders",)),
        ),
        active_prefixes=("procurement.", "shipments."),
    ),
    ModuleDefinition(
        key="operations", name="Operations", icon="workflow", description="Order tracking, bookings and delivery requests", group="OPERATIONS",
        launcher_order=40, sidebar_section="Operations", sidebar_section_icon="workflow", sidebar_order=10,
        links=(
            _link("Order Tracking", "tracking", "operations_order_tracking", "operations.order_tracking", active_prefixes=("operations.order_tracking", "operations.full_view", "operations.line_details"), active_endpoints=("delivery_requests.request_page", "delivery_requests.create_request")),
            _link("Booked Qty", "booked", "operations_booked_qty", "operations.booked_qty", active_prefixes=("operations.booking_",), active_endpoints=("operations.booked_qty", "operations.lookup_bookable_lines", "operations.create_bookings_bulk_route", "operations.create_booking_route", "operations.cancel_booking_route", "operations.confirm_booking_delivery")),
            _link("Request Details", "delivery", "operations_delivery_request", "delivery_requests.operations_requests", active_endpoints=("delivery_requests.operations_requests", "delivery_requests.operations_request_details")),
        ),
        active_prefixes=("operations.",),
        active_endpoints=("delivery_requests.request_page", "delivery_requests.create_request", "delivery_requests.operations_requests", "delivery_requests.operations_request_details"),
    ),
    ModuleDefinition(
        key="invoices", name="Invoices", icon="invoice", description="Invoice entry, bulk processing and PO-line quantity control", group="OPERATIONS",
        launcher_order=45, sidebar_section="Operations", sidebar_section_icon="workflow", sidebar_order=20,
        links=(
            _link("Invoice List", "invoice", "invoices", "invoices.list_invoices", active_endpoints=("invoices.list_invoices", "invoices.invoice_details", "invoices.invoice_quick_view", "invoices.export_invoices")),
            _link("Add Invoice", "file-plus", "invoices", "invoices.add_invoice", active_endpoints=("invoices.add_invoice",)),
            _link("Bulk Invoice Entry", "bulk", "invoices", "invoices.bulk_entry", active_endpoints=("invoices.bulk_entry",)),
        ),
        active_prefixes=("invoices.",),
    ),
    ModuleDefinition(
        key="warehouse_3d", name="3D Warehouse", icon="cube", description="Visual warehouse, stock search and relocation", group="OPERATIONS",
        launcher_order=70, sidebar_section="Warehouse", sidebar_section_icon="warehouse", sidebar_order=30,
        links=(_link("3D Warehouse Map", "cube", "warehouse_3d", "warehouse_map.warehouse_map", active_prefixes=("warehouse_map.",)),),
        active_prefixes=("warehouse_map.",),
    ),
)


PAGE_TITLE_OVERRIDES: dict[str, str] = {
    "home.dashboard": "Home",
    "auth.my_profile": "My Profile",
    "auth.quick_modules_page": "Quick Modules",
    "auth.notification_preferences_page": "Notifications",
    "auth.update_notification_preferences": "Notifications",
    "auth.update_quick_modules": "Quick Modules",
    "auth.modules_page": "Modules",
    "auth.change_password": "Change Password",
    "admin.user_details": "User Details",
    "admin.dashboard": "Audit / Activity",
    "invoices.list_invoices": "Invoices",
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
    if endpoint in PAGE_TITLE_OVERRIDES:
        return PAGE_TITLE_OVERRIDES[endpoint]
    if getattr(user, "is_authenticated", False):
        for module in authorized_navigation(user, endpoint):
            for link in module["links"]:
                if link.get("active"):
                    return str(link.get("label") or module.get("name") or "Home")
            if module.get("active"):
                return str(module.get("name") or "Home")
    # Safe readable fallback for authenticated utility/detail pages that are not
    # intentional Sidebar destinations. Avoid showing the stale hardcoded Home.
    leaf = endpoint.split(".")[-1].replace("_", " ").strip()
    return leaf.title() if leaf else "Home"


def normalize_navigation_mode(value: str | None) -> str:
    raw = str(value or NAV_MODE_SIDEBAR).strip().upper()
    return raw if raw in NAVIGATION_MODES else NAV_MODE_SIDEBAR


def _candidate_endpoint(user, link: NavigationLink) -> str | None:
    if link.admin_only:
        return link.candidates[0][1] if getattr(user, "is_admin", False) else None
    if link.self_service:
        return link.candidates[0][1] if getattr(user, "is_authenticated", False) and getattr(user, "is_active", False) else None
    for permission_key, endpoint in link.candidates:
        if permission_key is None:
            if getattr(user, "is_authenticated", False) and getattr(user, "is_active", False):
                return endpoint
            continue
        if module_permissions(user, permission_key).view:
            return endpoint
    return None


def _endpoint_active(endpoint: str | None, prefixes: Iterable[str], exact: Iterable[str]) -> bool:
    current = str(endpoint or "")
    if current in set(exact):
        return True
    return any(current.startswith(prefix) for prefix in prefixes)


def authorized_navigation(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    modules: list[dict] = []
    for module in MODULE_REGISTRY:
        links: list[dict] = []
        for link in module.links:
            endpoint = _candidate_endpoint(user, link)
            if not endpoint:
                continue
            links.append({
                "label": link.label,
                "icon": link.icon,
                "endpoint": endpoint,
                "fragment": link.fragment,
                "css_class": link.css_class,
                "active": _endpoint_active(current_endpoint, link.active_prefixes, link.active_endpoints),
            })
        if not links:
            continue
        active = _endpoint_active(current_endpoint, module.active_prefixes, module.active_endpoints) or any(link["active"] for link in links)
        modules.append({
            "key": module.key,
            "name": module.name,
            "icon": module.icon,
            "description": module.description,
            "group": module.group,
            "launcher_order": module.launcher_order,
            "sidebar_section": module.sidebar_section,
            "sidebar_section_icon": module.sidebar_section_icon,
            "sidebar_order": module.sidebar_order,
            "landing_endpoint": links[0]["endpoint"],
            "active": active,
            "links": tuple(links),
        })
    return tuple(modules)


def launcher_modules(user, current_endpoint: str | None = None, *, limit: int | None = None) -> tuple[dict, ...]:
    modules = sorted(authorized_navigation(user, current_endpoint), key=lambda row: (row["launcher_order"], row["name"]))
    if limit is not None:
        modules = modules[: max(0, int(limit))]
    return tuple(modules)


def _submodule_destination_key(module_key: str, endpoint: str) -> str:
    """Stable code-level key for a direct submodule shortcut.

    Main modules retain their historic plain module key for backward compatibility.
    Direct submodule shortcuts use the canonical registry's Flask endpoint metadata;
    no URL, label, icon, or permission copy is persisted in PostgreSQL.
    """
    return f"{module_key}::{endpoint}"


def quick_destination_groups(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    """Authorized main/submodule destinations grouped by canonical main module."""
    groups: list[dict] = []
    for module in launcher_modules(user, current_endpoint):
        destinations: list[dict] = [{
            "key": module["key"],
            "name": module["name"],
            "icon": module["icon"],
            "description": module["description"],
            "landing_endpoint": module["landing_endpoint"],
            "fragment": "",
            "active": bool(module["active"]),
            "kind": "module",
            "parent_key": module["key"],
            "parent_name": module["name"],
        }]
        for link in module["links"]:
            # When a module consists of one identically named landing link, the
            # main-module shortcut already represents the same direct destination.
            if link["endpoint"] == module["landing_endpoint"] and link["label"] == module["name"]:
                continue
            destinations.append({
                "key": _submodule_destination_key(module["key"], link["endpoint"]),
                "name": link["label"],
                "icon": link["icon"],
                "description": f"{module['name']} · direct page",
                "landing_endpoint": link["endpoint"],
                "fragment": link.get("fragment", ""),
                "active": bool(link.get("active")),
                "kind": "submodule",
                "parent_key": module["key"],
                "parent_name": module["name"],
            })
        groups.append({
            "key": module["key"],
            "name": module["name"],
            "icon": module["icon"],
            "description": module["description"],
            "destinations": tuple(destinations),
        })
    return tuple(groups)


def authorized_quick_destinations(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    """Flat permission-filtered destination list derived only from MODULE_REGISTRY."""
    return tuple(destination for group in quick_destination_groups(user, current_endpoint) for destination in group["destinations"])


def quick_launcher_modules(user, current_endpoint: str | None = None, *, limit: int | None = None) -> tuple[dict, ...]:
    """Return this user's authorized main/submodule quick destinations.

    Existing users with no saved preference keep the historic main-module fallback at
    their current display count. Saved destination keys never grant access: the current permission-filtered
    canonical registry is authoritative and silently drops destinations whose permission
    has since been removed.
    """
    authorized = authorized_quick_destinations(user, current_endpoint)
    by_key = {row["key"]: row for row in authorized}
    if limit is None:
        try:
            limit = int(getattr(user, "quick_module_limit", 5) or 5)
        except (TypeError, ValueError):
            limit = 5
    limit = max(1, min(int(limit), max(1, len(authorized)), 500))
    saved = sorted(
        list(getattr(user, "quick_modules", ()) or ()),
        key=lambda row: (int(getattr(row, "position", 999) or 999), int(getattr(row, "id", 0) or 0)),
    )
    if not saved:
        # Preserve the historic fallback for uncustomized accounts, while honoring
        # the user's current display count if they later change it.
        return tuple(launcher_modules(user, current_endpoint, limit=limit))
    result: list[dict] = []
    seen: set[str] = set()
    for preference in saved:
        key = str(getattr(preference, "module_key", "") or "").strip()
        destination = by_key.get(key)
        if not destination or key in seen:
            continue
        seen.add(key)
        result.append(destination)
        if len(result) >= max(0, int(limit)):
            break
    return tuple(result)


def sidebar_sections(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    modules = authorized_navigation(user, current_endpoint)
    section_order = {"Work": 10, "Admin": 20, "Master Data": 30, "Warehouse": 40, "Procurement": 50, "Operations": 60}
    sections: dict[str, dict] = {}
    for module in modules:
        name = module["sidebar_section"]
        section = sections.setdefault(name, {"name": name, "icon": module["sidebar_section_icon"], "order": section_order.get(name, 999), "modules": []})
        section["modules"].append(module)
    for section in sections.values():
        section["modules"].sort(key=lambda row: (row["sidebar_order"], row["name"]))
    return tuple(sorted(sections.values(), key=lambda row: (row["order"], row["name"])))

def all_modules_navigation(user, current_endpoint: str | None = None) -> tuple[dict, ...]:
    """Return authorized main modules in the same business order used by Sidebar.

    Each module already contains its permission-filtered direct navigation links,
    so the All Modules page can render every legitimate submodule without
    maintaining a second route/permission map.
    """
    ordered: list[dict] = []
    for section in sidebar_sections(user, current_endpoint):
        ordered.extend(section["modules"])
    return tuple(ordered)

