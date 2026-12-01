"""Reviewed presentation settings, invoked only by central Admin service requests."""
from flask import g
from sqlalchemy import select,text
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import MultiDict
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.modules.admin.routes import _navigation_new_label
from .transport import RemoteError

def actor_for(payload):
    from .api import require_central_admin
    from SIERRA_HEALTHCARE.app.independent.identity import local_actor,project_shared_administrator
    from .identity import state
    admin,_=require_central_admin({**payload,'identity_id':payload.get('admin_id')})
    actor=local_actor(db.session,admin);db.session.flush()
    g.shared_identity=admin;g.shared_identity_access={**state(admin),'life':True};g.life_actor_id=actor.id;g.business_database='life'
    db.session.info['shared_administrator_id']=actor.id
    project_shared_administrator(actor)
    g.central_settings_actor_id=actor.id
    return actor

def operate_settings(operation,payload):
    actor=actor_for(payload)
    if operation=='control/navigation/read':
        from SIERRA_HEALTHCARE.app.core.navigation import authorized_navigation
        from SIERRA_HEALTHCARE.app.core.navigation_models import NavigationMainOverride,NavigationSubOverride
        return {'modules':authorized_navigation(actor),
            'main_overrides':list(db.session.scalars(select(NavigationMainOverride.module_key))),
            'sub_overrides':list(db.session.scalars(select(NavigationSubOverride.submodule_key)))}
    if operation=='control/navigation/write':
        values=payload.get('form')
        if not isinstance(values,dict) or len(values)>10 or any(not isinstance(v,list) or len(v)>200 or any(not isinstance(x,str) or len(x)>300 for x in v) for v in values.values()):raise RemoteError('Invalid navigation form.',400)
        return update_navigation(MultiDict((k,x) for k,v in values.items() for x in v),actor)
    from SIERRA_HEALTHCARE.app.modules.table_layouts.registry import TABLE_REGISTRY
    from SIERRA_HEALTHCARE.app.modules.table_layouts.services import can_read,read_layouts,save_layout
    from SIERRA_HEALTHCARE.app.modules.table_layouts.policy import DefinitionUnavailable,LayoutError,LayoutConflict
    from SIERRA_HEALTHCARE.app.modules.table_layouts.personal_services import personal_catalog,permitted_definition,catalog_status
    if operation=='control/tables/catalog':
        try:return {'catalog':personal_catalog(actor),'catalog_status':catalog_status()}
        except LayoutError as exc:raise RemoteError(str(exc),503)
    if operation=='control/tables/read':
        keys=payload.get('keys',[])
        if not isinstance(keys,list) or len(keys)>150 or any(not isinstance(k,str) or len(k)>190 for k in keys):raise RemoteError('Invalid table keys.',400)
        layouts=read_layouts(keys,actor)
        status=catalog_status()
        unavailable=[issue['table_key'] for issue in status['issues'] if issue['table_key'] in keys]
        if not layouts and unavailable:raise RemoteError('The requested table definitions are temporarily unavailable.',503)
        return {'ok':True,'layouts':layouts,'definitions':{k:permitted_definition(k,actor) for k in layouts},
                'can_edit':True,'catalog_status':status,'unavailable_keys':unavailable}
    if operation=='control/tables/write':
        try:result=save_layout(payload.get('key'),payload.get('layout'),actor);db.session.commit();return {'ok':True,'layout':result,'message':'Sierra Life global table layout saved.'}
        except PermissionError:raise RemoteError('This table is not available for Sierra Life.',403)
        except LayoutConflict as exc:raise RemoteError(str(exc),409)
        except DefinitionUnavailable as exc:raise RemoteError(str(exc),503)
        except LayoutError as exc:raise RemoteError(str(exc),400)
    raise RemoteError('Unknown central settings operation.',404)

def update_navigation(form, actor):
    from SIERRA_HEALTHCARE.app.core.navigation import module_workspace_keys, workspace_module_definitions
    from SIERRA_HEALTHCARE.app.core.workspaces import workspace_url_for
    from SIERRA_HEALTHCARE.app.core.navigation_models import NavigationMainOverride, NavigationSubOverride
    definitions = workspace_module_definitions()
    action = form.get("action", "").strip()
    key = form.get("key", "").strip()
    main_defs = {m.key: m for m in definitions}
    # The internal shortcut key is generated only from immutable registry metadata.
    sub_defs = {f"{m.key}::{l.key or l.candidates[0][1]}": (m, l) for m in definitions for l in m.links}
    selected = form.get("selected_module", "inventory")
    try:
        # Serialize competing Admin edits; PostgreSQL transaction-scoped advisory lock.
        db.session.execute(text("SELECT pg_advisory_xact_lock(2026101601)"))
        if action in {"reorder_main", "reset_main_order"}:
            base_order = [definition.key for definition in sorted(definitions, key=lambda m:m.launcher_order)]
            if action == "reorder_main":
                ordered = form.getlist("ordered_main_keys")
                if len(ordered) != len(base_order) or len(set(ordered)) != len(base_order) or set(ordered) != set(base_order):
                    raise ValueError("Main Module selection changed. Reload and retry.")
            else:
                ordered = base_order
            previous = [r.module_key for r in db.session.execute(select(NavigationMainOverride).where(
                NavigationMainOverride.sort_order_override.is_not(None)).order_by(NavigationMainOverride.sort_order_override)).scalars()]
            for position, module_key in enumerate(ordered, 1):
                existing = db.session.execute(select(NavigationMainOverride).where(
                    NavigationMainOverride.module_key == module_key).with_for_update()).scalar_one_or_none()
                if existing is None and action == "reorder_main":
                    existing = NavigationMainOverride(module_key=module_key, updated_by_user_id=actor.id)
                    db.session.add(existing)
                if existing is not None:
                    existing.sort_order_override = position * 10 if action == "reorder_main" else None
                    existing.updated_by_user_id = actor.id
                    if action == "reset_main_order" and not existing.display_name_override:
                        db.session.delete(existing)
            key = "main_module_order"
            new = ordered if action == "reorder_main" else None
        elif action == "reorder_children":
            from SIERRA_HEALTHCARE.app.core.navigation import authorized_navigation
            if selected not in main_defs:
                raise ValueError("Unknown main module.")
            current = next((m for m in authorized_navigation(actor) if m["key"] == selected), None)
            existing_keys = [l["key"] for l in (current["links"] if current else ()) if not l.get("protected")]
            ordered = form.getlist("ordered_keys")
            if len(ordered) != len(existing_keys) or len(ordered) != len(set(ordered)) or set(ordered) != set(existing_keys):
                raise ValueError("Submodule selection changed. Reload the page and retry.")
            previous = existing_keys
            new = ordered
            for position, child_key in enumerate(ordered, 1):
                override = db.session.execute(select(NavigationSubOverride).where(NavigationSubOverride.submodule_key == child_key).with_for_update()).scalar_one_or_none()
                if override is None:
                    override = NavigationSubOverride(submodule_key=child_key, updated_by_user_id=actor.id)
                    db.session.add(override)
                override.sort_order_override = position * 10
                override.updated_by_user_id = actor.id
            key = selected
        elif action in {"rename_main", "reset_main"}:
            if key not in main_defs:
                raise ValueError("Unknown main module.")
            existing = db.session.execute(select(NavigationMainOverride).where(NavigationMainOverride.module_key == key).with_for_update()).scalar_one_or_none()
            previous = existing.display_name_override if existing else None
            if action == "reset_main":
                if existing:
                    if existing.sort_order_override is None: db.session.delete(existing)
                    else: existing.display_name_override = None
                new = None
            else:
                new = _navigation_new_label(form.get("display_name"))
                if new == main_defs[key].name:
                    if existing:
                        if existing.sort_order_override is None: db.session.delete(existing)
                        else: existing.display_name_override = None
                    new = None
                elif existing:
                    existing.display_name_override = new
                    existing.updated_by_user_id = actor.id
                else:
                    db.session.add(NavigationMainOverride(module_key=key, display_name_override=new, updated_by_user_id=actor.id))
        elif action in {"rename_child", "move_child", "reset_child"}:
            if key not in sub_defs:
                raise ValueError("Unknown submodule.")
            module, link = sub_defs[key]
            existing = db.session.execute(select(NavigationSubOverride).where(NavigationSubOverride.submodule_key == key).with_for_update()).scalar_one_or_none()
            previous = {"label": existing.display_name_override, "parent": existing.parent_module_key_override} if existing else None
            if action == "reset_child":
                if existing:
                    db.session.delete(existing)
                new = None
            else:
                display = existing.display_name_override if existing else None
                parent = existing.parent_module_key_override if existing else None
                if action == "rename_child":
                    display = _navigation_new_label(form.get("display_name"))
                    if display == link.label:
                        display = None
                else:
                    from SIERRA_HEALTHCARE.app.core.navigation import authorized_navigation
                    destination = form.get("parent_key", "").strip()
                    if destination not in main_defs:
                        raise ValueError("Unknown destination main module.")
                    if frozenset(main_defs[destination].workspaces) != module_workspace_keys(key):
                        raise ValueError("Pages must stay within their original workspace scope.")
                    dest_nav = next((m for m in authorized_navigation(actor) if m["key"] == destination), None)
                    dest_orders = [int(child.get("sort_order", 0)) for child in (dest_nav["links"] if dest_nav else ()) if child["key"] != key]
                    appended_order = max([0] + dest_orders) + 10
                    parent = destination
                    if parent == ("shipments" if key == "procurement::shipments.upcoming_shipments" else module.key):
                        parent = None
                order = (appended_order if action == "move_child" else (existing.sort_order_override if existing else None))
                new = {"label": display, "parent": parent, "sort_order": order}
                if not display and not parent and order is None:
                    if existing:
                        db.session.delete(existing)
                elif existing:
                    existing.display_name_override = display
                    existing.parent_module_key_override = parent
                    existing.sort_order_override = order
                    existing.updated_by_user_id = actor.id
                else:
                    db.session.add(NavigationSubOverride(submodule_key=key, display_name_override=display,
                        parent_module_key_override=parent, sort_order_override=order, updated_by_user_id=actor.id))
        else:
            raise ValueError("Unknown navigation modification.")
        add_audit_event(module="admin", action="navigation_" + action,
            summary=f"Navigation {action.replace('_', ' ')}: {key}", actor_id=actor.id,
            entity_type="navigation_configuration", metadata={"stable_key": key, "before": previous, "after": new})
        db.session.commit()
        return {"ok":True,"selected":selected}
    except (ValueError, IntegrityError) as exc:
        db.session.rollback()
        raise RemoteError(str(exc) if isinstance(exc,ValueError) else "Navigation changed concurrently. Reload and retry.",409)

