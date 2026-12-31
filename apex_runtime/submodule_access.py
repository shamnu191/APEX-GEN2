"""Workspace-local submodule authorization over the installed navigation catalog.

The matrix groups existing activity capabilities without weakening their record
or cross-module checks. Canonical submodule grants are separate from the old
activity rows; a frozen LEGACY snapshot preserves mixed rights until an explicit
administrator decision. Missing definitions/grants always mean no access.
"""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from importlib import import_module


WORKSPACES = ('healthcare', 'life')
# Operational Quality must be explicitly granted even to a shared Administrator.
ADJUSTMENT = 'stock_adjustment.index'
EXPLICIT_ADMIN_ROWS = {'life': frozenset({'flow.quality', ADJUSTMENT}), 'healthcare': frozenset({ADJUSTMENT})}

def explicit_admin_row(workspace, key):
    return key in EXPLICIT_ADMIN_ROWS.get(workspace, ())



def _package(workspace):
    if workspace not in WORKSPACES:
        raise ValueError('Choose a valid workspace.')
    return 'SIERRA_HEALTHCARE' if workspace == 'healthcare' else 'SIERRA_LIFE'


def _module(workspace, name):
    return import_module(_package(workspace) + '.app.' + name)


# These are existing capabilities, not text-prefix grants. The view bundle also
# includes ordinary reports/history; Edit adds only this submodule's activities.
CAPABILITIES = {
    'guarantee_letters.index': (('warehouse_gl','gl_print'), ('warehouse_gl','gl_void')),
    'flow.dispatched': (('flow_dispatched',), ()),
    'po_types.list_types': (('po_types',), ('po_types', 'po_types_create', 'po_types_edit', 'po_types_status')),
    'facility_types.list_types': (('facility_types',), ('facility_types', 'facility_types_create', 'facility_types_edit', 'facility_types_status')),
    'hospital_codes.list_codes': (('hospital_codes', 'hospital_codes_export'), ('hospital_codes', 'hospital_codes_import')),
    'asn_booking.index': (('operations_asn',), ('operations_asn', 'asn_create', 'asn_upload', 'asn_allocate', 'asn_status', 'asn_date', 'asn_cancel', 'asn_deliver')),
    'operations.order_tracking': (('operations_order_tracking',), ('operations_order_tracking', 'sales_doe_post', 'sales_doe_reverse', 'sales_penalty_manage')),
    'operations_stock_holdings.list_holdings': (('operations_stock_holdings',), ('operations_stock_holdings', 'operations_holding_create', 'operations_holding_release', 'operations_holding_cancel', 'operations_holding_transfer', 'operations_holding_reconcile')),
    'warehouse_stock_holdings.list_holdings': (('warehouse_stock_holdings',), ('warehouse_stock_holdings', 'warehouse_holding_create', 'warehouse_holding_release', 'warehouse_holding_cancel', 'warehouse_holding_transfer')),
    'ready_to_ship.list_ready': (('procurement_ready_to_ship', 'procurement_ready_history'), ('procurement_ready_to_ship', 'procurement_ready_stage', 'procurement_ready_release', 'procurement_ready_dispatch', 'procurement_ready_multi_dispatch')),
    'delivery_requests.approval_list': (('delivery_request_approval', 'delivery_request_approval_history'), ('delivery_request_approval', 'delivery_request_approval_approve', 'delivery_request_approval_reject', 'delivery_request_approval_return', 'delivery_request_approval_edit')),
    'delivery_notes.list_notes': (('delivery_notes', 'delivery_notes_export'), ('delivery_notes', 'delivery_notes_reconcile')),
    'transfer_out.list_transfers': (('transfer_out', 'transfer_return', 'customer_delivery'), ('transfer_out', 'transfer_return', 'customer_delivery')),
    'invoices.list_invoices': (('invoices', 'invoices_export'), ('invoices', 'invoices_gr', 'invoices_workflow', 'invoices_payment', 'invoices_remarks', 'invoices_cancel_partial', 'invoices_cancel_full', 'invoices_reconcile')),
    'hospital_return.index': (('inventory_hospital_return',), ('inventory_hospital_return','inventory_hospital_return_create')),
    'expired_return.index': (('inventory_expired_return',), ('inventory_expired_return', 'inventory_expired_return_create', 'inventory_expired_return_confirm')),
    'expired_stock.index': (('inventory_expired_stock',), ('inventory_expired_stock', 'inventory_expired_clearance')),
    'tasks.list_tasks': (('tasks_team',), ('tasks_team',)),
    # These genuine installed report pages share old coarse activity keys with
    # other pages. Their Edit level has no business mutation to add.
    'inventory.inventory_summary': (('inventory',), ()),
    'inventory.item_analysis': (('inventory',), ()),
    'inventory.movement_history': (('inventory',), ()),
    'inventory_entry_list.index': (('inventory_entry_list',), ()),
    'damage_reports.list_reports': (('damage_reports',), ()),
    'shortage_reports.list_reports': (('shortage_reports',), ()),
    'item_commitments.index': (('inventory_booked_hold_report',), ()),
    'request_report.index': (('operations_request_report',), ()),
    'procurement.procurement_analytics': (('procurement',), ()),
}

# Invoice entry and bulk entry are activities inside the same Invoice access
# boundary even where older navigation presents them as separate destinations.
NAVIGATION_ALIASES = {
    'invoices.add_invoice': 'invoices.list_invoices',
    'invoices.bulk_entry': 'invoices.list_invoices',
}


def canonical_key(workspace, navigation_key):
    key = NAVIGATION_ALIASES.get(str(navigation_key), str(navigation_key))
    # Healthcare's dedicated Celiac pool and Life's physical warehouse holding
    # are different functions despite retaining an identical historical route.
    if key == 'warehouse_stock_holdings.list_holdings':
        return workspace + ':' + key
    return key


@lru_cache(maxsize=2)
def rows(workspace):
    """Code-only catalog; no database reads, per-row queries or remote calls."""
    navigation = _module(workspace, 'core.navigation')
    permissions = _module(workspace, 'core.permissions')
    registered = permissions.PERMISSION_KEYS
    aliases = permissions.LEGACY_PERMISSION_ALIASES
    result = []
    seen = set()
    for parent in navigation.MODULE_REGISTRY:
        if not parent.enabled or workspace not in parent.workspaces:
            continue
        for index, link in enumerate(parent.links):
            if not link.enabled or link.admin_only or (link.workspaces and workspace not in link.workspaces):
                continue
            if not link.candidates:
                continue
            nav_key = link.key or link.candidates[0][1]
            # Separate launch destination, sharing the original two grant owners.
            if nav_key == 'delivery_requests.request_page':
                continue
            endpoint = NAVIGATION_ALIASES.get(nav_key, link.candidates[0][1])
            # Personal tasks and notifications retain their established
            # authenticated access. Only team task supervision is assignable.
            if link.self_service and endpoint != 'tasks.list_tasks':
                continue
            key = canonical_key(workspace, nav_key)
            if key in seen:
                continue
            candidates = tuple(dict.fromkeys(permission for permission, _ in link.candidates if permission))
            view, edit = CAPABILITIES.get(endpoint, (candidates, candidates))
            view = tuple(permission for permission in view if permission in registered or permission in aliases)
            edit = tuple(permission for permission in edit if permission in registered or permission in aliases)
            if not view:
                continue
            legacy_keys = tuple(dict.fromkeys(child for permission in (*view, *edit)
                for child in aliases.get(permission, (permission,)) if child in registered))
            group_key = 'shipments' if endpoint == 'shipments.upcoming_shipments' else parent.key
            group = next((m for m in navigation.MODULE_REGISTRY if m.key == group_key), parent)
            label = ('Tasks' if endpoint == 'tasks.list_tasks' else
                     'Invoices' if endpoint == 'invoices.list_invoices' else
                     group.name if parent.direct_endpoint == endpoint else link.label)
            if workspace == 'healthcare' and endpoint == 'delivery_requests.asn_coordinator':
                label = 'ASN Booking Request · Edit to Respond'
            result.append({
                'key': key, 'navigation_key': nav_key, 'module_key': group_key,
                'module_label': group.name, 'module_order': group.launcher_order,
                'label': label, 'endpoint': endpoint, 'view_keys': view, 'edit_keys': edit,
                'legacy_view_keys': legacy_keys, 'legacy_edit_keys': legacy_keys,
                'self_service': False, 'protected': False,
                'order': index * 10, 'workspaces': (workspace,),
                'active_prefixes': tuple(link.active_prefixes),
                'active_endpoints': tuple(link.active_endpoints),
            })
            seen.add(key)
            if workspace == 'healthcare' and endpoint == 'hospital_return.index':
                # This is a permission row only. The entry screen remains the sole
                # navigation destination. Its Edit grant cannot post a receipt.
                action = 'hospital_return.confirm'
                keys = ('inventory_hospital_return_confirm',)
                result.append(dict(result[-1], key=action, endpoint=action, navigation_key=action,
                                   label='Hospital Return · Confirm receipt', order=index * 10 + 1,
                                   view_keys=keys, edit_keys=keys, legacy_view_keys=keys,
                                   legacy_edit_keys=keys, active_prefixes=(), active_endpoints=()))
                seen.add(action)
    return tuple(result)


@lru_cache(maxsize=2)
def rows_by_key(workspace):
    return {row['key']: row for row in rows(workspace)}


def _permissions(value):
    if isinstance(value, dict):
        edit = bool(value.get('edit', value.get('can_edit', False)))
        return {'view': bool(value.get('view', value.get('can_view', False)) or edit), 'edit': edit}
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        return {'view': bool(value[0] or value[1]), 'edit': bool(value[1])}
    if value is not None:
        edit = bool(getattr(value, 'edit', getattr(value, 'can_edit', False)))
        return {'view': bool(getattr(value, 'view', getattr(value, 'can_view', False)) or edit), 'edit': edit}
    return {'view': False, 'edit': False}


def legacy_row_snapshot(user_flags, raw_permissions, row, workspace):
    """Freeze one row's old effective rights without minting Admin privileges.

    Account status remains a separate live guard; blocking/unblocking an account
    must not erase its existing rights. Legacy workspace-role gates are applied
    before adopting old activity grants, so dormant rights are not activated.
    """
    flags = user_flags or {}
    eligible = (bool(flags.get('is_factory_account')) if workspace == 'life' else
        bool(flags.get('is_admin') or flags.get('staff_access') or
             (flags.get('sales_enabled') and flags.get('sales_active'))))
    if not eligible:
        return {}
    return {key: _permissions(raw_permissions.get(key))
            for key in dict.fromkeys((*row['legacy_view_keys'], *row['legacy_edit_keys']))
            if any(_permissions(raw_permissions.get(key)).values())}


def _value(grant, name, default=None):
    return grant.get(name, default) if isinstance(grant, dict) else getattr(grant, name, default)


def effective_capabilities(row, grant):
    """Translate one local grant; absent/future rows never inherit old keys."""
    mode = str(_value(grant, 'mode', 'NONE') or 'NONE').upper()
    if mode == 'LEGACY':
        saved = _value(grant, 'legacy_capabilities', {}) or {}
        allowed = set(row['legacy_view_keys']) | set(row['legacy_edit_keys'])
        return {key: _permissions(value) for key, value in saved.items() if key in allowed}
    if mode not in ('VIEW', 'EDIT'):
        return {}
    result = {key: {'view': True, 'edit': False} for key in row['view_keys']}
    if mode == 'EDIT':
        for key in row['edit_keys']:
            result[key] = {'view': True, 'edit': True}
    return result


def _capability_value(capabilities, key, workspace):
    aliases = _module(workspace, 'core.permissions').LEGACY_PERMISSION_ALIASES
    values = [_permissions(capabilities.get(child)) for child in aliases.get(key, (key,))]
    # A newly assigned canonical coarse capability, such as Analytics' read-only
    # procurement access, never expands to grants on individual PO submodules.
    values.append(_permissions(capabilities.get(key)))
    return {'view': any(value['view'] for value in values), 'edit': any(value['edit'] for value in values)}


def describe_grant(row, grant, workspace=None):
    mode = str(_value(grant, 'mode', 'NONE') or 'NONE').upper()
    if mode in ('NONE', 'VIEW', 'EDIT'):
        return {'level': mode.lower(), 'view': mode != 'NONE', 'edit': mode == 'EDIT', 'mixed': False}
    workspace = workspace or row['workspaces'][0]
    caps = effective_capabilities(row, grant)
    any_view = any(value['view'] for value in caps.values())
    any_edit = any(value['edit'] for value in caps.values())
    full_view = bool(row['view_keys']) and all(_capability_value(caps, key, workspace)['view'] for key in row['view_keys'])
    full_edit = full_view and (all(_capability_value(caps, key, workspace)['edit'] for key in row['edit_keys'])
                              if row['edit_keys'] else any_edit)
    mixed = bool(any_view and ((any_edit and not full_edit) or not full_view))
    return {'level': 'mixed' if mixed else 'edit' if full_edit else 'view' if any_view else 'none',
            'view': any_view, 'edit': full_edit, 'mixed': mixed}


def matrix_catalog(workspace_catalogs):
    """Merge canonical definitions, keeping unavailable workspace cells empty."""
    grouped, merged = {}, {}
    for workspace in WORKSPACES:
        for definition in workspace_catalogs.get(workspace, ()):
            key = definition['key']
            if key not in merged:
                group_key = definition['module_key']
                group = grouped.setdefault(group_key, {
                    'key': group_key, 'id': 'access-group-' + sha256(group_key.encode()).hexdigest()[:16],
                    'label': definition['module_label'], 'order': definition.get('module_order', 0), 'rows': [],
                })
                row = {'key': key, 'id': 'access-row-' + sha256(key.encode()).hexdigest()[:16],
                       'label': definition['label'], 'healthcare': None, 'life': None}
                group['rows'].append(row); merged[key] = row
            merged[key][workspace] = dict(definition)
    return sorted(grouped.values(), key=lambda group: (group['order'], group['label'], group['key']))


# Exact ownership overrides for real pages which historically reused another
# submodule's activity key. New navigation rows win before the family fallback.
_INVENTORY_PAGES = {
    'inventory.inventory_summary': ('inventory_summary', 'inventory_summary_details', 'export_inventory_summary'),
    'inventory.item_analysis': ('item_analysis', 'item_analysis_details', 'export_item_analysis', 'save_item_analysis_preferences'),
    'inventory.movement_history': ('movement_history', 'movement_history_details', 'export_movement_history'),
    'inventory.add_receipt': ('add_receipt',),
    'inventory.pending_allocation': ('pending_allocation', 'allocate_direct_batch_route', 'allocate_pending_line', 'allocate_pending_batch'),
}
_EXACT_OWNERS = {('inventory.' + name): (key,) for key, names in _INVENTORY_PAGES.items() for name in names}
_EXACT_OWNERS.update({
    'raw.receipt': ('warehouse_receipts.list_receipts',),
    'raw.locations': ('warehouse_receipts.list_receipts',),
    'raw.mapping': ('raw.delivery',),
    'raw.detail': ('raw.requests',),
    'flow.shipping_detail': ('flow.shipping','flow.dispatched'),
    'flow.shipping_positions': ('flow.shipping',),
    'flow.shipping_connect': ('flow.shipping',),
    'flow.shipping_review': ('flow.shipping',),
    'flow.shipping_dispatch': ('flow.shipping',),
    'flow.production_extra_stock': ('flow.production',),
    'procurement.factory_delivery_request': ('procurement.my_orders',),
    'procurement.factory_delivery_view': ('procurement.my_orders','procurement.purchase_orders','procurement.open_orders','procurement.pending_orders'),
    'flow.production_booking': ('flow.production','flow.planning','factory.order_requests','factory.confirmed_orders'),
    'flow.studio_read': ('flow.production','flow.quality'),
    'flow.studio_write': ('flow.production','flow.quality'),
    'asn_booking.correct_number': ('asn_booking.index',),
    'asn_booking.remove_booking': ('asn_booking.index',),
    'asn_booking.removal_review': ('asn_booking.index',),
    'flow.production_order': ('flow.production',),
    'flow.direct_production': ('flow.production',),
    'flow.direct_action': ('flow.production',),
    'flow.direct_extra_stock': ('flow.production',),
    'flow.production_schedule_history': ('flow.planning','flow.production','flow.reports'),
    'flow.quality_warehouses': ('flow.quality',),
    'flow.quality_locations': ('flow.quality',),
    'flow.delivery_destinations': ('flow.shipping',),
    'flow.shortage_report': ('flow.materials','flow.planning','factory.order_requests','flow.reports','procurement.pending_orders'),
    'flow.procurement_preview': ('flow.materials','flow.planning'),
    'flow.procurement_submit': ('flow.materials','flow.planning'),
    'flow.initialize_sales': ('flow.teams',),
    'shipments.delete_dispatch_route': ('procurement.open_orders',),
    'procurement.update_order_etd': ('procurement.open_orders',),
    'delivery_requests.request_page': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'delivery_requests.asn_request_page': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'delivery_requests.asn_direct': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'delivery_requests.po_request_page': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'delivery_requests.request_from_sales_po': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'delivery_requests.private_request_page': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'delivery_requests.create_private_request': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'delivery_requests.lookup_private_items': ('operations.order_tracking', 'delivery_requests.operations_requests'),
    'operations.request_delivery': ('operations.booked_qty', 'delivery_requests.operations_requests', 'delivery_requests.list_requests'),
    'operations.request_delivery_details': ('operations.booked_qty', 'delivery_requests.operations_requests', 'delivery_requests.list_requests'),
    'operations.confirm_request_delivery_route': ('operations.booked_qty', 'delivery_requests.operations_requests', 'delivery_requests.list_requests'),
    'operations.cancel_request_delivery': ('operations.booked_qty', 'delivery_requests.operations_requests', 'delivery_requests.list_requests'),
})
# A family is an implementation controller, never a label-prefix permission.
# Endpoint activity policies and exact rows take priority. These cover existing
# auxiliary APIs whose final service still applies record/role/cross-module rules.
_FAMILY_OWNERS = {
    'items': ('items.list_items',), 'suppliers': ('suppliers.list_suppliers',),
    'factory_access': ('suppliers.list_suppliers',), 'po_types': ('po_types.list_types',),
    'facility_types': ('facility_types.list_types',), 'hospital_codes': ('hospital_codes.list_codes',),
    'hospitals': ('hospitals.list_hospitals',), 'item_types': ('item_types.list_item_types',),
    'warehouses': ('warehouses.list_warehouses',), 'locations': ('locations.list_locations',),
    'minimum_stock': ('minimum_stock.list_levels',), 'celiac_denominations': ('celiac_denominations.index',),
    'hospital_return': ('hospital_return.index',),
    'inventory': ('inventory.list_inventory',), 'expired_return': ('expired_return.index',),
    'expired_stock': ('expired_stock.index',), 'item_commitments': ('item_commitments.index',),
    'inventory_entry_list': ('inventory_entry_list.index',),
    'warehouse_receipts': ('warehouse_receipts.list_receipts',),
    'local_factory_receiving': ('warehouse_receipts.list_receipts',),
    'damage_reports': ('damage_reports.list_reports',), 'shortage_reports': ('shortage_reports.list_reports',),
    'warehouse_stock_holdings': ('warehouse_stock_holdings.list_holdings',),
    'operations_stock_holdings': ('operations_stock_holdings.list_holdings',),
    'ready_to_ship': ('ready_to_ship.list_ready',), 'shipments': ('shipments.upcoming_shipments',),
    'operations': ('operations.order_tracking',), 'sales_fulfillment': ('operations.order_tracking',),
    'historical_openings': ('operations.order_tracking',),
    'auto_allocation': ('auto_allocation.hub',), 'auto_allocation_exclusions': ('auto_allocation.hub',),
    'asn_booking': ('asn_booking.index',), 'delivery_notes': ('delivery_notes.list_notes',), 'celiac_notes': ('celiac_notes.index',),
    'invoices': ('invoices.list_invoices',), 'transfer_out': ('transfer_out.list_transfers',),
    'customer_delivery': ('transfer_out.list_transfers',),
    'delivery_requests': ('delivery_requests.list_requests',),
    'request_report': ('request_report.index',), 'warehouse_map': ('warehouse_map.warehouse_map',),
    'factory_dispatch': ('factory.confirmed_orders',),
    'procurement_comments': ('procurement.purchase_orders', 'procurement.open_orders', 'procurement.pending_orders',
                             'procurement.my_orders', 'ready_to_ship.list_ready'),
    'procurement_update': ('procurement.my_orders',),
}
# These POSTs only read reports/validate drafts or save the current user's own
# display state. Their existing service checks remain in force unchanged.
_LEGACY_VIEW_ACTIONS = frozenset(('operations.propose_line_change',))
_EDIT_FORMS = frozenset(('operations.order_tracking_add_entry','flow.shipping_review'))
_READ_POSTS = frozenset((
    'delivery_requests.asn_excel',  # request workbook, no stock or response mutation
    'transfer_out.saved_verification',  # history metadata, viewer cannot reserve or upload
    'delivery_requests.warehouse_opened',  # personal view state, no business decision
    'customer_delivery.source_data', 'customer_delivery.document_data', 'customer_delivery.summary_pdf',
    'inventory.save_item_analysis_preferences', 'asn_booking.save_preferences',
    'delivery_notes.card_preferences', 'invoices.api_preferences',
    'notifications.new_purchase_order_viewed',
    'delivery_requests.warehouse_draft_summary_pdf', 'delivery_requests.preparation_summary_pdf',
    'delivery_requests.celiac_preparation_pdf', 'auto_allocation.export_current_page',
    'auto_allocation.search_workspace', 'auto_allocation.line_diagnostics',
    'auto_allocation.workspace_demand', 'auto_allocation.workspace_filter_options', 'auto_allocation.workspace_po_lines',
    'auto_allocation.workspace_stock_summary', 'auto_allocation.workspace_excel_errors',
))


@lru_cache(maxsize=2)
def _activity_owners(workspace):
    result = {}
    for row in rows(workspace):
        for key in (*row['view_keys'], *row['edit_keys']):
            result.setdefault(key, []).append(row['key'])
    # Shared coarse keys must not let one report's grant impersonate another.
    result['inventory'] = ['inventory.list_inventory']
    result['operations_booked_qty'] = ['operations.booked_qty']
    return {key: tuple(value) for key, value in result.items()}


def _default_owners(workspace, activity):
    known = rows_by_key(workspace)
    direct = _activity_owners(workspace).get(activity, ())
    if activity in ('inventory', 'operations_booked_qty'):
        return tuple(key for key in direct if key in known)
    aliases = _module(workspace, 'core.permissions').LEGACY_PERMISSION_ALIASES
    return tuple(dict.fromkeys(key for child in (activity, *aliases.get(activity, ()))
        for key in _activity_owners(workspace).get(child, ()) if key in known))


@lru_cache(maxsize=4096)
def endpoint_rows(workspace, endpoint, method='GET'):
    """Authoritative canonical owners, independent of the current request."""
    endpoint = str(endpoint or '')
    known = rows_by_key(workspace)
    family = endpoint.partition('.')[0]
    permissions = _module(workspace, 'core.permissions')
    policy = permissions.endpoint_policy(endpoint, method)
    if policy and any(key == permissions.AUTHENTICATED_SELF_SERVICE for key, _ in policy):
        # Personal features and shared reconciliation have their own record and
        # source-module authorization. No business row replaces those checks.
        return ()
    explicit = _EXACT_OWNERS.get(endpoint)
    if explicit is not None:
        return tuple(canonical_key(workspace, key) for key in explicit if canonical_key(workspace, key) in known)
    if family in ('auto_allocation', 'auto_allocation_exclusions'):
        return ('auto_allocation.hub',) if 'auto_allocation.hub' in known else ()
    exact = canonical_key(workspace, endpoint)
    if exact in known:
        return (exact,)
    if not policy:
        declared = permissions._ENDPOINT_POLICIES.get(endpoint, {})
        policy = tuple(dict.fromkeys(rule for values in declared.values() for rule in values))
    owners = tuple(dict.fromkeys(owner for key, _ in (policy or ()) for owner in _default_owners(workspace, key)))
    if owners:
        return owners
    return tuple(canonical_key(workspace, key) for key in _FAMILY_OWNERS.get(family, ())
                 if canonical_key(workspace, key) in known)


from contextlib import contextmanager
from contextvars import ContextVar
_authorization_endpoint = ContextVar('apex_submodule_authorization_endpoint', default=None)


@contextmanager
def endpoint_context(workspace, endpoint):
    """Give existing helper checks the exact source page in widgets/providers."""
    token = _authorization_endpoint.set((workspace, endpoint))
    try:
        yield
    finally:
        _authorization_endpoint.reset(token)


def _current_endpoint(workspace):
    value = _authorization_endpoint.get()
    if value is not None and value[0] == workspace:
        return value[1]
    from flask import has_request_context, request
    return request.endpoint if has_request_context() else None


def _row_capabilities(user, workspace):
    from flask import g, has_request_context
    from apex_runtime.notification_projection import permission_cache
    cache = permission_cache(user)
    cache_key = 'submodule_effective_' + workspace + '_' + str(user.id)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    if has_request_context() and hasattr(g, cache_key):
        return getattr(g, cache_key)
    from apex_runtime.user_access import local_grants
    grants = local_grants(user)
    value = {row['key']: effective_capabilities(row, grants.get(row['key'])) for row in rows(workspace)}
    # Stock Adjustment inherits Admin Edit only until the first explicit
    # setting. A stored NONE, including a revoked prior grant, always wins.
    if ADJUSTMENT in value:
        access = _live_state(user, workspace)
        if access.get('admin'):
            if ADJUSTMENT not in grants:
                value[ADJUSTMENT] = {'stock_adjustment': {'view': True, 'edit': True}}
            if workspace == 'life':
                from apex_runtime.user_access import _state, _parts
                _, _, db, _, _ = _parts('life')
                local = _state(db.session, user.id, 'life')
                revision = access.get('signed_access_revision', -1)
                status = access.get('signed_access_status')
                # Older administrators may have no operational grant history
                # at either end. Never treat a missing revision as a match
                # once a grant or positive revision exists on either side.
                untouched = (ADJUSTMENT not in grants and revision == 0
                             and status in ('READY', 'UNVERIFIED')
                             and (not local or (local.status == 'READY'
                                  and local.revision == local.applied_revision == 0)))
                verified = (local and local.status == 'READY' and status == 'READY'
                            and local.revision == local.applied_revision == revision)
                if not (untouched or verified):
                    value[ADJUSTMENT] = {}
    if workspace == 'life' and has_request_context():
        principal = getattr(g, 'shared_identity', None)
        # Admin role remains available for administration, but a pending or
        # stale signed operational grant cannot authorize Quality release.
        if principal is not None and getattr(principal, 'is_admin', False):
            from apex_runtime.user_access import _state, _parts
            _, _, db, _, _ = _parts('life')
            state = _state(db.session, user.id, 'life')
            if (not state or state.status != 'READY'
                    or getattr(principal, 'life_access_status', 'UNVERIFIED') != 'READY'
                    or int(getattr(principal, 'life_access_revision', -1)) != int(state.revision)):
                value['flow.quality'] = {}
    if has_request_context():
        setattr(g, cache_key, value)
    if cache is not None:
        cache[cache_key] = value
    return value


def _uses_activity(row, key, workspace):
    aliases = _module(workspace, 'core.permissions').LEGACY_PERMISSION_ALIASES
    row_keys = set(row['view_keys']) | set(row['edit_keys'])
    return key in row_keys or bool(row_keys.intersection(aliases.get(key, ())))


def activity_permissions(user, workspace, activity, *, endpoint=None):
    """Resolve old service capability calls from independent canonical rows.

    Callers retain live account/workspace checks. A cross-module permission call
    resolves that other module's grant, never the current page's Edit level.
    """
    known = rows_by_key(workspace)
    endpoint = endpoint if endpoint is not None else _current_endpoint(workspace)
    owners = endpoint_rows(workspace, endpoint) if endpoint else ()
    contextual = tuple(key for key in owners if _uses_activity(known[key], activity, workspace))
    owners = contextual or _default_owners(workspace, activity)
    capabilities = _row_capabilities(user, workspace)
    values = [_capability_value(capabilities.get(key, {}), activity, workspace) for key in owners]
    return {'view': any(value['view'] for value in values), 'edit': any(value['edit'] for value in values)}


def _live_state(user, workspace):
    if not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return {'active': False, 'admin': False, workspace: False}
    return _module(workspace, 'core.workspaces').access_state(user)


def submodule_permissions(user, workspace, key):
    """Navigation/matrix level; exact row identity, no coarse-key inheritance."""
    key = canonical_key(workspace, key)
    row = rows_by_key(workspace).get(key)
    if row is None:
        return {'view': False, 'edit': False}
    state = _live_state(user, workspace)
    if not state.get('active') or not state.get(workspace):
        return {'view': False, 'edit': False}
    if state.get('admin') and not explicit_admin_row(workspace, key):
        return {'view': True, 'edit': True}
    caps = _row_capabilities(user, workspace).get(key, {})
    return {'view': any(value['view'] for value in caps.values()),
            'edit': any(value['edit'] for value in caps.values())}


def endpoint_access(user, workspace, endpoint, method='GET'):
    """Boolean row and activity check, including explicit View-only POST safety.

    Self-service/unowned routes keep their existing guards; protected admin and
    record-level service checks are never replaced by this function.
    """
    method = str(method or 'GET').upper()
    # Life now has one canonical Dispatch Request workflow. Retired delivery
    # screens cannot survive in a cached page, shortcut or a protected-admin
    # exception; their historical rows and grant identities remain intact.
    if workspace == 'life' and str(endpoint or '').startswith('delivery_requests.'):
        return False
    if workspace=='life' and endpoint=='operations.order_tracking' and method in ('GET','HEAD'):
        if any(endpoint_access(user,workspace,ep,method) for ep in ('factory.confirmed_orders','factory.order_requests','flow.production','flow.planning','flow.shipping','flow.reports')):
            return True
    state = _live_state(user, workspace)
    if not state.get('active'):
        return False
    permissions = _module(workspace, 'core.permissions')
    policy = permissions.endpoint_policy(endpoint, method)
    if policy and any(key == permissions.AUTHENTICATED_SELF_SERVICE for key, _ in policy):
        return True
    owners = endpoint_rows(workspace, endpoint, method)
    if not owners:
        declared = policy or tuple(rule for rules in permissions._ENDPOINT_POLICIES.get(endpoint, {}).values() for rule in rules)
        if any(key != permissions.AUTHENTICATED_SELF_SERVICE for key, _ in declared):
            # A legacy policy key without an installed canonical row must not
            # authorize phantom Life pages or newly introduced missing grants.
            return bool(workspace == 'healthcare' and state.get('admin'))
        if str(endpoint or '').partition('.')[0] in _FAMILY_OWNERS:
            return False
        return True  # Existing unowned personal/service-specific checks remain.
    if not state.get(workspace):
        return False
    if state.get('admin') and not any(explicit_admin_row(workspace, key) for key in owners):
        return True
    caps_by_row = _row_capabilities(user, workspace)
    from apex_runtime.user_access import local_grants
    grants = local_grants(user)
    mutation = ((method not in ('GET', 'HEAD', 'OPTIONS') and endpoint not in _READ_POSTS)
                or endpoint in _EDIT_FORMS)
    available = []
    for key in owners:
        caps = caps_by_row.get(key, {})
        if not any(value['view'] for value in caps.values()):
            continue
        mode = str(_value(grants.get(key), 'mode', 'NONE')).upper()
        # Preserve historically explicit View-approved request exceptions for
        # frozen legacy rows, without promoting them to the full Edit bundle.
        legacy_view_action = mode == 'LEGACY' and (endpoint in _LEGACY_VIEW_ACTIONS
            or bool(policy and any(cap == 'view' for _, cap in policy)))
        if mutation and not legacy_view_action and not any(value['edit'] for value in caps.values()):
            continue
        available.append(key)
    if not available:
        return False
    if policy:
        # Resolve each declared activity only through eligible rows owning this
        # endpoint. Additional cross-module decorators continue to run normally.
        for activity, capability in policy:
            for key in available:
                if _capability_value(caps_by_row.get(key, {}), activity, workspace).get(capability):
                    return True
        return False
    return True


def activity_user_condition(workspace, activity, capability='view', *, user_id_column=None,
                            endpoint=None, include_legacy=True):
    """Indexed SQL predicate for recipient/scope batches, using the same grants.

    No user is hydrated and no old UserModulePermission row is authoritative.
    The caller keeps active-account, role, record and remote identity fencing.
    """
    from sqlalchemy import and_, exists, false, or_, select
    models = _module(workspace, 'core.access_models')
    User = _module(workspace, 'core.models').User
    Grant, Definition = models.UserSubmoduleGrant, models.AccessSubmoduleDefinition
    if user_id_column is None:
        user_id_column = User.id
    if capability not in ('view', 'edit'):
        raise ValueError('Choose a valid activity capability.')
    known = rows_by_key(workspace)
    owners = endpoint_rows(workspace, endpoint) if endpoint else ()
    contextual = tuple(key for key in owners if _uses_activity(known[key], activity, workspace))
    owners = contextual or _default_owners(workspace, activity)
    aliases = _module(workspace, 'core.permissions').LEGACY_PERMISSION_ALIASES
    branches = []
    for key in owners:
        row = known[key]
        modes = [mode for mode in ('VIEW', 'EDIT') if _capability_value(
            effective_capabilities(row, {'mode': mode}), activity, workspace)[capability]]
        allowed = [Grant.mode.in_(modes)] if modes else []
        if include_legacy:
            relevant = set(row['legacy_view_keys']) | set(row['legacy_edit_keys'])
            children = tuple(child for child in dict.fromkeys((activity, *aliases.get(activity, ()))) if child in relevant)
            legacy = []
            for child in children:
                saved = Grant.legacy_capabilities[child]
                legacy.append(saved['edit'].as_boolean().is_(True))
                if capability == 'view':
                    legacy.append(saved['view'].as_boolean().is_(True))
            if legacy:
                legacy_guard = and_(Grant.mode == 'LEGACY', or_(*legacy))
                if workspace == 'life':
                    State = models.UserWorkspaceAccessState
                    verified_legacy = exists(select(State.id).where(
                        State.user_id == Grant.user_id, State.workspace == 'life',
                        State.remote_snapshot['legacy_identity_entitled'].as_boolean().is_(True))
                        .correlate(Grant))
                    legacy_guard = and_(legacy_guard, verified_legacy)
                allowed.append(legacy_guard)
        if allowed:
            branches.append(and_(Definition.key == key, or_(*allowed)))
    if not branches:
        return false()
    return exists(select(Grant.id).join(Definition, Definition.id == Grant.submodule_id)
        .where(Grant.user_id == user_id_column, or_(*branches))
        .correlate_except(Grant, Definition))


def filter_life_recipients(user_ids, activities, *, capability='view'):
    """Batched central identity/revision fence for local Life recipients.

    Role metadata such as Factory Account never substitutes for an acknowledged
    access revision. A pending revoke or unavailable identity service denies
    delivery; the existing durable notification mechanisms may retry later.
    """
    from flask import current_app
    from sqlalchemy import and_, func, or_, select
    ids = tuple(sorted({int(value) for value in user_ids}))
    if not ids:
        return ()
    db = _module('life', 'extensions').db
    Identity = _module('life', 'independent.models').LifeIdentity
    State = _module('life', 'core.access_models').UserWorkspaceAccessState
    User = _module('life', 'core.models').User
    remote_identities = _module('life', 'federation.identity').remote_identities
    pairs = db.session.execute(select(Identity.user_id, Identity.healthcare_identity_id, Identity.central_created_at,
        User.id.label('id'), User.created_at, User.email,
        func.coalesce(State.revision, 0).label('revision'))
        .join(User, User.id == Identity.user_id)
        .outerjoin(State, and_(State.user_id == Identity.user_id, State.workspace == 'life'))
        .where(Identity.user_id.in_(ids))).all()
    identities = sorted({int(row.healthcare_identity_id) for row in pairs})
    principals = {}
    try:
        for offset in range(0, len(identities), 1000):
            principals.update(remote_identities(identities[offset:offset + 1000]))
    except Exception as exc:
        current_app.logger.warning('Life recipient authorization pending: error_type=%s', type(exc).__name__)
        return ()
    authorized, explicit_only = [], []
    for row in pairs:
        principal = principals.get(int(row.healthcare_identity_id))
        if not principal or not principal.is_active or principal.access_status != 'ACTIVE':
            continue
        from apex_runtime.identity_binding import binding_problem
        if binding_problem(row,row,principal):
            continue
        if principal.is_admin:
            if 'flow_quality' in activities:
                if (getattr(principal, 'life_access_status', 'UNVERIFIED') == 'READY'
                        and int(getattr(principal, 'life_access_revision', -1)) == int(row.revision)):
                    explicit_only.append(int(row.user_id))
            else:
                authorized.append(int(row.user_id))
            continue
        if (not getattr(principal, 'life_access', False)
                or getattr(principal, 'life_access_status', 'UNVERIFIED') != 'READY'
                or int(getattr(principal, 'life_access_revision', -1)) != int(row.revision)):
            continue
        if getattr(principal, 'life_legacy_entitled', False):
            authorized.append(int(row.user_id))
        else:
            explicit_only.append(int(row.user_id))
    if explicit_only:
        predicates = [activity_user_condition('life', key, capability, include_legacy=False) for key in activities]
        if predicates:
            authorized.extend(int(value) for value in db.session.scalars(select(User.id)
                .where(User.id.in_(explicit_only), or_(*predicates))))
    return tuple(sorted(set(authorized)))


def exact_activity_permissions(user, workspace, activity):
    """Strict underlying activity check for services rejecting legacy aliases."""
    state = _live_state(user, workspace)
    if not state.get('active') or not state.get(workspace):
        return {'view': False, 'edit': False}
    if state.get('admin') and activity != 'stock_adjustment' and not (workspace=='life' and activity=='flow_quality'):
        return {'view': True, 'edit': True}
    caps = _row_capabilities(user, workspace)
    values = [_permissions(caps.get(key, {}).get(activity)) for key in _default_owners(workspace, activity)]
    return {'view': any(value['view'] for value in values), 'edit': any(value['edit'] for value in values)}


def table_source_endpoint(table_key, user=None, workspace=None):
    """Exact report family for layout metadata formerly sharing coarse keys."""
    key = str(table_key or '')
    if key == 'inventory.preview_commitments':
        choices = ('inventory.item_analysis', 'inventory.inventory_summary')
        if user is not None and workspace in WORKSPACES:
            current = _current_endpoint(workspace)
            ordered = (current, *choices) if current in choices else choices
            return next((endpoint for endpoint in ordered if endpoint_access(user, workspace, endpoint)), choices[0])
        return choices[0]
    for prefix, endpoint in (
        ('inventory.item_analysis', 'inventory.item_analysis'),
        ('inventory.analysis_preview_positions', 'inventory.item_analysis'),
        ('inventory.summary', 'inventory.inventory_summary'),
        ('inventory.inventory_summary', 'inventory.inventory_summary'),
        ('inventory.movement_', 'inventory.movement_history'),
        ('inventory.pending_allocation', 'inventory.pending_allocation'),
        ('inventory.direct_entry', 'inventory.add_receipt'),
        ('inventory.direct_receipt', 'inventory.add_receipt'),
        ('inventory.', 'inventory.list_inventory'),
        ('auto_allocation.', 'auto_allocation.hub'),
    ):
        if key.startswith(prefix):
            return endpoint
    return None
