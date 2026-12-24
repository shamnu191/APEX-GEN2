"""Reviewed independent adapters over the live navigation and permission registries.

An adapter enables existing code against the Life session; it never copies source
files, performs DDL at runtime, or migrates Healthcare operational records.
"""
from dataclasses import replace
from sqlalchemy import select
from SIERRA_LIFE.app.extensions import db
from .models import LifeModule

# Dependencies provision functionality/schema, never user action permissions.
ADAPTERS = {
    'stock_adjustment.index': ('inventory.list_inventory',),
    'items.list_items': ('suppliers.list_suppliers', 'item_types.list_item_types'),
    'suppliers.list_suppliers': (), 'item_types.list_item_types': (),
    'po_types.list_types': (), 'hospitals.list_hospitals': (),
    'hospital_codes.list_codes': ('hospitals.list_hospitals', 'items.list_items'),
    'warehouses.list_warehouses': (),
    'locations.list_locations': ('warehouses.list_warehouses',),
    'minimum_stock.list_levels': ('items.list_items',),
    'inventory.list_inventory': ('items.list_items', 'locations.list_locations'),
    'inventory.inventory_summary': ('inventory.list_inventory',),
    'inventory.item_analysis': ('inventory.list_inventory',),
    'inventory.movement_history': ('inventory.list_inventory',),
    'inventory.add_receipt': ('inventory.list_inventory', 'inventory.pending_allocation'),
    'inventory.pending_allocation': ('inventory.list_inventory',),
    'warehouse_receipts.list_receipts': ('inventory.pending_allocation', 'shipments.upcoming_shipments'),
    'damage_reports.list_reports': ('inventory.list_inventory',),
    'shortage_reports.list_reports': ('inventory.list_inventory',),
    'warehouse_stock_holdings.list_holdings': ('inventory.list_inventory', 'transfer_out.list_transfers'),
    'transfer_out.list_transfers': ('inventory.list_inventory',),
    'procurement.my_orders': ('items.list_items',),
    'procurement.new_order_request': ('procurement.my_orders',),
    'procurement.pending_orders': ('procurement.my_orders',),
    'procurement.open_orders': ('procurement.my_orders',),
    'procurement.purchase_orders': ('procurement.my_orders',),
    'procurement.shortfall_orders': ('procurement.my_orders',),
    'ready_to_ship.list_ready': ('procurement.open_orders',),
    'shipments.upcoming_shipments': ('ready_to_ship.list_ready',),
    'procurement.procurement_analytics': ('procurement.purchase_orders',),
    'operations.order_tracking': ('items.list_items', 'po_types.list_types', 'hospitals.list_hospitals'),
    'operations.booked_qty': ('operations.order_tracking', 'inventory.list_inventory'),
    'delivery_requests.operations_requests': ('operations.order_tracking',),
    'delivery_requests.approval_list': ('delivery_requests.operations_requests',),
    'delivery_requests.list_requests': ('delivery_requests.operations_requests', 'inventory.list_inventory'),
    'invoices.list_invoices': ('operations.order_tracking',),
    'invoices.add_invoice': ('invoices.list_invoices',),
    'invoices.bulk_entry': ('invoices.list_invoices',),
    'warehouse_map.warehouse_map': ('inventory.list_inventory',),
    'admin.dashboard': (), 'admin.stock_activity': ('inventory.list_inventory',),
}
# Existing services are already available. Users is explicitly shared identity
# administration, not an independently copied business module.
BUILTINS = frozenset(('documents.settings_page', 'tasks.list_tasks', 'notifications.list_notifications', 'admin.users'))
NATIVE = frozenset(('factory.order_requests', 'factory.confirmed_orders'))
ACTION_KEYS = {
    'po_types.list_types': ('po_types_create', 'po_types_edit', 'po_types_status'),
    'hospital_codes.list_codes': ('hospital_codes_import', 'hospital_codes_export'),
    'warehouse_stock_holdings.list_holdings': ('warehouse_holding_create','warehouse_holding_release','warehouse_holding_cancel','warehouse_holding_transfer'),
    'ready_to_ship.list_ready': ('procurement_ready_stage','procurement_ready_release','procurement_ready_dispatch','procurement_ready_multi_dispatch','procurement_ready_history'),
    'delivery_requests.approval_list': ('delivery_request_approval_approve','delivery_request_approval_reject','delivery_request_approval_return','delivery_request_approval_edit','delivery_request_approval_history'),
    'tasks.list_tasks': ('tasks_team',),
}


def entries():
    from SIERRA_LIFE.app.core.navigation import MODULE_REGISTRY
    return tuple({'module': module.key, 'module_name': module.name, 'endpoint': link.candidates[0][1],
                  'label': link.label, 'permission_keys': tuple(k for k, _ in link.candidates if k) + ACTION_KEYS.get(link.candidates[0][1], ()),
                  'supported': True,
                  'builtin': link.candidates[0][1] in BUILTINS,
                  'dependencies': ADAPTERS.get(link.candidates[0][1], ())}
                 for module in MODULE_REGISTRY if module.key != 'admin' for link in module.links)


def permission_keys():
    from SIERRA_LIFE.app.core.permissions import PERMISSION_REGISTRY
    return sorted(p.key for p in PERMISSION_REGISTRY if p.group != 'ADMIN')


def installed(session=None):
    return {row['endpoint'] for row in entries()} | set(NATIVE)


def closure(selected):
    result = set()
    def visit(key):
        if key in result: return
        if key not in ADAPTERS and key not in BUILTINS:
            raise ValueError('This submodule has no reviewed independent Sierra Life adapter: ' + str(key))
        result.add(key)
        for dep in ADAPTERS.get(key, ()): visit(dep)
    for key in selected: visit(key)
    return result


# Explicit families cover legacy endpoints whose decorators predate central policies.
FAMILIES = {
    'stock_adjustment': 'stock_adjustment.index',
    'items': 'items.list_items', 'suppliers': 'suppliers.list_suppliers', 'item_types': 'item_types.list_item_types',
    'po_types': 'po_types.list_types', 'hospitals': 'hospitals.list_hospitals', 'hospital_codes': 'hospital_codes.list_codes',
    'warehouses': 'warehouses.list_warehouses', 'locations': 'locations.list_locations', 'minimum_stock': 'minimum_stock.list_levels',
    'warehouse_receipts': 'warehouse_receipts.list_receipts', 'local_factory_receiving': 'warehouse_receipts.list_receipts',
    'damage_reports': 'damage_reports.list_reports', 'shortage_reports': 'shortage_reports.list_reports',
    'warehouse_stock_holdings': 'warehouse_stock_holdings.list_holdings', 'transfer_out': 'transfer_out.list_transfers',
    'warehouse_map': 'warehouse_map.warehouse_map', 'ready_to_ship': 'ready_to_ship.list_ready', 'shipments': 'shipments.upcoming_shipments',
    'admin_reversals': 'admin.dashboard', 'historical_openings': 'operations.order_tracking', 'procurement_email': 'procurement.pending_orders', 'procurement_update': 'procurement.my_orders',
}
EXACT = {
    'inventory.allocate_pending_batch': 'inventory.pending_allocation',
    'inventory.allocate_pending_line': 'inventory.pending_allocation',
    'inventory.allocate_direct_batch_route': 'inventory.pending_allocation',
    'delivery_requests.po_request_page': 'delivery_requests.operations_requests',
    'delivery_requests.request_from_sales_po': 'delivery_requests.operations_requests',
    'delivery_requests.private_request_page': 'delivery_requests.operations_requests',
    'delivery_requests.lookup_private_items': 'delivery_requests.operations_requests',
    'delivery_requests.create_private_request': 'delivery_requests.operations_requests',
    'delivery_requests.warehouse_draft_summary_pdf': 'delivery_requests.list_requests',
    'delivery_requests.edit_stock_response': 'delivery_requests.list_requests',
    'procurement.update_order_etd': 'procurement.open_orders',
    'operations.propose_line_change': 'operations.order_tracking',
    'operations.review_line_change': 'operations.order_tracking',
    'admin.export_activity': 'admin.dashboard',
    'admin.stock_activity_details': 'admin.stock_activity', 'admin.export_stock_activity': 'admin.stock_activity',
}


def adapters_for_endpoint(endpoint):
    if endpoint in ADAPTERS or endpoint in BUILTINS: return {endpoint}
    if endpoint in EXACT: return {EXACT[endpoint]}
    if endpoint.startswith('inventory.'):
        for fragment, key in (('item_analysis','inventory.item_analysis'),('inventory_summary','inventory.inventory_summary'),('movement_history','inventory.movement_history')):
            if fragment in endpoint: return {key}
        return {'inventory.list_inventory'}
    if endpoint in {'procurement.procurement_analytics_excel'}: return {'procurement.procurement_analytics'}
    family = endpoint.split('.')[0]
    if family in FAMILIES: return {FAMILIES[family]}
    # Every reviewed operation still executes its original endpoint permission
    # policy. Sharing a workflow URL cannot bypass that action permission.
    from SIERRA_LIFE.app.core.permissions import _ENDPOINT_POLICIES, LEGACY_PERMISSION_ALIASES
    policies = _ENDPOINT_POLICIES.get(endpoint, {})
    wanted = {key for rules in policies.values() for key, _ in rules}
    return {row['endpoint'] for row in entries() if row['supported'] and any(
        bool(set(LEGACY_PERMISSION_ALIASES.get(key, (key,))) & wanted) for key in row['permission_keys'])}


def adapter_for_endpoint(endpoint):
    return next(iter(sorted(adapters_for_endpoint(endpoint))), None)


def table_adapters(table_key):
    if table_key.startswith('factory.'): return set(NATIVE)
    for prefix, key in (
        ('inventory.item_analysis','inventory.item_analysis'),('inventory.summary','inventory.inventory_summary'),
        ('inventory.movement_history','inventory.movement_history'),('inventory.pending_allocation','inventory.pending_allocation'),
        ('inventory.','inventory.list_inventory'),('warehouse.receipt','warehouse_receipts.list_receipts'),
        ('warehouse.local_factory','warehouse_receipts.list_receipts'),('warehouse.holdings','warehouse_stock_holdings.list_holdings'),
        ('hospitals.codes','hospital_codes.list_codes'),('procurement.analytics','procurement.procurement_analytics'),
        ('procurement.pending','procurement.pending_orders'),('procurement.open','procurement.open_orders'),
        ('procurement.my_orders','procurement.my_orders'),('procurement.ready_','ready_to_ship.list_ready'),
        ('procurement.','procurement.purchase_orders'),('operations.book','operations.booked_qty'),
        ('operations.','operations.order_tracking'),('delivery_requests.approval','delivery_requests.approval_list'),
        ('delivery_requests.operations','delivery_requests.operations_requests'),('delivery_requests.request','delivery_requests.operations_requests'),
        ('delivery_requests.private','delivery_requests.operations_requests'),('delivery_requests.','delivery_requests.list_requests'),
        ('invoices.add','invoices.add_invoice'),('invoices.bulk','invoices.bulk_entry'),('invoices.','invoices.list_invoices'),
        ('admin.dashboard','admin.dashboard'),('admin.stock_activity','admin.stock_activity')):
        if table_key.startswith(prefix): return {key}
    return adapters_for_endpoint(table_key)


def table_adapter(table_key):
    return next(iter(sorted(table_adapters(table_key))), None)


def life_definitions(session=None):
    from SIERRA_LIFE.app.core.navigation import MODULE_REGISTRY
    return tuple(replace(module,workspaces=('life',)) for module in MODULE_REGISTRY if module.key != 'admin')


def route_allowed(endpoint):
    if endpoint.startswith(('flow.','factory.','factory_dispatch.','factory_departments.')) or endpoint in {
        'factory_documents.current_document','factory_documents.document_history','factory_documents.factory_reference_document',
        'factory_proposals.order_proposals','factory_proposals.proposal_details'}: return True
    if endpoint.startswith(('tasks.','table_layouts.','documents.')): return True
    if endpoint.startswith('notifications.'):
        return endpoint in {'notifications.list_notifications','notifications.recent_api','notifications.open_notification','notifications.mark_read','notifications.mark_all_read'}
    if endpoint.startswith('auth.'):
        return endpoint not in {'auth.login','auth.logout','auth.change_password','auth.forgot_password'}
    if endpoint.startswith('home.'): return True
    if endpoint in {'workspaces.life_home','home.display_preferences','home.update_display_preferences','home.item_lookup'}: return True
    return bool(adapters_for_endpoint(endpoint) & installed())
