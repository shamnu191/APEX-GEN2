from __future__ import annotations
from uuid import uuid4
from flask import Blueprint, abort, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_date_bounds
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.factory.dispatch import local_dispatch_receipt_values
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import exact_qty
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatchLine, PurchaseOrderLine, SupplierResponse, SupplierResponseLine
from SIERRA_HEALTHCARE.app.modules.procurement.receiving_balance import receipt_lineage_statement
from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .local_factory import (WarehouseReceiptValidationError, local_receiving_po, local_receiving_quantities,
    receive_local_factory_lines, require_receiving_actor, local_receiving_lines_statement,
    local_receiving_capacity_statement)

bp = Blueprint("local_factory_receiving", __name__, url_prefix="/warehouse-receipts/local-factory", template_folder="templates")
view_required = permission_required("warehouse_receipt", "view")
edit_required = permission_required("warehouse_receipt", "edit")


def _values():
    return local_receiving_capacity_statement().subquery("local_receiving_values")


def _summary():
    values=_values()
    return select(values.c.po_id,func.count(values.c.line_id).label("line_count"),
        func.sum(values.c.confirmed).label("confirmed"),func.sum(values.c.received).label("received"),
        func.sum(values.c.remaining).label("remaining"),func.min(values.c.eta).label("eta")).group_by(values.c.po_id).subquery("local_receiving_summary")



def filtered_local_orders(args):
    q=args.get("q", "").strip()[:300]; status=args.get("status", "waiting")
    summary=_summary()
    stmt=select(PurchaseOrder).join(summary,summary.c.po_id==PurchaseOrder.id)
    if status=="waiting":stmt=stmt.where(summary.c.remaining>0,PurchaseOrder.status!="CANCELLED")
    elif status=="received":stmt=stmt.where(summary.c.remaining==0,summary.c.received>0)
    if q:
        needle="%"+q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
        matching=local_receiving_lines_statement().with_only_columns(PurchaseOrderLine.purchase_order_id).where(or_(
            Item.item_code.ilike(needle,escape="\\"),Item.item_name.ilike(needle,escape="\\"),Item.nupco_code.ilike(needle,escape="\\")))
        stmt=stmt.where(or_(PurchaseOrder.po_ref.ilike(needle,escape="\\"),PurchaseOrder.id.in_(matching)))
    from apex_runtime.action_registry import destination
    stmt = destination(stmt, "local_receiving_order", PurchaseOrder.id, current_user)
    return stmt,summary,q,status

@bp.get("/")
@login_required
@view_required
def local_orders():
    require_receiving_actor(current_user)
    if request.args.get('_facets')=='1':
        from SIERRA_HEALTHCARE.app.core.facets import render_facets,enum
        return render_facets(lambda a:filtered_local_orders(a)[0],{'status':enum('waiting','received')})
    stmt,summary,q,status=filtered_local_orders(request.args)
    page=paginate(stmt.order_by(PurchaseOrder.created_at.desc(),PurchaseOrder.id.desc()),request.args.get("page",1),per_page=10)
    ids=[po.id for po in page.items]
    summaries={int(row.po_id):row for row in db.session.execute(select(summary).where(summary.c.po_id.in_(ids)))} if ids else {}
    return render_template("warehouse_receipts/local_factory_list.html",po_page=page,summaries=summaries,q=q,status=status)


@bp.get("/lookup/warehouses")
@login_required
@edit_required
def warehouse_lookup():
    q=request.args.get("q", "").strip()[:160]
    stmt=select(Warehouse).where(Warehouse.is_active.is_(True))
    if q:
        needle="%"+q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
        stmt=stmt.where(or_(Warehouse.warehouse_code.ilike(needle,escape="\\"),Warehouse.warehouse_name.ilike(needle,escape="\\")))
    page=paginate(stmt.order_by(Warehouse.warehouse_code,Warehouse.id),request.args.get("page",1),per_page=10)
    return jsonify(ok=True,results=[{"id":str(row.id),"label":f"{row.warehouse_code} — {row.warehouse_name}"} for row in page.items],
        page=page.page,pages=page.pages,total=page.total,has_next=page.has_next,has_prev=page.has_prev)


@bp.get("/lookup/dispatch-lines")
@login_required
@edit_required
def dispatch_lookup():
    try:
        po_id=exact_qty(request.args.get("po_id", ""), "Purchase Order", positive=True)
        line_id=exact_qty(request.args.get("line_id", ""), "PO Line", positive=True)
        po=local_receiving_po(current_user, po_id)
    except (TypeError,ValueError):abort(400)
    except PermissionError:abort(403)
    values=local_dispatch_receipt_values(line_ids=(line_id,),po_ids=(po.id,)).subquery("dispatch_receipt_lookup")
    page=paginate(select(PurchaseOrderDispatchLine).join(values,values.c.dispatch_line_id==PurchaseOrderDispatchLine.id)
        .where(values.c.remaining>0).order_by(values.c.dispatch_date,values.c.dispatch_id,values.c.dispatch_line_id),
        request.args.get("page",1),per_page=10)
    ids=[row.id for row in page.items]
    selected=list(db.session.execute(select(values).where(values.c.dispatch_line_id.in_(ids))
        .order_by(values.c.dispatch_date,values.c.dispatch_id,values.c.dispatch_line_id))) if ids else []
    from ..procurement.dispatch_batches import local_batch_payloads
    batches=local_batch_payloads(ids)
    return jsonify(ok=True,results=[{"id":str(row.dispatch_line_id),"dispatch_ref":row.dispatch_ref,
        "batches":batches.get(int(row.dispatch_line_id),[]),
        "remaining_qty":str(row.remaining),"label":f"{row.dispatch_ref} · {row.dispatch_date.isoformat()} · {int(row.remaining):,} remaining"}
        for row in selected],page=page.page,pages=page.pages,total=page.total,has_next=page.has_next,has_prev=page.has_prev)


@bp.get("/<int:po_id>")
@login_required
@view_required
def local_order_details(po_id):
    try:po=local_receiving_po(current_user,po_id)
    except PermissionError:abort(403)
    q=request.args.get("q", "").strip()[:300]
    stmt=local_receiving_lines_statement(po_ids=(po.id,)).options(joinedload(PurchaseOrderLine.item))
    selected_dispatch_id=request.args.get("dispatch_line_id",type=int)
    if selected_dispatch_id is not None:
        available_sources=local_dispatch_receipt_values(po_ids=(po.id,)).subquery("selected_receiving_dispatch")
        selected_line=db.session.scalar(select(available_sources.c.line_id).where(
            available_sources.c.dispatch_line_id==selected_dispatch_id,available_sources.c.remaining>0))
        if selected_line is None:abort(404)
        stmt=stmt.where(PurchaseOrderLine.id==selected_line)
    if q:
        needle="%"+q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
        stmt=stmt.where(or_(Item.item_code.ilike(needle,escape="\\"),Item.item_name.ilike(needle,escape="\\"),Item.nupco_code.ilike(needle,escape="\\")))
    page=paginate(stmt.order_by(PurchaseOrderLine.id),request.args.get("page",1),per_page=10)
    ids=[line.id for line in page.items]
    values=_values()
    balances={int(row.line_id):row for row in db.session.execute(select(values).where(values.c.line_id.in_(ids)))} if ids else {}
    dispatch_options={}
    if ids:
        sources=local_dispatch_receipt_values(line_ids=ids,po_ids=(po.id,)).subquery("page_dispatch_sources")
        ranked=select(sources,func.row_number().over(partition_by=sources.c.line_id,
            order_by=(sources.c.dispatch_date,sources.c.dispatch_id,sources.c.dispatch_line_id)).label("position"))
        ranked=ranked.where(sources.c.remaining>0).subquery("ranked_dispatch_sources")
        for row in db.session.execute(select(ranked).where(or_(ranked.c.position<=11,
                ranked.c.dispatch_line_id==selected_dispatch_id)).order_by(ranked.c.line_id,ranked.c.position)):
            dispatch_options.setdefault(int(row.line_id),[]).append({"id":str(row.dispatch_line_id),
                "dispatch_ref":row.dispatch_ref,"dispatch_date":row.dispatch_date.isoformat(),"remaining_qty":str(row.remaining)})
    from SIERRA_HEALTHCARE.app.modules.procurement.dispatch_batches import local_batch_payloads
    dispatch_batches = local_batch_payloads(int(source['id']) for sources in dispatch_options.values() for source in sources)
    for sources in dispatch_options.values():
        if selected_dispatch_id is not None:
            sources.sort(key=lambda source:source['id']!=str(selected_dispatch_id))
        for source in sources:
            source['batches'] = dispatch_batches.get(int(source['id']), [])
    from ..procurement.factory_delivery import Destination
    destination=db.session.execute(select(Warehouse.id,Warehouse.warehouse_code,Warehouse.warehouse_name)
        .join(Destination,Destination.warehouse_id==Warehouse.id)
        .join(PurchaseOrderDispatchLine,PurchaseOrderDispatchLine.dispatch_id==Destination.dispatch_id)
        .where(PurchaseOrderDispatchLine.id==selected_dispatch_id)).first() if selected_dispatch_id else None
    destination_value=dict(id=str(destination.id),label=f'{destination.warehouse_code} · {destination.warehouse_name}') if destination else None
    rows=[{"id":str(line.id),"line_number":line.line_number,"item_name":line.item.item_name,"item_code":line.item.item_code,
        "nupco_code":line.item.nupco_code,"ordered_qty":str(line.ordered_qty),
        "confirmed_qty":str(balances[line.id].confirmed) if line.id in balances else None,
        "received_qty":str(balances[line.id].received) if line.id in balances else "0",
        "remaining_qty":str(balances[line.id].remaining) if line.id in balances else "0",
        "requires_dispatch":bool(balances[line.id].requires_dispatch) if line.id in balances else False,
        "selected_dispatch_id":str(selected_dispatch_id) if selected_dispatch_id else None,
        "dispatch_options":dispatch_options.get(line.id,[])[:10],
        "dispatch_has_next":len(dispatch_options.get(line.id,[]))>10} for line in page.items]
    eligible=local_receiving_lines_statement(po_ids=(po.id,)).with_only_columns(PurchaseOrderLine.id)
    receipt_lineage=receipt_lineage_statement(po_ids=(po.id,)).subquery("local_receipt_history_lineage")
    history_stmt=select(WarehouseReceipt).where(WarehouseReceipt.purchase_order_id==po.id,
        WarehouseReceipt.id.in_(select(receipt_lineage.c.receipt_id).where(receipt_lineage.c.line_id.in_(eligible))))
    if selected_dispatch_id is not None:
        # Scope before pagination so receipts from other dispatches cannot hide
        # this canonical dispatch's partial receiving history.
        history_stmt=history_stmt.where(WarehouseReceipt.dispatch_line_id==selected_dispatch_id)
    history=paginate(history_stmt
        .options(joinedload(WarehouseReceipt.dispatch))
        .order_by(WarehouseReceipt.created_at.desc(),WarehouseReceipt.id.desc()),
        request.args.get("history_page",1),per_page=10)
    can_receive=module_permissions(current_user,"warehouse_receipt").edit and po.status!="CANCELLED"
    if request.args.get("format")=="json":
        receipt_line_map={int(row.receipt_id):int(row.line_id) for row in db.session.execute(select(receipt_lineage)
            .where(receipt_lineage.c.receipt_id.in_([receipt.id for receipt in history.items])))} if history.items else {}
        return jsonify(ok=True,destination=destination_value,po={"id":str(po.id),"po_ref":po.po_ref,"can_receive":can_receive},lines=rows,
            page=page.page,pages=page.pages,total=page.total,per_page=10,
            receipt_history={"page":history.page,"pages":history.pages,"total":history.total,
                "per_page":history.per_page,"has_next":history.has_next,"has_prev":history.has_prev,
                "full_details_url":url_for("local_factory_receiving.local_order_details",po_id=po.id,
                    q=q or None,page=page.page,history_page=history.page,dispatch_line_id=selected_dispatch_id,
                    _anchor="localReceiptHistory")},
            receipts=[{"id":str(row.id),"receipt_ref":row.receipt_ref,"purchase_order_line_id":str(receipt_line_map[row.id]),
                "dispatch_id":str(row.dispatch_id) if row.dispatch_id else None,
                "dispatch_line_id":str(row.dispatch_line_id) if row.dispatch_line_id else None,
                "good_qty":str(row.accepted_qty),"damage_qty":str(row.damage_qty),"batch":row.batch,
                "mfg_date":str(row.mfg_date),"exp_date":str(row.exp_date),"inventory_receipt_id":str(row.inventory_receipt_id) if row.inventory_receipt_id else None}
                for row in history.items])
    from ..procurement.factory_progress import managed
    today,yesterday,tomorrow=business_date_bounds()
    return render_template("warehouse_receipts/local_factory_details.html",po=po,line_page=page,lines=rows,history_page=history,
        q=q,can_receive=can_receive,destination=destination_value,request_key=uuid4().hex,mfg_max=(today if managed(po.id) else yesterday).isoformat(),exp_min=tomorrow.isoformat(),
        pagination_args={"po_id":po.id,"q":q,"dispatch_line_id":selected_dispatch_id},
        history_args={"po_id":po.id,"q":q,"page":page.page,"dispatch_line_id":selected_dispatch_id})


@bp.post("/<int:po_id>/receive")
@login_required
@edit_required
def receive_local_order(po_id):
    value=request.get_json(silent=True) or {}
    try:
        result=receive_local_factory_lines(po_id=po_id,actor_id=current_user.id,warehouse_id=value.get("warehouse_id"),
            sfda_status=value.get("sfda_status"),lines=value.get("lines"),request_key=value.get("request_key"))
        return jsonify(ok=True,replayed=result.replayed,inbound_receipt_id=str(result.inbound_receipt.id),
            receipt_ref=result.inbound_receipt.receipt_ref,receipt_ids=[str(value) for value in result.receipt_ids],
            message=("This receipt was already committed." if result.replayed else f"Local goods received: {result.inbound_receipt.receipt_ref}."))
    except PermissionError as exc:return jsonify(ok=False,message=str(exc)),403
    except WarehouseReceiptValidationError as exc:return jsonify(ok=False,message=str(exc)),400
