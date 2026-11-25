"""Read-only Warehouse 3D management-area projections.

Holding is a reservation view, not an Inventory position. Damage is recorded
incident history: the present schema does not track damaged-stock disposition
or a dedicated damage warehouse/location. Never advertise it as physical stock.
"""
from __future__ import annotations
from sqlalchemy import select, func, cast, String, case, or_, literal, union
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport as Damage
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InboundReceiptBatch, InboundReceiptLine
from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reporting import holding_items_statement, line_location_label

DAMAGE_SCOPE = ("Recorded damage history, NOT current damaged On Hand. Only incidents whose canonical receipt allocation history identifies exactly one Warehouse are shown. "
                "Unassigned or multi-warehouse incidents are excluded, not guessed. Damaged-stock location/disposition is not recorded. "
                "Multiple receipt batches on one incident share one incident quantity; no per-batch damage split is invented.")
HOLDING_SCOPE = ("Virtual reservation area. Remaining Held is already part of physical rack stock; do not add it to On Hand. "
                 "Remaining Held and locations include only current reservation positions in this Warehouse. Original/released/transferred quantities are the full Holding-line history. Release/cancel changes reservations, not physical stock.")


def damage_statement(warehouse_id: int):
    # UNION, not UNION ALL: one incident may have multiple legitimate paths to
    # the same inventory receipt. Deduplicate BEFORE aggregation.
    links = union(
        select(Damage.id.label("damage_id"), WarehouseReceipt.inventory_receipt_id.label("inventory_id"))
        .join(WarehouseReceipt,WarehouseReceipt.id==Damage.warehouse_receipt_id).where(WarehouseReceipt.inventory_receipt_id.is_not(None)),
        select(Damage.id.label("damage_id"), InventoryReceipt.id.label("inventory_id"))
        .join(InventoryReceipt,InventoryReceipt.warehouse_receipt_id==Damage.warehouse_receipt_id),
        select(Damage.id.label("damage_id"),InboundReceiptBatch.inventory_receipt_id.label("inventory_id"))
        .join(InboundReceiptBatch,InboundReceiptBatch.inbound_receipt_line_id==Damage.inbound_receipt_line_id)
        .where(InboundReceiptBatch.inventory_receipt_id.is_not(None)),
        select(Damage.id.label("damage_id"),WarehouseReceipt.inventory_receipt_id.label("inventory_id"))
        .join(InboundReceiptLine,InboundReceiptLine.id==Damage.inbound_receipt_line_id)
        .join(WarehouseReceipt,WarehouseReceipt.id==InboundReceiptLine.warehouse_receipt_id)
        .where(WarehouseReceipt.inventory_receipt_id.is_not(None)),
    ).subquery("damage_inventory_lineage")
    scoped=(select(links.c.damage_id,
                   func.min(Location.warehouse_id).label("warehouse_id"),
                   func.string_agg(func.distinct(InventoryReceipt.batch),literal(" / ")).label("batches"))
            .select_from(links).join(InventoryReceipt,InventoryReceipt.id==links.c.inventory_id)
            .outerjoin(InventoryReceiptLocation,InventoryReceiptLocation.receipt_id==links.c.inventory_id)
            .outerjoin(Location,Location.id==InventoryReceiptLocation.location_id)
            .group_by(links.c.damage_id)
            .having(func.count(func.distinct(Location.warehouse_id))==1,
                    func.count(func.distinct(links.c.inventory_id))==func.count(func.distinct(case((Location.warehouse_id.is_not(None),links.c.inventory_id)))),
                    func.min(Location.warehouse_id)==int(warehouse_id)).subquery("damage_single_warehouse"))
    return (select(Damage.id,Damage.damage_ref,Damage.item_id,Item.item_code,Item.nupco_code,Item.item_name,
                   scoped.c.batches,Damage.damage_qty,Damage.remarks,Damage.reported_at,
                   func.coalesce(User.username,"Former user").label("recorded_by"),WarehouseReceipt.receipt_ref,
                   Damage.inbound_receipt_line_id,scoped.c.warehouse_id)
            .select_from(Damage).join(scoped,scoped.c.damage_id==Damage.id).join(Item,Item.id==Damage.item_id)
            .outerjoin(User,User.id==Damage.reported_by).outerjoin(WarehouseReceipt,WarehouseReceipt.id==Damage.warehouse_receipt_id))


def area_statement(kind: str, warehouse_id: int, query=""):
    if kind=="holding":
        statement=holding_items_statement({"warehouse_id":int(warehouse_id),"sort":"date","direction":"desc"},active_only=True)
        rows=statement.order_by(None).subquery("active_warehouse_held")
        statement=select(rows)
        if query:
            p=f"%{query}%"
            statement=statement.where(or_(rows.c.holding_ref.ilike(p),rows.c.stored_holding_ref.ilike(p),rows.c.held_for.ilike(p),rows.c.item_code.ilike(p),
                                         cast(rows.c.nupco_code,String).ilike(p),rows.c.item_name.ilike(p),rows.c.batch.ilike(p)))
        return statement.order_by(rows.c.created_at.desc(),rows.c.holding_id.desc(),rows.c.line_id)
    if kind=="damage":
        rows=damage_statement(warehouse_id).subquery("selected_warehouse_damage")
        statement=select(rows)
        if query:
            p=f"%{query}%"
            statement=statement.where(or_(rows.c.damage_ref.ilike(p),rows.c.item_code.ilike(p),cast(rows.c.nupco_code,String).ilike(p),
                                         rows.c.item_name.ilike(p),rows.c.batches.ilike(p),rows.c.remarks.ilike(p)))
        return statement.order_by(rows.c.reported_at.desc(),rows.c.id.desc())
    raise ValueError("Unknown warehouse management area.")


def summary_statement(statement, kind):
    rows=statement.order_by(None).subquery("area_summary_rows")
    qty=rows.c.line_remaining if kind=="holding" else rows.c.damage_qty
    return select(func.count().label("total"),func.count(func.distinct(rows.c.item_id)).label("items"),func.coalesce(func.sum(qty),0).label("quantity")).select_from(rows)


def serialize_area_row(row, kind):
    common={"item_code":str(row["item_code"] or ""),"nupco":str(row["nupco_code"] or ""),"item_name":row["item_name"]}
    if kind=="holding":
        return {**common,"id":str(row["line_id"]),"reference":row["holding_ref"],"held_for":row["held_for"],"batch":row["batch"],
                "location":line_location_label(row),"original":str(row["line_original"]),"released":str(row["line_released"]),
                "transferred":str(row["line_transferred"]),"cancelled":str(row["line_cancelled"]),"remaining":str(row["line_remaining"]),
                "status":row["effective_status"],"date":format_business_date(row["created_at"]),"remarks":row["remarks"]}
    return {**common,"id":str(row["id"]),"reference":row["damage_ref"],"batch":row["batches"] or "Not recorded",
            "quantity":str(row["damage_qty"]),"reason":row["remarks"],"receipt":row["receipt_ref"] or f"Inbound line {row['inbound_receipt_line_id']}",
            "date":format_business_date(row["reported_at"]),"recorded_by":row["recorded_by"],"location":"Not recorded for damaged stock"}


def area_page(kind, warehouse_id, query="", page=1):
    stmt=area_statement(kind,warehouse_id,query)
    summary=db.session.execute(summary_statement(stmt,kind)).mappings().one()
    total=int(summary["total"] or 0);pages=max(1,(total+9)//10);page=min(max(1,int(page)),pages)
    rows=db.session.execute(stmt.limit(10).offset((page-1)*10)).mappings()
    return {"ok":True,"kind":kind,"warehouse_id":str(warehouse_id),"rows":[serialize_area_row(r,kind) for r in rows],
            "page":page,"pages":pages,"total":total,"items":int(summary["items"] or 0),"quantity":str(summary["quantity"] or 0),
            "scope":HOLDING_SCOPE if kind=="holding" else DAMAGE_SCOPE}
