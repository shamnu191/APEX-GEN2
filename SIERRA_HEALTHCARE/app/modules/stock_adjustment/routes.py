"""Single, permission-scoped Aurora register for requesters and reviewers."""
from uuid import uuid4

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from ..items.models import ItemFlavour as F
from sqlalchemy import func as sqlfunc
from sqlalchemy.orm import joinedload as join_one
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import lazyload, selectinload

from ...extensions import db
from ...core.models import User
from ...core.timezone import format_business_datetime
from ..items.models import Item
from ..inventory.models import InventoryReceipt as Receipt, StockActivity
from ..locations.models import Location
from ..warehouses.models import Warehouse
from .models import Adjustment, AdjustmentLine
from . import services as service

bp = Blueprint('stock_adjustment', __name__, url_prefix='/inventory/stock-adjustments',
               template_folder='templates')
PAGE = 20


@bp.after_request
def private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def show(**context):
    return render_template('stock_adjustment/index.html', labels=service.LABELS,
        number=service.number, stamp=format_business_datetime,
        can_edit=service.grants(current_user)['edit'], **context)


def page(query, *, size=PAGE):
    number = min(1000000, max(1, request.args.get('page', 1, type=int)))
    rows = db.session.execute(query.limit(size + 1).offset((number - 1) * size)).all()
    def link(delta):
        args = request.args.to_dict()
        args['page'] = number + delta
        return url_for('stock_adjustment.index', **args)
    return dict(rows=rows[:size], previous=link(-1) if number > 1 else None,
                more=link(1) if len(rows) > size else None, page=number)


def search(query, q, *columns):
    if q:
        query = query.where(or_(*(column.icontains(q, autoescape=True) for column in columns)))
    return query


def entry(q):
    if not service.grants(current_user)['edit']:
        abort(403)
    values = request.form if request.method == 'POST' else request.args
    item_id = values.get('item', type=int)
    receipt_id = values.get('receipt', type=int)
    if receipt_id:
        receipt, item, places = service.stock(current_user, service.identifier(receipt_id))
        if not receipt or item.id != item_id:
            abort(404)
        return show(mode='locations', receipt=receipt, item=item, positions=places.values(),
                    unit=service.unit_display(receipt, item), token=request.form.get('token') or str(uuid4()))
    eligible = service.active_receipts()
    if item_id:
        item = db.session.scalar(select(Item).where(Item.id == service.identifier(item_id),
            service.active_item(current_user)))
        if not item:
            abort(404)
        query = select(Receipt).outerjoin(F,F.id==Receipt.flavour_id).options(lazyload('*'), join_one(Receipt.flavour)).where(Receipt.item_id == item.id, eligible)
        query = search(query, q, Receipt.batch, Receipt.inventory_ref,F.name,F.code).order_by(Receipt.exp_date, Receipt.id)
        return show(mode='batches', item=item, q=q, **page(query))
    query = select(Item).where(service.active_item(current_user),
        select(Receipt.id).where(Receipt.item_id == Item.id, eligible).correlate(Item).exists())
    query = search(query, q, Item.item_name, Item.item_code).order_by(Item.item_name, Item.id)
    return show(mode='items', q=q, **page(query))


@bp.get('/')
@login_required
def index():
    if not service.grants(current_user)['view']:
        abort(403)
    q = request.args.get('q', '').strip()[:150]
    pending = request.args.get('action_required') == 'stock_adjustment.approval'
    if pending and not service.reviewer(current_user):
        abort(403)
    try:
        if request.args.get('selected'):
            return detail(service.identifier(request.args.get('selected')))
        if request.args.get('new') and not pending:
            return entry(q)
    except service.Invalid:
        abort(400)
    from apex_runtime.adjustment_pages import register_page
    status, query = register_query(q, pending)
    data = register_page(db.session,query)
    if request.headers.get('X-Apex-Adjustment-Page')=='1':
        # Return only the affected register. Filters, dialogs and drafts stay mounted.
        return render_template('stock_adjustment/_grid.html',mode='register', labels=service.LABELS,
            stamp=format_business_datetime, **data)
    return show(mode='register', status=status, q=q, pending_scope=pending,
                can_approve=service.reviewer(current_user), **data)


def register_query(q, pending):
    status = 'PENDING' if pending else request.args.get('status', '')
    scope = service.review_scope(current_user) if pending else service.request_scope(current_user)
    query = (select(Adjustment,(Item.item_name+sqlfunc.coalesce(' — '+F.name,'')).label('item_name'),
                    sqlfunc.coalesce(F.code,Item.item_code).label('item_code'), User.username)
        .select_from(Adjustment).join(Receipt,Receipt.id==Adjustment.receipt_id).outerjoin(F,F.id==Receipt.flavour_id)
        .join(Item, Item.id == Adjustment.item_id).join(User, User.id == Adjustment.requested_by)
        .where(scope))
    if status in service.LABELS:
        query = query.where(Adjustment.status == status)
    query = search(query, q, Adjustment.reference, Adjustment.batch, Item.item_name, Item.item_code,F.name,F.code, User.username)
    return status, query.order_by((Adjustment.status == 'PENDING').desc(), Adjustment.id.desc())


@bp.get('/export.xlsx')
@bp.get('/<int:adjustment_id>/export.xlsx')
@login_required
def export_excel(adjustment_id=None):
    from sqlalchemy.orm import contains_eager
    from apex_runtime.adjustment_export import workbook

    if not service.grants(current_user)['view']:
        abort(403)
    single = adjustment_id is not None
    if single:
        if not 0 < adjustment_id <= service.MAX_ID:
            abort(404)
        status = None
        criteria = (Adjustment.id == adjustment_id, service.request_scope(current_user))
    else:
        pending = request.args.get('action_required') == 'stock_adjustment.approval'
        if pending and not service.reviewer(current_user):
            abort(403)
        status, register = register_query(request.args.get('q', '').strip()[:150], pending)
        criteria = (Adjustment.id.in_(register.with_only_columns(Adjustment.id).order_by(None)),)
    line = AdjustmentLine
    query = (select(Adjustment.status,sqlfunc.coalesce(F.code,Item.item_code).label('item_code'),
                    (Item.item_name+sqlfunc.coalesce(' — '+F.name,'')).label('item_name'), Adjustment.batch,
                    Receipt.mfg_date, Receipt.exp_date, line.before_qty, line.after_qty,
                    StockActivity.old_quantity, StockActivity.new_quantity, Location)
             .select_from(Adjustment)
             .join(Item, Item.id == Adjustment.item_id)
             .join(Receipt, Receipt.id == Adjustment.receipt_id).outerjoin(F,F.id==Receipt.flavour_id)
             .join(line, line.adjustment_id == Adjustment.id)
             .join(Location, Location.id == line.location_id)
             .join(Warehouse, Warehouse.id == line.warehouse_id)
             .options(lazyload('*'), contains_eager(Location.warehouse))
             .outerjoin(StockActivity, (StockActivity.id == line.stock_activity_id) &
                        (StockActivity.inventory_receipt_id == Adjustment.receipt_id) &
                        (StockActivity.activity_type == 'STOCK_ADJUSTMENT'))
             .where(*criteria)
             .order_by(Adjustment.id.desc(), line.position_id, line.id)
             .execution_options(yield_per=500))
    return workbook(db.session.execute(query), service.LABELS, single=single, status=status)


@bp.get('/<int:adjustment_id>')
@login_required
def detail(adjustment_id):
    if not service.grants(current_user)['view']:
        abort(403)
    if adjustment_id > service.MAX_ID:
        abort(404)
    proposal = db.session.scalar(select(Adjustment).where(Adjustment.id == adjustment_id,
        service.request_scope(current_user)).options(selectinload(Adjustment.lines)))
    if not proposal:
        abort(404)
    item = db.session.get(Item, proposal.item_id)
    receipt = db.session.scalar(select(Receipt).options(lazyload("*"), join_one(Receipt.flavour)).where(Receipt.id == proposal.receipt_id))
    ref = receipt.inventory_ref
    users = dict(db.session.execute(select(User.id, User.username)
        .where(User.id.in_([proposal.requested_by, proposal.decided_by]))).all())
    details = list(db.session.execute(select(AdjustmentLine, Location, Warehouse, StockActivity)
        .options(lazyload('*')).join(Location, Location.id == AdjustmentLine.location_id)
        .join(Warehouse, Warehouse.id == AdjustmentLine.warehouse_id)
        .outerjoin(StockActivity, StockActivity.id == AdjustmentLine.stock_activity_id)
        .where(AdjustmentLine.adjustment_id == proposal.id).order_by(AdjustmentLine.position_id)))
    current = None
    if proposal.status == 'PENDING' and service.reviewer(current_user):
        current = service.review(current_user, proposal)
    return show(mode='detail', proposal=proposal, item=item, users=users, reference=ref, receipt=receipt,
                details=details, current=current)


def save(operation, *, selected=None):
    try:
        proposal = operation()
        ref, status, identity = proposal.reference, proposal.status, proposal.id
        db.session.commit()
    except (service.Invalid, SQLAlchemyError) as exc:
        db.session.rollback()
        if isinstance(exc, service.Invalid):
            message = str(exc)
        else:
            current_app.logger.exception('Unable to confirm Stock Adjustment')
            message = 'The result could not be confirmed. Reopen the request before retrying.'
        if request.is_json:
            return jsonify(ok=False, message=message, refresh_review=bool(selected and isinstance(exc, service.Invalid))), 409
        flash(message, 'error')
        if selected:
            return redirect(url_for('stock_adjustment.detail', adjustment_id=selected), code=303)
        # Re-render in this request so validation never discards entered remarks
        # or writes business text into a redirect URL or a session cookie.
        return entry(''), 409
    message = ref + ' · ' + service.LABELS[status]
    if request.is_json:
        return jsonify(ok=True, message=message, id=str(identity), reference=ref, status=status)
    flash(message, 'success')
    return redirect(url_for('stock_adjustment.detail', adjustment_id=identity), code=303)


@bp.post('/submit')
@login_required
def submit():
    if not service.grants(current_user)['edit']:
        abort(403)
    def create():
        if request.is_json:
            data = request.get_json()
            if not isinstance(data, dict):
                abort(400)
            changes = data.get('changes')
        else:
            data = request.form
            changes = []
            for name, qty in data.items(multi=True):
                if name.startswith('change_') and qty.strip():
                    pid = name[7:]
                    if any(len(data.getlist(key + pid)) != 1 for key in ('direction_', 'snapshot_', 'change_')):
                        raise service.Invalid('Each changed position needs one direction and quantity.')
                    changes.append(dict(position=pid, quantity=qty, direction=data['direction_' + pid],
                                        snapshot=data['snapshot_' + pid]))
        return service.submit(current_user, data.get('receipt'), data.get('token'), changes, data.get('remarks'))
    return save(create)


@bp.post('/<int:adjustment_id>/decision')
@login_required
def decide(adjustment_id):
    if not service.reviewer(current_user):
        abort(403)
    data = request.get_json() if request.is_json else request.form
    if not isinstance(data, dict) and request.is_json:
        abort(400)
    bulk = request.is_json and data.get('bulk') is True
    if bulk and data.get('decision') != 'APPROVED':
        abort(400)
    return save(lambda: service.decide(current_user, adjustment_id, data.get('decision'), data.get('review'), bulk=bulk),
                selected=adjustment_id)


@bp.get('/pending-review')
@login_required
def pending_review():
    from apex_runtime.adjustment_bulk import review_page
    return review_page(service, User, AdjustmentLine, format_business_datetime)
