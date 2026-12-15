"""0329: default-deny browser display policy. Never cache operational windows.

The original registry remains intact for reviewed migrations, source clocks and
server-side derived summaries. Only this explicit subset may reach a browser.
A new endpoint must be reviewed here, not merely registered as read-only.
"""

# Master records, bounded label-only pickers, and event history (not current
# PO/stock/payment state). Keep the original reviewed dependency clocks unless
# the endpoint's complete, smaller master dependency set is known.
MASTER = {
    'items.list_items', 'items.item_details', 'items.lookup_item_types',
    'items.lookup_suppliers', 'items.lookup_units',
    'suppliers.list_suppliers', 'suppliers.supplier_details',
    'item_types.list_item_types', 'item_types.item_type_details',
    'po_types.list_types', 'po_types.details',
    'facility_types.list_types', 'facility_types.details',
    'hospitals.list_hospitals', 'hospitals.hospital_details',
    'hospital_codes.list_codes', 'hospital_codes.code_details',
    'hospital_codes.lookup_items', 'hospital_codes.lookup_hospitals',
    'warehouses.list_warehouses', 'warehouses.warehouse_details',
    'locations.list_locations', 'locations.location_details',
    'minimum_stock.list_levels', 'celiac_denominations.index',
    'inventory.lookup_item_suppliers', 'inventory.lookup_picker_items',
    'inventory.lookup_items',
    'flow.finished_products', 'flow.raw_materials', 'flow.production_lines', 'flow.master_lookup',
}
HISTORY = {'factory.response_history', 'factory.decision_history'}

# Only use a narrow dependency list where the entire response is a label-only
# lookup. A list/preview can contain other master labels, so retain its reviewed
# clocks. The legacy stock lookup groups otherwise invalidate on every receipt.
LABEL_SOURCES = {
    'items.item_details': ('items', 'item_types', 'suppliers'),
    'suppliers.supplier_details': ('suppliers',),
    'item_types.item_type_details': ('item_types',),
    'po_types.details': ('po_types',),
    'facility_types.details': ('facility_types',),
    'hospitals.hospital_details': ('hospitals',),
    'hospital_codes.code_details': ('hospital_item_codes',),
    'hospital_codes.lookup_hospitals': ('hospitals',),
    'warehouses.warehouse_details': ('warehouses',),
    'locations.location_details': ('locations', 'warehouses'),
    'items.lookup_item_types': ('item_types',),
    'items.lookup_suppliers': ('suppliers',),
    'inventory.lookup_item_suppliers': ('suppliers',),
    'inventory.lookup_picker_items': ('items', 'suppliers', 'item_types'),
    'inventory.lookup_items': ('items',),
}
LOOKUP_SOURCES = {
    'sales_items': ('items', 'item_types'),
    'inventory_items': ('items', 'item_types'),
    'receipt_warehouses': ('warehouses',),
    'receipt_locations': ('locations', 'warehouses'),
}


def select_policies(policies, workspace=None):
    result = {}
    for key, policy in policies.items():
        if (key not in MASTER | HISTORY or policy['endpoint'] != key
                or 'GET' not in policy['methods'] or policy.get('live_transfer')):
            continue
        sources = LABEL_SOURCES.get(key, policy['sources'])
        if workspace == 'life' and key == 'items.item_details':
            sources = sorted(set(sources) | {'item_measurement_units'})
        result[key] = dict(policy, methods=['GET'], page=False,
                           facets_only=bool(policy.get('page')), sources=list(sources),
                           sources_profile=key, requires_window_authorization=True)
    return result
