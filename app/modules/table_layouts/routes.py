from flask import Blueprint, abort, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy.exc import ProgrammingError, IntegrityError
from app.extensions import db
from .registry import TABLE_REGISTRY
from .policy import LayoutError, LayoutConflict
from .services import can_manage, read_layouts, save_layout

bp=Blueprint('table_layouts',__name__,url_prefix='/ui/table-layouts',template_folder='templates')

@bp.after_request
def private_response(response):
    response.headers['Cache-Control']='no-store, private'
    return response

@bp.get('/')
@login_required
def manager():
    if not can_manage(current_user):abort(403)
    return render_template('table_layouts/manager.html',catalog=list(TABLE_REGISTRY.values()))

@bp.get('/config')
@login_required
def configuration():
    if not getattr(current_user,'is_active',False):abort(403)
    keys=list(dict.fromkeys(request.args.getlist('key')))
    if len(keys)>150 or any(len(key)>190 for key in keys):return jsonify(ok=False,error='Too many table keys.'),400
    try:
        layouts=read_layouts(keys,current_user)
        return jsonify(ok=True,layouts=layouts,definitions={key:TABLE_REGISTRY[key] for key in layouts},can_edit=can_manage(current_user))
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
