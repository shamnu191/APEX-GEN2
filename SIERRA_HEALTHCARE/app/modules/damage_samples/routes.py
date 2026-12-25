"""Healthcare Damage and Samples register, split review and decisions."""
from uuid import uuid4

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
from ..stock_adjustment.routes import search
from ..stock_adjustment import services as stock
from .models import DamageSample as Record, DamageSampleLine as Line
from . import services as service

bp = Blueprint('damage_samples', __name__, url_prefix='/inventory/damage-samples', template_folder='templates')


@bp.before_request
@login_required
def protect():
    capability = 'view' if request.endpoint in ('damage_samples.index', 'damage_samples.detail') else 'edit'
    if not service.grants(current_user)[capability]:
        abort(403)


@bp.after_request
def private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def show(mode, **context):
    return render_template('damage_samples/index.html', mode=mode, labels=service.LABELS,
        stamp=format_business_datetime, can_edit=service.grants(current_user)['edit'], **context)


def page(query):
    number = min(1000000, max(1, request.args.get('page', 1, type=int)))
    rows = db.session.execute(query.limit(21).offset((number - 1) * 20)).all()
    def link(delta):
        return url_for('damage_samples.index', **{**request.args.to_dict(), 'page': number + delta})
    return dict(rows=rows[:20], previous=link(-1) if number > 1 else None,
                more=link(1) if len(rows)>20 else None, page=number)


def entry(data, q=''):
    if not service.grants(current_user)['edit']:
        abort(403)
    kind = data.get('kind')
    if kind not in ('DAMAGE', 'SAMPLES'):
        return show('choose')
    eligible = stock.active_receipts()
    if not data.get('item'):
        query = (select(Item).where(stock.active_item(current_user),
            select(Receipt.id).where(Receipt.item_id == Item.id, eligible).correlate(Item).exists())
            .options(lazyload('*')))
        query = search(query, q, Item.item_name, Item.item_code).order_by(Item.item_name, Item.id)
        return show('items', q=q, kind=kind, **page(query))
    item = service.item_for(current_user, data['item'])
    token = data.get('token') or str(uuid4())
    if not data.get('receipt'):
        query = select(Receipt).options(lazyload('*')).where(Receipt.item_id == item.id, eligible)
        query = search(query, q, Receipt.batch, Receipt.inventory_ref).order_by(Receipt.exp_date, Receipt.id)
        return show('batches', item=item, q=q, kind=kind, **page(query))
    rid = service.identifier(data['receipt'])
    receipt = db.session.scalar(select(Receipt).options(lazyload('*')).where(
        Receipt.id == rid, Receipt.item_id == item.id, eligible))
    if not receipt:
        raise service.Invalid('Select an eligible batch.')
    rows = service.positions(current_user, item.id, [rid])
    selected = None
    if kind == 'SAMPLES' and str(data.get('approver_id','')).isdecimal():
        selected = db.session.execute(service.editors(item).where(User.id != current_user.id,
            User.id == service.identifier(data['approver_id']))).first()
    return show('damage' if kind == 'DAMAGE' else 'sample', item=item, kind=kind, token=token,
                receipt=receipt, selected=selected, unit=stock.unit_display(receipt, item),
                positions=rows.values(), has_stock=any(row['available'] for row in rows.values()))


@bp.get('/')
def index():
    q = request.args.get('q', '').strip()[:150]
    pending = request.args.get('action_required') == 'damage_samples.approval'
    if pending and not service.grants(current_user)['edit']:
        abort(403)
    try:
        if request.args.get('selected'):
            return detail(service.identifier(request.args['selected']))
        if request.args.get('new') and not pending:
            return entry(request.args, q)
    except service.Invalid:
        abort(404)
    status = 'PENDING' if pending else request.args.get('status', '')
    scope = service.review_scope(current_user) if pending else service.scope(current_user)
    query = (select(Record, Item.item_name, Item.item_code, User.username)
        .join(Item, Item.id == Record.item_id).join(User, User.id == Record.requested_by).where(scope))
    if status in service.LABELS:
        query = query.where(Record.status == status)
    query = search(query, q, Record.reference, Record.serial_number, Item.item_name, Item.item_code, User.username)
    return show('register', status=status, q=q, pending=pending,
        **page(query.order_by((Record.status == 'PENDING').desc(), Record.id.desc())))


@bp.get('/approvers')
def approvers():
    try:
        item = service.item_for(current_user, request.args.get('item'))
    except service.Invalid:
        abort(404)
    query = search(service.editors(item).where(User.id != current_user.id),
                   request.args.get('q', '').strip()[:150], User.username)
    return jsonify(users=[dict(id=str(row.id), username=row.username) for row in
                          db.session.execute(query.order_by(User.username, User.id).limit(25))])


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
    details = list(db.session.execute(select(Line, Location, Warehouse, StockActivity, Receipt.inventory_ref)
        .options(lazyload('*')).join(Location, Location.id == Line.location_id)
        .join(Warehouse, Warehouse.id == Line.warehouse_id).join(Receipt, Receipt.id == Line.receipt_id)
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
        return redirect(url_for('damage_samples.detail', record_id=selected), code=303)
    try:
        return entry(request.form), 409
    except service.Invalid:
        return redirect(url_for('damage_samples.index', new=1), code=303)


@bp.post('/preview')
def preview():
    try:
        context = service.prepare(current_user, inputs())
    except service.Invalid as exc:
        return failed(str(exc))
    if request.is_json:
        return jsonify(ok=True, review=context['review'], rows=[dict(position=str(r['position_id']),
            receipt=str(r['receipt'].id), batch=r['receipt'].batch, before=str(r['before']),
            available=str(r['available']), qty=str(r['change']), after=str(r['after'])) for r in context['plan']])
    return show('preview', **context)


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
    return redirect(url_for('damage_samples.detail', record_id=identity), code=303)


@bp.post('/submit')
def submit():
    data = inputs()
    if data.get('edit') and not request.is_json:
        try:
            return entry(data)
        except service.Invalid as exc:
            return failed(str(exc))
    return save(lambda: service.prepare(current_user, data, confirm=True))


@bp.post('/<int:record_id>/decision')
def decide(record_id):
    data = inputs()
    return save(lambda: service.decide(current_user, record_id, data.get('decision'), data.get('review')),
                selected=record_id)

@bp.post('/evidence/<int:pk>')
def damage_evidence(pk):
    from ..warehouse_receipts.evidence import draft
    try:
        return jsonify(ok=True,id=draft(current_user,'issue',pk,inputs()))
    except ValueError as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc)),400


@bp.context_processor
def evidence_settings():
    from ..warehouse_receipts.evidence import policy
    return dict(proof_policy=policy(current_user))
