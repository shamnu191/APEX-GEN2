from flask import Blueprint, abort, current_app, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy.exc import ProgrammingError, IntegrityError
from SIERRA_HEALTHCARE.app.extensions import db
from .registry import TABLE_REGISTRY
from .source_text import SourceTextError
from .policy import DefinitionUnavailable, LayoutError, LayoutConflict
from .services import can_manage, can_read, read_layouts, save_layout
from .personal_services import catalog_status, personal_catalog, permitted_definition, read_personal_layouts, require_active_user, save_personal_layout
from .personal_policy import SCHEMA_VERSION
from .invoice_preferences import table_invoice_view, validated_invoice_view

bp=Blueprint('table_layouts',__name__,url_prefix='/ui/table-layouts',template_folder='templates')

@bp.after_request
def private_response(response):
    response.headers['Cache-Control']='no-store, private'
    # Presentation-only responses may use the browser's private HTTP cache.
    # The existing route always resolves live user/table permissions before
    # comparing the representation. A 304 is never an authorization shortcut.
    if (request.endpoint in {'table_layouts.configuration','table_layouts.personal_configuration'}
            and request.method == 'GET' and response.status_code == 200 and response.is_json):
        from hashlib import sha256
        from flask import g
        scope = (g.get('apex_verified_identity'), current_app.config.get('APPLICATION_WORKSPACE'),
                 str(current_user.id), getattr(current_user, 'auth_version', None))
        tag = sha256(repr(scope).encode() + response.get_data()).hexdigest()
        response.headers['Cache-Control']='private, no-cache, must-revalidate'
        response.vary.add('Cookie')
        response.set_etag(tag)
        response.make_conditional(request)
    return response

@bp.get('/')
@login_required
def manager():
    if not can_manage(current_user):abort(403)
    try:
        catalog = personal_catalog(current_user)
    except LayoutError as exc:
        abort(503, description=str(exc))
    return render_template('table_layouts/manager.html', catalog=catalog, catalog_status=catalog_status())

@bp.get('/config')
@login_required
def configuration():
    if not getattr(current_user,'is_active',False):abort(403)
    keys=list(dict.fromkeys(request.args.getlist('key')))
    if len(keys)>150 or any(len(key)>190 for key in keys):return jsonify(ok=False,error='Too many table keys.'),400
    try:
        layouts=read_layouts(keys,current_user)
        definitions = {key: permitted_definition(key, current_user) for key in layouts}
        status = catalog_status()
        unavailable = [issue['table_key'] for issue in status['issues'] if issue['table_key'] in keys]
        if not layouts and unavailable:
            return jsonify(ok=False,error='The requested table definitions are temporarily unavailable.',
                           layouts=layouts,definitions=definitions,unavailable_keys=unavailable,catalog_status=status),503
        return jsonify(ok=True,layouts=layouts,definitions=definitions,can_edit=can_manage(current_user),
                       unavailable_keys=unavailable,catalog_status=status,registry_revision=TABLE_REGISTRY.revision)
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
    except DefinitionUnavailable as exc:
        db.session.rollback();return jsonify(ok=False,error=str(exc),catalog_status=catalog_status()),503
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
    except LayoutError as exc:
        abort(503, description=str(exc))
    return render_template('table_layouts/personal.html', catalog=catalog, catalog_status=catalog_status())


@bp.get('/personal/catalog')
@login_required
def personal_catalog_api():
    try:
        return jsonify(ok=True, catalog=personal_catalog(current_user), catalog_status=catalog_status(),
                       schema_version=SCHEMA_VERSION, registry_revision=TABLE_REGISTRY.revision)
    except PermissionError:
        abort(403)
    except LayoutError as exc:
        return jsonify(ok=False, error=str(exc), catalog_status=catalog_status()), 503


@bp.get('/personal/designer/<path:table_key>')
@login_required
def personal_designer(table_key):
    try:
        definition = permitted_definition(table_key, current_user)
    except PermissionError:
        abort(403)
    except DefinitionUnavailable as exc:
        abort(503, description=str(exc))
    except LayoutError:
        abort(404)
    try:
        invoice_view = table_invoice_view(table_key, request.args.get('invoice_view'))
    except LayoutError as exc:
        abort(400, description=str(exc))
    return render_template('table_layouts/personal_designer.html', definition=definition, table_key=table_key,
                           invoice_view=invoice_view)


@bp.get('/personal/preview/<path:table_key>')
@login_required
def personal_preview(table_key):
    try:
        definition = permitted_definition(table_key, current_user)
    except PermissionError:
        abort(403)
    except DefinitionUnavailable as exc:
        abort(503, description=str(exc))
    except LayoutError:
        abort(404)
    from .preview_services import document_data
    from .preview_assets import stylesheets
    try:
        invoice_view = table_invoice_view(table_key, request.args.get('invoice_view'))
    except LayoutError as exc:
        abort(400, description=str(exc))
    try:
        data = document_data(definition, request.args.get('context'))
        data['invoice_view'] = invoice_view
        context = data['context']
        assets = stylesheets(context['blueprint'], context['endpoint'], context.get('templates', ()))
    except LayoutError:
        abort(404)
    except SourceTextError as error:
        current_app.logger.error('Table preview source unavailable: %s', error)
        abort(503, description='This table preview is temporarily unavailable because an application source could not be read.')
    return render_template('table_layouts/preview_frame.html', preview=data, stylesheets=assets,
                           component_scripts=context.get('scripts', ()))


@bp.get('/personal/config')
@login_required
def personal_configuration():
    keys = list(dict.fromkeys(request.args.getlist('key')))
    if len(keys) > 150 or any(len(key) > 190 for key in keys):
        return jsonify(ok=False, error='Too many table keys.'), 400
    try:
        result = read_personal_layouts(keys, current_user,
                       invoice_view=validated_invoice_view(request.args.get('invoice_view')))
        if not result['definitions'] and result['unavailable_keys']:
            return jsonify(ok=False, error='The requested table definitions are temporarily unavailable.', **result), 503
        return jsonify(ok=True, **result)
    except PermissionError:
        abort(403)
    except LayoutError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    except ProgrammingError:
        db.session.rollback()
        return jsonify(ok=False, error='Table Designer preferences require the current 20261103_0131_designer schema. Default table styling remains active.'), 503


def _save_personal(table_key, *, reset=False):
    try:
        result = save_personal_layout(table_key, request.get_json(silent=True), current_user, reset=reset,
                                     invoice_view=request.args.get('invoice_view'))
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
    except DefinitionUnavailable as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), catalog_status=catalog_status()), 503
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
