"""Read-only actual Holding stock and separate recorded damage history."""
from __future__ import annotations
from ..items.models import ItemFlavour as F
from sqlalchemy import select, func, cast, String, case, or_, literal, union
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport as Damage
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InboundReceiptBatch, InboundReceiptLine
from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import (
    WarehouseStockHolding as Holding, WarehouseStockHoldingLine as HoldingLine,
    WarehouseStockHoldingPosition as HoldingPosition, ACTIVE_STATUSES,
)

DAMAGE_SCOPE = ("Recorded damage history, NOT current damaged On Hand. Only incidents whose canonical receipt allocation history identifies exactly one Warehouse are shown. "
                "Unassigned or multi-warehouse incidents are excluded, not guessed. Damaged-stock location/disposition is not recorded. "
                "Multiple receipt batches on one incident share one incident quantity; no per-batch damage split is invented.")
HOLDING_SCOPE = ("Current physical stock at this warehouse's actual Holding locations. This stock is already included in physical inventory. "
                 "Booked stock retains its existing booking; moving it here does not create another Held Stock reservation. "
                 "In-place reservations on ordinary shelves are not physical Holding Area stock.")


def holding_statement(warehouse_id: int):
    """One row per physical allocation, regardless of reservation-owner count."""
    ids = (select(InventoryReceiptLocation.id)
           .join(Location, Location.id == InventoryReceiptLocation.location_id)
           .where(Location.warehouse_id == int(warehouse_id), Location.location_kind == LOCATION_KIND_HOLDING))
    balances = inventory_location_balance_subquery("warehouse_area_physical_holding", allocation_ids=ids)
    references = (select(HoldingPosition.inventory_allocation_id.label("allocation_id"),
                         func.string_agg(func.distinct(Holding.display_reference), literal(" / ")).label("holding_refs"))
                  .select_from(HoldingPosition)
                  .join(HoldingLine, HoldingLine.id == HoldingPosition.holding_line_id)
                  .join(Holding, Holding.id == HoldingLine.holding_id)
                  .where(HoldingPosition.inventory_allocation_id.in_(ids), HoldingPosition.allocated_qty > 0,
                         Holding.status.in_(ACTIVE_STATUSES))
                  .group_by(HoldingPosition.inventory_allocation_id).subquery("warehouse_area_holding_references"))
    return (select(balances.c.allocation_id.label("line_id"), InventoryReceipt.item_id,
                   func.coalesce(F.code,Item.item_code).label('item_code'), Item.nupco_code,
                   (Item.item_name+func.coalesce(' — '+F.name,'')).label('item_name'), InventoryReceipt.batch,
                   balances.c.damage_qty,balances.c.sample_qty,
                   InventoryReceipt.mfg_date, InventoryReceipt.exp_date, InventoryReceipt.display_reference.label("inventory_ref"),
                   Location.id.label("location_id"), Location.location_ref, Location.holding_name,
                   Warehouse.warehouse_code, balances.c.remaining_qty.label("line_remaining"),
                   balances.c.booking_allocated_qty, balances.c.on_hold_qty, balances.c.warehouse_held_qty,
                   balances.c.available_qty, references.c.holding_refs)
            .select_from(balances).join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
            .join(Item, Item.id == InventoryReceipt.item_id).outerjoin(F,F.id==InventoryReceipt.flavour_id).join(Location, Location.id == balances.c.location_id)
            .join(Warehouse, Warehouse.id == Location.warehouse_id)
            .outerjoin(references, references.c.allocation_id == balances.c.allocation_id)
            .where(balances.c.remaining_qty > 0, Location.warehouse_id == int(warehouse_id)))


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
        rows=holding_statement(warehouse_id).subquery("active_warehouse_held")
        statement=select(rows)
        if query:
            p="%"+str(query).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")+"%"
            statement=statement.where(or_(rows.c.holding_refs.ilike(p, escape="\\"),rows.c.location_ref.ilike(p, escape="\\"),rows.c.item_code.ilike(p, escape="\\"),
                                         cast(rows.c.nupco_code,String).ilike(p, escape="\\"),rows.c.item_name.ilike(p, escape="\\"),rows.c.batch.ilike(p, escape="\\")))
        return statement.order_by(rows.c.item_name, rows.c.exp_date, rows.c.batch, rows.c.line_id)
    if kind=="damage":
        rows=damage_statement(warehouse_id).subquery("selected_warehouse_damage")
        statement=select(rows)
        if query:
            p="%"+str(query).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")+"%"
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
        classifications = []
        if row["booking_allocated_qty"]: classifications.append("Booked stock in Holding Area")
        if row["damage_qty"]: classifications.append(f'Damage · {int(row["damage_qty"])}')
        if row["sample_qty"]: classifications.append(f'Samples · {int(row["sample_qty"])}')
        if row["warehouse_held_qty"]: classifications.append("Held Stock")
        if row["on_hold_qty"]: classifications.append("Sales On Hold")
        return {**common,"id":str(row["line_id"]),"reference":row["holding_refs"] or row["inventory_ref"],"batch":row["batch"],
                "location":format_location_display(row["warehouse_code"], None, None, location_kind=LOCATION_KIND_HOLDING, holding_name=row["holding_name"]),
                "location_id":str(row["location_id"]), "location_ref":row["location_ref"],
                "remaining":str(row["line_remaining"]), "quantity":str(row["line_remaining"]),
                "mfg":format_business_date(row["mfg_date"]), "exp":format_business_date(row["exp_date"]),
                "booked_qty":str(row["booking_allocated_qty"] or 0), "manual_held_qty":str(row["warehouse_held_qty"] or 0),
                "on_hold_qty":str(row["on_hold_qty"] or 0), "available_qty":str(row["available_qty"] or 0),
                "classification":" · ".join(classifications) or "Restricted physical stock", "status":"Restricted physical stock"}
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
