from __future__ import annotations
from . import flavours as receipt_flavours
from uuid import uuid4
from flask import g, Blueprint, abort, current_app, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from apex_runtime.placement_details import unit_label
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_date_bounds, format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.factory.dispatch import local_dispatch_receipt_values
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from ..factory.dispatch_models import FactoryDispatchLineBatch
from ..factory.models import LocalFactoryReceiptSubmission as Submission
from ..inventory.models import InboundReceipt, InboundReceiptLine
from ..inventory.sfda import sfda_status_label
from ..procurement.factory_progress import life_line_search, life_line_references, managed
from ..shipments.queries import supplier_references
from .services import current_unallocated_by_inventory
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import exact_qty
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderDispatchLine, PurchaseOrderLine, SupplierResponse
from SIERRA_HEALTHCARE.app.modules.procurement.receiving_balance import receipt_lineage_statement
from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .local_factory import (WarehouseReceiptValidationError, local_receiving_po,
    receive_local_factory_lines, require_receiving_actor, local_receiving_lines_statement,
    local_receiving_capacity_statement, outstanding_dispatch_lots)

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
            PurchaseOrderLine.id.in_(life_line_search(q)), Item.item_code.ilike(needle,escape="\\"),Item.item_name.ilike(needle,escape="\\"),(Item.nupco_code.ilike(needle,escape="\\") | Item.nupco_shared_code.ilike(needle,escape="\\"))))
        supplier_match = select(SupplierResponse.purchase_order_id).where(
            SupplierResponse.supplier_reference.ilike(needle, escape="\\"))
        receipt_match = select(WarehouseReceipt.purchase_order_id).where(
            WarehouseReceipt.receipt_ref.ilike(needle, escape="\\"))
        inbound_match = select(Submission.purchase_order_id).join(InboundReceipt,
            InboundReceipt.id == Submission.inbound_receipt_id).where(InboundReceipt.receipt_ref.ilike(needle, escape="\\"))
        dispatch_match = select(PurchaseOrderDispatchLine.purchase_order_id).join(PurchaseOrderDispatch).where(
            PurchaseOrderDispatch.transport_mode=="LOCAL", PurchaseOrderDispatch.is_active.is_(True),
            PurchaseOrderDispatch.dispatch_ref.ilike(needle, escape="\\"))
        stmt=stmt.where(or_(PurchaseOrder.id.in_(supplier_match), PurchaseOrder.id.in_(receipt_match),
            PurchaseOrder.id.in_(inbound_match), PurchaseOrder.id.in_(dispatch_match), PurchaseOrder.po_ref.ilike(needle,escape="\\"),PurchaseOrder.id.in_(matching)))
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
    return render_template("warehouse_receipts/local_factory_list.html",po_page=page,q=q,status=status,
        supplier_refs=supplier_references(ids),can_edit=module_permissions(current_user,"warehouse_receipt").edit)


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
    batches=outstanding_dispatch_lots(ids)
    return jsonify(ok=True,results=[{"id":str(row.dispatch_line_id),"dispatch_ref":row.dispatch_ref,
        "batches":batches.get(int(row.dispatch_line_id),[]),
        "remaining_qty":str(row.remaining),"label":f"{row.dispatch_ref} · {row.dispatch_date.isoformat()} · {int(row.remaining):,} remaining"}
        for row in selected],page=page.page,pages=page.pages,total=page.total,has_next=page.has_next,has_prev=page.has_prev)


def _receipt_summary(po_id, inbound_id, *, dispatch_line_id=None):
    # Look up the committed transaction, never trust quantities or references from a redirect.
    rows = list(db.session.scalars(select(WarehouseReceipt)
        .join(InboundReceiptLine, InboundReceiptLine.warehouse_receipt_id == WarehouseReceipt.id)
        .join(Submission, Submission.inbound_receipt_id == InboundReceiptLine.inbound_receipt_id)
        .where(Submission.purchase_order_id == po_id, InboundReceiptLine.inbound_receipt_id == inbound_id,
               WarehouseReceipt.purchase_order_id == po_id,
               WarehouseReceipt.shipment_id.is_(None)).order_by(WarehouseReceipt.id)))
    if not rows or (dispatch_line_id is not None and not any(r.dispatch_line_id == dispatch_line_id for r in rows)):
        abort(404)
    if dispatch_line_id is not None:
        header = next(r.dispatch_id for r in rows if r.dispatch_line_id == dispatch_line_id)
        rows = [r for r in rows if r.dispatch_id == header]
    live = current_unallocated_by_inventory(rows)
    good = sum(row.accepted_qty for row in rows)
    damage = sum(row.damage_qty for row in rows)
    pending = sum(int(live.get(row.inventory_receipt_id, 0)) for row in rows)
    inbound = db.session.get(InboundReceipt, inbound_id)
    # The permanent receipt-to-dispatch relationship survives complete receipt.
    # Outstanding stock is an entry limit and must never decide navigation.
    selected = rows[0].dispatch_line_id if len({r.dispatch_id for r in rows}) == 1 else None
    next_url = (url_for("local_factory_receiving.local_order_details", po_id=po_id,
                        saved=inbound_id, dispatch_line_id=selected)
                if selected or not any(r.dispatch_id for r in rows)
                else url_for("warehouse_receipts.list_receipts"))
    return dict(committed=True, inbound_receipt_id=str(inbound_id), receipt_ref=inbound.receipt_ref,
        receipt_ids=[str(row.id) for row in rows], receipt_refs=[row.receipt_ref for row in rows],
        good_qty=str(good), damage_qty=str(damage), allocated_qty=str(good-pending), pending_qty=str(pending),
        next_url=next_url, selected_dispatch_line_id=str(selected) if selected else None,
        message=f"Saved {inbound.receipt_ref} · {good:,} good · {damage:,} damaged · {good-pending:,} allocated · {pending:,} pending allocation")


@bp.get("/<int:po_id>/submission/<key>")
@login_required
@view_required
def receipt_submission(po_id, key):
    """Resolve an uncertain POST by the exact original operation, PO and actor."""
    from ..procurement.confirmation_rules import idempotency_key
    try:
        local_receiving_po(current_user, po_id)
        key = idempotency_key(key)
    except PermissionError:
        abort(403)
    except ValueError:
        abort(404)
    inbound_id = db.session.scalar(select(Submission.inbound_receipt_id).where(
        Submission.purchase_order_id == po_id, Submission.actor_id == current_user.id, Submission.request_key == key))
    response = jsonify(ok=True, **(_receipt_summary(po_id, inbound_id) if inbound_id else {"committed": False}))
    response.cache_control.no_store = True
    return response


def _query_identity(field):
    if field not in request.args:
        return None
    try:
        return exact_qty(request.args[field], field, positive=True)
    except ValueError:
        abort(404)


def _dispatch_picker(po, stmt):
    """A PO-only bookmark can select a physical delivery but cannot open its order balance."""
    source = local_dispatch_receipt_values(po_ids=(po.id,)).subquery("life_dispatch_picker")
    grouped = (select(source.c.dispatch_id, func.min(source.c.dispatch_line_id).label('line_id'))
        .where(source.c.line_id.in_(stmt.with_only_columns(PurchaseOrderLine.id)))
        .group_by(source.c.dispatch_id).subquery("life_dispatch_headers"))
    page = paginate(select(PurchaseOrderDispatch).join(grouped, grouped.c.dispatch_id == PurchaseOrderDispatch.id)
        .order_by(PurchaseOrderDispatch.dispatch_date.desc(), PurchaseOrderDispatch.id.desc()), request.args.get('page',1))
    anchors = dict(db.session.execute(select(grouped).where(
        grouped.c.dispatch_id.in_([row.id for row in page.items]))).tuples().all()) if page.items else {}
    choices = [dict(id=str(anchors[row.id]), dispatch_ref=row.dispatch_ref, date=row.dispatch_date.isoformat(),
        url=url_for('local_factory_receiving.local_order_details', po_id=po.id, dispatch_line_id=anchors[row.id]))
        for row in page.items]
    if request.args.get('format') == 'json':
        response = jsonify(ok=True, po={'po_ref':po.po_ref}, dispatches=choices, page=page.page, pages=page.pages)
        response.cache_control.no_store = True
        return response
    return render_template("warehouse_receipts/local_life_dispatches.html", po=po, choices=choices, page=page)


@bp.get("/<int:po_id>")
@login_required
@view_required
def local_order_details(po_id):
    try:po=local_receiving_po(current_user,po_id)
    except PermissionError:abort(403)
    q=request.args.get("q", "").strip()[:300]
    stmt=local_receiving_lines_statement(po_ids=(po.id,)).options(joinedload(PurchaseOrderLine.item))
    saved_id = _query_identity("saved")
    selected_dispatch_id = _query_identity("dispatch_line_id")
    saved = _receipt_summary(po.id, saved_id, dispatch_line_id=selected_dispatch_id) if saved_id else None
    if saved and not selected_dispatch_id and saved.get("selected_dispatch_line_id"):
        selected_dispatch_id = int(saved["selected_dispatch_line_id"])
    is_managed = bool(managed(po.id))
    batched = select(FactoryDispatchLineBatch.id).join(PurchaseOrderDispatchLine,
        PurchaseOrderDispatchLine.id == FactoryDispatchLineBatch.dispatch_line_id).where(
        PurchaseOrderDispatchLine.purchase_order_id == po.id)
    if selected_dispatch_id:
        batched = batched.where(PurchaseOrderDispatchLine.id == selected_dispatch_id)
    dispatch_only = is_managed or bool(db.session.scalar(batched.limit(1)))
    if dispatch_only:
        # The generic response tracker must not expand this route back to its
        # purchase order. Only a checked, current dispatch may supply a stage.
        g.receiving_dispatch = None
    if dispatch_only and selected_dispatch_id is None:
        return _dispatch_picker(po, stmt)
    selected = None
    shipment = {}
    if selected_dispatch_id is not None:
        available_sources=local_dispatch_receipt_values(po_ids=(po.id,)).subquery("selected_receiving_dispatch")
        # Selection is identity-based. A zero balance closes entry, never the receipt history.
        selected = db.session.execute(select(available_sources).where(
            available_sources.c.dispatch_line_id == selected_dispatch_id,
            available_sources.c.line_id.in_(stmt.with_only_columns(PurchaseOrderLine.id)
                .where(PurchaseOrderLine.item_id == available_sources.c.item_id).correlate(available_sources)))).one_or_none()
        if selected is None:
            abort(404)
        if dispatch_only:
            # The queue anchor is a permanent dispatch-line ID. A dispatch can
            # include several distinct item lines, but no other dispatch.
            shipment = {r.line_id:r for r in db.session.execute(select(available_sources,
                PurchaseOrderDispatchLine.stock_uom).join(PurchaseOrderDispatchLine,
                    PurchaseOrderDispatchLine.id == available_sources.c.dispatch_line_id).where(
                available_sources.c.dispatch_id == selected.dispatch_id,
                available_sources.c.line_id.in_(stmt.with_only_columns(PurchaseOrderLine.id)
                    .where(PurchaseOrderLine.item_id == available_sources.c.item_id).correlate(available_sources))))}
            g.receiving_dispatch = (selected.dispatch_id, selected.dispatch_ref, selected.dispatch_date,
                                    all(not row.remaining for row in shipment.values()))
            stmt=stmt.where(PurchaseOrderLine.id.in_(shipment))
            q = ""
        else:
            stmt=stmt.where(PurchaseOrderLine.id==selected.line_id)
    if q:
        needle="%"+q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
        stmt=stmt.where(or_(PurchaseOrderLine.id.in_(life_line_search(q)), Item.item_code.ilike(needle,escape="\\"),Item.item_name.ilike(needle,escape="\\"),(Item.nupco_code.ilike(needle,escape="\\") | Item.nupco_shared_code.ilike(needle,escape="\\"))))
    page=paginate(stmt.order_by(PurchaseOrderLine.id),request.args.get("page",1),per_page=10)
    ids=[line.id for line in page.items]
    values=local_receiving_capacity_statement(line_ids=ids,po_ids=(po.id,)).subquery("page_receiving_values")
    balances={int(row.line_id):row for row in db.session.execute(select(values).where(values.c.line_id.in_(ids)))} if ids else {}
    dispatch_options={}
    if ids:
        sources=local_dispatch_receipt_values(line_ids=ids,po_ids=(po.id,)).subquery("page_dispatch_sources")
        ranked=select(sources,func.row_number().over(partition_by=sources.c.line_id,
            order_by=(sources.c.dispatch_date,sources.c.dispatch_id,sources.c.dispatch_line_id)).label("position"))
        if selected is not None:
            ranked=ranked.where(sources.c.dispatch_id == selected.dispatch_id if dispatch_only else sources.c.dispatch_line_id == selected_dispatch_id)
        ranked=ranked.where(sources.c.remaining>0).subquery("ranked_dispatch_sources")
        for row in db.session.execute(select(ranked).where(or_(ranked.c.position<=11,
                ranked.c.dispatch_line_id==selected_dispatch_id)).order_by(ranked.c.line_id,ranked.c.position)):
            dispatch_options.setdefault(int(row.line_id),[]).append({"id":str(row.dispatch_line_id),
                "dispatch_ref":row.dispatch_ref,"dispatch_date":row.dispatch_date.isoformat(),"remaining_qty":str(row.remaining)})
    dispatch_batches = outstanding_dispatch_lots(int(source['id']) for sources in dispatch_options.values() for source in sources)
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
    if dispatch_only:
        rows=[]
        for line in page.items:
            source=shipment[line.id]
            permitted=min(source.remaining, balances[line.id].remaining) if line.id in balances else 0
            rows.append(dict(id=str(line.id), line_number=line.line_number, item_name=line.item.item_name,
                item_code=line.item.item_code, nupco_code=line.item.nupco_code,
                uom=unit_label(line.item.stock_uom or source.stock_uom or line.item.factory_order_uom),
                shipment_qty=str(source.dispatched), good_received_qty=str(source.good),
                remaining_qty=str(permitted), requires_dispatch=True, selected_dispatch_id=str(source.dispatch_line_id),
                dispatch_options=dispatch_options.get(line.id,[]), dispatch_has_next=False))
    else:
        rows=[{"id":str(line.id),"line_number":line.line_number,"item_name":line.item.item_name,"item_code":line.item.item_code,
        "nupco_code":line.item.nupco_code,"ordered_qty":str(line.ordered_qty),
        "confirmed_qty":str(balances[line.id].confirmed) if line.id in balances else None,
        "received_qty":str(selected.received if selected else (balances[line.id].received if line.id in balances else 0)),
        "remaining_qty":str((min(selected.remaining,balances[line.id].remaining) if selected else balances[line.id].remaining)
            if line.id in balances else 0),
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
        history_stmt=history_stmt.where(WarehouseReceipt.dispatch_line_id.in_([r.dispatch_line_id for r in shipment.values()])
            if dispatch_only else WarehouseReceipt.dispatch_line_id==selected_dispatch_id)
    from ..inventory.models import InventoryReceipt
    history=paginate(history_stmt
        .options(joinedload(WarehouseReceipt.dispatch), joinedload(WarehouseReceipt.damage_report),
                 joinedload(WarehouseReceipt.inventory_receipt).joinedload(InventoryReceipt.flavour))
        .order_by(WarehouseReceipt.created_at.desc(),WarehouseReceipt.id.desc()),
        request.args.get("history_page",1),per_page=10)
    receipt_lines = {row.receipt_id: row for row in db.session.execute(
        select(receipt_lineage.c.receipt_id, receipt_lineage.c.line_id, Item.item_name, Item.item_code)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == receipt_lineage.c.line_id)
        .join(Item, Item.id == PurchaseOrderLine.item_id)
        .where(receipt_lineage.c.receipt_id.in_([r.id for r in history.items])))} if history.items else {}
    refs = life_line_references(set(ids).union(r.line_id for r in receipt_lines.values()))
    supplier_ref = supplier_references((po.id,)).get(po.id, "—")
    for row in rows:
        row["life_line_reference"] = refs.get(int(row["id"]))
    from .evidence import for_receipts
    proofs = for_receipts(current_user,history.items)
    receipts = []
    for r in history.items:
        info = receipt_lines[r.id]
        receipts.append(dict(evidence=proofs.get(r.id),id=str(r.id), receipt_ref=r.receipt_ref, po_ref=po.po_ref,
            purchase_order_line_id=str(info.line_id), life_line_reference=refs.get(info.line_id),
            **receipt_flavours.labels(info, r.inventory_receipt),
            dispatch_id=str(r.dispatch_id) if r.dispatch_id else None,
            dispatch_line_id=str(r.dispatch_line_id) if r.dispatch_line_id else None,
            dispatch_ref=r.dispatch.dispatch_ref if r.dispatch else None,
            shipment_qty=str(shipment[info.line_id].dispatched) if dispatch_only else str(selected.dispatched) if selected else None,
            uom=unit_label(shipment[info.line_id].stock_uom) if dispatch_only else None,
            good_qty=str(r.accepted_qty), damage_qty=str(r.damage_qty), missing_qty=str(r.missing_qty),
            damage_ref=r.damage_report.damage_ref if r.damage_report else None, batch=r.batch,
            mfg_date=str(r.mfg_date), exp_date=str(r.exp_date), received_at=r.created_at.isoformat(), received_date=format_business_date(r.created_at),
            sfda_status_label=sfda_status_label(r.sfda_status),
            inventory_receipt_id=str(r.inventory_receipt_id) if r.inventory_receipt_id else None))
    can_receive = (module_permissions(current_user,"warehouse_receipt").edit and po.status!="CANCELLED"
                   and any(int(row["remaining_qty"]) > 0 and (not dispatch_only or
                       dispatch_batches.get(int(row["selected_dispatch_id"]))) for row in rows))
    if can_receive:
        choices = receipt_flavours.line_choices(line.item_id for line in page.items)
        for line, entry in zip(page.items, rows):
            entry["flavours"] = choices.get(line.item_id)
    request_key = uuid4().hex
    history_url = url_for("local_factory_receiving.local_order_details",po_id=po.id,
        q=q or None,page=page.page,history_page=history.page,dispatch_line_id=selected_dispatch_id,
        _anchor="localReceiptHistory")
    if request.args.get("format")=="json":
        payload = dict(ok=True,destination=destination_value,
            po=dict(id=str(po.id),po_ref=po.po_ref,supplier_reference=supplier_ref,can_receive=can_receive),
            lines=rows,page=page.page,pages=page.pages,total=page.total,per_page=10,
            receipt_history=dict(page=history.page,pages=history.pages,total=history.total,
                per_page=history.per_page,has_next=history.has_next,has_prev=history.has_prev,full_details_url=history_url),
            receipts=receipts)
        if dispatch_only and rows:
            manifest=[]
            for line in rows:
                lots=dispatch_batches.get(int(line['selected_dispatch_id']), [])
                allowed=bool(can_receive and int(line["remaining_qty"]) and lots)
                status="Received" if not shipment[int(line["id"])].remaining else "Awaiting Receipt" if lots else "No eligible batch"
                manifest.append(dict(**line, po_ref=po.po_ref, can_receive=allowed, batches=lots, receiving_status_label=status))
            open_line=any(line['can_receive'] for line in manifest)
            accounted=all(not row.remaining for row in shipment.values())
            payload["shipment"]=dict(kind="local_factory", id=str(selected_dispatch_id),
                actor_id=str(current_user.id), po_id=str(po.id), po_ref=po.po_ref, supplier_reference=supplier_ref,
                life_line_reference=" · ".join(line["life_line_reference"] for line in rows if line["life_line_reference"]),
                supplier=po.supplier_name_snapshot or "Sierra Life", shipment_ref=selected.dispatch_ref, dispatch_ref=selected.dispatch_ref,
                shipment_qty=str(sum(row.dispatched for row in shipment.values())),
                good_received_qty=str(sum(row.good for row in shipment.values())),
                damage_qty=str(sum(row.received-row.good for row in shipment.values())),
                remaining_qty=str(sum(int(line["remaining_qty"]) for line in rows)),
                receiving_status_label="Received" if accounted else "Awaiting Receipt", can_receive=open_line, allow_partial=True,
                fully_accounted=accounted, sfda_selection_required=open_line,
                receipt_sfda_status_label=receipts[0]["sfda_status_label"] if receipts else None,
                warehouses=[dict(id=str(pk),code=code,name=name) for pk,code,name in db.session.execute(
                    select(Warehouse.id,Warehouse.warehouse_code,Warehouse.warehouse_name)
                    .where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code,Warehouse.id))] if open_line else [],
                warehouse_id=destination_value["id"] if destination_value else None,
                lines=manifest, receipts=receipts, history_url=history_url, request_key=request_key,
                receive_url=url_for("local_factory_receiving.receive_local_order",po_id=po.id))
        elif selected and rows:
            line = rows[0]
            options = line["dispatch_options"]
            lots = options[0]["batches"] if options else []
            if not lots and not is_managed and int(line["remaining_qty"]):
                # Older direct deliveries predate dispatched lots and require manual batch entry.
                payload["legacy_url"] = url_for("local_factory_receiving.local_order_details",
                    po_id=po.id, dispatch_line_id=selected_dispatch_id, legacy=1)
            else:
                open_line = bool(can_receive and lots)
                status = ("Received" if not selected.remaining else
                          "Awaiting Receipt" if lots and int(line["remaining_qty"]) else "No eligible batch")
                payload["shipment"] = dict(kind="local_factory", id=str(selected_dispatch_id),
                    actor_id=str(current_user.id),po_id=str(po.id),po_ref=po.po_ref,supplier_reference=supplier_ref,
                    life_line_reference=line["life_line_reference"],supplier=po.supplier_name_snapshot or "Sierra Life",
                    shipment_ref=selected.dispatch_ref,dispatch_ref=selected.dispatch_ref,
                    shipment_qty=str(selected.dispatched),good_received_qty=str(selected.good),
                    damage_qty=str(selected.received-selected.good),remaining_qty=line["remaining_qty"],
                    receiving_status_label=status, can_receive=open_line, allow_partial=True,
                    fully_accounted=not int(line["remaining_qty"]),sfda_selection_required=open_line,
                    receipt_sfda_status_label=receipts[0]["sfda_status_label"] if receipts else None,
                    warehouses=[dict(id=str(pk),code=code,name=name) for pk,code,name in db.session.execute(
                        select(Warehouse.id,Warehouse.warehouse_code,Warehouse.warehouse_name)
                        .where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code,Warehouse.id))] if open_line else [],
                    warehouse_id=destination_value["id"] if destination_value else None,
                    lines=[dict(**line,po_ref=po.po_ref,can_receive=open_line,batches=lots,
                        shipment_qty=str(selected.dispatched),good_received_qty=str(selected.good),receiving_status_label=status)],
                    receipts=receipts,history_url=history_url,request_key=request_key,
                    receive_url=url_for("local_factory_receiving.receive_local_order",po_id=po.id))
        response = jsonify(payload)
        response.cache_control.no_store = True
        return response
    today,yesterday,tomorrow=business_date_bounds()
    # Maintain the pre-dispatch workflow only for legacy unbatched deliveries.
    use_shared = dispatch_only
    return render_template("warehouse_receipts/local_life_details.html" if use_shared else "warehouse_receipts/local_factory_details.html",
        po=po,line_page=page,lines=rows,history_page=history,receipts=receipts,selected=selected,saved=saved,
        supplier_ref=supplier_ref,q=q,can_receive=can_receive,destination=destination_value,request_key=request_key,
        mfg_max=(today if is_managed else yesterday).isoformat(),exp_min=tomorrow.isoformat(),
        pagination_args={"po_id":po.id,"q":q,"dispatch_line_id":selected_dispatch_id},
        history_args={"po_id":po.id,"q":q,"page":page.page,"dispatch_line_id":selected_dispatch_id})


@bp.post("/<int:po_id>/receive")
@login_required
@edit_required
def receive_local_order(po_id):
    value=request.get_json(silent=True) or {}
    if not isinstance(value, dict):
        return jsonify(ok=False, message="Invalid receipt submission."), 400
    try:
        result=receive_local_factory_lines(evidence_id=value.get("evidence_id"),po_id=po_id,actor_id=current_user.id,warehouse_id=value.get("warehouse_id"),
            sfda_status=value.get("sfda_status"),lines=value.get("lines"),request_key=value.get("request_key"))
    except PermissionError as exc:return jsonify(ok=False,message=str(exc)),403
    except WarehouseReceiptValidationError as exc:return jsonify(ok=False,message=str(exc)),400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Local Factory receipt failed for purchase order %s", po_id)
        return jsonify(ok=False,message="Unable to verify receipt. Retry this same submission to check its saved status."),500

    try:
        return jsonify(ok=True, replayed=result.replayed, **_receipt_summary(po_id,result.inbound_receipt.id))
    except Exception:
        from .routes import _committed_without_detail
        return _committed_without_detail("Warehouse Receipt", po_id, replayed=result.replayed,
                                         receipt_ids=[str(i) for i in result.receipt_ids])

@bp.context_processor
def evidence_settings():
    from .evidence import policy
    return dict(proof_policy=policy(current_user))
