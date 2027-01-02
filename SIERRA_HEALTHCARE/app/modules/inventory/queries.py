from apex_runtime.action_registry import destination as action_destination
from sqlalchemy import String, cast
from .flavour_stock import match as flavour_match
from . import product_scope as products
from ..items.models import ItemFlavour
from SIERRA_HEALTHCARE.app.core.reference_presentation import inventory_search
from sqlalchemy import and_, case, exists, func, or_, select, literal
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery, operational_location_balance_subquery, operational_receipt_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import (
    STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR, STOCK_ISSUE_RESOLVED,
    InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_UNALLOCATED
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.intercompany_models import IncomingShipment, IncomingShipmentLine, IncomingShipmentBatch


def incoming_source_match(warehouse_receipt_id, pattern):
    """Qualified source references for an explicit search, without stock scans."""
    return exists(select(1).select_from(WarehouseReceipt)
        .join(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id)
        .join(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
        .join(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
        .where(WarehouseReceipt.id == warehouse_receipt_id,
            or_(IncomingShipmentLine.source_po_reference.ilike(pattern), IncomingShipment.source_reference.ilike(pattern),
                IncomingShipment.dispatch_reference.ilike(pattern))).correlate_except(WarehouseReceipt, IncomingShipmentBatch, IncomingShipmentLine, IncomingShipment))


def incoming_inventory_sources(receipt_ids):
    """One bounded projection for list/detail labels; no manifest JSON is read."""
    if not receipt_ids:
        return {}
    from SIERRA_HEALTHCARE.app.extensions import db
    rows = db.session.execute(select(InventoryReceipt.id.label('inventory_id'), IncomingShipment.id.label('handover_id'),
        IncomingShipment.source_instance, IncomingShipment.source_shipment_id, IncomingShipment.source_reference.label('shipment_ref'),
        IncomingShipment.dispatch_reference.label('dispatch_ref'), IncomingShipmentLine.source_po_reference.label('po_ref'),
        IncomingShipmentLine.source_purchase_order_id, IncomingShipmentLine.source_purchase_order_line_id,
        IncomingShipmentLine.source_line_id, IncomingShipmentBatch.source_batch_id, IncomingShipmentBatch.id.label('destination_batch_id'))
        .select_from(InventoryReceipt).join(WarehouseReceipt, WarehouseReceipt.id == InventoryReceipt.warehouse_receipt_id)
        .join(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id)
        .join(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
        .join(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
        .where(InventoryReceipt.id.in_(receipt_ids))).mappings()
    return {row['inventory_id']: {key: str(value) if key.endswith('_id') and value is not None else value
        for key, value in row.items()} for row in rows}


def _with_relations(stmt):
    return stmt.options(
        joinedload(InventoryReceipt.item), joinedload(InventoryReceipt.flavour),
        joinedload(InventoryReceipt.creator),
        selectinload(InventoryReceipt.allocations).joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
        selectinload(InventoryReceipt.allocations).selectinload(InventoryReceiptLocation.transfer_out_lines),
        selectinload(InventoryReceipt.transfer_out_lines),
        joinedload(InventoryReceipt.stock_removal).joinedload(InventoryStockRemoval.actor),
        joinedload(InventoryReceipt.purchase_order),
        joinedload(InventoryReceipt.shipment),
        joinedload(InventoryReceipt.dispatch),
        joinedload(InventoryReceipt.warehouse_receipt).joinedload(WarehouseReceipt.damage_report),
    )


def _with_list_relations(stmt):
    return stmt.options(
        joinedload(InventoryReceipt.item), joinedload(InventoryReceipt.flavour),
        joinedload(InventoryReceipt.purchase_order),
    )


def _active_stock_predicate():
    """Backward-compatible current-stock predicate using the canonical aggregate."""
    balances = operational_receipt_balance_subquery("inventory_active_receipt_balance_exists")
    return exists(
        select(1).where(
            balances.c.receipt_id == InventoryReceipt.id,
            balances.c.stock_removed.is_(False),
            balances.c.remaining_qty > 0,
        )
    )


def inventory_list_statement(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None):
    balances = operational_receipt_balance_subquery("inventory_list_receipt_balance",include_reservations=False)
    location_balances = operational_location_balance_subquery("inventory_list_location_balance",include_reservations=False)
    stmt = (
        select(InventoryReceipt)
        .join(InventoryReceipt.item)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InventoryReceipt.purchase_order_id)
        .outerjoin(WarehouseReceipt, WarehouseReceipt.id == InventoryReceipt.warehouse_receipt_id)
        .where(
            balances.c.stock_removed.is_(False),
            balances.c.remaining_qty > 0,
        )
    )
    sfda = (sfda_status or "").strip().upper()
    if sfda in {"CLEARED", "PENDING"}:
        stmt = stmt.where(InventoryReceipt.sfda_status == sfda)
    flag = (flag_status or "").strip().upper()
    if flag in {STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        stmt = stmt.where(InventoryReceipt.stock_issue_status == flag)
    permitted = products.warehouse_scope()
    if warehouse_id or getattr(products.viewer(), 'warehouse_ids', None) is not None:
        warehouse_match = exists(
            select(1)
            .select_from(location_balances)
            .join(Location, Location.id == location_balances.c.location_id)
            .where(
                location_balances.c.receipt_id == InventoryReceipt.id,
                location_balances.c.remaining_qty > 0,
                permitted, Location.warehouse_id == int(warehouse_id) if warehouse_id else True,
            )
        )
        stmt = stmt.where(warehouse_match)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        location_match = exists(
            select(1)
            .select_from(location_balances)
            .join(Location, Location.id == location_balances.c.location_id)
            .where(
                location_balances.c.receipt_id == InventoryReceipt.id,
                location_balances.c.remaining_qty > 0,
                permitted, or_(Location.main_location.ilike(pattern), Location.rack.ilike(pattern), Location.level.ilike(pattern), Location.aisle_name.ilike(pattern)),
            )
        )
        stmt = stmt.where(
            or_(
                inventory_search(InventoryReceipt.inventory_ref, pattern),
                InventoryReceipt.batch.ilike(pattern),
                products.code_match(pattern), flavour_match(pattern),
                PurchaseOrder.po_ref.ilike(pattern),
                WarehouseReceipt.receipt_ref.ilike(pattern),
                incoming_source_match(InventoryReceipt.warehouse_receipt_id, pattern),
                location_match,
            )
        )
    stmt = stmt.where(products.item_scope())
    return action_destination((_with_list_relations(stmt).order_by(InventoryReceipt.created_at.desc(), InventoryReceipt.id.desc())), 'inventory_receipt', InventoryReceipt.id)


def inventory_by_id_statement(receipt_id: int):
    return _with_relations(select(InventoryReceipt).where(InventoryReceipt.id == receipt_id).limit(1))


def _stock_report_location_subquery(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None, physical_export: bool = False, as_of=None):
    """Aggregate CURRENT active stock by PO + Item/Batch/date/Location.

    Current quantity comes from the shared exact-allocation PostgreSQL balance
    aggregate, so list/view/Transfer Out/Excel reconcile without overwriting
    historical Warehouse Allocation rows.
    """
    q = (search or "").strip()
    # Physical export is deliberately separate from normal operational pages.
    balances = (inventory_location_balance_subquery("inventory_report_location_balance", as_of=as_of)
                if physical_export else operational_location_balance_subquery("inventory_report_location_balance"))
    stmt = (
        select(
            InventoryReceipt.id.label("source_receipt_id"),
            InventoryReceipt.purchase_order_id.label("purchase_order_id"),
            func.coalesce(PurchaseOrder.po_ref, IncomingShipmentLine.source_po_reference).label("po_ref"),
            IncomingShipmentLine.source_purchase_order_id.label("source_purchase_order_id"),
            IncomingShipment.source_instance.label("source_instance"),
            Item.id.label("item_id"),
            func.coalesce(ItemFlavour.code,Item.item_code).label("item_code"),
            Item.nupco_code.label("nupco_code"),
            (Item.item_name + func.coalesce(" — " + ItemFlavour.name,"")).label("item_name"),
            Item.item_type.label("item_type"),
            Supplier.name.label("supplier_name"),
            InventoryReceipt.batch.label("batch"),
            func.string_agg(func.distinct(InventoryReceipt.display_reference + " [Record #" + cast(InventoryReceipt.id, String) + "]"), "; ").label("inventory_references"),
            InventoryReceipt.mfg_date.label("mfg_date"),
            InventoryReceipt.exp_date.label("exp_date"),
            InventoryReceipt.sfda_status.label("sfda_status"),
            InventoryReceipt.stock_issue_status.label("stock_issue_status"),
            InventoryReceipt.stock_issue_reason.label("stock_issue_reason"),
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location.label("main_location"),
            Location.rack.label("rack"),
            Location.level.label("level"),
            Location.aisle_name.label("aisle_name"),
            Location.location_kind.label("location_kind"),
            func.sum(balances.c.remaining_qty).label("location_qty"),
            func.sum(balances.c.booking_allocated_qty).label("booking_allocated_qty"),
            func.sum(balances.c.on_hold_qty).label("on_hold_qty"),
            func.sum(balances.c.held_stock_qty).label("held_stock_qty"),
            func.sum(balances.c.allocated_qty).label("allocated_qty"),
            func.sum(products.eligible_quantity(balances)).label("available_qty"),
        )
        .select_from(InventoryReceipt)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(ItemFlavour,ItemFlavour.id==InventoryReceipt.flavour_id)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InventoryReceipt.purchase_order_id)
        .outerjoin(WarehouseReceipt, WarehouseReceipt.id == InventoryReceipt.warehouse_receipt_id)
        .outerjoin(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id)
        .outerjoin(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
        .outerjoin(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(
            products.warehouse_scope(), products.item_scope(),
            ~exists(
                select(1)
                .select_from(InventoryStockRemoval)
                .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
            ),
            balances.c.remaining_qty > 0,
        )
    )
    sfda = (sfda_status or "").strip().upper()
    if sfda in {"CLEARED", "PENDING"}:
        stmt = stmt.where(InventoryReceipt.sfda_status == sfda)
    flag = (flag_status or "").strip().upper()
    if flag in {STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        stmt = stmt.where(InventoryReceipt.stock_issue_status == flag)
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    # Select the same receipt identities as the register first. A location
    # search must not drop the other balances of a matched receipt, or match
    # an extra receipt via a field that the register never searched.
    from flask import has_request_context, request
    args = request.args if has_request_context() else {}
    if q or args.get('action_required') or args.get('open_inventory'):
        visible = inventory_list_statement(q, sfda_status=sfda_status,
            flag_status=flag_status, warehouse_id=warehouse_id)
        if args.get('open_inventory'):
            visible = visible.where(InventoryReceipt.id == int(args['open_inventory']))
        stmt = stmt.where(InventoryReceipt.id.in_(visible.with_only_columns(InventoryReceipt.id).order_by(None)))
    return stmt.group_by(
        InventoryReceipt.id, InventoryReceipt.purchase_order_id,
        PurchaseOrder.po_ref,
        IncomingShipmentLine.source_po_reference, IncomingShipmentLine.source_purchase_order_id, IncomingShipment.source_instance,
        Item.id,
        Item.item_code,ItemFlavour.id,
        Item.nupco_code,
        Item.item_name,
        Item.item_type,
        Supplier.name,
        InventoryReceipt.batch,
        InventoryReceipt.mfg_date,
        InventoryReceipt.exp_date,
        InventoryReceipt.sfda_status,
        InventoryReceipt.stock_issue_status,
        InventoryReceipt.stock_issue_reason,
        Location.id,
        Warehouse.warehouse_code,
        Location.main_location,
        Location.rack,
        Location.level,
        Location.aisle_name,
        Location.location_kind,
    ).subquery("stock_by_location")


def inventory_stock_report_statement(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None, physical_export: bool = False, as_of=None):
    """Inventory Summary: one canonical PO + Item + Batch/date/status grouping, no Location columns."""
    by_location = _stock_report_location_subquery(
        search, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id, physical_export=physical_export, as_of=as_of
    )
    return (
        select(
            by_location.c.purchase_order_id,
            by_location.c.po_ref,
            by_location.c.source_purchase_order_id,
            by_location.c.source_instance,
            func.string_agg(func.distinct(by_location.c.inventory_references), "; ").label("inventory_references"),
            by_location.c.item_id,
            by_location.c.item_code,
            by_location.c.nupco_code,
            by_location.c.item_name,
            by_location.c.item_type,
            by_location.c.supplier_name,
            by_location.c.batch,
            by_location.c.mfg_date,
            by_location.c.exp_date,
            by_location.c.sfda_status,
            by_location.c.stock_issue_status,
            by_location.c.stock_issue_reason,
            func.sum(by_location.c.location_qty).label("total_quantity"),
            func.sum(by_location.c.booking_allocated_qty).label("booking_allocated_qty"),
            func.sum(by_location.c.on_hold_qty).label("on_hold_qty"),
            func.sum(by_location.c.held_stock_qty).label("held_stock_qty"),
            func.sum(by_location.c.allocated_qty).label("allocated_qty"),
            func.sum(by_location.c.available_qty).label("available_qty"),
        )
        .group_by(
            by_location.c.source_receipt_id, by_location.c.purchase_order_id, by_location.c.po_ref,
            by_location.c.source_purchase_order_id, by_location.c.source_instance,
            by_location.c.item_id, by_location.c.item_code, by_location.c.nupco_code,
            by_location.c.item_name, by_location.c.item_type, by_location.c.supplier_name,
            by_location.c.batch, by_location.c.mfg_date, by_location.c.exp_date,
            by_location.c.sfda_status, by_location.c.stock_issue_status, by_location.c.stock_issue_reason,
        )
        .order_by(
            by_location.c.item_name.asc(),
            by_location.c.item_code.asc(),
            by_location.c.batch.asc(),
            by_location.c.po_ref.asc().nullsfirst(),
            by_location.c.purchase_order_id.asc().nullsfirst(),
            by_location.c.mfg_date.asc(),
            by_location.c.exp_date.asc(),
            by_location.c.sfda_status.asc(),
            by_location.c.stock_issue_status.asc(),by_location.c.source_receipt_id.asc(),
        )
    )


def inventory_stock_report_location_statement(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None, physical_export: bool = False, as_of=None):
    """Inventory by Location: one exact physical Location row per canonical stock grouping."""
    by_location = _stock_report_location_subquery(
        search, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id, physical_export=physical_export, as_of=as_of
    )
    return select(*by_location.c).order_by(
        by_location.c.item_name.asc(),
        by_location.c.item_code.asc(),
        by_location.c.batch.asc(),
        by_location.c.warehouse_code.asc(),
        by_location.c.rack.asc().nullsfirst(),
        by_location.c.level.asc().nullsfirst(),
        by_location.c.location_id.asc(), by_location.c.source_receipt_id.asc(),
        by_location.c.po_ref.asc().nullsfirst(),
        by_location.c.purchase_order_id.asc().nullsfirst(),
        by_location.c.mfg_date.asc(),
        by_location.c.exp_date.asc(),
        by_location.c.sfda_status.asc(),
        by_location.c.stock_issue_status.asc(),
    )


# Backward-compatible name retained for any internal import that still uses it.
def inventory_export_statement(search: str = ""):
    return inventory_stock_report_statement(search)



def _summary_search(pattern):
    return or_(inventory_search(InventoryReceipt.inventory_ref,pattern),
               products.code_match(pattern),flavour_match(pattern),
               Supplier.name.ilike(pattern))


def _inventory_summary_conditions(
    balances,
    *,
    search: str = "",
    warehouse_id: int | None = None,
    supplier_id: int | None = None,
    item_type_id: int | None = None,
    batch: str = "",
    sfda_status: str = "",
    flag_status: str = "",
    location: str = "",
    expiry_operator: str = "",
    expiry_from=None,
    expiry_to=None,
    include_physical: bool = True,
):
    """Shared predicates for Inventory Summary and its on-demand detail."""
    conditions = [
        balances.c.remaining_qty > 0 if include_physical else True,
        products.warehouse_scope(), products.item_scope(),
        ~exists(
            select(1)
            .select_from(InventoryStockRemoval)
            .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
        ),
    ]
    if warehouse_id:
        conditions.append(Location.warehouse_id == int(warehouse_id))
    if supplier_id:
        conditions.append(Item.supplier_id == int(supplier_id))
    if item_type_id:
        conditions.append(Item.item_type_id == int(item_type_id))
    sfda = (sfda_status or "").strip().upper()
    if sfda in {"CLEARED", "PENDING"}:
        conditions.append(InventoryReceipt.sfda_status == sfda)
    flag = (flag_status or "").strip().upper()
    if flag in {STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        conditions.append(InventoryReceipt.stock_issue_status == flag)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        conditions.append(_summary_search(pattern))
    batch_q = (batch or "").strip()
    if batch_q:
        conditions.append(InventoryReceipt.batch.ilike(f"%{batch_q}%"))
    location_q = (location or "").strip()
    if location_q:
        pattern = f"%{location_q}%"
        conditions.append(or_(
            Warehouse.warehouse_code.ilike(pattern),
            Location.main_location.ilike(pattern),
            Location.rack.ilike(pattern),
            Location.level.ilike(pattern),
                Location.aisle_name.ilike(pattern),
        ))
    op = (expiry_operator or "").strip().upper()
    if op == "ON" and expiry_from is not None:
        conditions.append(InventoryReceipt.exp_date == expiry_from)
    elif op == "BEFORE" and expiry_from is not None:
        conditions.append(InventoryReceipt.exp_date < expiry_from)
    elif op == "AFTER" and expiry_from is not None:
        conditions.append(InventoryReceipt.exp_date > expiry_from)
    elif op == "BETWEEN" and expiry_from is not None and expiry_to is not None:
        conditions.extend((InventoryReceipt.exp_date >= expiry_from, InventoryReceipt.exp_date <= expiry_to))
    return conditions


def _inventory_summary_operations_qty_by_item_subquery(user, *, kind: str, name: str,item_ids=None):
    """Permission-scoped physical Booked and separate Sales PO On Hold totals.

    Physical bookings aggregate canonical active source positions. Sales PO
    response commitments continue using the established effective Hold service.
    Neither source multiplies stock rows through an unaggregated join.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import (
        active_booked_qty_subquery, active_on_hold_qty_subquery,
    )

    if kind == "booked":
        from .booked_positions import booked_by_item
        return booked_by_item(user,name=name,item_ids=item_ids)
    elif kind == "hold":
        line_ids=select(OperationsOrderLine.id).where(OperationsOrderLine.item_id.in_(item_ids)) if item_ids is not None else None
        effective = active_on_hold_qty_subquery(f"{name}_by_line",line_ids=line_ids)
        field = effective.c.on_hold_qty
        label = "on_hold_qty"
    else:
        raise ValueError("Unknown Operations quantity kind")

    stmt = (
        select(
            OperationsOrderLine.item_id.label("item_id"),
            func.coalesce(func.sum(field), 0).label(label),
        )
        .select_from(OperationsOrderLine)
        .join(effective, effective.c.operations_order_line_id == OperationsOrderLine.id)
        .where(
            OperationsOrderLine.is_active.is_(True),
            OperationsOrderLine.item_id.is_not(None),
            OperationsOrderLine.item_id.in_(item_ids) if item_ids is not None else True,
        )
    )
    scope = operations_line_scope_predicate(user)
    if scope is not None:
        stmt = stmt.where(scope)
    return stmt.group_by(OperationsOrderLine.item_id).subquery(name)




def _inventory_summary_position_commitments(item_id: int, user, *, scope_ids=None):
    """Two independent ACTIVE, permission-scoped aggregates per stock allocation ID.

    Join holds by exact physical split and its original authorized PO line.
    Both must be members of the same group. Genuine replacement quantities
    stay unassigned for the original product.

    Do not join raw Booking and Hold children together: doing so would multiply
    both. The caller joins these independently grouped sources onto Inventory.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import (
        OperationsOrderLine, OperationsBooking, OperationsBatchAllocation,
        OperationsBatchAllocationLine,
    )
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import ACTIVE_BOOKING_STATUS
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequestOffer, DeliveryRequestOfferLine,
        DeliveryRequestOfferAllocationLine, DeliveryRequestLine,
        OFFER_ACTIVE_ALLOCATION_STATUSES, active_offer_stock_predicate, OFFER_LINE_STOCK_PROPOSED,
    )

    item_id = int(item_id)
    scope = operations_line_scope_predicate(user)
    from .booked_positions import booked_by_source
    if scope_ids is None:
        scope_ids = products.members([item_id])
    booked = booked_by_source(user,item_ids=scope_ids,name='summary_position_booked')

    held_stmt = (
        select(
            DeliveryRequestOfferAllocationLine.inventory_allocation_id.label("allocation_id"),
            func.sum(DeliveryRequestOfferAllocationLine.allocated_qty-DeliveryRequestOfferAllocationLine.issued_qty).label("on_hold_qty"),
        )
        .select_from(DeliveryRequestOfferAllocationLine)
        .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == DeliveryRequestOfferAllocationLine.offer_line_id)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .join(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .join(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id)
        .join(InventoryReceipt, InventoryReceipt.id == DeliveryRequestOfferAllocationLine.inventory_receipt_id)
        .join(InventoryReceiptLocation, InventoryReceiptLocation.id == DeliveryRequestOfferAllocationLine.inventory_allocation_id)
        .where(
            active_offer_stock_predicate(),
            DeliveryRequestOfferLine.disposition == OFFER_LINE_STOCK_PROPOSED,
            OperationsOrderLine.is_active.is_(True),
            OperationsOrderLine.item_id.in_(scope_ids),
            InventoryReceiptLocation.receipt_id == InventoryReceipt.id,
            InventoryReceiptLocation.location_id == DeliveryRequestOfferAllocationLine.location_id,
            InventoryReceipt.item_id.in_(scope_ids),
        )
    )
    if getattr(user, 'warehouse_ids', None) is not None:
        held_stmt = held_stmt.join(Location, Location.id == InventoryReceiptLocation.location_id).where(products.warehouse_scope(user))
    if scope is not None:
        held_stmt = held_stmt.where(scope)
    held = held_stmt.group_by(DeliveryRequestOfferAllocationLine.inventory_allocation_id).subquery("summary_position_held")
    return booked, held


def inventory_summary_position_commitment_totals_statement(item_id: int, user):
    """Assigned source totals independent of the Inventory Summary stock filters.

    Used to distinguish genuinely unassigned commitments from physical
    reservations outside the currently selected Warehouse/Batch/etc. filters.
    """
    booked, held = _inventory_summary_position_commitments(item_id, user)
    return select(
        select(func.coalesce(func.sum(booked.c.booked_qty), 0)).scalar_subquery().label("booked_qty"),
        select(func.coalesce(func.sum(held.c.on_hold_qty), 0)).scalar_subquery().label("on_hold_qty"),
    )


def inventory_summary_item_commitments_statement(item_id: int, user):
    """Current authorized item-level Operations quantities for an expanded row.

    Uses exactly the same grouped, effective Booking/Hold sources as the main
    Inventory Summary statement, with independent item_id joins. No stock
    location/batch joins and no fabricated batch-level commitment values.
    Run only when the caller has Operations Sales Orders view permission.
    """
    scope_ids = products.members([item_id])
    booked = _inventory_summary_operations_qty_by_item_subquery(
        user, kind="booked", name="inventory_summary_detail_booked_by_item", item_ids=scope_ids)
    held = _inventory_summary_operations_qty_by_item_subquery(
        user, kind="hold", name="inventory_summary_detail_hold_by_item", item_ids=scope_ids)
    return select(
        select(func.coalesce(func.sum(booked.c.booked_qty), 0)).scalar_subquery().label("booked_qty"),
        select(func.coalesce(func.sum(held.c.on_hold_qty), 0)).scalar_subquery().label("on_hold_qty"),
    )


def _batch_fields():
    """Same product scope is established independently by permanent member IDs."""
    from ..items.stock_match import _reviewed_label
    r = InventoryReceipt
    # Existing label corrections and catalogue aliases are reversible metadata.
    # An incompatible historical unit must retain its own physical batch.
    current = products.sql_unit(Item.stock_uom)
    snapshot = products.sql_unit(r.stock_uom)
    unit = case((or_(r.stock_uom.is_(None), func.btrim(r.stock_uom) == '',
                     snapshot == current, _reviewed_label(r, Item)), current), else_=snapshot)
    return r.batch, r.mfg_date, r.exp_date, r.flavour_id, unit.label('stock_uom')


def inventory_summary_statement(
    search: str = "",
    *,
    warehouse_id: int | None = None,
    supplier_id: int | None = None,
    item_type_id: int | None = None,
    batch: str = "",
    sfda_status: str = "",
    flag_status: str = "",
    location: str = "",
    expiry_operator: str = "",
    expiry_from=None,
    expiry_to=None,
    booked_user=None,
    include_booked: bool = True,
    sort: str = "ITEM_NAME",
    direction: str = "ASC",
    item_ids=None,
    mobile=False, receipt_scope=None, qty_metric="on_hand", qty_compare="eq", qty_value=None,
):
    """One Item per row, with independent Inventory, Booking and Hold totals.

    Inventory Available uses canonical stock eligibility. Physical Booked uses
    active source reservations within the same Warehouse/Batch/Location filters.
    Sales PO On Hold remains a separate authorized business commitment.
    """
    from apex_runtime.sql_cte import materialized_cte
    is_summary = receipt_scope is None
    batch_count = mobile and is_summary
    if (search or "").strip() and item_ids is None and receipt_scope is None:
        # The expression index can expand only matching products. Retain
        # receipt-level hits separately so a reference/flavour search does
        # not silently display other receipts under the same product.
        hits = materialized_cte(select(InventoryReceipt.id,InventoryReceipt.item_id)
            .join(Item,Item.id==InventoryReceipt.item_id)
            .outerjoin(Supplier,Supplier.id==Item.supplier_id)
            .where(_summary_search(f"%{search.strip()}%"),products.item_scope()).cte())
        item_ids = select(hits.c.item_id).distinct()
        receipt_scope = select(hits.c.id)
        search = ""
    links = products.mapping(item_ids)
    scope_ids = select(links.c.item_id) if item_ids is not None else None
    balances = operational_location_balance_subquery("inventory_summary_balance", item_ids=scope_ids)
    if is_summary and scope_ids is not None:
        # Fence the authorized product balance once before filtered grouping.
        balances = materialized_cte(select(balances).cte("summary_item_balances"))
    conditions = _inventory_summary_conditions(
        balances, search=search, warehouse_id=warehouse_id, supplier_id=supplier_id,
        item_type_id=item_type_id, batch=batch, sfda_status=sfda_status, flag_status=flag_status,
        location=location, expiry_operator=expiry_operator, expiry_from=expiry_from, expiry_to=expiry_to,
    )
    from .booked_positions import booked_by_source
    if receipt_scope is not None:
        conditions.append(InventoryReceipt.id.in_(receipt_scope))
    if booked_user is not None:
        conditions.append(products.warehouse_scope(booked_user))
    if include_booked:
        if booked_user is None:
            raise ValueError("booked_user is required when including Operations Booked Quantity")
        physical_booked = booked_by_source(booked_user, name='summary_physical_bookings', item_ids=scope_ids)
        if is_summary and scope_ids is not None:
            physical_booked = materialized_cte(select(physical_booked).cte())
    # The product key never replaces a receipt's original item. Physical totals
    # are computed over unique stock positions. PO commitments are independent.
    physical = (
        select(
            links.c.pool_id.label("item_id"),
            func.min(products.sql_unit(Item.stock_uom)).label("stock_unit"),
            *([products.labels(Item.pack_size).label("pack"),
               func.count(func.distinct(func.row(*_batch_fields()) if batch_count else InventoryReceipt.id)).label("receipt_count")] if mobile else []),
            products.labels(Supplier.name).label("supplier_name"),
            products.labels(ItemType.name).label("item_type_name"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("total_qty"),
            func.coalesce(func.sum(products.eligible_quantity(balances)), 0).label("available_qty"),
            func.coalesce(func.sum(balances.c.held_stock_qty), 0).label("held_stock"),
            (func.coalesce(func.sum(physical_booked.c.booked_qty),0) if include_booked else literal(0)).label("physical_booked"),
        )
        .select_from(InventoryReceipt)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(links, links.c.item_id == Item.id)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id)
        .join(ItemType, ItemType.id == Item.item_type_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(*conditions)
        .group_by(links.c.pool_id)
    )
    if include_booked:
        physical = physical.outerjoin(physical_booked,physical_booked.c.allocation_id==balances.c.allocation_id)
    # Restrict label aggregation to products with qualifying stock. The
    # materialized stock set serves both the metadata join and final result.
    stock = materialized_cte(physical.cte())
    codes = products.product_labels(links,select(stock.c.item_id))
    booked_qty = stock.c.physical_booked
    on_hold_qty = literal(0)
    if include_booked:
        holds = _inventory_summary_operations_qty_by_item_subquery(
            booked_user, kind="hold", name="inventory_summary_hold_by_item",item_ids=scope_ids)
        held = products.grouped(holds, links, 'on_hold_qty')
        on_hold_qty = func.coalesce(held.c.on_hold_qty, 0)
    stmt = (select(*stock.c, codes.c.item_name, codes.c.item_code, codes.c.nupco_code, codes.c.shared_code,
                   booked_qty.label("booked_qty"), on_hold_qty.label("on_hold_qty"))
        .select_from(stock).join(codes,codes.c.pool_id==stock.c.item_id))
    if include_booked:
        stmt = stmt.outerjoin(held, held.c.item_id == stock.c.item_id)

    if qty_value is not None:
        value = stock.c.available_qty if qty_metric == 'available' else stock.c.total_qty
        stmt = stmt.where({'lt': value < qty_value, 'gt':value > qty_value, 'eq':value == qty_value}[qty_compare])
    sort_map = {
        "ITEM_CODE": codes.c.item_code,
        "ITEM_NAME": codes.c.item_name,
        "TOTAL_QTY": stock.c.total_qty,
        "AVAILABLE_QTY": stock.c.available_qty,
        "BOOKED_QTY": booked_qty,
        "ON_HOLD_QTY": on_hold_qty,
    }
    key = str(sort or "ITEM_NAME").upper()
    order_expr = sort_map.get(key, codes.c.item_name)
    order_fn = order_expr.desc if str(direction or "ASC").upper() == "DESC" else order_expr.asc
    return stmt.order_by(order_fn(), stock.c.item_id.asc())


def summary_receipts_for_export(parents, filters, *, booked_user=None):
    """Stream the same physical batches as the detail view across accepted products."""
    from .booked_positions import booked_by_source
    from apex_runtime.sql_cte import materialized_cte
    scope = {k:v for k,v in filters.items()
             if k not in {'qty_metric','qty_compare','qty_value','direction','sort'}}
    # Avoid repeating the full parent calculation unless a quantity filter needs it.
    wanted = hits = None
    if filters.get('qty_value') is not None:
        accepted = parents.order_by(None).subquery()
        wanted = select(accepted.c.item_id)
    elif scope.get('search'):
        hits = materialized_cte(select(InventoryReceipt.id, InventoryReceipt.item_id)
            .join(Item, Item.id == InventoryReceipt.item_id)
            .outerjoin(Supplier, Supplier.id == Item.supplier_id)
            .where(_summary_search('%' + scope.pop('search').strip() + '%'), products.item_scope()).cte())
        wanted = select(hits.c.item_id).distinct()
    links = products.mapping(wanted)
    ids = select(links.c.item_id) if wanted is not None else None
    balances = operational_location_balance_subquery('summary_export_positions', item_ids=ids)
    if ids is not None:
        balances = materialized_cte(select(balances).cte())
    conditions = _inventory_summary_conditions(balances, **scope)
    if hits is not None:
        conditions.append(InventoryReceipt.id.in_(select(hits.c.id)))
    booked_qty = literal(None)
    if booked_user is not None:
        booked = booked_by_source(booked_user, name='export_physical_bookings', item_ids=ids)
        if ids is not None:
            booked = materialized_cte(select(booked).cte())
        booked_qty = func.coalesce(func.sum(booked.c.booked_qty), 0)
    batch, mfg, exp, flavour, unit = _batch_fields()
    stmt = (select(products.labels(Item.item_code),
            products.labels(func.coalesce(ItemFlavour.code, Item.item_code)),
            func.coalesce(func.max(Item.item_name).filter(Item.id == links.c.pool_id),
                          func.min(Item.item_name)) + func.coalesce(' — ' + ItemFlavour.name, ''),
            func.coalesce(ItemFlavour.name, '—'), batch, mfg, exp,
            func.sum(balances.c.remaining_qty), booked_qty,
            func.sum(balances.c.held_stock_qty), func.sum(products.eligible_quantity(balances)),
            products.labels(Item.nupco_shared_code), products.labels(Item.nupco_code), unit)
        .select_from(InventoryReceipt).join(Item, Item.id == InventoryReceipt.item_id)
        .join(links, links.c.item_id == Item.id)
        .outerjoin(ItemFlavour, ItemFlavour.id == flavour)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id).join(ItemType, ItemType.id == Item.item_type_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(*conditions).group_by(links.c.pool_id, flavour, ItemFlavour.name, unit, batch, mfg, exp)
        .order_by(links.c.pool_id, ItemFlavour.name, exp, batch, mfg, func.min(InventoryReceipt.id)))
    if booked_user is not None:
        stmt = stmt.outerjoin(booked, booked.c.allocation_id == balances.c.allocation_id)
    return stmt


def inventory_summary_detail_statement(
    item_id: int,
    search: str = "",
    *,
    booked_user=None,
    include_booked: bool = False,
    batch_identity=None,
    assignable_items=(),
    reconcile=False,
    include_lot_references: bool = True,
    exact_positions: bool = False,
    group_batches: bool = False,
    flavour_group=None, receipt_key=None, assignment_sources=None,
    **filters,
):
    """Current Batch/Location detail for one Item; loaded only on Expand."""
    scope_ids = products.members([item_id])
    selected_receipts = None
    if batch_identity is not None and receipt_key is None:
        batch, manufactured, expiry = batch_identity
        selected_receipts = select(InventoryReceipt.id).where(InventoryReceipt.item_id.in_(scope_ids),
            (InventoryReceipt.batch == batch),
            (InventoryReceipt.mfg_date == manufactured),
            (InventoryReceipt.exp_date == expiry))
    elif receipt_key is not None and not exact_positions:
        # Narrow the balance calculation before touching the movement ledger.
        # This is only a prefilter. The anchor must also pass every stock and
        # access predicate below in the same database snapshot.
        from sqlalchemy.orm import aliased
        seed = aliased(InventoryReceipt)
        selected_receipts = (select(InventoryReceipt.id).select_from(InventoryReceipt)
            .join(seed, seed.id == receipt_key)
            .where(seed.item_id.in_(scope_ids), InventoryReceipt.item_id.in_(scope_ids),
                   *(getattr(InventoryReceipt, key).is_not_distinct_from(getattr(seed, key))
                     for key in ('batch', 'mfg_date', 'exp_date', 'flavour_id'))))
    balances = operational_location_balance_subquery("inventory_summary_detail_balance", item_ids=scope_ids, receipt_ids=selected_receipts)
    from apex_runtime.sql_cte import materialized_cte
    if not exact_positions:
        # Prevent rescanning the balance ledger for each receipt in large pools.
        balances = materialized_cte(select(balances).cte('summary_detail_positions'))
    conditions = _inventory_summary_conditions(balances, search=search, **filters)
    conditions.append(Item.id.in_(scope_ids))
    if booked_user is not None:
        conditions.append(products.warehouse_scope(booked_user))
    if exact_positions and receipt_key is not None:
        conditions.append(InventoryReceipt.id == receipt_key)
    if flavour_group is not None:
        conditions.append(InventoryReceipt.flavour_id == (flavour_group or None))
    if batch_identity is not None:
        batch, manufactured, expiry = batch_identity
        conditions.extend(((InventoryReceipt.batch == batch),
                           (InventoryReceipt.mfg_date == manufactured),
                           (InventoryReceipt.exp_date == expiry)))
    if include_booked:
        if booked_user is None:
            raise ValueError("booked_user is required for assigned Booked/Hold stock positions")
        booked, held = _inventory_summary_position_commitments(item_id, booked_user, scope_ids=scope_ids)
        if not exact_positions:
            booked = materialized_cte(select(booked).cte('visible_bookings'))
            held = materialized_cte(select(held).cte('visible_holds'))
        booked_qty = func.coalesce(func.sum(booked.c.booked_qty), 0)
        on_hold_qty = func.coalesce(func.sum(held.c.on_hold_qty), 0)
    else:
        booked = held = None
        booked_qty = literal(0)
        on_hold_qty = literal(0)
    stmt = (select()
        .select_from(InventoryReceipt)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id)
        .join(ItemType, ItemType.id == Item.item_type_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(*conditions)
    )

    if include_booked:
        # Each side has at most one row for each permanent position.
        stmt = stmt.outerjoin(booked, booked.c.allocation_id == balances.c.allocation_id)
        stmt = stmt.outerjoin(held, held.c.allocation_id == balances.c.allocation_id)
    if exact_positions:
        # Source-specific inventory screens and flavour summaries retain the
        # uncombined receipt/position read model.
        stmt = (stmt.add_columns(
            InventoryReceipt.batch.label("batch"),
            func.min(balances.c.allocation_id).label('position_id'),
            func.min(InventoryReceipt.id).label('receipt_id'),
            (func.jsonb_agg(func.distinct(func.jsonb_build_object("id", cast(InventoryReceipt.id, String), "reference", InventoryReceipt.display_reference)))
             if include_lot_references else literal(None)).label("inventory_lots"),
            InventoryReceipt.mfg_date.label("mfg_date"),
            InventoryReceipt.exp_date.label("exp_date"),
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location.label("main_location"),
            Location.rack.label("rack"),
            Location.level.label("level"),
            Location.aisle_name.label("aisle_name"),
            Location.location_kind.label("location_kind"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("qty"),
            func.coalesce(func.sum(products.eligible_quantity(balances)), 0).label("available_qty"),
            func.coalesce(func.sum(balances.c.held_stock_qty), 0).label("held_stock"),
            booked_qty.label("booked_qty"),
            on_hold_qty.label("on_hold_qty"),
        )
        .group_by(
            InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
            Location.id, Warehouse.warehouse_code, Location.main_location, Location.rack,
            Location.level, Location.aisle_name, Location.location_kind,
        )
        .order_by(
            InventoryReceipt.exp_date.asc(), InventoryReceipt.batch.asc(),
            Warehouse.warehouse_code.asc().nullsfirst(), Location.rack.asc().nullsfirst(),
            Location.level.asc().nullsfirst(), Location.id.asc(),
            func.min(balances.c.allocation_id).asc(),
        )
        )
        return stmt.add_columns(InventoryReceipt.item_id.label('source_item_id'),
            Item.item_code.label('source_code'), Item.stock_uom, Item.nupco_code,
            Item.nupco_shared_code).group_by(InventoryReceipt.id, balances.c.allocation_id, Item.id)

    fields = [*_batch_fields(), balances.c.allocation_id.label('position_id'),
              InventoryReceipt.id.label('receipt_id'), InventoryReceipt.item_id.label('source_item_id'),
              Location.id.label('location_id'), balances.c.remaining_qty.label('qty'),
              products.eligible_quantity(balances).label('available_qty'),
              balances.c.held_stock_qty.label('held_stock'),
              (booked.c.booked_qty if include_booked else literal(0)).label('booked_qty'),
              (held.c.on_hold_qty if include_booked else literal(0)).label('on_hold_qty')]
    if assignable_items:
        fields.append(InventoryReceipt.item_id.in_(assignable_items).label('can_assign'))
    if assignment_sources is not None:
        fields.extend((Item.item_code.label('source_code'), InventoryReceipt.created_at))
    if not group_batches:
        fields.extend((func.coalesce(Warehouse.warehouse_code, Location.main_location).label('warehouse_code'),
                       Warehouse.warehouse_name, Location.main_location, Location.rack,
                       Location.level, Location.aisle_name, Location.location_kind))
    positions = stmt.add_columns(*fields)
    if receipt_key is not None:
        visible = materialized_cte(positions.cte('visible_batch_positions'))
        # Batch, both dates and flavour were matched above. Validate the
        # anchor itself and restrict results to the same effective stock unit.
        anchor = (select(visible.c.stock_uom).where(visible.c.receipt_id == receipt_key)
                  .limit(1).subquery('visible_anchor'))
        source = visible.join(anchor, visible.c.stock_uom.is_not_distinct_from(anchor.c.stock_uom))
    else:
        visible = source = positions.subquery()
    p = visible.c
    keys = [p.batch, p.mfg_date, p.exp_date, p.flavour_id, p.stock_uom]
    extra = []
    if include_booked and reconcile:
        # Compare to all authorized assignments, including those outside the
        # visible filters, without issuing another stock query per expansion.
        extra.extend((select(func.coalesce(func.sum(booked.c.booked_qty), 0))
                      .scalar_subquery().label('_assigned_booked'),
                      select(func.coalesce(func.sum(held.c.on_hold_qty), 0))
                      .scalar_subquery().label('_assigned_hold')))
    order = [p.exp_date.asc().nullslast(), p.batch, p.mfg_date.asc().nullslast(), func.min(p.receipt_id)]
    if assignment_sources is not None:
        # Only an explicit stock or flavour action can open source choices.
        keys.extend((p.receipt_id, p.source_code, p.created_at))
    elif group_batches:
        if assignable_items:
            extra.append(func.bool_or(p.can_assign).label('can_assign'))
        extra.append(func.count(func.distinct(p.location_id)).label('location_count'))
    else:
        keys.extend((p.location_id, p.warehouse_code, p.warehouse_name, p.main_location, p.rack,
                     p.level, p.aisle_name, p.location_kind))
        order = [p.warehouse_code.asc().nullsfirst(), p.location_id, func.min(p.position_id)]
    totals = [func.coalesce(func.sum(p[name]), 0).label(name)
              for name in ('qty','available_qty','held_stock','booked_qty','on_hold_qty')]
    result = (select(*keys, *extra, *totals, func.min(p.position_id).label('position_id'),
                     func.min(p.source_item_id).label('source_item_id'),
                     func.max(p.receipt_id).label('last_receipt_id'),
                     func.count(func.distinct(p.receipt_id)).label('receipt_count'))
              .select_from(source).group_by(*keys).order_by(*order))
    if assignment_sources is not None:
        return result.where(p.source_item_id.in_(assignment_sources))
    return result.add_columns(func.min(p.receipt_id).label('receipt_id'))



def direct_pending_batches_statement(search: str = ""):
    """Direct physical receipt batches still waiting for Location allocation."""
    from SIERRA_HEALTHCARE.app.modules.inventory.models import INBOUND_SOURCE_DIRECT, InboundReceipt, InboundReceiptBatch, InboundReceiptLine
    from SIERRA_HEALTHCARE.app.modules.shipments.models import ShipmentLine
    stmt = (
        select(InboundReceiptBatch)
        .join(InboundReceiptLine, InboundReceiptLine.id == InboundReceiptBatch.inbound_receipt_line_id)
        .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .join(Item, Item.id == InboundReceiptLine.item_id)
        .where(InboundReceipt.source_type == INBOUND_SOURCE_DIRECT, InboundReceiptBatch.inventory_receipt_id.is_(None), InboundReceiptLine.inventory_reset_run_id.is_(None), InboundReceiptLine.admin_removal_run_id.is_(None))
        .options(
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.item),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.receipt),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.purchase_order),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.shipment),
        )
    )
    q=(search or "").strip()
    if q:
        pattern=f"%{q}%"
        stmt=stmt.where(or_(InboundReceipt.receipt_ref.ilike(pattern), InboundReceiptBatch.batch.ilike(pattern), Item.item_code.ilike(pattern), Item.item_name.ilike(pattern)))
    return stmt.order_by(InboundReceiptBatch.created_at.desc(), InboundReceiptBatch.id.desc())


def pending_allocation_lines_statement(search: str = "", *, source_type: str = ""):
    """Central line-level queue for Good Quantity still requiring Batch/Location allocation.

    Purchase physical receipts intentionally arrive here before any Batch exists.
    Direct receipts may already contain normalized Batches; both sources use the
    same allocation engine and fully allocated lines leave this query.
    """
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InboundReceiptBatch, InboundReceiptLine
    from SIERRA_HEALTHCARE.app.modules.procurement.models import (
        PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch, PurchaseOrderDispatchLine,
    )
    from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentLine, WarehouseReceipt
    from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.intercompany_models import IncomingShipment, IncomingShipmentLine, IncomingShipmentBatch

    batch_qty = (
        select(func.coalesce(func.sum(InboundReceiptBatch.quantity), 0))
        .where(InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id)
        .correlate(InboundReceiptLine)
        .scalar_subquery()
    )
    unallocated_batch = exists(
        select(1).where(
            InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id,
            InboundReceiptBatch.inventory_receipt_id.is_(None),
        )
    )
    placement_balances = operational_location_balance_subquery("pending_line_unallocated_balance")
    unallocated_current = exists(
        select(1)
        .select_from(InboundReceiptBatch)
        .join(placement_balances, placement_balances.c.receipt_id == InboundReceiptBatch.inventory_receipt_id)
        .join(Location, Location.id == placement_balances.c.location_id)
        .where(
            InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id,
            Location.location_kind == LOCATION_KIND_UNALLOCATED,
            placement_balances.c.remaining_qty > 0,
            ~exists(select(1).where(InventoryStockRemoval.inventory_receipt_id==InboundReceiptBatch.inventory_receipt_id)),
        )
    )
    batch_search = lambda pattern: exists(
        select(1).where(
            InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id,
            InboundReceiptBatch.batch.ilike(pattern),
        )
    )
    # The physical receipt already owns the stock. Its exact LOCAL Dispatch
    # lineage remains valid after a later Supplier/Factory routing change, and
    # a single inbound receipt may contain batches from several dispatches.
    direct_local_source = and_(
        WarehouseReceipt.dispatch_id.is_(None), WarehouseReceipt.dispatch_line_id.is_(None),
        InventoryReceipt.dispatch_id.is_(None), InboundReceipt.dispatch_id.is_(None),
    )
    dispatched_local_source = and_(
        PurchaseOrderDispatchLine.id == WarehouseReceipt.dispatch_line_id,
        PurchaseOrderDispatchLine.dispatch_id == WarehouseReceipt.dispatch_id,
        PurchaseOrderDispatchLine.purchase_order_id == InboundReceipt.purchase_order_id,
        PurchaseOrderDispatchLine.purchase_order_line_id == InboundReceiptLine.purchase_order_line_id,
        PurchaseOrderDispatchLine.item_id == InboundReceiptLine.item_id,
        PurchaseOrderDispatch.id == WarehouseReceipt.dispatch_id,
        # Consolidated local dispatches carry the exact PO on each
        # dispatch line. A populated header must still agree with it.
        or_(PurchaseOrderDispatch.purchase_order_id.is_(None),
            PurchaseOrderDispatch.purchase_order_id == InboundReceipt.purchase_order_id),
        PurchaseOrderDispatch.transport_mode == "LOCAL",
        InventoryReceipt.dispatch_id == WarehouseReceipt.dispatch_id,
        or_(InboundReceipt.dispatch_id.is_(None), WarehouseReceipt.dispatch_id == InboundReceipt.dispatch_id),
    )
    local_received = exists(
        select(WarehouseReceipt.id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == WarehouseReceipt.purchase_order_line_id)
        .join(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
        .outerjoin(PurchaseOrderDispatchLine, PurchaseOrderDispatchLine.id == WarehouseReceipt.dispatch_line_id)
        .outerjoin(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(
            WarehouseReceipt.id == InboundReceiptLine.warehouse_receipt_id,
            WarehouseReceipt.purchase_order_id == InboundReceipt.purchase_order_id,
            WarehouseReceipt.purchase_order_line_id == InboundReceiptLine.purchase_order_line_id,
            WarehouseReceipt.shipment_id.is_(None), WarehouseReceipt.shipment_line_id.is_(None),
            WarehouseReceipt.shipment_line_batch_id.is_(None),
            PurchaseOrderLine.purchase_order_id == InboundReceipt.purchase_order_id,
            PurchaseOrderLine.item_id == InboundReceiptLine.item_id,
            InventoryReceipt.purchase_order_id == InboundReceipt.purchase_order_id,
            InventoryReceipt.purchase_order_line_id == InboundReceiptLine.purchase_order_line_id,
            InventoryReceipt.item_id == InboundReceiptLine.item_id, InventoryReceipt.shipment_id.is_(None),
            InboundReceipt.shipment_id.is_(None),
            InboundReceiptLine.shipment_line_id.is_(None),
            or_(direct_local_source, dispatched_local_source),
        ).correlate(InboundReceiptLine, InboundReceipt)
    )
    incoming_received = exists(
        select(WarehouseReceipt.id)
        .join(IncomingShipmentBatch, IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id)
        .join(IncomingShipmentLine, IncomingShipmentLine.id == IncomingShipmentBatch.line_id)
        .join(IncomingShipment, IncomingShipment.id == IncomingShipmentLine.handover_id)
        .join(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
        .where(
            WarehouseReceipt.id == InboundReceiptLine.warehouse_receipt_id,
            IncomingShipment.id == InboundReceipt.incoming_handover_id,
            IncomingShipment.status == 'ACTIVE',
            IncomingShipment.physical_status.in_(('ARRIVED_AT_WAREHOUSE', 'RECEIVED_IN_WAREHOUSE')),
            IncomingShipment.arrival_authorization.is_not(None),
            IncomingShipmentLine.destination_item_id == InboundReceiptLine.item_id,
            InventoryReceipt.item_id == InboundReceiptLine.item_id,
            InventoryReceipt.warehouse_receipt_id == WarehouseReceipt.id,
            WarehouseReceipt.purchase_order_id.is_(None), WarehouseReceipt.shipment_id.is_(None),
            InventoryReceipt.purchase_order_id.is_(None), InventoryReceipt.shipment_id.is_(None),
            InboundReceipt.shipment_id.is_(None), InboundReceiptLine.shipment_line_id.is_(None),
        ).correlate(InboundReceiptLine, InboundReceipt)
    )

    stmt = (
        select(InboundReceiptLine)
        .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .join(Item, Item.id == InboundReceiptLine.item_id)
        .outerjoin(ShipmentLine, ShipmentLine.id == InboundReceiptLine.shipment_line_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == func.coalesce(ShipmentLine.purchase_order_id, InboundReceipt.purchase_order_id))
        .outerjoin(Shipment, Shipment.id == InboundReceipt.shipment_id)
        .where(
            InboundReceiptLine.good_qty > 0,
            InboundReceiptLine.inventory_reset_run_id.is_(None), InboundReceiptLine.admin_removal_run_id.is_(None),
            or_(
                # Purchase Good Qty is already in canonical Inventory. An old
                # receipt status, short batch sum or spent/fully placed source
                # must not resurrect a completed record in the Pending queue.
                (InboundReceipt.source_type == "PURCHASE") & unallocated_current,
                (InboundReceipt.source_type == "DIRECT") & or_(
                    batch_qty < InboundReceiptLine.good_qty, unallocated_batch
                ),
            ),
            or_(InboundReceipt.source_type == "DIRECT", Shipment.status == "RECEIVED_IN_WAREHOUSE", local_received, incoming_received),
        )
        .options(
            joinedload(InboundReceiptLine.item),
            joinedload(InboundReceiptLine.receipt),
            joinedload(InboundReceiptLine.receipt).joinedload(InboundReceipt.incoming_handover)
                .load_only(IncomingShipment.id, IncomingShipment.source_reference, IncomingShipment.dispatch_reference),
            joinedload(InboundReceiptLine.warehouse_receipt).joinedload(WarehouseReceipt.purchase_order),
            joinedload(InboundReceiptLine.warehouse_receipt).joinedload(WarehouseReceipt.incoming_batch)
                .load_only(IncomingShipmentBatch.id, IncomingShipmentBatch.line_id)
                .joinedload(IncomingShipmentBatch.line)
                .load_only(IncomingShipmentLine.id, IncomingShipmentLine.source_po_reference),
            joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.purchase_order),
            joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.shipment),
            selectinload(InboundReceiptLine.batches).joinedload(InboundReceiptBatch.inventory_receipt).joinedload(InventoryReceipt.flavour),
        )
    )
    if source_type in {"PURCHASE", "DIRECT"}:
        stmt = stmt.where(InboundReceipt.source_type == source_type)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        from ..procurement.models import SupplierResponse
        # Related labels are searchable without joining one-to-many lots to
        # the paginated line query or changing its eligibility conditions.
        dispatch_ids = select(PurchaseOrderDispatch.id).where(PurchaseOrderDispatch.dispatch_ref.ilike(pattern))
        wr_ids = select(WarehouseReceipt.id).where(or_(
            WarehouseReceipt.receipt_ref.ilike(pattern), WarehouseReceipt.dispatch_id.in_(dispatch_ids)))
        receipt_lines = select(InboundReceiptBatch.inbound_receipt_line_id).where(
            InboundReceiptBatch.warehouse_receipt_id.in_(wr_ids))
        from ..procurement.factory_progress import life_line_search
        ref_match = func.coalesce(ShipmentLine.purchase_order_line_id, InboundReceiptLine.purchase_order_line_id,
            select(WarehouseReceipt.purchase_order_line_id).where(
                WarehouseReceipt.id == InboundReceiptLine.warehouse_receipt_id).scalar_subquery()
        ).in_(life_line_search(q))
        stmt = stmt.where(or_(
            ref_match, PurchaseOrder.supplier_name_snapshot.ilike(pattern),
            PurchaseOrder.supplier_id.in_(select(Supplier.id).where(Supplier.name.ilike(pattern))),
            PurchaseOrder.id.in_(select(SupplierResponse.purchase_order_id).where(
                SupplierResponse.supplier_reference.ilike(pattern))),
            Shipment.dispatch_id.in_(dispatch_ids), InboundReceipt.dispatch_id.in_(dispatch_ids),
            InboundReceiptLine.warehouse_receipt_id.in_(wr_ids), InboundReceiptLine.id.in_(receipt_lines),
            InboundReceipt.receipt_ref.ilike(pattern),
            Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
            PurchaseOrder.po_ref.ilike(pattern), Shipment.shipment_ref.ilike(pattern),
            incoming_source_match(InboundReceiptLine.warehouse_receipt_id, pattern),
            InboundReceiptLine.id.in_(select(InboundReceiptBatch.inbound_receipt_line_id)
                .join(InventoryReceipt, InventoryReceipt.id == InboundReceiptBatch.inventory_receipt_id)
                .join(ItemFlavour, ItemFlavour.id == InventoryReceipt.flavour_id)
                .where(or_(ItemFlavour.code.ilike(pattern), ItemFlavour.name.ilike(pattern)))),
            batch_search(pattern),
        ))
    return action_destination((stmt.order_by(InboundReceipt.created_at.desc(), InboundReceiptLine.id.desc())), 'inbound_receipt_line', InboundReceiptLine.id)



def pending_allocation_line_count() -> int:
    """Count the exact DB-side Pending queue, not an obsolete receipt NULL pointer.

    Shared by role-aware home KPIs and Pending Allocation itself so completed
    historical items cannot linger as fictitious work on dashboards.
    """
    from SIERRA_HEALTHCARE.app.extensions import db
    stmt = pending_allocation_lines_statement().order_by(None).subquery()
    return int(db.session.execute(select(func.count()).select_from(stmt)).scalar_one() or 0)


def pending_allocation_batches_statement(search: str = "", *, source_type: str = ""):
    """Central queue for unallocated Good batches from Purchase and Direct receipts."""
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InboundReceiptBatch, InboundReceiptLine
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentLine
    stmt = (
        select(InboundReceiptBatch)
        .join(InboundReceiptLine, InboundReceiptLine.id == InboundReceiptBatch.inbound_receipt_line_id)
        .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .join(Item, Item.id == InboundReceiptLine.item_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InboundReceipt.purchase_order_id)
        .outerjoin(Shipment, Shipment.id == InboundReceipt.shipment_id)
        .where(
            InboundReceiptLine.good_qty > 0, InboundReceiptBatch.quantity > 0, InboundReceiptBatch.inventory_receipt_id.is_(None),
            InboundReceiptLine.inventory_reset_run_id.is_(None), InboundReceiptLine.admin_removal_run_id.is_(None),
            or_(InboundReceipt.source_type == "DIRECT", Shipment.status == "RECEIVED_IN_WAREHOUSE"),
        )
        .options(
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.item),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.receipt),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.purchase_order),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.shipment),
        )
    )
    if source_type in {"PURCHASE", "DIRECT"}:
        stmt = stmt.where(InboundReceipt.source_type == source_type)
    q=(search or "").strip()
    if q:
        pattern=f"%{q}%"
        stmt=stmt.where(or_(
            InboundReceipt.receipt_ref.ilike(pattern), InboundReceiptBatch.batch.ilike(pattern),
            Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
            PurchaseOrder.po_ref.ilike(pattern), Shipment.shipment_ref.ilike(pattern),
        ))
    return stmt.order_by(InboundReceiptBatch.created_at.desc(), InboundReceiptBatch.id.desc())
