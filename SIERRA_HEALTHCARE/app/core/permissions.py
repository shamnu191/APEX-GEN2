from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class PermissionDefinition:
    key: str
    label: str
    group: str
    description: str = ""


# Stable internal keys. Display labels may change without changing persisted access.
PERMISSION_REGISTRY: tuple[PermissionDefinition, ...] = (
    PermissionDefinition('warehouse_gl','GL — View / Create','WAREHOUSE'),
    PermissionDefinition('gl_print','GL — Print / Download','WAREHOUSE'),
    PermissionDefinition('gl_void','GL — Delete Record','WAREHOUSE'),
    PermissionDefinition('inventory_hospital_return', 'Hospital Return — View', 'WAREHOUSE'),
    PermissionDefinition('inventory_hospital_return_create', 'Hospital Return — Create / Review', 'WAREHOUSE'),
    PermissionDefinition('inventory_hospital_return_confirm', 'Hospital Return — Confirm Physical Receipt', 'WAREHOUSE'),
    PermissionDefinition('inventory_expired_return', 'Expired Return — View', 'WAREHOUSE'),
    PermissionDefinition('inventory_expired_return_create', 'Expired Return — Create / Review', 'WAREHOUSE'),
    PermissionDefinition('inventory_expired_return_confirm', 'Expired Return — Confirm Physical Receipt', 'WAREHOUSE'),
    PermissionDefinition('inventory_booked_hold_report','Item Booked/Hold Report — View','WAREHOUSE'),
    PermissionDefinition('operations_holding_reconcile','Operations Holding — Review / Reconcile Historical Physical Movement','OPERATIONS'),
    PermissionDefinition('inventory_expired_stock','Expired Stock — View','WAREHOUSE'),
    PermissionDefinition('inventory_expired_clearance','Expired Stock — Physical Clearance','WAREHOUSE'),
    PermissionDefinition('operations_asn_requests','ASN Booking Request — View / Respond','OPERATIONS'),
    PermissionDefinition('operations_asn','ASN Booking — View','OPERATIONS'),
    PermissionDefinition('asn_create','ASN Booking — Create','OPERATIONS'),
    PermissionDefinition('asn_upload','ASN Booking — Excel Upload','OPERATIONS'),
    PermissionDefinition('asn_allocate','ASN Booking — Allocate Stock','OPERATIONS'),
    PermissionDefinition('asn_status','ASN Booking — Update Status','OPERATIONS'),
    PermissionDefinition('asn_date','ASN Booking — Edit Delivery Date','OPERATIONS'),
    PermissionDefinition('asn_cancel','ASN Booking — Cancel / Reject','OPERATIONS'),
    PermissionDefinition('asn_deliver','ASN Booking — Complete Delivery (also requires Booking / Transfer Out rights)','OPERATIONS'),
    PermissionDefinition("admin_table_layouts", "Global Table Layout — Admin only", "ADMIN", "Display widths and alignment only; backend also requires an active Admin."),
    PermissionDefinition("admin_audit", "Admin Dashboard / Audit", "ADMIN"),
    PermissionDefinition("admin_stock_activity", "Stock Activity", "ADMIN"),
    PermissionDefinition("celiac_denominations", "Item Celiac Denomination", "MASTER DATA", "View Celiac item categories and both box denominations; Edit permits audited combined updates."),
    PermissionDefinition("minimum_stock", "Minimum Stock Levels", "MASTER DATA"),
    PermissionDefinition("items", "Item Master", "MASTER DATA"),
    PermissionDefinition("suppliers", "Supplier Master", "MASTER DATA"),
    PermissionDefinition("po_types", "PO Type — View", "MASTER DATA"),
    PermissionDefinition("po_types_create", "PO Type — Create", "MASTER DATA"),
    PermissionDefinition("po_types_edit", "PO Type — Edit Name / Color", "MASTER DATA"),
    PermissionDefinition("po_types_status", "PO Type — Activate / Deactivate", "MASTER DATA"),
    PermissionDefinition("facility_types", "Facility Types — View", "MASTER DATA"),
    PermissionDefinition("facility_types_create", "Facility Types — Create", "MASTER DATA"),
    PermissionDefinition("facility_types_edit", "Facility Types — Edit", "MASTER DATA"),
    PermissionDefinition("facility_types_status", "Facility Types — Activate / Deactivate", "MASTER DATA"),
    PermissionDefinition("sales_doe_post", "Sales PO — Record DOE", "OPERATIONS"),
    PermissionDefinition("sales_doe_reverse", "Sales PO — Reverse DOE", "OPERATIONS"),
    PermissionDefinition("sales_penalty_manage", "Sales PO — Manage Penalties", "OPERATIONS"),
    PermissionDefinition("item_types", "Item Type Master", "MASTER DATA"),
    PermissionDefinition("celiac_hospitals", "Celiac Hospital", "MASTER DATA"),
    PermissionDefinition("hospital_list", "Hospital List", "MASTER DATA"),
    PermissionDefinition("hospital_codes", "Hospital Codes", "MASTER DATA"),
    PermissionDefinition("hospital_codes_import", "Hospital Codes — Import", "MASTER DATA"),
    PermissionDefinition("hospital_codes_export", "Hospital Codes — Export", "MASTER DATA"),
    PermissionDefinition("warehouses", "Warehouse Master", "MASTER DATA"),
    PermissionDefinition("locations", "Location Master", "MASTER DATA"),
    PermissionDefinition("inventory_entry_list", "Entry List — View", "WAREHOUSE"),
    PermissionDefinition("inventory", "Inventory", "WAREHOUSE"),
    PermissionDefinition("direct_stock_entry", "Direct Stock Entry", "WAREHOUSE"),
    PermissionDefinition("raw_material_request", "Raw Material Request", "WAREHOUSE"),
    PermissionDefinition("damage_samples", "Damage and Samples", "WAREHOUSE", "Edit allows shelf records, damage clearance, sample deliveries and reversals. Assigned reviews remain available for earlier requests."),
    PermissionDefinition("stock_adjustment", "Stock Adjustment", "WAREHOUSE"),
    PermissionDefinition("pending_allocation", "Pending Allocation", "WAREHOUSE"),
    PermissionDefinition("warehouse_stock_holdings", "Move to Holding Area", "WAREHOUSE"),
    PermissionDefinition("warehouse_holding_create", "Move to Holding Area — Create", "WAREHOUSE"),
    PermissionDefinition("warehouse_holding_release", "Move to Holding Area — Release", "WAREHOUSE"),
    PermissionDefinition("warehouse_holding_cancel", "Move to Holding Area — Cancel", "WAREHOUSE"),
    PermissionDefinition("warehouse_holding_transfer", "Move to Holding Area — Transfer Out", "WAREHOUSE"),
    PermissionDefinition("warehouse_receipt", "Warehouse Receipt", "WAREHOUSE"),
    PermissionDefinition("warehouse_delivery_requests", "Delivery Requests", "WAREHOUSE"),
    PermissionDefinition("damage_reports", "Damage Reports", "WAREHOUSE"),
    PermissionDefinition("shortage_reports", "Shortage Report", "WAREHOUSE"),
    PermissionDefinition("transfer_out", "Transfer Out", "WAREHOUSE"),
    PermissionDefinition("transfer_return", "Transfer Return", "WAREHOUSE"),
    PermissionDefinition("warehouse_3d", "3D Warehouse Map", "WAREHOUSE"),
    PermissionDefinition("procurement_my_orders", "Order Request", "PROCUREMENT"),
    PermissionDefinition("procurement_create_po", "Create PO", "PROCUREMENT"),
    PermissionDefinition("procurement_pending_orders", "Pending Orders", "PROCUREMENT"),
    PermissionDefinition("procurement_open_orders", "Open Orders", "PROCUREMENT"),
    PermissionDefinition("procurement_ready_to_ship", "Ready to Ship — View", "PROCUREMENT", "View authorized staged PO quantities; Factory users remain restricted to their Sierra scope."),
    PermissionDefinition("procurement_ready_stage", "Ready to Ship — Add Quantities", "PROCUREMENT", "Stage accepted, undispatched PO quantities without changing Ordered Quantity or Inventory."),
    PermissionDefinition("procurement_ready_release", "Ready to Ship — Release Undispatched", "PROCUREMENT", "Release only undispatched staging; cannot reverse a Dispatch."),
    PermissionDefinition("procurement_ready_dispatch", "Ready to Ship — Single-PO Dispatch", "PROCUREMENT", "Requires the existing Factory or international Dispatch permission as well."),
    PermissionDefinition("procurement_ready_multi_dispatch", "Ready to Ship — Multi-PO Dispatch", "PROCUREMENT", "Dispatch compatible selected POs; existing Factory/Supplier authorization still applies."),
    PermissionDefinition("procurement_ready_history", "Ready to Ship — Dispatch History", "PROCUREMENT", "View authorized staging, release and Dispatch lineage."),
    PermissionDefinition("procurement_shortfall_orders", "Shortfall Orders", "PROCUREMENT"),
    PermissionDefinition("procurement_upcoming_shipments", "Shipments", "PROCUREMENT"),
    PermissionDefinition("procurement_purchase_orders", "Purchase Orders", "PROCUREMENT"),
    PermissionDefinition("factory_order_requests", "Order Request", "FACTORY", "View eligible Sierra POs; explicit Supplier assignments narrow scope. Edit permits acceptance, response, rejection and requests for correction."),
    PermissionDefinition("factory_confirmed_orders", "Confirmed Orders", "FACTORY", "View eligible confirmed Sierra POs; explicit Supplier assignments narrow scope. Edit permits confirmation revisions and local Factory dispatch."),
    PermissionDefinition("operations_stock_holdings", "Stock Holding — View", "OPERATIONS"),
    PermissionDefinition("operations_holding_create", "Stock Holding — Create", "OPERATIONS"),
    PermissionDefinition("operations_holding_release", "Stock Holding — Release", "OPERATIONS"),
    PermissionDefinition("operations_holding_cancel", "Stock Holding — Cancel", "OPERATIONS"),
    PermissionDefinition("operations_holding_transfer", "Stock Holding — Transfer (also requires Transfer Out)", "OPERATIONS"),
    PermissionDefinition("operations_order_tracking", "Sales Orders", "OPERATIONS"),
    PermissionDefinition("operations_booked_qty", "Delivery Schedule", "OPERATIONS"),
    PermissionDefinition("operations_delivery_request", "Request Details", "OPERATIONS"),
    PermissionDefinition("operations_request_report", "Request Report — View / Export", "OPERATIONS", "Read existing request, ASN and direct customer delivery history within authorized Sales scope."),
    PermissionDefinition("delivery_request_approval", "Delivery Request Approval — View", "OPERATIONS", "Review original requests before Warehouse; existing Sales scope still applies."),
    PermissionDefinition("delivery_request_approval_approve", "Delivery Request Approval — Approve", "OPERATIONS"),
    PermissionDefinition("delivery_request_approval_reject", "Delivery Request Approval — Reject", "OPERATIONS"),
    PermissionDefinition("delivery_request_approval_return", "Delivery Request Approval — Send Back for Edit", "OPERATIONS"),
    PermissionDefinition("delivery_request_approval_edit", "Delivery Request Approval — Edit Request", "OPERATIONS"),
    PermissionDefinition("delivery_request_approval_history", "Delivery Request Approval — View History", "OPERATIONS"),
    PermissionDefinition("celiac_notes", "Celiac Delivery Notes", "OPERATIONS", "View notes or edit invoice groups and record actual deliveries."),
    PermissionDefinition("delivery_notes", "Delivery Notes", "OPERATIONS", "View delivery documents; Edit creates, amends and cancels notes without moving stock."),
    PermissionDefinition("delivery_notes_reconcile", "Delivery Notes — Reconcile PO / Invoice", "OPERATIONS", "Connect actual delivery quantities to Sales POs and invoices; authorize replacement coverage corrections."),
    PermissionDefinition("delivery_notes_export", "Delivery Notes — Export / PDF", "OPERATIONS"),
    PermissionDefinition("customer_delivery", "Customer Delivery — Source Documents", "WAREHOUSE", "Prepare customer stock deliveries from invoices or Delivery Notes; final stock confirmation also requires Transfer Out editing."),
    PermissionDefinition("invoices", "Invoices", "OPERATIONS", "View Invoices; Edit allows Add Invoice and Bulk Invoice Entry."),
    PermissionDefinition("invoices_gr", "Invoicing — Update GR / POD", "OPERATIONS"),
    PermissionDefinition("invoices_workflow", "Invoicing — Update Workflow References", "OPERATIONS"),
    PermissionDefinition("invoices_payment", "Invoicing — Record Payment", "OPERATIONS"),
    PermissionDefinition("invoices_remarks", "Invoicing — Add Remarks", "OPERATIONS"),
    PermissionDefinition("invoices_cancel_partial", "Invoicing — Partial Cancellation", "OPERATIONS"),
    PermissionDefinition("invoices_cancel_full", "Invoicing — Full Cancellation", "OPERATIONS"),
    PermissionDefinition("invoices_reconcile", "Invoicing — External / Financial Reconciliation", "OPERATIONS"),
    PermissionDefinition("invoices_export", "Invoicing — Export Reports", "OPERATIONS"),
    PermissionDefinition("tasks_team", "Tasks — Team View / Supervision", "COLLABORATION", "View all Tasks; Edit allows team reassignment and closure."),
)

PERMISSION_BY_KEY = {row.key: row for row in PERMISSION_REGISTRY}
PERMISSION_KEYS = frozenset(PERMISSION_BY_KEY)
# Internal policy token for authenticated self-service pages. It is deliberately
# not persisted as a module permission because every active User must be able to
# manage their own mailbox connection.
AUTHENTICATED_SELF_SERVICE = "__authenticated_self_service__"

PERMISSION_GROUPS: tuple[tuple[str, tuple[PermissionDefinition, ...]], ...] = tuple(
    (group, tuple(row for row in PERMISSION_REGISTRY if row.group == group))
    for group in ("ADMIN", "MASTER DATA", "WAREHOUSE", "PROCUREMENT", "FACTORY", "OPERATIONS", "COLLABORATION")
)

# Legacy module names remain compatibility aliases for existing decorators. The
# endpoint policy below is authoritative for page/action granularity.
LEGACY_PERMISSION_ALIASES: dict[str, tuple[str, ...]] = {
    "po_types": ("po_types", "po_types_create", "po_types_edit", "po_types_status"),
    "facility_types": ("facility_types", "facility_types_create", "facility_types_edit", "facility_types_status"),
    "inventory": ("inventory", "direct_stock_entry", "pending_allocation"),
    "procurement": (
        "procurement_my_orders", "procurement_create_po", "procurement_pending_orders",
        "procurement_open_orders", "procurement_shortfall_orders",
        "procurement_upcoming_shipments", "procurement_purchase_orders",
    ),
    "shipments": ("procurement_upcoming_shipments",),
    "transfer_out": ("transfer_out", "transfer_return"),
    "warehouse_map": ("warehouse_3d",),
}


# One endpoint may be reachable from more than one page workspace. Any listed
# permission grants the stated capability; mutation endpoints always require Edit.
_ENDPOINT_POLICIES: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {}


def _policy(endpoint: str, *, view: Iterable[str] = (), get_edit: Iterable[str] = (), edit: Iterable[str] = (), post_edit: Iterable[str] = ()) -> None:
    rules: dict[str, tuple[tuple[str, str], ...]] = {}
    if view:
        rules["GET"] = tuple((key, "view") for key in view)
    if get_edit:
        rules["GET"] = tuple((key, "edit") for key in get_edit)
    if edit:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            rules[method] = tuple((key, "edit") for key in edit)
    if post_edit:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            rules[method] = tuple((key, "edit") for key in post_edit)
    _ENDPOINT_POLICIES[endpoint] = rules


_ENDPOINT_POLICIES["auth.quick_appearance"] = {"POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}
_ENDPOINT_POLICIES["home.dashboard"] = {"GET": ((AUTHENTICATED_SELF_SERVICE, "view"),)}
for ep in ("auth.home_pins", "home.widget_details", "home.widget_excel", "home.save_layout", "home.reset_layout", "home.widget_preview", "home.widget_configure"):
    _ENDPOINT_POLICIES[ep] = {"POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}
# The former Procurement Analytics document is now only a redirect.
# Its authorized export remains protected by its original Procurement policy.
for ep in ("home.analytics", "home.analytics_excel", "procurement.procurement_analytics",
           "home.item_lookup", "home.widget_catalog", "home.widget_data", "home.widget_options"):
    _ENDPOINT_POLICIES[ep] = {"GET": ((AUTHENTICATED_SELF_SERVICE, "view"),)}

# Authenticated self-service account pages. These routes never accept another
# User ID and remain additionally protected by @login_required.
for ep in ("email_connections.settings", "email_connections.connect", "email_connections.oauth_callback"):
    _ENDPOINT_POLICIES[ep] = {"GET": ((AUTHENTICATED_SELF_SERVICE, "view"),)}
_ENDPOINT_POLICIES["email_connections.disconnect"] = {"POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}

# Central Tasks/Notifications self-service. Row-level access is enforced again in
# each route; tasks_team is used only for all/team visibility and supervision.
for ep in ("quick_jump", "tasks.list_tasks", "tasks.new_task", "tasks.user_lookup", "tasks.task_details", "tasks.reply_task", "tasks.update_status", "tasks.reassign",
           "notifications.count_api", "notifications.inbox_api", "notifications.feed_api", "notifications.actions_summary_api", "notifications.action_records_api", "notifications.reminder_preferences_api",
           "notifications.list_notifications", "notifications.recent_api", "notifications.open_notification", "notifications.mark_read", "notifications.mark_all_read"):
    _ENDPOINT_POLICIES[ep] = {"GET": ((AUTHENTICATED_SELF_SERVICE, "view"),), "POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}

# Viewing a creation notice is a Sales View capability, never a business Edit.
for ep in ('notifications.new_purchase_orders', 'notifications.new_purchase_order_summary'):
    _ENDPOINT_POLICIES[ep] = {'GET': (('operations_order_tracking', 'view'),)}
_ENDPOINT_POLICIES['notifications.new_purchase_order_viewed'] = {'POST': (('operations_order_tracking', 'view'),)}

# Admin operational pages. User Management itself is deliberately super-admin only.
# New User Access mutation routes remain super-admin-only at the route layer.
# Register them here as well so the centralized request policy has an explicit
# capability contract before the stricter @admin_required check runs.
for ep in ("admin.create_sales_user", "admin.block_user", "admin.unblock_user", "admin.remove_user_access", "admin.reset_user_password"):
    _policy(ep, edit=("admin_audit",))

_policy("admin.dashboard", view=("admin_audit",))
_policy("admin.export_activity", view=("admin_audit",))
_policy("admin.stock_activity", view=("admin_stock_activity",))
_policy("admin.stock_activity_details", view=("admin_stock_activity",))
_policy("admin.export_stock_activity", view=("admin_stock_activity",))

# Capability declarations do not confer reset authority. Every reset endpoint
# additionally rechecks the active central administrator against Healthcare DB.
for ep in ("inventory_reset.index", "inventory_reset.diagnostic", "inventory_reset.backups",
           "inventory_reset.history", "inventory_reset.result", "inventory_reset.run_detail",
           "inventory_reset.preview_excel", "inventory_reset.run_report"):
    _policy(ep, view=("admin_audit",))
for ep in ("inventory_reset.reauthenticate", "inventory_reset.execute"):
    _policy(ep, edit=("admin_audit",))

# Item-level stock removal retains the existing Admin capability boundary;
# its blueprint and authoritative service additionally require central Admin.
for ep in ("admin_inventory_removal.index", "admin_inventory_removal.items"):
    _policy(ep, view=("admin_audit",))
for ep in ("admin_inventory_removal.preview", "admin_inventory_removal.execute"):
    _policy(ep, edit=("admin_audit",))

# Hospital Master and Hospital Code permissions (also enforced on routes).
for ep in ("hospitals.list_hospitals", "hospitals.hospital_details", "hospitals.export_hospitals"):
    _policy(ep, view=("hospital_list",))
for ep in ("hospitals.create_hospital", "hospitals.update_hospital"):
    _policy(ep, edit=("hospital_list",))
for ep in ("hospital_codes.list_codes", "hospital_codes.code_details", "hospital_codes.lookup_items", "hospital_codes.lookup_hospitals"):
    _policy(ep, view=("hospital_codes",))
for ep in ("hospital_codes.create_code", "hospital_codes.update_code"):
    _policy(ep, edit=("hospital_codes",))
for ep in ("hospital_codes.download_template", "hospital_codes.export_codes"):
    _policy(ep, view=("hospital_codes_export",))
for ep in ("hospital_codes.preview_import", "hospital_codes.commit_import"):
    _policy(ep, edit=("hospital_codes_import",))

# Master data.
for ep in ("items.list_items", "items.item_details", "items.product_image_file", "items.download_template", "items.export_items"):
    _policy(ep, view=("items",))
for ep in ("items.update_item_popup", "items.deactivate", "items.remove_item_record", "items.confirm_upload"):
    _policy(ep, edit=("items",))
for ep in ("items.add_item", "items.edit_item", "items.upload_items"):
    _policy(ep, get_edit=("items",), edit=("items",))
for ep in ("locations.list_locations", "locations.location_details", "locations.download_template", "locations.export_locations"):
    _policy(ep, view=("locations",))
for ep in ("locations.update_location_popup", "locations.remove_location_record", "locations.confirm_upload"):
    _policy(ep, edit=("locations",))
for ep in ("locations.add_location", "locations.upload_locations"):
    _policy(ep, get_edit=("locations",), edit=("locations",))

# Warehouse Master.
for ep in ("warehouses.list_warehouses", "warehouses.warehouse_details"):
    _policy(ep, view=("warehouses",))
for ep in ("warehouses.create_warehouse_route", "warehouses.update_warehouse_route"):
    _policy(ep, edit=("warehouses",))

# Supplier and Item Type masters.
for ep in ("suppliers.list_suppliers", "suppliers.supplier_details"):
    _policy(ep, view=("suppliers",))
for ep in ("suppliers.create_supplier_route", "suppliers.update_supplier_route"):
    _policy(ep, edit=("suppliers",))
for ep in ("item_types.list_item_types", "item_types.item_type_details"):
    _policy(ep, view=("item_types",))
for ep in ("item_types.create_item_type_route", "item_types.update_item_type_route"):
    _policy(ep, edit=("item_types",))
_policy("items.lookup_suppliers", get_edit=("items",))
_policy("items.lookup_item_types", get_edit=("items",))
_policy("items.import_preview", get_edit=("items",))

# Inventory, Direct Entry and Pending Allocation are distinct page permissions.
for ep in (
    "inventory.list_inventory", "inventory.inventory_summary", "inventory.inventory_summary_details", "inventory.export_inventory_summary",
    "inventory.item_analysis", "inventory.item_analysis_details", "inventory.export_item_analysis",
    "inventory.inventory_details", "inventory.download_template", "inventory.export_inventory",
    "inventory.allocated_breakdown", "inventory.on_hold_breakdown",
    "inventory.movement_history", "inventory.movement_history_details", "inventory.export_movement_history",
):
    _policy(ep, view=("inventory",))
for ep in (
    "inventory.update_inventory_popup", "inventory.remove_inventory_stock", "inventory.confirm_upload",
    "inventory.clear_inventory_sfda", "inventory.flag_inventory_stock_issue", "inventory.resolve_inventory_stock_issue",
    "inventory.relocate_inventory_api",
):
    _policy(ep, edit=("inventory",))
_policy("inventory.upload_inventory", get_edit=("inventory",), edit=("inventory",))
_policy("inventory.add_receipt", view=("direct_stock_entry",), edit=("direct_stock_entry",))
_policy("inventory.lookup_items", get_edit=("direct_stock_entry", "inventory"))
_policy("inventory.lookup_item_suppliers", get_edit=("direct_stock_entry", "inventory"))
_policy("inventory.lookup_picker_items", get_edit=("direct_stock_entry", "inventory"))
_policy("raw.requests", view=("raw_material_request",), edit=("raw_material_request",))
_policy("raw.detail", view=("raw_material_request",), edit=("raw_material_request",))
_policy("inventory.assign_flavour", get_edit=("inventory",), edit=("inventory",))
for ep in ("shelf_items","shelf_batches","shelf_positions","shelf_staff","shelf_customers"):
    _policy("damage_samples."+ep, get_edit=("damage_samples",))
for ep in ("damage_samples.index", "damage_samples.detail", "damage_samples.shelf_list", "damage_samples.shelf_record"):
    _policy(ep, view=("damage_samples",))
_policy("damage_samples.approvers", get_edit=("damage_samples",))
for ep in ("damage_samples.proof_stage", "damage_samples.damage_evidence", "damage_samples.preview", "damage_samples.submit", "damage_samples.decide"):
    _policy(ep, edit=("damage_samples",))
_policy("stock_adjustment.pending_review", get_edit=("stock_adjustment",))
for ep in ("stock_adjustment.index", "stock_adjustment.detail", "stock_adjustment.export_excel"):
    _policy(ep, view=("stock_adjustment",))
for ep in ("stock_adjustment.submit", "stock_adjustment.decide"):
    _policy(ep, edit=("stock_adjustment",))
for ep in ("inventory.pending_allocation",):
    _policy(ep, view=("pending_allocation",))
for ep in ("inventory.allocate_direct_batch_route", "inventory.allocate_pending_line", "inventory.allocate_pending_batch"):
    _policy(ep, get_edit=("pending_allocation",), edit=("pending_allocation",))
_policy("inventory.lookup_locations", get_edit=("pending_allocation", "inventory"))

# Warehouse Delivery Requests. Creation is part of the authorized Operations Order
# Tracking workspace; Warehouse viewing has its own normalized page permission.
_policy("delivery_requests.request_page", get_edit=("operations_order_tracking", "operations_delivery_request"))
_policy("celiac_notes.index", view=("celiac_notes",))
_policy("celiac_notes.invoices", get_edit=("celiac_notes",))
_policy("celiac_notes.save", edit=("celiac_notes",))
_policy("celiac_notes.record", edit=("celiac_notes",))
_policy("celiac_notes.correct", edit=("celiac_notes",))
_policy("celiac_notes.request_note", get_edit=("operations_order_tracking","operations_delivery_request"),edit=("operations_order_tracking","operations_delivery_request"))
_policy("celiac_hospitals.index", view=("celiac_hospitals",))
_policy("celiac_hospitals.save", edit=("celiac_hospitals",))
for ep in ("delivery_requests.celiac_request_page", "delivery_requests.lookup_celiac_areas",
           "delivery_requests.lookup_intake_hospitals", "delivery_requests.lookup_intake_orders"):
    _policy(ep, get_edit=("operations_order_tracking", "operations_delivery_request"))
_ENDPOINT_POLICIES["delivery_requests.create_celiac_request"] = {"POST": (("operations_order_tracking", "edit"), ("operations_delivery_request", "edit"))}
for ep in ("delivery_requests.lookup_celiac_pos", "delivery_requests.lookup_celiac_po_lines"):
    _policy(ep, get_edit=("warehouse_delivery_requests",))
_policy("delivery_requests.select_celiac_po", get_edit=("warehouse_delivery_requests",), edit=("warehouse_delivery_requests",))
_policy("delivery_requests.lookup_operations_pos", get_edit=("operations_order_tracking", "operations_delivery_request"))
_policy("delivery_requests.lookup_operations_po_lines", get_edit=("operations_order_tracking", "operations_delivery_request"))
_ENDPOINT_POLICIES["delivery_requests.create_request"] = {"POST": (("operations_order_tracking", "edit"), ("operations_delivery_request", "edit"))}
_ENDPOINT_POLICIES["delivery_requests.warehouse_opened"] = {"POST": (("warehouse_delivery_requests", "view"),)}
for ep in ("delivery_requests.list_requests", "delivery_requests.request_details"):
    _policy(ep, view=("warehouse_delivery_requests",))
for ep in ("delivery_requests.operations_requests", "delivery_requests.operations_request_details", "delivery_requests.operations_request_po_summary_pdf"):
    _policy(ep, view=("operations_delivery_request",))
for ep in ("delivery_requests.prepare_offer", "delivery_requests.edit_stock_response", "delivery_requests.validate_stock_response_context", "delivery_requests.lookup_offer_suppliers", "delivery_requests.lookup_offer_items", "delivery_requests.lookup_offer_stock"):
    _policy(ep, get_edit=("warehouse_delivery_requests",))
_policy("delivery_requests.send_offer", edit=("warehouse_delivery_requests",))
_policy("delivery_requests.respond_offer", edit=("operations_delivery_request",))
_policy("delivery_requests.cancel_requester_delivery_request", edit=("operations_delivery_request",))

# Original-request approval is independent of the later Warehouse stock reply.
for ep in ("delivery_requests.approval_list", "delivery_requests.approval_details"):
    _policy(ep, view=("delivery_request_approval",))
_policy("delivery_requests.approval_action", edit=("delivery_request_approval_approve", "delivery_request_approval_reject", "delivery_request_approval_return"))
_policy("delivery_requests.approval_edit", get_edit=("delivery_request_approval_edit",), edit=("delivery_request_approval_edit",))
_policy("delivery_requests.approval_editor_candidates", get_edit=("delivery_request_approval_edit", "operations_delivery_request", "operations_order_tracking"))
_policy("delivery_requests.requester_edit", get_edit=("operations_delivery_request", "operations_order_tracking"), edit=("operations_delivery_request", "operations_order_tracking"))
_policy("delivery_requests.requester_resubmit", edit=("operations_delivery_request", "operations_order_tracking"))

# Warehouse Holding is isolated from receiving and physical placement permissions.
for ep in ("warehouse_stock_holdings.list_holdings", "warehouse_stock_holdings.details", "warehouse_stock_holdings.history", "warehouse_stock_holdings.export_holdings"):
    _policy(ep, view=("warehouse_stock_holdings",))
for ep in ("warehouse_stock_holdings.new_holding", "warehouse_stock_holdings.lookup",
           "warehouse_stock_holdings.booking_choices", "warehouse_stock_holdings.booking_stock"):
    _policy(ep, get_edit=("warehouse_holding_create",), edit=("warehouse_holding_create",))
_policy("warehouse_stock_holdings.release", edit=("warehouse_holding_release",))
_policy("warehouse_stock_holdings.cancel", edit=("warehouse_holding_cancel",))
_policy("warehouse_stock_holdings.transfer", edit=("warehouse_holding_transfer",))

for ep in ("index", "preview", "export"):
    _policy("inventory_entry_list." + ep, view=("inventory_entry_list",))

# Warehouse receipt/reporting.
for ep in ("warehouse_receipts.receiving_history", "warehouse_receipts.list_receipts", "warehouse_receipts.receipt_details", "warehouse_receipts.export_receipts", "warehouse_receipts.intercompany_details"):
    _policy(ep, view=("warehouse_receipt",))
for ep in ("warehouse_receipts.lookup_locations", "warehouse_receipts.confirm_arrival", "warehouse_receipts.receipt_evidence", "warehouse_receipts.confirm_receipt", "warehouse_receipts.confirm_allocation", "warehouse_receipts.add_warehouse_shipment_batches", "warehouse_receipts.correct_warehouse_shipment_batch", "warehouse_receipts.intercompany_arrival", "warehouse_receipts.intercompany_receive", "warehouse_receipts.intercompany_add_batches", "warehouse_receipts.intercompany_correct_batch"):
    _policy(ep, get_edit=("warehouse_receipt",), edit=("warehouse_receipt",))
for ep in ("damage_reports.list_reports", "damage_reports.view_report", "damage_reports.report_details", "damage_reports.export_reports"):
    _policy(ep, view=("damage_reports",))
for ep in ("shortage_reports.list_reports", "shortage_reports.view_report", "shortage_reports.export_reports"):
    _policy(ep, view=("shortage_reports",))

# Transfer Out / Return.
_policy("transfer_out.review_verification", edit=("transfer_out",))
_policy("transfer_out.verification_pdf", view=("transfer_out",))
_policy("transfer_out.history_verification_pdf", view=("transfer_out",))
_ENDPOINT_POLICIES["transfer_out.saved_verification"] = {"POST": (("transfer_out", "view"),)}
for ep in ("transfer_out.list_transfers", "transfer_out.download_transfer_pdf", "transfer_out.export_transfers"):
    _policy(ep, view=("transfer_out", "transfer_return"))
for ep in (
    "transfer_out.new_transfer", "transfer_out.lookup_replacement_original_lines", "transfer_out.lookup_suppliers",
    "transfer_out.lookup_items", "transfer_out.lookup_batches", "transfer_out.lookup_locations",
    "transfer_out.lookup_batch_locations", "transfer_out.lookup_replacement_pair_stock", "transfer_out.lookup_stock",
):
    _policy(ep, get_edit=("transfer_out",), edit=("transfer_out",))
_policy("transfer_out.lookup_return_locations", get_edit=("transfer_return",))
_policy("transfer_out.authorize_transfer_return", edit=("transfer_return",))
_policy("transfer_out.return_transfer", get_edit=("transfer_return",), edit=("transfer_return",))

# 3D Warehouse.
for ep in ("warehouse_map.warehouse_map", "warehouse_map.location_report", "warehouse_map.layout_api", "warehouse_map.stock_search_api", "warehouse_map.location_stock_api", "warehouse_map.area_details_api", "warehouse_map.area_summary_api", "warehouse_map.area_report"):
    _policy(ep, view=("warehouse_3d",))
for ep in ("warehouse_map.layout_designer", "warehouse_map.designer_state_api", "warehouse_map.map_setup"):
    _policy(ep, get_edit=("warehouse_3d",))
for ep in ("warehouse_map.designer_save_draft_api", "warehouse_map.designer_publish_api", "warehouse_map.designer_discard_api", "warehouse_map.designer_rollback_api", "warehouse_map.designer_aisle_gaps_api"):
    _policy(ep, edit=("warehouse_3d",))
_policy("warehouse_map.relocate_stock_api", edit=("inventory",))
_policy("warehouse_map.relocation_destinations_api", get_edit=("inventory",))

# Procurement page workspaces.
_policy("procurement.procurement_home", view=("procurement_create_po", "procurement_pending_orders", "procurement_open_orders", "procurement_shortfall_orders", "procurement_purchase_orders", "procurement_my_orders"))
for ep in ("procurement.lookup_suppliers", "procurement.lookup_supplier_items", "procurement.lookup_items", "procurement.new_order_request"):
    _policy(ep, view=("procurement_create_po",))
_policy("procurement.prepare_order_preview", edit=("procurement_create_po",))

for ep in ("procurement.pending_orders",):
    _policy(ep, view=("procurement_pending_orders",))
for ep in ("procurement.retry_po_email",):
    _policy(ep, edit=("procurement_pending_orders",))
_policy("procurement.save_supplier_response", edit=("procurement_pending_orders", "procurement_purchase_orders"))
for ep in ("procurement.supplier_confirmation_diagnostic", "procurement.supplier_confirmation_diagnostic_excel"):
    _policy(ep, view=("procurement_pending_orders", "procurement_purchase_orders"))

for ep in ("procurement.open_orders", "procurement.dispatch_details"):
    _policy(ep, view=("procurement_open_orders",))
for ep in ("procurement.review_cancellation_page", "procurement.direct_cancellation_page"):
    _policy(ep, get_edit=("procurement_open_orders",))
for ep in ("procurement.multi_po_dispatch_page", "procurement.multi_po_dispatch_suppliers", "procurement.multi_po_dispatch_orders", "procurement.multi_po_dispatch_lines"):
    _policy(ep, view=("procurement_ready_to_ship",))
_policy("procurement.confirm_multi_po_dispatch", edit=("procurement_ready_multi_dispatch",))
for ep in ("procurement.add_dispatch", "procurement.delete_dispatch_from_open_orders", "procurement.edit_dispatch", "procurement.review_cancellation", "procurement.direct_cancellation"):
    _policy(ep, edit=("procurement_open_orders",))

# Ready to Ship has explicit permissions. Its services additionally enforce
# canonical PO/Supplier scope and existing Factory/international Dispatch rights.
for ep in ("ready_to_ship.list_ready", "ready_to_ship.ready_details", "ready_to_ship.ready_entry", "ready_to_ship.dispatch_page"):
    _policy(ep, view=("procurement_ready_to_ship",))
_policy("ready_to_ship.stage_page", get_edit=("procurement_ready_stage",))
for ep in ("ready_to_ship.review_stage", "ready_to_ship.confirm_stage"):
    _policy(ep, edit=("procurement_ready_stage",))
for ep in ("ready_to_ship.review_release", "ready_to_ship.confirm_release", "ready_to_ship.review_delete_entry", "ready_to_ship.confirm_delete_entry"):
    _policy(ep, edit=("procurement_ready_release",))
for ep in ("ready_to_ship.review_dispatch", "ready_to_ship.confirm_dispatch"):
    _policy(ep, edit=("procurement_ready_dispatch", "procurement_ready_multi_dispatch"))
_policy("ready_to_ship.dispatch_history", view=("procurement_ready_history",))
_policy("shipments.delete_dispatch_route", edit=("procurement_open_orders",))
_policy("factory_dispatch.dispatch_details", view=("factory_confirmed_orders",))
_policy("factory_dispatch.delete_dispatch_route", edit=("factory_confirmed_orders",))

_policy("procurement.shortfall_orders", view=("procurement_shortfall_orders",))
_policy("procurement.reorder_shortfalls", edit=("procurement_shortfall_orders",))
_policy("procurement.purchase_orders", view=("procurement_purchase_orders",))
_policy("procurement.export_purchase_orders", view=("procurement_purchase_orders",))
_policy("procurement.update_po", edit=("procurement_purchase_orders",))
_policy("procurement.revise_po_line", edit=("procurement_purchase_orders",))
_policy("procurement.mark_po_line_ready", edit=("procurement_purchase_orders",))

for ep in ("procurement.my_orders", "procurement.my_order_details", "procurement.my_order_preview", "procurement.order_status"):
    _policy(ep, view=("procurement_my_orders",))
_policy("procurement.factory_decision", edit=("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders"))
_ENDPOINT_POLICIES["procurement.factory_language"] = {"POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}
_policy("procurement.factory_export", view=("procurement_my_orders",))
_policy("procurement.request_cancellation_page", get_edit=("procurement_my_orders",))
_policy("procurement.request_cancellation", edit=("procurement_my_orders",))
for ep in ("procurement_returned.editor", "procurement_returned.state", "procurement_returned.items"):
    _policy(ep, get_edit=("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders"))
_policy("procurement_returned.save", edit=("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders"))
for ep in ("factory_proposals.order_proposals", "factory_proposals.proposal_details"):
    _policy(ep, view=("procurement_my_orders", "procurement_create_po", "procurement_pending_orders", "procurement_open_orders",
                     "procurement_shortfall_orders", "procurement_purchase_orders", "factory_order_requests", "factory_confirmed_orders"))
_policy("factory_proposals.requester_decision", edit=("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders"))

_policy("procurement.confirm_supplier_quantities_action", edit=("procurement_pending_orders", "procurement_open_orders", "procurement_purchase_orders"))
_policy("procurement.supplier_confirmation_history", view=("procurement_pending_orders", "procurement_open_orders", "procurement_purchase_orders"))

# Shared PO documents/details are reachable from multiple PO workspaces.
_shared_po_view = ("procurement_pending_orders", "procurement_open_orders", "procurement_purchase_orders")
for ep in ("procurement.download_po_pdf", "procurement.po_details"):
    _policy(ep, view=_shared_po_view)
for ep in ("procurement.po_email", "procurement.email_preview"):
    _policy(ep, view=("procurement_pending_orders", "procurement_purchase_orders"))
_policy("procurement.send_po", edit=("procurement_pending_orders", "procurement_purchase_orders"))
_policy("procurement.update_po_shipment_status", edit=("procurement_upcoming_shipments",))

# Shipments is shipment-scoped and independent from other Procurement pages.
for ep in ("shipments.upcoming_shipments", "shipments.shipment_details", "shipments.export_shipments", "shipments.shipment_comments_list"):
    _policy(ep, view=("procurement_upcoming_shipments",))
for ep in ("shipments.update_shipment_route", "shipments.update_shipment_eta_route", "shipments.progress_shipment_status_route", "shipments.shipment_comments_add", "shipments.shipment_comments_edit", "shipments.shipment_comments_remove", "shipments.correct_batch_details"):
    _policy(ep, edit=("procurement_upcoming_shipments",))

# Operations Sales Orders. Export is a View capability; creation/update require Edit.
for ep in ("operations.order_tracking", "operations.full_view", "operations.tracking_summary", "operations.filter_options_route", "operations.line_details", "operations.export_excel"):
    _policy(ep, view=("operations_order_tracking",))
for ep in ("operations.create_line", "operations.update_line", "operations.remove_line", "operations.transfer_sales_assignment", "operations.transfer_sales_targets", "operations.validate_upload", "operations.import_upload", "operations.order_tracking_add_entry", "operations.order_tracking_check_po", "operations.create_order_tracking_entry"):
    _policy(ep, get_edit=("operations_order_tracking",), edit=("operations_order_tracking",))
for ep in ("operations.download_template", "operations.lookup_items"):
    _policy(ep, get_edit=("operations_order_tracking",))


# Operations Booked Qty. Viewing/search/export are View capabilities;
# booking/cancellation/delivery/import and stock-selection proxies require Edit.
for ep in ("request_report.index", "request_report.details", "request_report.export"):
    _policy(ep, view=("operations_request_report",))

for ep in (
    "operations.booked_qty", "operations.delivery_schedule_preview", "operations.booking_details", "operations.export_bookings",
):
    _policy(ep, view=("operations_booked_qty",))
for ep in (
    "operations.lookup_bookable_pos", "operations.lookup_bookable_lines", "operations.bookable_po_lines", "operations.booking_add_page", "operations.booking_draft_allocate", "operations.allocate_booking_page", "operations.booking_draft_replacement_items", "operations.booking_draft_stock_sources", "operations.create_bookings_bulk_route", "operations.create_booking_route", "operations.update_booking_route", "operations.allocate_booking_route", "operations.cancel_booking_route",
    "operations.booking_upload_validate", "operations.booking_upload_import",
    "operations.booking_delivery", "operations.confirm_booking_delivery",
    "operations.booking_stock_suppliers", "operations.booking_stock_items", "operations.booking_stock_batches",
    "operations.booking_stock_locations", "operations.booking_stock_batch_locations",
):
    _policy(ep, get_edit=("operations_booked_qty",), edit=("operations_booked_qty",))
_policy("operations.booking_download_template", get_edit=("operations_booked_qty",))
# This shared route has two actual owners. Source-specific edit, allocation,
# request ownership and line scope are revalidated by booking_amendments.
_policy("operations.booking_quantity", get_edit=("asn_create", "operations_booked_qty"),
        post_edit=("asn_create", "operations_booked_qty"))
_policy("operations.booking_quantity_decision", post_edit=("operations_delivery_request",))

# Healthcare-only Auto Allocation reuses existing Booking permissions, not a new grant.
for ep in ("auto_allocation.hub", "auto_allocation.drafts", "auto_allocation.draft_view", "auto_allocation.draft_list", "auto_allocation.draft_details", "auto_allocation.export_committed", "auto_allocation.guarantee_committed"):
    _policy(ep, view=("operations_booked_qty",))
for ep in ("auto_allocation.create", "auto_allocation.review", "auto_allocation.draft_continue", "auto_allocation.lines", "auto_allocation.proposal", "auto_allocation.save_draft", "auto_allocation.confirm", "auto_allocation.delete_draft", "auto_allocation.export_proposal", "auto_allocation.guarantee_proposal"):
    _policy(ep, get_edit=("operations_booked_qty",), edit=("operations_booked_qty",))

# Invoices. List/details/export require View; creation, lookups and bulk workflows require Edit.
for ep in ("invoices.list_invoices", "invoices.full_view", "invoices.invoice_full_detail", "invoices.invoice_details", "invoices.invoice_quick_view", "invoices.export_invoices"):
    _policy(ep, view=("invoices",))
for ep in (
    "invoices.add_invoice", "invoices.bulk_entry", "invoices.check_number", "invoices.lookup_orders",
    "invoices.lookup_order_lines", "invoices.lookup_items", "invoices.bulk_template", "invoices.excel_template",
    "invoices.amend_invoice", "invoices.amend_options",
):
    _policy(ep, get_edit=("invoices",))
for ep in ("invoices.create_invoice", "invoices.resolve_bulk", "invoices.save_bulk", "invoices.update_invoice_header", "invoices.excel_preview", "invoices.excel_save", "invoices.preview_invoice", "invoices.preview_amendment", "invoices.confirm_amendment"):
    _policy(ep, edit=("invoices",))
_policy("invoices.invoice_pdf", view=("invoices", "invoices_export"))

# Healthcare customer delivery documents and the shared stock preparation route.
for ep in ("delivery_notes.list_notes", "delivery_notes.api_list", "delivery_notes.api_detail", "delivery_notes.card_preferences"):
    _policy(ep, view=("delivery_notes",), edit=("delivery_notes",))
for ep in ("delivery_notes.add_note", "delivery_notes.amend_note"):
    _policy(ep, get_edit=("delivery_notes",))
for ep in ("delivery_notes.preview_note", "delivery_notes.confirm_note", "delivery_notes.preview_amendment", "delivery_notes.confirm_amendment", "delivery_notes.cancel_note"):
    _policy(ep, edit=("delivery_notes",))
for ep in ("delivery_notes.lookup_orders", "delivery_notes.lookup_items", "delivery_notes.lookup_customers", "delivery_notes.lookup_order_lines"):
    _policy(ep, view=("delivery_notes",))
_ENDPOINT_POLICIES["delivery_notes.card_preferences"] = {"GET": (("delivery_notes", "view"),), "POST": (("delivery_notes", "view"),)}
_policy("delivery_notes.reconcile_note", get_edit=("delivery_notes_reconcile",))
for ep in ("delivery_notes.physical_sources", "delivery_notes.lookup_invoices", "delivery_notes.lookup_invoice_lines"):
    _policy(ep, get_edit=("delivery_notes_reconcile",))
for ep in ("delivery_notes.preview_connection", "delivery_notes.confirm_connection", "delivery_notes.preview_conversion", "delivery_notes.confirm_conversion"):
    _policy(ep, edit=("delivery_notes_reconcile",))
for ep in ("delivery_notes.download_pdf", "delivery_notes.export_notes"):
    _policy(ep, view=("delivery_notes", "delivery_notes_export"))
for ep in ("customer_delivery.prepare", "customer_delivery.sources", "customer_delivery.stock", "customer_delivery.details"):
    _policy(ep, view=("customer_delivery",))
for ep in ("customer_delivery.source_data", "customer_delivery.document_data", "customer_delivery.summary_pdf"):
    _ENDPOINT_POLICIES[ep] = {"POST": (("customer_delivery", "view"),)}
_policy("customer_delivery.confirm", edit=("customer_delivery", "transfer_out"))
_policy("customer_delivery.coverage_adjustment", edit=("delivery_notes_reconcile",))

def endpoint_policy(endpoint: str | None, method: str) -> tuple[tuple[str, str], ...] | None:
    if not endpoint:
        return None
    rules = _ENDPOINT_POLICIES.get(endpoint)
    if rules is None:
        return None
    method = method.upper()
    if method in rules:
        return rules[method]
    if method == "HEAD" and "GET" in rules:
        return rules["GET"]
    # Explicitly registered endpoint but unsupported method: let Flask return 405.
    return tuple()


def default_landing_candidates() -> tuple[tuple[str, str], ...]:
    return (
        ("admin_audit", "admin.dashboard"),
        ("admin_stock_activity", "admin.stock_activity"),
        ("items", "items.list_items"),
        ("suppliers", "suppliers.list_suppliers"),
        ("item_types", "item_types.list_item_types"),
        ("po_types", "po_types.list_types"),
        ("facility_types", "facility_types.list_types"),
        ("celiac_hospitals", "celiac_hospitals.index"),
        ("hospital_list", "hospitals.list_hospitals"),
        ("hospital_codes", "hospital_codes.list_codes"),
        ("warehouses", "warehouses.list_warehouses"),
        ("locations", "locations.list_locations"),
        ("inventory", "inventory.list_inventory"),
        ("inventory_entry_list", "inventory_entry_list.index"),
        ("direct_stock_entry", "inventory.add_receipt"),
        ("raw_material_request", "raw.requests"),
        ("stock_adjustment", "stock_adjustment.index"),
        ("damage_samples", "damage_samples.index"),
        ("pending_allocation", "inventory.pending_allocation"),
        ("warehouse_receipt", "warehouse_receipts.list_receipts"),
        ("warehouse_stock_holdings", "warehouse_stock_holdings.list_holdings"),
        ("warehouse_delivery_requests", "delivery_requests.list_requests"),
        ("damage_reports", "damage_reports.list_reports"),
        ("shortage_reports", "shortage_reports.list_reports"),
        ("transfer_out", "transfer_out.list_transfers"),
        ("transfer_return", "transfer_out.list_transfers"),
        ("warehouse_3d", "warehouse_map.warehouse_map"),
        ("procurement_my_orders", "procurement.my_orders"),
        ("procurement_create_po", "procurement.new_order_request"),
        ("procurement_pending_orders", "procurement.pending_orders"),
        ("procurement_open_orders", "procurement.open_orders"),
        ("procurement_shortfall_orders", "procurement.shortfall_orders"),
        ("procurement_upcoming_shipments", "shipments.upcoming_shipments"),
        ("procurement_purchase_orders", "procurement.purchase_orders"),
        ("factory_order_requests", "factory.order_requests"),
        ("factory_confirmed_orders", "factory.confirmed_orders"),
        ("operations_asn", "asn_booking.index"),
        ("operations_asn_requests", "delivery_requests.asn_coordinator"),
        ("inventory_expired_stock", "expired_stock.index"),
        ("inventory_hospital_return", "hospital_return.index"),
        ("inventory_expired_return", "expired_return.index"),
        ("inventory_booked_hold_report", "item_commitments.index"),
        ("operations_stock_holdings", "operations_stock_holdings.list_holdings"),
        ("operations_order_tracking", "operations.order_tracking"),
        ("operations_booked_qty", "operations.booked_qty"),
        ("operations_delivery_request", "delivery_requests.operations_requests"),
        ("operations_request_report", "request_report.index"),
        ("invoices", "invoices.list_invoices"),
        ("tasks_team", "tasks.list_tasks"),
    )

# User-managed PO Type actions; no blanket grant to ordinary users.
for ep in ("po_types.list_types", "po_types.details"):
    _policy(ep, view=("po_types", "po_types_create", "po_types_edit", "po_types_status"))
_policy("po_types.create_type", edit=("po_types_create",))
_policy("po_types.update_type", edit=("po_types_edit", "po_types_status"))

for ep in ("facility_types.list_types", "facility_types.details"):
    _policy(ep, view=("facility_types", "facility_types_create", "facility_types_edit", "facility_types_status"))
_policy("facility_types.create_type", edit=("facility_types_create",))
_policy("facility_types.update_type", edit=("facility_types_edit", "facility_types_status"))
_policy("sales_fulfillment.line_history", view=("operations_order_tracking",))
_policy("sales_fulfillment.line_page", view=("operations_order_tracking",))
_policy("sales_fulfillment.post_doe", edit=("sales_doe_post",))
_policy("sales_fulfillment.reverse_doe", edit=("sales_doe_reverse",))
_policy("sales_fulfillment.add_penalty", edit=("sales_penalty_manage",))
_policy("sales_fulfillment.correct_penalty", edit=("sales_penalty_manage",))

# Display customization has an explicit capability and an additional Admin guard.
_policy("table_layouts.manager", get_edit=("admin_table_layouts",))
_policy("table_layouts.update", edit=("admin_table_layouts",))
_ENDPOINT_POLICIES["table_layouts.configuration"]={"GET":((AUTHENTICATED_SELF_SERVICE,"view"),)}
for _ep in ("personal_manager", "personal_catalog_api", "personal_configuration", "personal_designer", "personal_preview"):
    _ENDPOINT_POLICIES["table_layouts." + _ep] = {"GET": ((AUTHENTICATED_SELF_SERVICE, "view"),)}
for _ep in ("personal_update", "personal_reset"):
    _ENDPOINT_POLICIES["table_layouts." + _ep] = {"POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}
for _ep in ("session_context", "lookup"):
    _ENDPOINT_POLICIES["browser_cache." + _ep] = {"GET": ((AUTHENTICATED_SELF_SERVICE, "view"),)}
_policy("invoices.excel_errors",edit=("invoices",))
_policy("operations.upload_errors",edit=("operations_order_tracking",))

# Historical opening import has the existing Sales Orders Edit entitlement.
# Admin reconciliation/correction and Sales scope are additionally enforced inside the blueprint/services.
for _endpoint in ('workspace','batches','batch_preview','row_invoices','errors_csv','openings_search','opening_invoices','current_upload','job_status',
                  'comparison_access','comparison_history','comparison_excel'):
    _policy('historical_openings.' + _endpoint, get_edit=('operations_order_tracking',))
for _endpoint in ('preview','confirm','refresh','batch_policy','row_policy','correction','reconcile_invoice','validate_next','dismiss_upload','recover_upload'):
    _policy('historical_openings.' + _endpoint, edit=('operations_order_tracking',))


# Controlled workflow endpoints. Record ownership and write capability are
# checked again by the route/service; a Sales request never grants Staff Edit.
for _ep in ("order_tracking_add_entry", "order_tracking_check_po", "lookup_items"):
    _policy("operations." + _ep, view=("operations_order_tracking",))
_policy("operations.create_order_tracking_entry", view=("operations_order_tracking",))
_ENDPOINT_POLICIES["operations.create_order_tracking_entry"]["POST"] = (("operations_order_tracking", "view"),)
for _ep in ("sales_approvals", "approval_details"):
    _policy("operations." + _ep, view=("operations_order_tracking",))
_policy("operations.sales_assignment_options", get_edit=("operations_order_tracking",))
_policy("operations.review_sales_approval", edit=("operations_order_tracking",))
_policy("delivery_requests.request_changes", edit=("operations_delivery_request",))
for _ep in ("home.display_preferences", "home.attention_queue"):
    _ENDPOINT_POLICIES[_ep] = {"GET": ((AUTHENTICATED_SELF_SERVICE, "view"),), "POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}

# Sierra Factory and same-PO amendments retain separate backend capabilities.
for ep in ("factory.order_requests",):
    _policy(ep, view=("factory_order_requests",))
for ep in ("factory.order_details", "factory.export_orders", "factory.response_history", "factory.decision_history"):
    _policy(ep, view=("factory_order_requests", "factory_confirmed_orders"))
for ep in ("factory.confirmed_orders", "factory.confirmed_order_details", "factory_dispatch.dispatch_history"):
    _policy(ep, view=("factory_confirmed_orders",))
for ep in ("factory.save_draft", "factory.submit_response"):
    _policy(ep, edit=("factory_order_requests",))
_policy("factory.decide_order", edit=("factory_order_requests",))
for ep in ("factory.revise_confirmation", "factory.save_confirmed_draft", "factory_dispatch.dispatch_order"):
    _policy(ep, edit=("factory_confirmed_orders",))
_policy("factory_dispatch.dispatch_form", get_edit=("factory_confirmed_orders",))
_amend_keys = ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders")
_policy("factory_documents.resend", edit=_amend_keys)
_policy("factory_documents.factory_reference_document", view=("factory_order_requests", "factory_confirmed_orders"))
for ep in ("factory_documents.current_document", "factory_documents.document_history"):
    _policy(ep, view=("factory_order_requests", "factory_confirmed_orders", *_amend_keys, "procurement_my_orders", "procurement_shortfall_orders"))
for ep in ("procurement_amendments.amend_po", "procurement_amendments.lookup_items"):
    _policy(ep, get_edit=_amend_keys)
for ep in ("procurement_amendments.review", "procurement_amendments.confirm", "procurement_amendments.save", "procurement.place_order"):
    _policy(ep, edit=_amend_keys)
_email_keys = ("procurement_pending_orders", "procurement_purchase_orders")
for ep in ("procurement_email.external_detail", "procurement_email.external_pdf", "procurement_email.external_eml"):
    _policy(ep, view=_email_keys)
for ep in ("procurement_email.create_external", "procurement_email.mark_external_sent"):
    _policy(ep, edit=_email_keys)
for ep in ("local_factory_receiving.local_orders", "local_factory_receiving.local_order_details", "local_factory_receiving.receipt_submission"):
    _policy(ep, view=("warehouse_receipt",))
_policy("local_factory_receiving.receive_local_order", edit=("warehouse_receipt",))
for ep in ("factory_access.details", "factory_access.lookup_users"):
    _policy(ep, view=("suppliers",))
_policy("factory_access.update_access", edit=("suppliers",))

_policy("procurement_email.external_handoff", edit=_email_keys)

_policy("local_factory_receiving.warehouse_lookup", get_edit=("warehouse_receipt",))
_policy("local_factory_receiving.dispatch_lookup", get_edit=("warehouse_receipt",))

for _ep in ('list_levels','template'):
    _policy('minimum_stock.' + _ep, view=('minimum_stock',))
for _ep in ('preview','changes'):
    _policy('minimum_stock.' + _ep, get_edit=('minimum_stock',))
for _ep in ('edit','upload'):
    _policy('minimum_stock.' + _ep, get_edit=('minimum_stock',), edit=('minimum_stock',))
_policy('minimum_stock.apply', edit=('minimum_stock',))

for _ep in ('editor','items'):
    _policy('procurement_update.'+_ep, get_edit=('procurement_my_orders',))
_policy('procurement_update.save', edit=('procurement_my_orders',))

# Self-owned Item Analysis display state; operational writes retain their existing policies.
_ENDPOINT_POLICIES["inventory.save_item_analysis_preferences"] = {"POST": (("inventory", "view"),)}

# Healthcare-only, fixed Celiac denomination master.
_policy("celiac_denominations.index", view=("celiac_denominations",), edit=("celiac_denominations",))
_policy("celiac_denominations.box", view=("celiac_denominations",), edit=("celiac_denominations",))

# Quantity-first Operations Holdings: independent action grants, no Warehouse aliases.
for ep in ("list_holdings", "detail_page", "details", "history", "return_locations", "export_holdings"):
    _policy("operations_stock_holdings." + ep, view=("operations_stock_holdings",))
for ep in ("create_page", "items", "sources", "proposal", "check", "create"):
    _policy("operations_stock_holdings." + ep, get_edit=("operations_holding_create",), edit=("operations_holding_create",))
for action in ("release", "cancel", "transfer"):
    _policy("operations_stock_holdings." + action, edit=("operations_holding_" + action,))

# Healthcare 0216 workflows: read access never grants physical actions.
for ep in ('index','details','export'):_policy('expired_stock.'+ep,view=('inventory_expired_stock',))
for ep in ('index','preview','export'):_policy('item_commitments.'+ep,view=('inventory_booked_hold_report',))
_policy('operations_stock_holdings.reconcile_preview',get_edit=('operations_holding_reconcile',),view=('operations_stock_holdings',))
_policy('operations_stock_holdings.reconcile_apply',edit=('operations_holding_reconcile',),view=('operations_stock_holdings',))
_policy("expired_stock.download_template", view=("inventory_expired_stock",))
for ep in ("upload_inventory", "upload_preview", "upload_preview_locations", "confirm_upload", "add", "positions", "review", "classify_selected"):
    _policy("expired_stock."+ep, get_edit=("inventory",), edit=("inventory",))
_policy('expired_stock.clear',edit=('inventory_expired_clearance',))
for ep in ('index','detail','preview','export','save_preferences'):_policy('asn_booking.'+ep,view=('operations_asn',))
for key,eps in {'asn_create':('new','lookup','create'),'asn_upload':('template','upload','upload_preview','upload_preview_page','upload_apply'),'asn_allocate':('sources','allocate','clear_list','clear_all','clear_review','clear_confirm','clear_cards'),'asn_date':('date',)}.items():
    for ep in eps:_policy('asn_booking.'+ep,get_edit=(key,),edit=(key,))
_policy('asn_booking.correct_number',post_edit=('asn_create',))
_policy('asn_booking.removal_review',get_edit=('asn_cancel',))
_policy('asn_booking.remove_booking',post_edit=('asn_cancel',))
_policy('asn_booking.update',view=('operations_asn',))
_policy('asn_booking.edit_sources',get_edit=('asn_allocate',),edit=('asn_allocate',))
_policy('asn_booking.status',view=('operations_asn',))  # Exact status-specific grants enforced by service.

# Expired returns do not grant stock clearance or Sales editing permissions.
for ep in ('index', 'detail'):
    _policy('expired_return.' + ep, view=('inventory_expired_return',))
for ep in ('new', 'lookup', 'preview'):
    _policy('expired_return.' + ep, view=('inventory_expired_return',), get_edit=('inventory_expired_return_create',), edit=('inventory_expired_return_create',))
for ep in ('index','detail'):
    _policy('hospital_return.'+ep,view=('inventory_hospital_return',))
for ep in ('new','lookup','preview'):
    _policy('hospital_return.'+ep,view=('inventory_hospital_return',),get_edit=('inventory_hospital_return_create',),edit=('inventory_hospital_return_create',))
_policy('hospital_return.confirm',view=('inventory_hospital_return',),edit=('inventory_hospital_return_create','inventory_hospital_return_confirm'))
_policy('expired_return.confirm', view=('inventory_expired_return',), edit=('inventory_expired_return_create', 'inventory_expired_return_confirm'))

# Upload is a step inside the existing Operations Booking permission boundary.
_policy('auto_allocation.upload_page', get_edit=('operations_booked_qty',), edit=('operations_booked_qty',))

# Own UI-only list preferences; does not grant access to list records.
_ENDPOINT_POLICIES["list_pagination.save_preference"] = {"POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}
_ENDPOINT_POLICIES["page_info.save_preference"] = {"POST": ((AUTHENTICATED_SELF_SERVICE, "edit"),)}

# Healthcare Operations invoice-specific capabilities; each service also checks scope.
for _ep in ('api_list','api_detail','api_summary','api_filter_options','api_history','api_connections','bags_tender','direct_purchase','formula_tender','celiac_tender','low_protein_tender','gluten_free_tender','marketplace','hospital_po','direct_customers','cancelled'):
    _policy('invoices.'+_ep,view=('invoices',))
_ENDPOINT_POLICIES['invoices.api_preferences']={'GET':(('invoices','view'),),'POST':(('invoices','view'),)}
for _ep,_key in (('api_gr','invoices_gr'),('api_workflow','invoices_workflow'),('api_remarks','invoices_remarks'),('api_review','invoices_workflow')):
    _policy('invoices.'+_ep,edit=(_key,))
_policy('invoices.api_cancellations',edit=('invoices_cancel_partial','invoices_cancel_full'))
_policy('invoices.api_delete',edit=('invoices_cancel_full',))
_policy('invoices.export_invoices',view=('invoices_export',))
# POST only cancels an authenticated user's own in-progress download.
_ENDPOINT_POLICIES['invoices.export_invoices']['POST'] = (('invoices_export', 'view'),)
_ENDPOINT_POLICIES['operations.export_excel']['POST'] = (('operations_order_tracking', 'view'),)
_policy('delivery_requests.reopen_request',edit=('operations_delivery_request','operations_order_tracking'))
_ENDPOINT_POLICIES['delivery_requests.attention_required']={'GET':((AUTHENTICATED_SELF_SERVICE,'view'),)}
_ENDPOINT_POLICIES['auth.update_delivery_request_alert']={'POST':((AUTHENTICATED_SELF_SERVICE,'edit'),)}

_policy('invoices.api_workflow',edit=('invoices_workflow','invoices_payment','invoices_gr'))

# The common reconciliation controller is shared by three separately authorized
# modules. Each service resolves its real scope and checks that module's edit
# permission; a Delivery Notes user need not receive Warehouse editing rights.
for _ep in ('connection_context','connection_invoice_candidates','connection_invoice_lines'):
    _ENDPOINT_POLICIES['customer_delivery.'+_ep]={'GET':((AUTHENTICATED_SELF_SERVICE,'view'),)}
for _ep in ('connection_preview','connection_confirm'):
    _ENDPOINT_POLICIES['customer_delivery.'+_ep]={'POST':((AUTHENTICATED_SELF_SERVICE,'edit'),)}

for _ep in ('update_request_delivery_date', 'confirm_request_not_delivered'):
    _policy('operations.' + _ep,
            edit=('operations_booked_qty', 'operations_delivery_request', 'warehouse_delivery_requests'))

# Secondary reads retain the same permission as their parent register.
_policy('asn_booking.summary', view=('operations_asn',))
_policy('asn_booking.history', view=('operations_asn',))
_policy('asn_booking.lines_page', view=('operations_asn',))
_policy('delivery_notes.api_summary', view=('delivery_notes',))
_policy('delivery_notes.api_history', view=('delivery_notes',))
_policy('request_report.summary', view=('operations_request_report',))
_policy('expired_stock.location_details', view=('inventory_expired_stock',))

_policy('item_commitments.holding_history',view=('inventory_booked_hold_report',))
_policy('inventory.upload_preview',get_edit=('inventory',))
_policy('inventory.upload_preview_locations',get_edit=('inventory',))
_policy('locations.upload_preview',get_edit=('locations',))

# Independent invoice remarks reuse the existing view and author edit grants.
_policy("invoices.api_remarks_read",view=("invoices",))
_policy("invoices.api_remark_edit",edit=("invoices_remarks",))
_policy("invoices.api_remark_remove",edit=("invoices_remarks",))

_policy('procurement.factory_delivery_request',edit=('procurement_my_orders',))
_policy('procurement.factory_delivery_view',view=('procurement_my_orders','procurement_purchase_orders','procurement_open_orders','procurement_pending_orders',))

# Warehouse GL rights never grant canonical ASN creation/allocation rights.
for _ep in ('index','records','orders','lines','batches','detail','preview'):
    _policy('guarantee_letters.'+_ep,view=('warehouse_gl',))
_policy('guarantee_letters.new',get_edit=('warehouse_gl',))
for _ep in ('review','asn_review','saved_asn_review','create','add_asn'):
    _policy('guarantee_letters.'+_ep,edit=('warehouse_gl',))
_policy('guarantee_letters.download',view=('gl_print',))
_policy('guarantee_letters.delete_review',edit=('gl_void',))
_policy('guarantee_letters.delete_records',edit=('gl_void',))

_policy('delivery_requests.asn_request_page', get_edit=('operations_order_tracking','operations_delivery_request'), edit=('operations_order_tracking','operations_delivery_request'))
_policy('delivery_requests.asn_forward', edit=('warehouse_delivery_requests',))
for ep in ('coordinator','queue','detail'):
    _policy('delivery_requests.asn_'+ep, view=('operations_asn_requests',))
_policy('delivery_requests.asn_stock', get_edit=('operations_asn_requests',))
_ENDPOINT_POLICIES['delivery_requests.asn_excel'] = {'POST': (('operations_asn_requests','view'),)}
for ep in ('lookup','gl','submit'):
    _policy('delivery_requests.asn_'+ep, edit=('operations_asn_requests',))
_policy('delivery_requests.asn_direct', get_edit=('operations_order_tracking','operations_delivery_request'), edit=('operations_order_tracking','operations_delivery_request'))
