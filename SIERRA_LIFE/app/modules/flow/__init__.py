"""Factory operations, mounted only in the authenticated Sierra Life app."""
from urllib.parse import urlsplit
from flask import Blueprint, abort, flash, jsonify, redirect, request, url_for
from flask_login import login_required
from sqlalchemy.exc import IntegrityError
from ...extensions import db
from .common import profile, can, files, language, page_url, serialize, tr

bp = Blueprint('flow', __name__, url_prefix='/factory/flow', template_folder='templates')


@bp.before_request
@login_required
def authorize():
    if request.method == 'POST':
        serialize()


@bp.context_processor
def view_context():
    return dict(ff_layout=getattr(profile(),"layout",{}) or {},can=can, tr=tr, rtl=language()=='ar', files=files, page_url=page_url)


def back():
    ref = urlsplit(request.referrer or '')
    if ref.netloc == request.host and (ref.path.startswith(request.script_root + '/factory/') or ref.path==url_for('operations.order_tracking')):
        return redirect(ref.path + ('?' + ref.query if ref.query else ''),303)
    return redirect(url_for('home.dashboard'),303)


@bp.errorhandler(PermissionError)
def forbidden(exc):
    db.session.rollback()
    return jsonify(ok=False,error='Access denied.'),403


@bp.errorhandler(ValueError)
@bp.errorhandler(IntegrityError)
def invalid(exc):
    db.session.rollback()
    message = str(exc) if isinstance(exc,ValueError) else tr(
        'This record conflicts with saved data. Reload the current balance and try again.',
        'يتعارض هذا السجل مع البيانات المحفوظة. أعد تحميل الرصيد وحاول مجدداً.')
    if request.is_json or request.accept_mimetypes.best=='application/json':
        return jsonify(ok=False,error=message,message=message),422
    flash(message,'danger')
    return back()


from . import models, master_models, material_models, planning_models, production_models, shipping_models
from . import material_refresh
from . import bridge, catalog, masters, master_excel, materials, planning, production, shipping

from . import orders, access, dashboard, reports, order_units, delivery
from . import live

from . import sales
from . import schedule_lines

from . import order_review

from . import production_orders
from . import production_workspace
