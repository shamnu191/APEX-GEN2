"""Read-only Holding list/export/3D projections; no reservation mutations."""
from __future__ import annotations
from SIERRA_HEALTHCARE.app.core.reference_presentation import holding_search
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
from sqlalchemy import String, cast, func, or_, select
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .models import WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line, WarehouseStockHoldingPosition as Position
from .queries import (holding_totals_subquery, line_balances_subquery,
    celiac_quantity_columns, celiac_status_expression)

STATES = ("ACTIVE", "PARTIALLY RELEASED", "PARTIALLY TRANSFERRED", "PARTIALLY COMPLETED",
          "PARTIALLY USED", "FULLY USED", "RELEASED", "TRANSFERRED OUT", "COMPLETED", "CANCELLED")
SORTS = ("date", "reference", "held_for", "items", "original", "remaining", "status")


def holding_filter_values(args):
    result = {key: str(args.get(key) or "").strip()[:255] for key in ("q", "reference", "held_for", "date_from", "date_to")}
    result["status"] = str(args.get("status") or "").strip().upper()
    if result["status"] and result["status"] not in STATES:
        raise ValueError("Select a valid holding status.")
    raw = str(args.get("warehouse_id") or "").strip()
    if raw and (not raw.isdigit() or int(raw) <= 0 or int(raw) > 9223372036854775807):
        raise ValueError("Warehouse filter is invalid.")
    result["warehouse_id"] = int(raw) if raw else None
    for key in ("date_from", "date_to"):
        if result[key]:
            try:
                value = date.fromisoformat(result[key])
                if key == "date_to" and value == date.max:
                    raise ValueError("End date is too large.")
            except (TypeError, ValueError):
                raise ValueError("Holding date filters must use YYYY-MM-DD.") from None
    if result["date_from"] and result["date_to"] and result["date_from"] > result["date_to"]:
        raise ValueError("From date must not be after To date.")
    result["sort"] = str(args.get("sort") or "date")
    if result["sort"] not in SORTS:
        result["sort"] = "date"
    result["direction"] = "asc" if args.get("direction") == "asc" else "desc"
    return result


def apply_holding_filters(stmt, totals, filters, *, status_column=None):
    if filters.get("q"):
        pattern = f"%{filters['q']}%"
        stmt = stmt.where(or_(holding_search(Holding, pattern), Holding.held_for.ilike(pattern),
                             Holding.remarks.ilike(pattern), _booking_reference_match(pattern),
                             select(Line.id).join(Item, Item.id == Line.item_id)
                             .join(InventoryReceipt, InventoryReceipt.id == Line.inventory_receipt_id).outerjoin(ItemFlavour, FLAVOUR_ON)
                             .where(Line.holding_id == Holding.id,
                                    or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern),
                                        ItemFlavour.name.ilike(pattern), ItemFlavour.code.ilike(pattern), InventoryReceipt.batch.ilike(pattern))).exists()))
    for key, column in (("reference", Holding.holding_ref), ("held_for", Holding.held_for)):
        if filters.get(key):
            stmt = stmt.where(holding_search(Holding, f"%{filters[key]}%") if key == "reference" else column.ilike(f"%{filters[key]}%"))
    if filters.get("warehouse_id"):
        stmt = stmt.where(Holding.warehouse_id == filters["warehouse_id"])
    if filters.get("status"):
        stmt = stmt.where((totals.c.effective_status if status_column is None else status_column) == filters["status"])
    # Inclusive business dates, half-open timestamp interval; no casting away
    # the indexed timestamp and no UTC-vs-Riyadh end-date drift.
    tz = ZoneInfo("Asia/Riyadh")
    if filters.get("date_from"):
        stmt = stmt.where(Holding.created_at >= datetime.combine(date.fromisoformat(filters["date_from"]), time.min, tz))
    if filters.get("date_to"):
        end = date.fromisoformat(filters["date_to"]) + timedelta(days=1)
        stmt = stmt.where(Holding.created_at < datetime.combine(end, time.min, tz))
    return stmt


def _booking_reference_match(pattern):
    """Search authoritative source relationships before list pagination."""
    from flask import has_request_context
    from flask_login import current_user
    from .models import WarehouseBookingStagingOrigin as Origin
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader as Header, OperationsBooking as Booking, OperationsOrderLine, OperationsOrder
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_rows_subquery
    user = current_user._get_current_object() if has_request_context() else None
    invoices = source_invoice_rows_subquery("holding_search_invoice_refs", user=user, invoice_pattern=pattern)
    po_headers = (select(Booking.booking_header_id)
                  .join(OperationsOrderLine, OperationsOrderLine.id == Booking.operations_entry_id)
                  .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
                  .where(OperationsOrder.external_po_number.ilike(pattern)))
    return (select(Origin.holding_id)
            .outerjoin(Header, Header.id == Origin.booking_header_id)
            .outerjoin(ASNBooking, ASNBooking.id == Origin.booking_header_id)
            .outerjoin(DeliveryRequest, or_(DeliveryRequest.id == Origin.delivery_request_id,
                                           DeliveryRequest.id == Header.source_delivery_request_id))
            .where(Origin.holding_id == Holding.id,
                   or_(Header.booking_ref.ilike(pattern), ASNBooking.asn_number.ilike(pattern),
                       DeliveryRequest.request_ref.ilike(pattern),
                       Origin.booking_header_id.in_(po_headers),
                       Origin.booking_header_id.in_(select(invoices.c.header_id).where(invoices.c.header_id.is_not(None))),
                       Origin.delivery_request_id.in_(select(invoices.c.request_id).where(invoices.c.request_id.is_not(None)))))
            .exists())


def holding_order(totals, filters, *, status_column=None):
    columns = {"date": Holding.created_at, "reference": Holding.holding_ref, "held_for": Holding.held_for}
    if totals is not None:
        columns.update(items=totals.c.total_items, original=totals.c.original,
                       remaining=totals.c.remaining,
                       status=totals.c.effective_status if status_column is None else status_column)
    column = columns.get(filters.get("sort"), Holding.created_at)
    return (column.asc() if filters.get("direction") == "asc" else column.desc(), Holding.id.desc())


def holding_identity_statement(filters, *, include_celiac=False):
    """Filter parent IDs before preparing current-page quantity projections.

    Explicit quantity/status sorting or filtering still evaluates the complete
    matching register; ordinary date/reference pages require only parent data.
    """
    derived = bool(filters.get('status')) or filters.get('sort') in ('items', 'original', 'remaining', 'status')
    totals = holding_totals_subquery('whh_matching_totals', include_celiac=include_celiac) if derived else None
    stmt = select(Holding.id)
    status_column = None
    if derived:
        stmt = stmt.join(totals, totals.c.holding_id == Holding.id)
        if include_celiac and (filters.get('status') or filters.get('sort') == 'status'):
            status_column = celiac_status_expression(celiac_quantity_columns(totals, totals), totals.c.effective_status)
    else:
        stmt = stmt.where(select(Line.id).where(Line.holding_id == Holding.id).exists())
    return apply_holding_filters(stmt, totals, filters, status_column=status_column).order_by(
        *holding_order(totals, filters, status_column=status_column))


def holding_summary_statement(filters, *, holding_ids=None, include_celiac=False):
    totals = holding_totals_subquery("whh_report_totals", holding_ids=holding_ids, include_celiac=include_celiac)
    stmt = (select(Holding.id.label("holding_id"), Holding.display_reference.label("holding_ref"), Holding.holding_ref.label("stored_holding_ref"), Holding.created_at,
                   Warehouse.warehouse_code, Holding.warehouse_id, Holding.held_for, Holding.remarks,
                   totals.c.total_items, totals.c.original, totals.c.released, totals.c.transferred,
                   totals.c.cancelled, totals.c.remaining, totals.c.effective_status,
                   func.coalesce(User.username, "Former user").label("created_by"))
            .select_from(Holding).join(totals, totals.c.holding_id == Holding.id)
            .join(Warehouse, Warehouse.id == Holding.warehouse_id)
            .outerjoin(User, User.id == Holding.created_by))
    status_column = None
    if include_celiac:
        quantities = celiac_quantity_columns(totals, totals)
        status_column = celiac_status_expression(quantities, totals.c.effective_status)
        stmt = stmt.add_columns(Holding.purpose,
            *[column.label(key) for key, column in quantities.items()], status_column.label('status_label'))
    return apply_holding_filters(stmt, totals, filters, status_column=status_column).order_by(
        *holding_order(totals, filters, status_column=status_column))


def active_positions_subquery(name="whh_report_positions", warehouse_id=None):
    stmt = (select(Position.holding_line_id.label("line_id"), func.sum(Position.allocated_qty).label("qty"),
                   func.jsonb_agg(func.jsonb_build_object(
                       "location_id", cast(Position.location_id, String), "warehouse_id", cast(Location.warehouse_id, String),
                       "warehouse", Warehouse.warehouse_code, "rack", Location.rack, "level", Location.level,
                       "kind", Location.location_kind, "aisle_name", Location.aisle_name,
                       "holding_name", Location.holding_name, "quantity", cast(Position.allocated_qty, String))).label("locations"))
            .join(Location, Location.id == Position.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)
            .where(Position.allocated_qty > 0))
    if warehouse_id is not None:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    return stmt.group_by(Position.holding_line_id).subquery(name)


def holding_items_statement(filters, *, active_only=False, include_celiac=False):
    # The list/export filters the Holding's original Warehouse. The 3D area
    # instead follows current canonical positions, including a legitimately
    # relocated reservation, without changing its original Holding header.
    header_filters = dict(filters)
    if active_only:
        header_filters.pop("warehouse_id", None)
    headers = holding_summary_statement(header_filters, include_celiac=include_celiac).order_by(None).subquery("whh_selected_headers")
    balances = line_balances_subquery("whh_report_line_balances", include_celiac=include_celiac)
    positions = active_positions_subquery(warehouse_id=filters.get("warehouse_id") if active_only else None)
    stmt = (select(headers, Line.id.label("line_id"), Line.item_id, STOCK_CODE, Item.nupco_code, STOCK_NAME,
                   Supplier.name.label("supplier"), InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
                   Location.main_location.label("original_main"), Location.rack.label("original_rack"),
                   Location.level.label("original_level"), Location.location_kind.label("original_kind"), Location.aisle_name.label("original_aisle_name"),
                   Location.holding_name.label("original_holding_name"),
                   positions.c.locations.label("current_locations"),
                   balances.c.original.label("line_original"), balances.c.released.label("line_released"),
                   balances.c.transferred.label("line_transferred"), balances.c.cancelled.label("line_cancelled"),
                   (func.coalesce(positions.c.qty, 0) if active_only else balances.c.remaining).label("line_remaining"))
            .select_from(headers).join(Line, Line.holding_id == headers.c.holding_id)
            .join(balances, balances.c.line_id == Line.id).join(Item, Item.id == Line.item_id)
            .outerjoin(Supplier, Supplier.id == Item.supplier_id)
            .join(InventoryReceipt, InventoryReceipt.id == Line.inventory_receipt_id).outerjoin(ItemFlavour, FLAVOUR_ON)
            .join(Location, Location.id == Line.original_location_id)
            .outerjoin(positions, positions.c.line_id == Line.id))
    if active_only:
        stmt = stmt.where(balances.c.remaining > 0, positions.c.qty > 0)
    if include_celiac:
        stmt = stmt.add_columns(*[column.label('line_' + key)
            for key, column in celiac_quantity_columns(balances, balances).items()])
    # One row per durable Holding line. Split positions stay a JSON array, never
    # multiply Original/Released/Transferred in the exported totals.
    sorts = {"date": headers.c.created_at, "reference": headers.c.holding_ref, "held_for": headers.c.held_for,
             "items": headers.c.total_items, "original": headers.c.original, "remaining": headers.c.remaining,
             "status": headers.c.effective_status}
    order = sorts.get(filters.get("sort"), headers.c.created_at)
    return stmt.order_by(order.asc() if filters.get("direction") == "asc" else order.desc(), headers.c.holding_id.desc(), Line.id)


def line_location_label(row):
    current = row.get("current_locations") or []
    if int(row.get("line_remaining") or 0) > 0 and current:
        locations = sorted(current, key=lambda p: (p.get("warehouse") or "", p.get("rack") or "", p.get("level") or "", p.get("location_id") or ""))
        labels = [format_location_display(p.get("warehouse"), p.get("rack"), p.get("level"), location_kind=p.get("kind"), aisle_name=p.get("aisle_name"), holding_name=p.get("holding_name"))
                  + (f" ({int(p['quantity']):,})" if len(locations) > 1 else "") for p in locations]
        return "; ".join(labels)
    return format_location_display(row.get("warehouse_code") or row.get("original_main"), row.get("original_rack"), row.get("original_level"), location_kind=row.get("original_kind"), aisle_name=row.get("original_aisle_name"), holding_name=row.get("original_holding_name")) + " (original; no active reservation)"


SUMMARY_HEADERS = ["HOLDING REFERENCE", "CREATED DATE", "WAREHOUSE", "HELD FOR", "REMARKS", "ORIGINAL TOTAL HELD QUANTITY", "TOTAL RELEASED QUANTITY", "TOTAL TRANSFERRED QUANTITY", "TOTAL CANCELLED QUANTITY", "REMAINING HELD QUANTITY", "STATUS", "CREATED BY", "HOLDING RECORD ID"]
ITEM_HEADERS = ["HOLDING REFERENCE", "WAREHOUSE", "HELD FOR", "ITEM CODE", "NUPCO", "ITEM NAME", "SUPPLIER", "BATCH", "MFG", "EXP", "CANONICAL LOCATION", "ORIGINAL HELD QUANTITY", "RELEASED QUANTITY", "TRANSFERRED QUANTITY", "CANCELLED QUANTITY", "REMAINING HELD QUANTITY", "HOLDING STATUS", "CREATED DATE", "REMARKS", "HOLDING RECORD ID"]


def summary_values(row):
    return (row["holding_ref"], to_business_tz(row["created_at"]).replace(tzinfo=None), row["warehouse_code"], row["held_for"], row["remarks"],
            *(int(row[k] or 0) for k in ("original", "released", "transferred", "cancelled", "remaining")), row["effective_status"], row["created_by"], str(row["holding_id"]))


def item_values(row):
    return (row["holding_ref"], row["warehouse_code"], row["held_for"], str(row["item_code"] or ""), str(row["nupco_code"] or ""), row["item_name"],
            row["supplier"] or "", row["batch"], row["mfg_date"], row["exp_date"], line_location_label(row),
            *(int(row[k] or 0) for k in ("line_original", "line_released", "line_transferred", "line_cancelled", "line_remaining")),
            row["effective_status"], to_business_tz(row["created_at"]).replace(tzinfo=None), row["remarks"], str(row["holding_id"]))


CELIAC_SUMMARY_HEADERS = ["HOLDING REFERENCE", "CREATED DATE", "WAREHOUSE", "HELD FOR", "REMARKS",
    "HELD QTY", "QTY USED", "RELEASED QTY", "TRANSFERRED QTY", "CANCELLED QTY", "QTY REMAINING",
    "PENDING RESPONSE QTY", "AVAILABLE FOR ALLOCATION", "STATUS", "CREATED BY", "HOLDING RECORD ID", "PURPOSE"]
CELIAC_ITEM_HEADERS = ["HOLDING REFERENCE", "WAREHOUSE", "HELD FOR", "ITEM CODE", "NUPCO", "ITEM NAME",
    "SUPPLIER", "BATCH", "MFG", "EXP", "CANONICAL LOCATION", "HELD QTY", "QTY USED", "RELEASED QTY",
    "TRANSFERRED QTY", "CANCELLED QTY", "QTY REMAINING", "PENDING RESPONSE QTY", "AVAILABLE FOR ALLOCATION",
    "HOLDING STATUS", "CREATED DATE", "REMARKS", "HOLDING RECORD ID", "PURPOSE"]


def celiac_summary_values(row):
    celiac = row['purpose'] == 'CELIAC'
    return (row['holding_ref'], to_business_tz(row['created_at']).replace(tzinfo=None), row['warehouse_code'],
        row['held_for'], row['remarks'], int(row['original']), int(row['used_qty'] or 0) if celiac else '',
        int(row['released_qty'] or 0) if celiac else int(row['released']), int(row['transferred']),
        int(row['cancelled']), int(row['remaining']), int(row['pending_qty'] or 0) if celiac else '',
        int(row['available_qty'] or 0) if celiac else '', row['status_label'], row['created_by'],
        str(row['holding_id']), row['purpose'])


def celiac_item_values(row):
    celiac = row['purpose'] == 'CELIAC'
    return (row['holding_ref'], row['warehouse_code'], row['held_for'], str(row['item_code'] or ''),
        str(row['nupco_code'] or ''), row['item_name'], row['supplier'] or '', row['batch'], row['mfg_date'],
        row['exp_date'], line_location_label(row), int(row['line_original']),
        int(row['line_used_qty'] or 0) if celiac else '',
        int(row['line_released_qty'] or 0) if celiac else int(row['line_released']), int(row['line_transferred']),
        int(row['line_cancelled']), int(row['line_remaining']),
        int(row['line_pending_qty'] or 0) if celiac else '', int(row['line_available_qty'] or 0) if celiac else '',
        row['status_label'], to_business_tz(row['created_at']).replace(tzinfo=None), row['remarks'],
        str(row['holding_id']), row['purpose'])


def holding_workbook(filters):
    from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
    from SIERRA_HEALTHCARE.app.core.report_snapshot import report_snapshot
    def stream(stmt, serializer):
        for row in report_connection.execute(stmt.execution_options(stream_results=True, max_row_buffer=1000)).mappings().yield_per(1000):
            yield serializer(row)
    labels = {key.replace("_", " ").title(): str(value or "All") for key, value in filters.items()}
    labels["Location basis"] = "Current reservation positions; fully consumed lines retain their original location as historical reference."
    with report_snapshot() as report_connection:
        return xlsx_multi_sheet_response_bytes([
            {"name": "Holding Summary", "headers": CELIAC_SUMMARY_HEADERS,
             "rows": stream(holding_summary_statement(filters, include_celiac=True), celiac_summary_values)},
            {"name": "Holding Items", "headers": CELIAC_ITEM_HEADERS,
             "rows": stream(holding_items_statement(filters, include_celiac=True), celiac_item_values)},
        ], report_name="Holded Stock by Warehouse", filters=labels)
