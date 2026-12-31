"""Healthcare Hospital Return register, item lookup and posting routes."""
from collections import defaultdict
from math import ceil
from flask import Blueprint,render_template,jsonify,url_for,request,abort
from flask_login import login_required,current_user
from sqlalchemy import select,func,or_
from sqlalchemy.orm import lazyload,contains_eager
from apex_runtime.stock_units import label
from ...extensions import db
from ...core.models import User
from ...core.timezone import business_today
from ...core.list_pagination import list_size
from ...core.security import module_permissions
from ...core.workflow_actions import authorize
from ...core.workflow_http import install_errors,body,commit_result
from ..operations.models import SalesArea
from ..expired_return.models import ExpiredReturn
from ..inventory.models import InventoryReceipt as Lot
from ..items.models import Item
from ..locations.models import Location
from ..warehouses.models import Warehouse
from ..transfer_out.models import TransferOut,TransferOutReturn
from . import services
from .models import HospitalReturn as Return, ReturnBatch as Batch, ReturnPlace as Place, ExpiryPortion

bp=Blueprint('hospital_return',__name__,url_prefix='/inventory/hospital-return',template_folder='templates')
install_errors(bp)

@bp.before_request
@login_required
def access():
    authorize(current_user,'inventory_hospital_return')
    if (request.content_length or 0)>2*1024*1024:abort(413)

@bp.after_request
def private(response):
    response.headers['Cache-Control']='private, no-store'
    return response


def register():
    return (select(Return,SalesArea.name,User.username,ExpiredReturn.return_ref,TransferOut.transfer_ref,
                   TransferOutReturn.return_ref)
        .join(SalesArea,SalesArea.id==Return.area_id).join(User,User.id==Return.actor_id)
        .outerjoin(ExpiredReturn,ExpiredReturn.id==Return.expired_return_id)
        .outerjoin(TransferOutReturn,TransferOutReturn.id==Return.transfer_return_id)
        .outerjoin(TransferOut,TransferOut.id==TransferOutReturn.transfer_out_id))


@bp.get('/')
def index():
    limit=list_size()
    page=max(1,request.args.get('page',1,type=int) or 1)
    q=request.args.get('q','').strip()[:180]
    area=request.args.get('area_id',type=int)
    stmt=register().where(services.scoped(current_user))
    if area:stmt=stmt.where(Return.area_id==area)
    if q:
        matches=select(Batch.return_id).where(or_(*(col.icontains(q,autoescape=True)
             for col in (Batch.item_code,Batch.item_name,Batch.batch))))
        stmt=stmt.where(or_(Return.id.in_(matches),*(col.icontains(q,autoescape=True)
            for col in (Return.return_ref,Return.hospital,Return.reference,ExpiredReturn.return_ref,
                        TransferOut.transfer_ref,TransferOutReturn.return_ref,SalesArea.name))))
    stmt=stmt.add_columns(func.count().over().label('total')).order_by(Return.id.desc())
    rows=db.session.execute(stmt.offset((page-1)*limit).limit(limit)).all()
    if not rows and page>1:
        page=1
        rows=db.session.execute(stmt.limit(limit)).all()
    total=rows[0].total if rows else 0
    totals=defaultdict(list)
    if rows:
        for rid,unit,qty in db.session.execute(select(Batch.return_id,Batch.uom,func.sum(Batch.quantity))
                .where(Batch.return_id.in_([row[0].id for row in rows])).group_by(Batch.return_id,Batch.uom)):
            totals[rid].append(f'{int(qty):,} {unit}')
    return render_template('hospital_return/index.html',rows=rows,totals=totals,page=page,total=total,
        q=q,area_id=area,areas=db.session.scalars(select(SalesArea).order_by(SalesArea.name)),
        can_create=module_permissions(current_user,'inventory_hospital_return_create').edit)


@bp.get('/new')
def new():
    authorize(current_user,'inventory_hospital_return_create',True)
    return render_template('hospital_return/new.html',today=business_today().isoformat(),
        areas=db.session.scalars(select(SalesArea).order_by(SalesArea.name)),
        can_confirm=module_permissions(current_user,'inventory_hospital_return_confirm').edit,
        can_link=module_permissions(current_user,'transfer_out').edit)


@bp.get('/lookup')
def lookup():
    authorize(current_user,'inventory_hospital_return_create',True)
    kind=request.args.get('kind')
    q=request.args.get('q','').strip()[:160]
    if kind=='transfer':
        return jsonify(ok=True,transfer=services.transfer_sources(current_user,q))
    if kind=='items':
        from ..items.models import ItemFlavour as F
        stmt=select(Item,F).outerjoin(F,F.item_id==Item.id).options(lazyload('*')).where(
            services.active_item(current_user),or_(F.is_active,F.id.is_(None)))
        if q:stmt=stmt.where(or_(*(col.icontains(q,autoescape=True) for col in
            (Item.item_name,Item.item_code,Item.nupco_code,Item.nupco_shared_code,F.name,F.code))))
        stmt=stmt.order_by(Item.item_name,Item.id,F.name,F.id)
        page=min(100000,max(1,request.args.get('page',1,type=int) or 1))
        items=db.session.execute(stmt.offset((page-1)*40).limit(41)).all()
        return jsonify(ok=True,more=len(items)>40,rows=[dict(id=('f'+str(f.id)) if f else str(i.id),
            item_id=str(i.id),flavour_id=str(f.id) if f else '',
            label=f'{f.code} · {i.item_name} — {f.name}' if f else f'{i.item_code} · {i.item_name}',
            unit=label(i.stock_uom or 'H87') or i.stock_uom or 'PCS') for i,f in items[:40]])
    if kind=='warehouses':
        return jsonify(ok=True,rows=[dict(id=str(w.id),label=w.warehouse_code) for w in
            db.session.scalars(select(Warehouse).where(Warehouse.is_active).order_by(Warehouse.warehouse_code))])
    if kind=='locations':
        stmt=(select(Location).join(Warehouse,Warehouse.id==Location.warehouse_id)
            .options(contains_eager(Location.warehouse)).where(services.position_scope(),
                Location.warehouse_id==request.args.get('warehouse_id',type=int))
            .order_by(Location.rack,Location.level,Location.id))
        return jsonify(ok=True,rows=[dict(id=str(l.id),label=l.display_name) for l in db.session.scalars(stmt)])
    abort(400)


@bp.post('/preview')
def preview():
    return jsonify(ok=True,**services.preview(current_user,body()))


@bp.post('/confirm')
def confirm():
    result=services.confirm(current_user,body())
    return commit_result({**result,'url':url_for('hospital_return.detail',return_id=result['id'])})


@bp.get('/<int:return_id>')
def detail(return_id):
    return show(return_id)


def show(return_id,expired_only=False):
    row=db.session.execute(register().where(Return.id==return_id,services.scoped(current_user,expired_only))).first()
    if row is None:abort(404)
    stmt=(select(Batch,Lot.display_reference,Place,ExpiryPortion.pending_qty)
        .join(Lot,Lot.id==Batch.receipt_id).join(Place,Place.batch_id==Batch.id)
        .outerjoin(ExpiryPortion,ExpiryPortion.place_id==Place.id)
        .where(Batch.return_id==return_id).order_by(Batch.id,Place.id))
    if expired_only:stmt=stmt.where(Batch.classification!='NORMAL')
    return render_template('hospital_return/detail.html',header=row,lines=db.session.execute(stmt).all(),
        expired_only=expired_only,can_expired=module_permissions(current_user,'inventory_expired_return').view,
        can_stock=module_permissions(current_user,'inventory_expired_stock').view,
        can_parent=module_permissions(current_user,'inventory_hospital_return').view and
           (not expired_only or db.session.scalar(select(Return.id).where(Return.id==return_id,services.scoped(current_user)))))

