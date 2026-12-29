"""UI-only collapsible sections in the existing per-user preference store."""
from flask import Blueprint, current_app, request, jsonify, abort, g
from flask_login import current_user, login_required
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core import presentation_preferences as preferences
from SIERRA_HEALTHCARE.app.core.workspaces import workspace_url_for

bp=Blueprint('module_sections',__name__,url_prefix='/ui/module-sections')
EXTRA={'procurement.shortfall_orders','inventory.full_view','operations.full_view','operations.sales_approvals',
       'invoices.full_view','auto_allocation.drafts','expired_stock.index','expired_stock.add','tasks.list_tasks',
       'local_factory_receiving.local_orders','factory.dispatches','factory.dispatch','ready_to_ship.index','ready_to_ship.list_ready',
       'procurement_ready.index','procurement_ready.list_ready','operations.delivery_schedule'}

def page_key():
    from SIERRA_HEALTHCARE.app.core.side_cards import CATALOG
    endpoint=request.endpoint or ''
    if endpoint not in set(CATALOG)|EXTRA:return None
    view=request.args.get('tab','')
    if view and len(view)<=50 and all(c.isalnum() or c in '_-' for c in view):endpoint+='::'+view
    return endpoint

def configuration(key):
    saved=preferences.read(current_user,'sections',key)
    return {'key':key,'summary':saved.get('summary') is True,'filters':saved.get('filters', key == 'expired_stock.add') is True,
            'version':saved.get('version',0),'save_url':workspace_url_for('module_sections.update',key=key)}

@bp.post('/<path:key>')
@login_required
def update(key):
    from SIERRA_HEALTHCARE.app.core.side_cards import CATALOG
    endpoint=key.split('::')[0]
    if endpoint not in set(CATALOG)|EXTRA or len(key)>150 or current_user.must_change_password:abort(403)
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)-{'summary','filters','version'}:abort(400)
    changes={k:v for k,v in data.items() if k in {'summary','filters'}}
    if not changes or any(type(v) is not bool for v in changes.values()):abort(400)
    current=configuration(key)
    try:
        preferences.save(current_user,'sections',key,{k:changes.get(k,current[k]) for k in ('summary','filters')},data.get('version'))
        db.session.commit();return jsonify(ok=True,configuration=configuration(key))
    except preferences.PreferenceConflict as exc:
        db.session.rollback();g.pop(f'presentation_preferences_{current_user.id}',None);return jsonify(ok=False,message=str(exc),configuration=configuration(key)),409

def install(app):
    app.register_blueprint(bp)
    @app.context_processor
    def context():
        key=page_key() if current_user.is_authenticated else None
        return {'module_section_configuration':configuration(key) if key else None}
