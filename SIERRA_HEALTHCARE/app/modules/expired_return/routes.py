from math import ceil
from flask import Blueprint, abort, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select, func, or_
from sqlalchemy.orm import selectinload, joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.workflow_http import install_errors, body, commit_result
from SIERRA_HEALTHCARE.app.modules.operations.models import SalesArea
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, StockActivity
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_receipt_balance_subquery, load_current_inventory_snapshot
from .models import ExpiredReturn, ExpiredReturnLine
from . import services
from ..items import flavours
from ...core.delivery_cost_access import item_cost_visibility_predicate

bp = Blueprint('expired_return', __name__, url_prefix='/inventory/expired-return', template_folder='templates')
install_errors(bp)

@bp.before_request
@login_required
def access():
    authorize(current_user, 'inventory_expired_return')
    if request.content_length and request.content_length > 2 * 1024 * 1024:
        abort(413)

@bp.after_request
def private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response

@bp.get('/')
def index():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    balance = inventory_receipt_balance_subquery('expired_return_list_balance')
    totals = (select(ExpiredReturnLine.return_id, func.sum(InventoryReceipt.received_qty).label('received'),
        func.sum(balance.c.remaining_qty).label('remaining'), func.count().label('batch_count'))
        .join(InventoryReceipt, InventoryReceipt.id == ExpiredReturnLine.inventory_receipt_id)
        .join(balance, balance.c.receipt_id == InventoryReceipt.id).group_by(ExpiredReturnLine.return_id).subquery())
    # Hospital returns can share an original transfer receipt. Count their
    # own placements and remaining portions, never that receipt's whole balance.
    from ..hospital_return.models import HospitalReturn as H, ReturnBatch as B, ReturnPlace as P, ExpiryPortion as E
    from ..hospital_return.services import scoped
    hospital=(select(H.expired_return_id,func.sum(P.quantity),func.sum(E.pending_qty),func.count(func.distinct(B.id)))
        .join(B,B.return_id==H.id).join(P,P.batch_id==B.id).join(E,E.place_id==P.id)
        .where(H.expired_return_id.is_not(None),B.classification!='NORMAL',scoped(current_user,True))
        .group_by(H.expired_return_id))
    totals=select(totals).union_all(hospital).subquery()
    stmt = select(ExpiredReturn, totals.c.received, totals.c.remaining, totals.c.batch_count).join(totals, totals.c.return_id == ExpiredReturn.id)
    filters = request.args.to_dict(); q = str(filters.get('q') or '').strip()[:200]
    if q:
        pattern = f'%{q}%'
        stmt = stmt.where(or_(ExpiredReturn.return_ref.ilike(pattern), ExpiredReturn.customer_name.ilike(pattern), ExpiredReturn.po_number.ilike(pattern)))
    area = request.args.get('area_id', type=int)
    if area: stmt = stmt.where(ExpiredReturn.area_id == area)
    status = filters.get('status', '')
    if status == 'pending': stmt = stmt.where(totals.c.remaining > 0)
    elif status == 'cleared': stmt = stmt.where(totals.c.remaining == 0)
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    pages = max(1, ceil(total / per_page)); page = min(pages, max(1, request.args.get('page', 1, type=int) or 1))
    rows = db.session.execute(stmt.options(joinedload(ExpiredReturn.area), joinedload(ExpiredReturn.receiver)).order_by(ExpiredReturn.received_at.desc(), ExpiredReturn.id.desc()).limit(per_page).offset((page-1)*per_page)).all()
    return render_template('expired_return/index.html', page_navigation=None, rows=rows, total=total, page=page, pages=pages, filters=filters,
        areas=db.session.scalars(select(SalesArea).order_by(SalesArea.name)),
        can_create=module_permissions(current_user, 'inventory_expired_return_create').edit)

@bp.get('/new')
def new():
    authorize(current_user, 'inventory_expired_return_create', True)
    return render_template('expired_return/new.html', page_navigation=None, areas=db.session.scalars(select(SalesArea).order_by(SalesArea.name)),
        can_confirm=module_permissions(current_user, 'inventory_expired_return_confirm').edit)

@bp.get('/lookup')
def lookup():
    authorize(current_user, 'inventory_expired_return_create', True)
    kind = request.args.get('kind')
    if kind == 'items':
        q = str(request.args.get('q') or '').strip()[:120]
        F=flavours.ItemFlavour
        stmt=select(Item,F).outerjoin(F, F.item_id==Item.id).where(
            Item.is_active, item_cost_visibility_predicate(current_user), or_(F.id.is_(None),F.is_active))
        if q:
            pattern=f'%{q}%'
            stmt=stmt.where(or_(Item.item_name.ilike(pattern),Item.item_code.ilike(pattern),
                Item.nupco_code.ilike(pattern),Item.nupco_shared_code.ilike(pattern),
                F.code.ilike(pattern),F.name.ilike(pattern)))
        return jsonify(ok=True,rows=[{'id':str(i.id),'flavour_id':str(f.id) if f else '',
            'label':f'{flavours.stock_name(i,f)} · {flavours.stock_code(i,f)}'}
            for i,f in db.session.execute(stmt.order_by(Item.item_name,Item.id,F.id).limit(40))])
    if kind == 'warehouses':
        return jsonify(ok=True, rows=[{'id':str(w.id),'label':w.warehouse_code} for w in db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code))])
    if kind == 'locations':
        wid = request.args.get('warehouse_id', type=int)
        stmt = select(Location).join(Warehouse).where(Location.warehouse_id == wid, Location.is_active.is_(True), Warehouse.is_active.is_(True),
            Location.location_kind.notin_(('UNALLOCATED','WAREHOUSE_HOLDING'))).options(joinedload(Location.warehouse)).order_by(Location.rack, Location.level, Location.id)
        return jsonify(ok=True, rows=[{'id':str(l.id), 'label':l.display_name} for l in db.session.scalars(stmt)])
    abort(400)

@bp.post('/preview')
def preview(): return jsonify(ok=True, **services.preview(current_user, body()))

@bp.post('/confirm')
def confirm():
    result = services.confirm(current_user, body())
    return commit_result({**result, 'url':url_for('expired_return.detail', return_id=result['id'])})

@bp.get('/<int:return_id>')
def detail(return_id):
    parent = db.session.get(ExpiredReturn, return_id, options=[
        selectinload(ExpiredReturn.lines).joinedload(ExpiredReturnLine.receipt).joinedload(InventoryReceipt.flavour),
        selectinload(ExpiredReturn.lines).joinedload(ExpiredReturnLine.receipt).joinedload(InventoryReceipt.item)])
    if parent is None: abort(404)
    from ..hospital_return.models import HospitalReturn
    linked=db.session.scalar(select(HospitalReturn.id).where(HospitalReturn.expired_return_id==return_id))
    if linked:
        from ..hospital_return.routes import show
        return show(linked,expired_only=True)
    ids = [line.inventory_receipt_id for line in parent.lines]
    snapshots = load_current_inventory_snapshot(ids)
    history = list(db.session.scalars(select(StockActivity).options(joinedload(StockActivity.actor)).where(StockActivity.inventory_receipt_id.in_(ids)).order_by(StockActivity.created_at, StockActivity.id)))
    return render_template('expired_return/detail.html', page_navigation=None, record=parent, snapshots=snapshots, history=history,
        can_clear_view=module_permissions(current_user, 'inventory_expired_stock').view)
