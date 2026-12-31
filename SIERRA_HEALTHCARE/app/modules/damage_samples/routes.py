"""Healthcare Damage and Samples register, split review and decisions."""
from functools import wraps

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import lazyload, selectinload

from ...extensions import db
from ...core.models import User
from ...core.timezone import format_business_datetime
from ..items.models import Item
from ..inventory.models import InventoryReceipt as Receipt, StockActivity
from ..locations.models import Location
from ..warehouses.models import Warehouse
from ..stock_adjustment import services as stock
from .models import DamageSample as Record, DamageSampleLine as Line
from . import services as service, shelf, shelf_reads

bp = Blueprint('damage_samples', __name__, url_prefix='/inventory/damage-samples', template_folder='templates')


@bp.before_request
@login_required
def protect():
    capability = 'view' if request.endpoint in (
        'damage_samples.index', 'damage_samples.detail', 'damage_samples.shelf_record', 'damage_samples.shelf_list') else 'edit'
    grants = service.grants(current_user)
    if not grants['view'] or not grants[capability]:
        abort(403)


@bp.after_request
def private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def show(mode, **context):
    return render_template('damage_samples/index.html', mode=mode, labels=service.LABELS,
        stamp=format_business_datetime, can_edit=service.grants(current_user)['edit'], **context)


@bp.get('/')
def index():
    pending = request.args.get('action_required') == 'damage_samples.approval'
    if pending and not service.grants(current_user)['edit']:
        abort(403)
    if request.args.get('selected'):
        try:
            return detail(service.identifier(request.args['selected']))
        except service.Invalid:
            abort(404)
    return show('shelf', pending=pending, q=_q(), kind=request.args.get('kind',''),
                new=bool(request.args.get('new')) and not pending, status=request.args.get('status',''))


def _q():
    return request.args.get('q','').strip()[:150]


def endpoint(fn):
    @wraps(fn)
    def run(*args,**kwargs):
        try:
            return jsonify(fn(*args,**kwargs))
        except ValueError as exc:
            db.session.rollback()
            return jsonify(ok=False,message=str(exc),position=getattr(exc,'position',None)),409
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception('Unable to complete Damage and Samples operation')
            return jsonify(ok=False,message='The operation could not be verified. Retry with the same details.'),409
    return run


@bp.get('/list')
@endpoint
def shelf_list():
    return shelf_reads.register(current_user, request.args)


@bp.get('/record')
@endpoint
def shelf_record():
    return shelf_reads.detail(current_user, request.args.get('id'))


@bp.get('/items')
@endpoint
def shelf_items():
    return shelf_reads.products(current_user,_q(),request.args.get('page'))


@bp.get('/batches')
@endpoint
def shelf_batches():
    return shelf_reads.batches(current_user,request.args.get('item'),_q(),request.args.get('page'))


@bp.get('/positions')
@endpoint
def shelf_positions():
    return shelf_reads.positions(current_user,request.args.get('item'),request.args.get('receipt'))


@bp.get('/staff')
@endpoint
def shelf_staff():
    return shelf_reads.roster(_q(),request.args.get('page'))


@bp.get('/customers')
@endpoint
def shelf_customers():
    return shelf_reads.customers(current_user,_q(),request.args.get('page'))


# Existing approval links and original evidence remain accessible only on
# pre-upgrade requests. The legacy request creator is permanently retired.
@bp.get('/<int:record_id>')
def detail(record_id):
    if record_id>stock.MAX_ID:
        abort(404)
    record = db.session.scalar(select(Record).where(Record.id == record_id,
        service.scope(current_user)).options(selectinload(Record.lines)))
    if not record:
        abort(404)
    item = db.session.get(Item, record.item_id)
    users = dict(db.session.execute(select(User.id, User.username).where(
        User.id.in_([record.requested_by, record.approver_id, record.decided_by]))).all())
    from ..transfer_out.stock_labels import STOCK_NAME, STOCK_CODE, ItemFlavour, FLAVOUR_ON
    details = list(db.session.execute(select(Line, Location, Warehouse, StockActivity, Receipt.inventory_ref, STOCK_NAME, STOCK_CODE)
        .options(lazyload('*')).join(Location, Location.id == Line.location_id)
        .join(Warehouse, Warehouse.id == Line.warehouse_id).join(Receipt, Receipt.id == Line.receipt_id)
        .join(Item, Item.id == Receipt.item_id).outerjoin(ItemFlavour, FLAVOUR_ON)
        .outerjoin(StockActivity, StockActivity.id == Line.stock_activity_id)
        .where(Line.request_id == record.id).order_by(Line.id)))
    current = None
    if record.status == 'PENDING' and record.approver_id == current_user.id and service.grants(current_user)['edit']:
        current = service.review(current_user, record)
    from sqlalchemy import text
    proof_id = db.session.scalar(text('SELECT id FROM physical_evidence WHERE damage_sample_id=:pk'),dict(pk=record.id)) if record.kind=='DAMAGE' else None
    return show('detail', evidence_id=proof_id, record=record, item=item, users=users, details=details, current=current)


def inputs():
    if request.is_json:
        data = request.get_json()
        if not isinstance(data, dict) or not isinstance(data.get('changes', []), list):
            abort(400)
        return data
    if any(len(vals) != 1 for _, vals in request.form.lists()):
        abort(400)
    data = request.form.to_dict()
    data['changes'] = [dict(position=k[7:], quantity=v) for k,v in data.items()
                       if k.startswith('change_') and v.strip()]
    return data


def failed(message, *, selected=None):
    db.session.rollback()
    if request.is_json:
        return jsonify(ok=False, message=message), 409
    flash(message, 'error')
    if selected:
        return redirect(url_for('damage_samples.detail', record_id=selected, **damage_origin()), code=303)
    return redirect(url_for('damage_samples.index'), code=303)


@bp.post('/preview')
@endpoint
def preview():
    return dict(ok=True, review=shelf.preview(current_user, inputs()))


@bp.post('/submit')
@endpoint
def submit():
    data = inputs()
    record = shelf.post(current_user,data)
    response = dict(ok=True,id=str(record.id),reference=record.reference,status=record.status)
    db.session.commit()
    return response


def save(operation, selected=None):
    try:
        record = operation()
        ref, status, identity = record.reference, record.status, record.id
        db.session.commit()
    except service.Invalid as exc:
        return failed(str(exc), selected=selected)
    except SQLAlchemyError:
        current_app.logger.exception('Damage and Samples transaction was not confirmed')
        return failed('The transaction could not be confirmed. Reopen the register to check the result.',
                      selected=selected)
    if request.is_json:
        return jsonify(ok=True, id=str(identity), reference=ref, status=status)
    flash(ref + ' · ' + service.LABELS[status], 'success')
    return redirect(url_for('damage_samples.detail', record_id=identity, **damage_origin()), code=303)


@bp.post('/<int:record_id>/decision')
def decide(record_id):
    data = inputs()
    return save(lambda: service.decide(current_user, record_id, data.get('decision'), data.get('review')),
                selected=record_id)

@bp.post('/evidence/<int:pk>')
def damage_evidence(pk):
    return jsonify(ok=False,message='Open New Record to stage damage evidence.'),410


from . import proofs  # register the staged OneDrive proof endpoint after bp exists

def damage_origin():
    return {k:request.args[k][:150] for k in ('page','q','kind','status','action_required','dsTop','dsScroll','dsX','dsY') if request.args.get(k)}

@bp.context_processor
def damage_navigation():
    return dict(damage_origin=damage_origin)
