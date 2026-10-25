from __future__ import annotations
import hashlib
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload
from app.extensions import db
from app.core.audit import add_audit_event
from app.core.security import module_permissions
from app.core.timezone import utcnow
from .models import TableLayout, TableLayoutColumn
from .policy import LayoutError, LayoutConflict, validate_configuration
from .registry import TABLE_REGISTRY


def can_manage(user):
    return bool(getattr(user,'is_authenticated',False) and getattr(user,'is_active',False)
        and getattr(user,'is_admin',False) and module_permissions(user,'admin_table_layouts').edit)


def can_read(user, definition):
    if not getattr(user,'is_authenticated',False) or not getattr(user,'is_active',False): return False
    if getattr(user,'is_admin',False): return True
    if definition.get('admin_only'):return False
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
    return {key:serialize(by_key.get(key),key) for key in authorized}


def save_layout(table_key,payload,actor):
    if not can_manage(actor):raise PermissionError('Admin table-customization permission required.')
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
