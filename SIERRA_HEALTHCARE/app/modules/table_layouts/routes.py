from flask import Blueprint, abort, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy.exc import ProgrammingError, IntegrityError
from SIERRA_HEALTHCARE.app.extensions import db
from .registry import TABLE_REGISTRY
from .policy import LayoutError, LayoutConflict
from .services import can_manage, can_read, read_layouts, save_layout
from .personal_services import personal_catalog, permitted_definition, read_personal_layouts, require_active_user, save_personal_layout
from .personal_policy import SCHEMA_VERSION

bp=Blueprint('table_layouts',__name__,url_prefix='/ui/table-layouts',template_folder='templates')

@bp.after_request
def private_response(response):
    response.headers['Cache-Control']='no-store, private'
    return response

@bp.get('/')
@login_required
def manager():
    if not can_manage(current_user):abort(403)
    return render_template('table_layouts/manager.html',
        catalog=[definition for definition in TABLE_REGISTRY.values() if can_read(current_user, definition)])

@bp.get('/config')
@login_required
def configuration():
    if not getattr(current_user,'is_active',False):abort(403)
    keys=list(dict.fromkeys(request.args.getlist('key')))
    if len(keys)>150 or any(len(key)>190 for key in keys):return jsonify(ok=False,error='Too many table keys.'),400
    try:
        layouts=read_layouts(keys,current_user)
        definitions = {key: TABLE_REGISTRY[key] if can_manage(current_user) else permitted_definition(key, current_user) for key in layouts}
        return jsonify(ok=True,layouts=layouts,definitions=definitions,can_edit=can_manage(current_user))
    except ProgrammingError:
        db.session.rollback()
        return jsonify(ok=False,error='Global table layout schema 20261024_0096 is not installed. Default table styling remains active; no schema changes were attempted.'),503

@bp.post('/<path:table_key>')
@login_required
def update(table_key):
    if not can_manage(current_user):abort(403)
    try:
        result=save_layout(table_key,request.get_json(silent=True),current_user)
        db.session.commit()
        return jsonify(ok=True,layout=result,message='Global table layout saved for all authorized users.')
    except PermissionError:
        db.session.rollback();abort(403)
    except LayoutConflict as exc:
        db.session.rollback();return jsonify(ok=False,error=str(exc)),409
    except LayoutError as exc:
        db.session.rollback();return jsonify(ok=False,error=str(exc)),400
    except ProgrammingError:
        db.session.rollback();return jsonify(ok=False,error='Table Layout Manager requires migration 20261024_0096. No layout was saved.'),503
    except IntegrityError:
        db.session.rollback();return jsonify(ok=False,error='The layout changed concurrently or failed validation. Reload and retry.'),409
    except Exception:
        db.session.rollback();raise


@bp.get('/personal')
@login_required
def personal_manager():
    try:
        require_active_user(current_user)
        catalog = personal_catalog(current_user)
    except PermissionError:
        abort(403)
    return render_template('table_layouts/personal.html', catalog=catalog)


@bp.get('/personal/catalog')
@login_required
def personal_catalog_api():
    try:
        return jsonify(ok=True, catalog=personal_catalog(current_user), schema_version=SCHEMA_VERSION)
    except PermissionError:
        abort(403)


@bp.get('/personal/designer/<path:table_key>')
@login_required
def personal_designer(table_key):
    try:
        definition = permitted_definition(table_key, current_user)
    except PermissionError:
        abort(403)
    except LayoutError:
        abort(404)
    return render_template('table_layouts/personal_designer.html', definition=definition, table_key=table_key)


@bp.get('/personal/config')
@login_required
def personal_configuration():
    keys = list(dict.fromkeys(request.args.getlist('key')))
    if len(keys) > 150 or any(len(key) > 190 for key in keys):
        return jsonify(ok=False, error='Too many table keys.'), 400
    try:
        return jsonify(ok=True, **read_personal_layouts(keys, current_user))
    except PermissionError:
        abort(403)
    except ProgrammingError:
        db.session.rollback()
        return jsonify(ok=False, error='Table Designer preferences require the current 20261103_0131_designer schema. Default table styling remains active.'), 503


def _save_personal(table_key, *, reset=False):
    try:
        result = save_personal_layout(table_key, request.get_json(silent=True), current_user, reset=reset)
        db.session.commit()
        return jsonify(ok=True, layout=result['layouts'][table_key], personal_layout=result['personal_layouts'][table_key],
                       definition=result['definitions'][table_key],
                       message='Your default table appearance was restored.' if reset else 'Your personal table layout was saved.')
    except PermissionError:
        db.session.rollback()
        abort(403)
    except LayoutConflict as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 409
    except LayoutError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 400
    except ProgrammingError:
        db.session.rollback()
        return jsonify(ok=False, error='Table Designer preferences require the current 20261103_0131_designer schema. No layout was saved.'), 503
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False, error='Your personal layout changed concurrently or failed validation. Reload and retry.'), 409
    except Exception:
        db.session.rollback()
        raise


@bp.post('/personal/<path:table_key>')
@login_required
def personal_update(table_key):
    return _save_personal(table_key)


@bp.post('/personal/<path:table_key>/reset')
@login_required
def personal_reset(table_key):
    return _save_personal(table_key, reset=True)
