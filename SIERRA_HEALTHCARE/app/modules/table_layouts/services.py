from __future__ import annotations
import hashlib
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.workspaces import access_state, current_workspace, workspace_entitled
from .models import TableLayout, TableLayoutColumn
from .policy import DefinitionUnavailable, LayoutError, LayoutConflict, validate_configuration
from .registry import TABLE_REGISTRY
from .workspace_scope import workspace_can_read_table


def can_manage(user):
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    from flask import g,has_request_context
    if WORKSPACE == "life":
        return bool(has_request_context() and getattr(g,"central_settings_actor_id",None)==user.id)
    return bool(workspace_entitled(user, current_workspace()) and access_state(user)['admin']
        and module_permissions(user,'admin_table_layouts').edit)


def can_read(user, definition):
    from apex_runtime.submodule_access import table_source_endpoint, endpoint_access, endpoint_context
    endpoint = table_source_endpoint(definition.get('key'), user, current_workspace())
    if endpoint:
        workspace = current_workspace()
        if not endpoint_access(user, workspace, endpoint):
            return False
        with endpoint_context(workspace, endpoint):
            return _can_read(user, definition)
    return _can_read(user, definition)


def _can_read(user, definition):
    # Admin authority applies within an entitled workspace, never before it.
    if not workspace_can_read_table(user, definition.get('key')): return False
    if definition.get('key') in {'operations.opening_reconciliation', 'operations.opening_invoice_matches',
                                'operations.import_comparison', 'operations.import_history'}:
        # These tools share the operational import/reconciliation route's
        # edit capability and its explicit exclusion of restricted Sales roles.
        from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
        if not module_permissions(user, 'operations_order_tracking').edit or scope_for_user(user).restricted:
            return False
    if definition.get('key') == 'auto_allocation.direct_allocations':
        from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
        if scope_for_user(user).restricted or not module_permissions(user, 'operations_booked_qty').view:
            return False
    if definition.get('key') == 'delivery_requests.approval_changes':
        # The shared history component can be reached by its requester or by
        # an approver with both approval and history access. Per-request row
        # ownership and scope remain enforced by the operational service.
        requester = module_permissions(user, 'operations_delivery_request').view
        approver = (module_permissions(user, 'delivery_request_approval').view
                    and module_permissions(user, 'delivery_request_approval_history').view)
        if not (requester or approver):
            return False
    if definition.get('key') in {'delivery_requests.approval_editor_lines', 'delivery_requests.candidate_pos',
                                'delivery_requests.candidate_areas', 'delivery_requests.candidate_lines',
                                'delivery_requests.candidate_items'}:
        approver = (module_permissions(user, 'delivery_request_approval').view
                    and module_permissions(user, 'delivery_request_approval_edit').edit)
        requester = (module_permissions(user, 'operations_order_tracking').view
                     and (module_permissions(user, 'operations_delivery_request').edit
                          or module_permissions(user, 'operations_order_tracking').edit))
        if not (requester or approver):
            return False
    if definition.get('key') == 'delivery_requests.request_review':
        if not (module_permissions(user, 'operations_order_tracking').view
                and (module_permissions(user, 'operations_order_tracking').edit
                     or module_permissions(user, 'operations_delivery_request').edit)):
            return False
    if definition.get('key') in {'warehouse_map.management_holdings', 'warehouse_map.management_damage',
                                'warehouse_map.management_aisle'}:
        if not module_permissions(user, 'warehouse_map').view:
            return False
        capability = {'warehouse_map.management_holdings': 'warehouse_stock_holdings',
                      'warehouse_map.management_damage': 'damage_reports'}.get(definition['key'])
        if capability and not module_permissions(user, capability).view:
            return False
    if definition.get('key') == 'procurement.ready_order_selection':
        if not (module_permissions(user, 'procurement_ready_to_ship').view
                and module_permissions(user, 'procurement_ready_stage').edit):
            return False
        from SIERRA_HEALTHCARE.app.modules.procurement.ready_service import require_actor
        try:
            require_actor(user, 'stage')
        except PermissionError:
            return False
    if current_workspace() == 'healthcare' and access_state(user)['admin']: return True
    if definition.get('admin_only') and not (current_workspace() == 'life' and user.is_admin):return False
    if str(definition.get('key', '')).startswith('procurement.ready_'):
        if current_workspace() == 'life':
            capability = 'edit' if definition['key'] in {'procurement.ready_stage', 'procurement.ready_dispatch', 'procurement.ready_review'} else 'view'
            if getattr(module_permissions(user, 'factory_confirmed_orders'), capability): return True
        if not module_permissions(user, 'procurement_ready_to_ship').view:
            return False
        if definition['key'] == 'procurement.ready_stage' and not module_permissions(user, 'procurement_open_orders').edit:
            return False
        if definition['key'] == 'procurement.ready_dispatch' and not (
                module_permissions(user, 'procurement_open_orders').edit or module_permissions(user, 'factory_confirmed_orders').edit):
            return False
    if definition.get('access_rules'):
        return any(getattr(module_permissions(user, key), capability, False)
                   for key, capability in definition['access_rules'])
    keys=definition.get('permissions') or []
    return bool(definition.get('self_service')) if not keys else any(module_permissions(user,key).view for key in keys)


def serialize(layout, table_key=None):
    return {'table_key':layout.table_key if layout else table_key,'version':int(layout.version) if layout else 0,
        'columns':{c.column_key:{'width':c.width,'body_alignment':c.body_alignment,'header_alignment':c.header_alignment}
                   for c in layout.columns} if layout else {}}


def read_layouts(keys,user):
    authorized=[key for key in keys if key in TABLE_REGISTRY and can_read(user,TABLE_REGISTRY[key])]
    from .personal_services import permitted_definition
    definitions = {}
    for key in authorized:
        try:
            definitions[key] = permitted_definition(key, user)
        except DefinitionUnavailable:
            continue
    authorized = list(definitions)
    rows=db.session.execute(select(TableLayout).options(selectinload(TableLayout.columns))
        .where(TableLayout.table_key.in_(authorized))).scalars() if authorized else []
    by_key={row.table_key:row for row in rows}
    result = {key:serialize(by_key.get(key),key) for key in authorized}
    for key, layout in result.items():
        current_columns = {column['key'] for column in definitions[key]['columns']}
        layout['columns'] = {column: settings for column, settings in layout['columns'].items() if column in current_columns}
        layout['registry_revision'] = TABLE_REGISTRY.revision
    # The legacy global-default read endpoint remains available, but it cannot
    # disclose forbidden column settings when called directly by a Sales user.
    if not can_manage(user):
        for key, layout in result.items():
            permitted = {column['key'] for column in definitions[key]['columns']}
            layout['columns'] = {column: values for column, values in layout['columns'].items() if column in permitted}
    return result


def save_layout(table_key,payload,actor):
    if not can_manage(actor):raise PermissionError('Admin table-customization permission required.')
    definition = TABLE_REGISTRY.get(table_key)
    if definition is None:raise LayoutError('Unknown table identity.')
    if not can_read(actor, definition):raise PermissionError('This table is not available in the current workspace.')
    # Reject the same unavailable current definition as catalog/config reads
    # before acquiring a write lock or changing any saved global preference.
    from .personal_services import permitted_definition
    permitted_definition(table_key, actor)
    expected,columns=validate_configuration(table_key,payload)
    lock_key=int.from_bytes(hashlib.sha256(('apex.table-layout:'+table_key).encode()).digest()[:8],'big',signed=True)
    db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':lock_key})
    row=db.session.execute(select(TableLayout).options(selectinload(TableLayout.columns))
        .where(TableLayout.table_key==table_key).with_for_update(of=TableLayout)
        .execution_options(populate_existing=True)).scalar_one_or_none()
    before=serialize(row,table_key)
    if before['version']!=expected:
        raise LayoutConflict('Another Admin changed this table layout. Reload the saved layout before editing; your preview has not been saved.')
    if before['columns']==columns:return before
    if row is None:
        row=TableLayout(table_key=table_key,version=1,configured_by_user_id=actor.id)
        db.session.add(row);db.session.flush()
    else:
        row.version+=1;row.configured_by_user_id=actor.id;row.updated_at=utcnow()
    by_key={c.column_key:c for c in row.columns}
    for key,child in list(by_key.items()):
        if key not in columns: row.columns.remove(child)
    for key,values in columns.items():
        child=by_key.get(key)
        if child is None:
            child=TableLayoutColumn(column_key=key,**values);row.columns.append(child)
        else:
            for field,value in values.items():setattr(child,field,value)
            child.updated_at=utcnow()
    db.session.flush()
    result=serialize(row)
    add_audit_event(module='table_layouts',action='TABLE_LAYOUT_SAVED' if columns else 'TABLE_LAYOUT_RESET',
        entity_type='TableLayout',entity_id=row.id,reference=str(row.id),actor_id=actor.id,
        summary=f"Global display layout updated for {TABLE_REGISTRY[table_key]['label']}.",
        metadata={'table_key':table_key,'before':before,'after':result})
    # Caller commits once, including the presentation audit.
    return result
