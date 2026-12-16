"""Content-level back links. Authorization stays in the existing route policies."""
from flask import request
from apex_runtime.compact_navigation import compact_page_content
from werkzeug.routing import BuildError

# Deep routes outside the registered list's active endpoint family.
PARENTS = {
    "flow.raw_stock": "inventory.list_inventory",
    "flow.raw_usage": "flow.materials",
    "flow.raw_supply": "flow.materials",
    "flow.raw_po": "flow.materials",
    "flow.shipping_detail": "flow.shipping",
    "flow.initialize": "flow.teams",
    "flow.order_detail": "factory.order_requests",
    "flow.orders": "factory.order_requests",
    "procurement.my_order_details": "procurement.my_orders",
    "procurement.order_details": "procurement.purchase_orders",
    "operations.order_tracking_add_entry": "operations.order_tracking",
    "operations.sales_approvals": "operations.order_tracking",
    "operations.approval_details": "operations.order_tracking",
    "operations.allocate_booking_page": "operations.booked_qty",
    "operations.booking_delivery": "operations.booked_qty",
    "invoices.bulk_entry": "invoices.list_invoices",
    "invoices.add_invoice": "invoices.list_invoices",
    "inventory.edit_receipt": "inventory.list_inventory",
    "delivery_requests.request_page": "delivery_requests.operations_requests",
    "delivery_requests.po_request_page": "delivery_requests.operations_requests",
    "delivery_requests.private_request_page": "delivery_requests.operations_requests",
    "delivery_requests.celiac_request_page": "delivery_requests.operations_requests",
    "delivery_requests.request_from_sales_po": "operations.order_tracking",
    "delivery_requests.select_celiac_po": "delivery_requests.list_requests",
    "delivery_requests.prepare_offer": "delivery_requests.list_requests",
    "delivery_requests.edit_stock_response": "delivery_requests.list_requests",
    "delivery_requests.group_offer_page": "delivery_requests.list_requests",
}
LABELS = {"procurement.my_orders": "Order Requests",
          "delivery_requests.operations_requests": "My Delivery Requests",
          "delivery_requests.list_requests": "Warehouse Requests",
          "warehouse_receipts.list_receipts": "Warehouse Receipts",
          "inventory.list_inventory": "Active Inventory"}
PREFIX_PARENTS = (("procurement_update.", "procurement.my_orders"),
                  ("procurement_returned.", "procurement.my_orders"),
                  ("procurement_amendments.", "procurement.purchase_orders"),
                  ("factory_dispatch.", "factory.confirmed_orders"),
                  ("factory_documents.", "factory.order_requests"),
                  ("factory_departments.", "factory.order_requests"),
                  ("historical_openings.", "operations.order_tracking"),
                  ("admin_reversals.", "admin.dashboard"))

def page_navigation(modules):
    from SIERRA_LIFE.app.core.workspaces import workspace_url_for, current_workspace
    endpoint = request.endpoint or ""
    if not endpoint or endpoint.startswith(("home.", "workspaces.", "static")) or endpoint in {"index", "auth.login", "auth.logout", "auth.forgot_password", "auth.change_password", "auth.choose_workspace", "auth.enter_workspace", "auth.module_hub", "auth.modules_page"}:
        return None
    links = [(module, link) for module in modules for link in module.get("links", ())]
    by_endpoint = {link["endpoint"]: (module, link) for module, link in links}
    parent = PARENTS.get(endpoint)
    if endpoint == 'flow.master_details':
        parent = 'flow.raw_materials' if (request.view_args or {}).get('kind') == 'raw' else 'flow.finished_products'
    if endpoint == 'flow.orders' and request.args.get('queue') == 'confirmed':
        parent = 'factory.confirmed_orders'
    if not parent:
        parent = next((p for prefix, p in PREFIX_PARENTS if endpoint.startswith(prefix)), None)
    # Some workspaces expose a separate page where another workspace
    # uses a detail view. The currently authorized page takes precedence.
    is_main = endpoint in by_endpoint
    choice = by_endpoint.get(endpoint) if is_main else by_endpoint.get(parent)
    if not choice:
        choice = next(((m, l) for m, l in links if l.get("active")), None)
    # Bounded fallback for details not explicitly listed in the catalog. Never
    # invent an inaccessible list or a numeric business identifier.
    if not choice:
        blueprint = endpoint.split(".")[0]
        choice = next(((m, l) for m, l in links if l["endpoint"].split(".")[0] == blueprint), None)
    if not choice:
        return None
    module, link = choice
    label = module["name"]
    try:
        list_url = link["url"]
        if module["single"] and endpoint == module["landing_endpoint"]:
            # A direct-entry module has no intermediate hub to return to.
            back_url = workspace_url_for("auth.modules_page")
            label = "Modules"
        else:
            back_url = module["landing_url"]
    except BuildError:
        return None
    return {"kind": "main" if is_main else "detail", "list_url": list_url,
            "single": module["single"], "hub_url": workspace_url_for("auth.module_hub", module_key=module["key"]),
            "back_url": back_url, "label": label, "module_key": module["key"],
            "workspace": current_workspace(), "endpoint": endpoint}
