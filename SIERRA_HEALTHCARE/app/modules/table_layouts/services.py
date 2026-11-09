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
from .policy import LayoutError, LayoutConflict, validate_configuration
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
    # Admin authority applies within an entitled workspace, never before it.
    if not workspace_can_read_table(user, definition.get('key')): return False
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
    return not keys or any(module_permissions(user,key).view for key in keys)


def serialize(layout, table_key=None):
    return {'table_key':layout.table_key if layout else table_key,'version':int(layout.version) if layout else 0,
        'columns':{c.column_key:{'width':c.width,'body_alignment':c.body_alignment,'header_alignment':c.header_alignment}
                   for c in layout.columns} if layout else {}}


def read_layouts(keys,user):
    authorized=[key for key in keys if key in TABLE_REGISTRY and can_read(user,TABLE_REGISTRY[key])]
    rows=db.session.execute(select(TableLayout).options(selectinload(TableLayout.columns))
        .where(TableLayout.table_key.in_(authorized))).scalars() if authorized else []
    by_key={row.table_key:row for row in rows}
    result = {key:serialize(by_key.get(key),key) for key in authorized}
    # The legacy global-default read endpoint remains available, but it cannot
    # disclose forbidden column settings when called directly by a Sales user.
    if not can_manage(user):
        from .personal_services import permitted_definition
        for key, layout in result.items():
            permitted = {column['key'] for column in permitted_definition(key, user)['columns']}
            layout['columns'] = {column: values for column, values in layout['columns'].items() if column in permitted}
    return result


def save_layout(table_key,payload,actor):
    if not can_manage(actor):raise PermissionError('Admin table-customization permission required.')
    definition = TABLE_REGISTRY.get(table_key)
    if definition is None:raise LayoutError('Unknown table identity.')
    if not can_read(actor, definition):raise PermissionError('This table is not available in the current workspace.')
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
