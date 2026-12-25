from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select, or_
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .update_service import authorize, editor_state, save_update, UpdateConflict

bp = Blueprint('procurement_update',__name__,url_prefix='/procurement/my-orders',template_folder='templates')


@bp.after_request
def no_cache(response):
    response.headers['Cache-Control']='private, no-store'
    return response


def failure(exc):
    db.session.rollback()
    return jsonify(ok=False,message=str(exc)),403 if isinstance(exc,PermissionError) else 409 if isinstance(exc,UpdateConflict) else 400


@bp.get('/<int:po_id>/update')
@login_required
def editor(po_id):
    try:
        po=authorize(current_user,po_id)
        from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import request_record
        row=request_record(po.id)
        if row and row.review_status=='EDIT_REQUESTED':
            return redirect(url_for('procurement_returned.editor',po_id=po.id))
        state=editor_state(po_id,current_user.id)
        return render_template('procurement/new_order_request.html',procurement_permissions={'view':True,'edit':True},
            returned_editor=True,update_editor=True,returned_state=state,po=po,
            return_url=url_for('procurement.my_order_details',po_id=po.id))
    except (PermissionError,ValueError) as exc:
        return failure(exc)


@bp.get('/<int:po_id>/update/items')
@login_required
def items(po_id):
    try: po=authorize(current_user,po_id)
    except (PermissionError,ValueError) as exc: return failure(exc)
    stmt=select(Item).where(Item.is_active.is_(True),Item.supplier_id==po.supplier_id)
    term=request.args.get('q','').strip()[:160]
    if term:
        pattern='%'+term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        stmt=stmt.where(or_(Item.item_code.ilike(pattern),Item.item_name.ilike(pattern),(Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))))
    page=paginate(stmt.order_by(Item.item_name,Item.id),request.args.get('page',1))
    return jsonify(results=[{'id':str(item.id),'item_code':item.item_code,'item_name':item.item_name,'nupco_code':item.nupco_code} for item in page.items],
        pagination={key:getattr(page,key) for key in ('page','pages','total','has_prev','has_next','page_numbers')})


@bp.post('/<int:po_id>/update/save')
@login_required
def save(po_id):
    try:
        row,replayed=save_update(po_id,current_user.id,request.get_json(silent=True))
        status=row.status
        return jsonify(ok=True,replayed=replayed,status=status,
            message=('Draft saved. Current PO quantities are unchanged.' if status=='DRAFT' else
                     'Cancellation submitted for review. The affected quantities remain active until approved.' if status=='PENDING_REVIEW' else
                     'Updates saved to the original Purchase Order.'),
            view_url=url_for('procurement.my_orders',open=po_id),
            state=editor_state(po_id,current_user.id) if status=='DRAFT' else None)
    except (PermissionError,ValueError) as exc:
        return failure(exc)
