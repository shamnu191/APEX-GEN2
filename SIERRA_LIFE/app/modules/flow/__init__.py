"""Factory operations, mounted only in the authenticated Sierra Life app."""
from urllib.parse import urlsplit
from flask import Blueprint, abort, flash, g, jsonify, redirect, request, url_for
from flask_login import login_required
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from ...extensions import db
from .common import profile, can, files, language, page_url, serialize, tr

bp = Blueprint('flow', __name__, url_prefix='/factory/flow', template_folder='templates')


@bp.before_request
@login_required
def authorize():
    if request.endpoint in ('flow.shipping_review','flow.shipping_dispatch','flow.master_bom_confirm'):
        # A lock wait must not occupy a web worker indefinitely. These are
        # local to this transaction; ordinary Factory workflows are unchanged.
        db.session.execute(text("SET LOCAL lock_timeout = '8s'"))
        db.session.execute(text("SET LOCAL statement_timeout = '30s'"))
    if request.method == 'POST' and request.endpoint not in (
            'flow.shipping_review', 'flow.master_bom_download', 'flow.master_bom_upload', 'flow.master_bom_review'):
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
    if getattr(g,'flow_dispatch_commit_started',False):
        return _uncertain_dispatch()
    db.session.rollback()
    message = str(exc) if isinstance(exc,ValueError) else tr(
        'This record conflicts with saved data. Reload the current balance and try again.',
        'يتعارض هذا السجل مع البيانات المحفوظة. أعد تحميل الرصيد وحاول مجدداً.')
    if request.is_json or request.accept_mimetypes.best=='application/json':
        state = {'committed':False} if request.endpoint in ('flow.shipping_review','flow.shipping_dispatch') else {}
        return jsonify(ok=False,error=message,message=message,**state),422
    flash(message,'danger')
    return back()


def _uncertain_dispatch():
    try:
        db.session.rollback()
    except Exception:
        db.session.remove()
    message = tr('The dispatch commit result could not be verified. It may already be saved. Retry the same confirmation and quantities to retrieve its result safely.',
                 'تعذر التحقق من نتيجة حفظ الإرسال وقد يكون محفوظاً بالفعل. أعد محاولة التأكيد والكميات نفسها لاسترجاع النتيجة بأمان.')
    return jsonify(ok=False,error=message,message=message,uncertain=True,retryable=True),503


@bp.errorhandler(OperationalError)
def dispatch_timeout(exc):
    if (request.endpoint == 'flow.master_bom_confirm' and
            getattr(exc.orig, 'sqlstate', None) in ('55P03', '57014', '40P01')):
        db.session.rollback()
        return jsonify(ok=False, error='The recipe is busy. Review the workbook again before saving.'), 409
    if (request.endpoint not in ('flow.shipping_review','flow.shipping_dispatch') or
            getattr(exc.orig,'sqlstate',None) not in ('55P03','57014')):
        raise exc
    if getattr(g,'flow_dispatch_commit_started',False):
        return _uncertain_dispatch()
    db.session.rollback()
    message = tr('Stock is busy or the live check timed out. No dispatch changes were saved. Retry this confirmation.',
                 'المخزون قيد الاستخدام أو انتهت مهلة التحقق. لم تُحفظ تغييرات الإرسال. أعد محاولة التأكيد.')
    return jsonify(ok=False,error=message,message=message,committed=False,retryable=True),409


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

from . import dispatch_selection, studio, direct
from . import bom_excel
