from __future__ import annotations

from apex_runtime.sql_cte import materialized_cte
from apex_runtime.action_registry import destination as action_destination

from datetime import date

from flask import current_app
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload, with_expression, aliased
from SIERRA_HEALTHCARE.app.core.workflow_actionability import action_first_order
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, delivery_cost_item_predicate

from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery, bookable_qty_expression
from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutReturn, TransferOutReturnLine

PERSISTED_BOOKING_STATUSES = {"AWAITING_DELIVERY", "DELIVERED", "RETURNED", "CANCELLED"}
BOOKING_STATUSES = PERSISTED_BOOKING_STATUSES | {"PARTIALLY_RETURNED", "RETURNED"}

_BOOKABLE_DOE_TOTALS = effective_doe_qty_subquery("bookable_doe_totals")
_BOOKABLE_INVOICE_TOTALS = effective_invoiced_qty_subquery("bookable_invoice_totals")
_BOOKABLE_BOOKING_TOTALS = active_booked_qty_subquery("bookable_booking_totals")
_BOOKABLE_HOLD_TOTALS = active_on_hold_qty_subquery("bookable_hold_totals")


def _bookable_remaining_expression():
    return bookable_qty_expression(invoiced=_BOOKABLE_INVOICE_TOTALS.c.invoiced_qty, historical_invoiced=_BOOKABLE_INVOICE_TOTALS.c.historical_invoiced_qty,
        booked=_BOOKABLE_BOOKING_TOTALS.c.booked_qty, held=_BOOKABLE_HOLD_TOTALS.c.on_hold_qty,
        doe=_BOOKABLE_DOE_TOTALS.c.doe_qty)


def _join_bookable_totals(stmt):
    return (
        stmt
        .outerjoin(_BOOKABLE_INVOICE_TOTALS, _BOOKABLE_INVOICE_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_BOOKABLE_BOOKING_TOTALS, _BOOKABLE_BOOKING_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_BOOKABLE_HOLD_TOTALS, _BOOKABLE_HOLD_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_BOOKABLE_DOE_TOTALS, _BOOKABLE_DOE_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
    )


def _bookable_invoiced_expression():
    return func.coalesce(_BOOKABLE_INVOICE_TOTALS.c.invoiced_qty, 0)


def _bookable_booked_expression():
    return func.coalesce(_BOOKABLE_BOOKING_TOTALS.c.booked_qty, 0)


def _bookable_hold_expression():
    return func.coalesce(_BOOKABLE_HOLD_TOTALS.c.on_hold_qty, 0)


def _booking_relations(stmt):
    return stmt.options(
        joinedload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.order),
        joinedload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.item),
        joinedload(OperationsBooking.item),
        joinedload(OperationsBooking.replacement_item),
        joinedload(OperationsBooking.replacement_group),
        selectinload(OperationsBooking.fulfillment_members).joinedload(OperationsBooking.operations_entry).joinedload(OperationsOrderLine.order),
        selectinload(OperationsBooking.fulfillment_members).joinedload(OperationsBooking.item),
        joinedload(OperationsBooking.fulfillment_owner_booking).joinedload(OperationsBooking.transfer_out).selectinload(TransferOut.returns).selectinload(TransferOutReturn.lines),
        joinedload(OperationsBooking.source_delivery_request_line).joinedload(DeliveryRequestLine.delivery_request),
        joinedload(OperationsBooking.booking_header).joinedload(OperationsBookingHeader.source_delivery_request).selectinload(DeliveryRequest.offer),
        joinedload(OperationsBooking.transfer_out)
        .selectinload(TransferOut.returns)
        .selectinload(TransferOutReturn.lines),
        joinedload(OperationsBooking.creator),
        joinedload(OperationsBooking.canceller),
        joinedload(OperationsBooking.deliverer),
        selectinload(OperationsBooking.batch_allocations).options(
            joinedload(OperationsBatchAllocation.creator),
            joinedload(OperationsBatchAllocation.releaser),
            joinedload(OperationsBatchAllocation.consumed_transfer_out),
            joinedload(OperationsBatchAllocation.item),
            selectinload(OperationsBatchAllocation.lines).options(
                joinedload(OperationsBatchAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
                joinedload(OperationsBatchAllocationLine.location),
            ),
        ),
    )


def _business_created_date_expr():
    timezone_name = current_app.config.get("APP_TIMEZONE", "Asia/Riyadh")
    return func.date(func.timezone(timezone_name, OperationsBooking.created_at))


def _date_value(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def booking_request_id_expression():
    """Canonical DRQ source, including historical child-linked booking headers."""
    header_id = (select(OperationsBookingHeader.source_delivery_request_id)
                 .where(OperationsBookingHeader.id == OperationsBooking.booking_header_id)
                 .correlate(OperationsBooking).scalar_subquery())
    line_id = (select(DeliveryRequestLine.delivery_request_id)
               .where(DeliveryRequestLine.id == OperationsBooking.source_delivery_request_line_id)
               .correlate(OperationsBooking).scalar_subquery())
    return func.coalesce(header_id, line_id)


def booking_delivery_window_expressions(*, historical=False):
    """Finalized Warehouse timing for DRQs; legacy standalone booking date stays."""
    request_id = booking_request_id_expression()
    legacy_booking = aliased(OperationsBooking, name="finalized_legacy_booking")
    legacy_line = aliased(DeliveryRequestLine, name="finalized_legacy_request_line")
    converted_booking = or_(
        exists(select(OperationsBookingHeader.id).where(
            OperationsBookingHeader.source_delivery_request_id == DeliveryRequest.id)),
        exists(select(legacy_booking.id).join(legacy_line,
            legacy_line.id == legacy_booking.source_delivery_request_line_id
        ).where(legacy_line.delivery_request_id == DeliveryRequest.id)),
    )
    if historical:
        # A completed/expired source keeps the confirmed date of its actual
        # booking cycle. Never substitute a newly reopened request's date.
        def historic_part(name):
            finalized = (select(getattr(DeliveryRequestOffer, name))
                .where(DeliveryRequestOffer.delivery_request_id == request_id,
                       DeliveryRequestOffer.workflow_cycle == OperationsBooking.source_workflow_cycle,
                       DeliveryRequestOffer.confirmed_delivery_from.is_not(None))
                .correlate(OperationsBooking).scalar_subquery())
            return case((request_id.is_not(None), func.coalesce(finalized, OperationsBooking.delivery_date)),
                        else_=OperationsBooking.delivery_date)
        return historic_part('confirmed_delivery_from'), historic_part('confirmed_delivery_to')
    def part(name):
        approved = (select(getattr(DeliveryRequestOffer, name))
                    .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
                    .where(DeliveryRequest.id == request_id,
                           DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
                           or_(and_(DeliveryRequest.status.in_(("ACCEPTED", "COMPLETED")),
                                    DeliveryRequestOffer.status.in_(("ACCEPTED", "CONVERTED_TO_BOOKING"))),
                               and_(DeliveryRequest.status == "CANCELLED", DeliveryRequestOffer.status == "CANCELLED",
                                    converted_booking)))
                    .correlate(OperationsBooking).scalar_subquery())
        return case((request_id.is_not(None), approved), else_=OperationsBooking.delivery_date)
    return part("confirmed_delivery_from"), part("confirmed_delivery_to")


def _contains(column, value: str):
    return column.ilike(f"%{value}%")


def _effective_transfer_id_expr():
    owner = aliased(OperationsBooking, name='collective_transfer_owner')
    inherited = select(owner.transfer_out_id).where(owner.id == OperationsBooking.fulfillment_owner_booking_id).correlate(OperationsBooking).scalar_subquery()
    return func.coalesce(OperationsBooking.transfer_out_id, inherited)


def _effective_physical_qty_expr():
    owner = aliased(OperationsBooking, name='collective_quantity_owner')
    inherited = select(owner.actual_fulfillment_qty).where(owner.id == OperationsBooking.fulfillment_owner_booking_id).correlate(OperationsBooking).scalar_subquery()
    return func.coalesce(inherited, OperationsBooking.actual_fulfillment_qty)


def _effective_returned_qty_expr():
    from .stock_lifecycle import lifecycle
    return lifecycle.returned_quantity_expression()


def _apply_effective_status_filter(stmt, normalized_status: str, *, effective=None):
    if not normalized_status or normalized_status == 'ALL':
        return stmt
    # Saved links keep their intended Pending meaning without a second filter.
    if normalized_status in {"ACTION_REQUIRED", "PENDING"}:
        normalized_status = "AWAITING_DELIVERY"
    if normalized_status == "AWAITING_DELIVERY":
        return stmt.where(OperationsBooking.status == "AWAITING_DELIVERY")
    if normalized_status == "CANCELLED":
        return stmt.where(OperationsBooking.status == "CANCELLED")
    if normalized_status in {"DELIVERED", "PARTIALLY_DELIVERED", "PARTIALLY_RETURNED", "RETURNED"}:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import booking_lifecycle_expression
        return stmt.where((booking_lifecycle_expression() if effective is None else effective) == normalized_status)
    return stmt.where(OperationsBooking.id == -1)


def _booking_transfer_reference_match(pattern):
    """Search each physical reference once, then match permanent source IDs.

    A correlated OR across five ownership paths would rescan Transfer Out text
    for every booking. The source paths and effective legacy header precedence
    stay identical; only the direction of this read-only lookup changes.
    """
    from sqlalchemy import union_all
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutLine, TransferOutReplacementOriginalLine
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment
    physical = aliased(TransferOut)
    matching = (materialized_cte(select(physical.id).where(physical.status == 'Confirmed',
        physical.transfer_ref.ilike(pattern)).cte()))
    transfer_ids = select(matching.c.id)
    owner_paths = union_all(
        select(TransferOutLine.operations_booking_id.label('booking_id')).where(
            TransferOutLine.transfer_out_id.in_(transfer_ids),
            TransferOutLine.operations_booking_id.is_not(None)),
        select(TransferOutReplacementOriginalLine.operations_booking_id.label('booking_id')).where(
            TransferOutReplacementOriginalLine.transfer_out_id.in_(transfer_ids),
            TransferOutReplacementOriginalLine.operations_booking_id.is_not(None)),
        select(DeliveryShipment.operations_booking_id.label('booking_id')).where(
            DeliveryShipment.transfer_out_id.in_(transfer_ids),
            DeliveryShipment.operations_booking_id.is_not(None)),
        select(OperationsBatchAllocation.operations_booking_id.label('booking_id')).where(
            OperationsBatchAllocation.consumed_transfer_out_id.in_(transfer_ids)),
    ).cte()
    owner = func.coalesce(OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id)
    return or_(_effective_transfer_id_expr().in_(transfer_ids),
        owner.in_(select(owner_paths.c.booking_id)))


def _apply_booking_state(stmt, state: dict | None, user=None):
    state = state or {}

    # Legacy q/status remain understood for old links/bookmarks, but the current UI
    # uses explicit panel + per-column filters and does not expose a large search bar.
    q = str(state.get("q", "") or "").strip()
    if q:
        pattern = f"%{q}%"
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_search_query
        invoice_matches=source_invoice_search_query(user,pattern)
        stmt = stmt.where(or_(
            OperationsBooking.booking_ref.ilike(pattern),
            OperationsBooking.booking_header_id.in_(select(ASNBooking.id).where(ASNBooking.asn_number.ilike(pattern))),
            OperationsBooking.id.in_(select(invoice_matches.c.booking_id)),
            OperationsOrder.external_po_number.ilike(pattern),
            OperationsOrderLine.line_number.ilike(pattern),
            (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
            Item.item_code.ilike(pattern),
            Item.item_name.ilike(pattern),
            OperationsOrderLine.area.ilike(pattern),
            OperationsOrderLine.facility_name.ilike(pattern),
            OperationsOrderLine.hospital.ilike(pattern),
            OperationsOrderLine.delivery_location.ilike(pattern),
            OperationsOrderLine.type.ilike(pattern),
            OperationsBooking.remarks.ilike(pattern),
            _booking_transfer_reference_match(pattern),
            OperationsBooking.booking_header.has(OperationsBookingHeader.source_delivery_request.has(or_(
                DeliveryRequest.request_ref.ilike(pattern), DeliveryRequest.hospital_name.ilike(pattern),
                DeliveryRequest.request_type.ilike(pattern)))),
            OperationsBooking.source_delivery_request_line.has(DeliveryRequestLine.delivery_request.has(or_(
                DeliveryRequest.request_ref.ilike(pattern), DeliveryRequest.hospital_name.ilike(pattern),
                DeliveryRequest.request_type.ilike(pattern)))),
        ))

    panel_text = {
        "filter_po_number": OperationsOrder.external_po_number,
        "filter_line_number": OperationsOrderLine.line_number,
        "filter_area": OperationsOrderLine.area,
        "filter_type": OperationsOrderLine.type,
    }
    for key, column in panel_text.items():
        value = str(state.get(key, "") or "").strip()
        if value:
            stmt = stmt.where(_contains(column, value))

    item_value = str(state.get("filter_item", "") or "").strip()
    if item_value:
        pattern = f"%{item_value}%"
        stmt = stmt.where(or_((Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_code.ilike(pattern), Item.item_name.ilike(pattern)))

    normalized_status = str(state.get("status", "") or "").strip().upper()
    if normalized_status:
        stmt = _apply_effective_status_filter(stmt, normalized_status)

    created_expr = _business_created_date_expr()
    created_from = _date_value(state.get("created_from"))
    created_to = _date_value(state.get("created_to"))
    if created_from:
        stmt = stmt.where(created_expr >= created_from)
    if created_to:
        stmt = stmt.where(created_expr <= created_to)

    from .date_ranges import date_window
    delivery_from,delivery_to=date_window(state,"delivery","Delivery Date")
    schedule_from,schedule_to=date_window(state,"schedule","Schedule Date")
    final_from, final_to = booking_delivery_window_expressions(historical=bool(state.get("_schedule_history")))
    if schedule_from:stmt=stmt.where(OperationsOrderLine.schedule_date>=schedule_from)
    if schedule_to:stmt=stmt.where(OperationsOrderLine.schedule_date<=schedule_to)
    if delivery_from:
        stmt = stmt.where(final_to >= delivery_from)
    if delivery_to:
        stmt = stmt.where(final_from <= delivery_to)
    if str(state.get("no_delivery_date", "") or "").strip() in {"1", "true", "TRUE", "yes", "YES"}:
        stmt = stmt.where(final_from.is_(None))

    # Per-column filters mirror the visible ASN table. They are always applied in
    # PostgreSQL before count/pagination/export; JavaScript only commits URL params.
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    asn_ref = str(state.get("cf_asn_ref", "") or "").strip()
    if asn_ref:
        stmt = stmt.where(or_(_contains(OperationsBooking.booking_ref, asn_ref),
            OperationsBooking.booking_header_id.in_(select(ASNBooking.id).where(_contains(ASNBooking.asn_number, asn_ref))),
            booking_request_id_expression().in_(select(DeliveryRequest.id).where(_contains(DeliveryRequest.request_ref, asn_ref)))))
    invoice_number=str(state.get('cf_invoice_number') or '').strip()
    if invoice_number:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_search_query
        invoice_matches=source_invoice_search_query(user,'%'+invoice_number+'%')
        stmt=stmt.where(OperationsBooking.id.in_(select(invoice_matches.c.booking_id)))
    text_filters = {
        "cf_po_number": OperationsOrder.external_po_number,
        "cf_line_number": OperationsOrderLine.line_number,
        "cf_nupco_code": Item.nupco_code,
        "cf_item_code": Item.item_code,
        "cf_product_name": Item.item_name,
        "cf_area": OperationsOrderLine.area,
        "cf_type": OperationsOrderLine.type,
        "cf_remarks": OperationsBooking.remarks,
    }
    for key, column in text_filters.items():
        value = str(state.get(key, "") or "").strip()
        if value:
            stmt = stmt.where(_contains(column, value))

    transfer_reference = str(state.get('cf_transfer_ref') or '').strip()
    if transfer_reference:
        stmt = stmt.where(_booking_transfer_reference_match('%' + transfer_reference + '%'))

    operations_id = str(state.get("cf_operations_id", "") or "").strip()
    if operations_id:
        try:
            stmt = stmt.where(OperationsBooking.operations_entry_id == int(operations_id))
        except ValueError:
            stmt = stmt.where(OperationsBooking.id == -1)

    item_filter = str(state.get("cf_item", "") or "").strip()
    if item_filter:
        pattern = f"%{item_filter}%"
        stmt = stmt.where(or_((Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_code.ilike(pattern), Item.item_name.ilike(pattern)))

    booked_qty = str(state.get("cf_booked_qty", "") or "").replace(",", "").strip()
    if booked_qty:
        try:
            stmt = stmt.where(OperationsBooking.booked_qty == int(booked_qty))
        except ValueError:
            stmt = stmt.where(OperationsBooking.id == -1)

    batch_filter = str(state.get("cf_batch", "") or "").strip()
    if batch_filter:
        batch_pattern = f"%{batch_filter}%"
        stmt = stmt.where(exists(
            select(1)
            .select_from(OperationsBatchAllocation)
            .join(OperationsBatchAllocationLine, OperationsBatchAllocationLine.allocation_id == OperationsBatchAllocation.id)
            .join(InventoryReceipt, InventoryReceipt.id == OperationsBatchAllocationLine.inventory_receipt_id)
            .where(
                OperationsBatchAllocation.operations_booking_id == func.coalesce(OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id),
                InventoryReceipt.batch.ilike(batch_pattern),
            )
        ))

    created_date = _date_value(state.get("cf_created_date"))
    if created_date:
        stmt = stmt.where(created_expr == created_date)
    elif str(state.get("cf_created_date", "") or "").strip():
        stmt = stmt.where(OperationsBooking.id == -1)

    delivery_date = _date_value(state.get("cf_delivery_date"))
    if delivery_date:
        stmt = stmt.where(final_from <= delivery_date, final_to >= delivery_date)
    elif str(state.get("cf_delivery_date", "") or "").strip():
        stmt = stmt.where(OperationsBooking.id == -1)

    allocation_status = str(state.get("cf_allocation_status", "") or "").strip().upper()
    if allocation_status:
        if allocation_status == "NOT_ALLOCATED":
            stmt = stmt.where(~exists(select(1).where(OperationsBatchAllocation.operations_booking_id == func.coalesce(OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id))))
        elif allocation_status in {"ACTIVE", "RELEASED", "CONSUMED"}:
            stmt = stmt.where(exists(select(1).where(
                OperationsBatchAllocation.operations_booking_id == func.coalesce(OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id),
                OperationsBatchAllocation.status == allocation_status,
            )))
        else:
            stmt = stmt.where(OperationsBooking.id == -1)

    column_status = str(state.get("cf_status", "") or "").strip().upper()
    if column_status:
        stmt = _apply_effective_status_filter(stmt, column_status)
    return stmt


def _booking_cost_scope(stmt, user):
    if delivery_cost_allowed(user):
        return stmt
    cost = delivery_cost_item_predicate()
    return stmt.where(
        ~OperationsBooking.item.has(cost),
        ~OperationsBooking.replacement_item.has(cost),
        ~OperationsBooking.batch_allocations.any(OperationsBatchAllocation.item.has(cost)),
    )


def booking_list_statement(*, state: dict | None = None, search: str = "", status: str = "", user=None, include_asn_management: bool = False, include_details: bool = True):
    stmt = select(OperationsBooking).join(
        OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id
    ).join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id).join(
        Item, Item.id == OperationsBooking.item_id
    ).outerjoin(TransferOut, TransferOut.id == _effective_transfer_id_expr())
    effective_state = dict(state or {})
    if search and not effective_state.get("q"):
        effective_state["q"] = search
    if status and not effective_state.get("status"):
        effective_state["status"] = status
    stmt = _apply_booking_state(stmt, effective_state, user=user)
    if user is not None:
        if include_asn_management:
            from SIERRA_HEALTHCARE.app.modules.asn_booking.access import can_manage_asn
            from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
            from .sales_scope import operations_line_scope_predicate
            scope=operations_line_scope_predicate(user)
            if scope is not None:
                scope=or_(scope, OperationsBooking.booking_header_id.in_(select(ASNBooking.id))) if can_manage_asn(user) else scope
                stmt=stmt.where(scope)
            stmt=_booking_cost_scope(stmt,user)
        else:
            stmt = _booking_cost_scope(apply_operations_scope(stmt, user), user)
    stmt = stmt.order_by(*action_first_order("operations_bookings", OperationsBooking.status, OperationsBooking.created_at, OperationsBooking.id))
    return action_destination(_booking_relations(stmt) if include_details else stmt,
                              'booking', OperationsBooking.id, user=user)


def booking_export_statement(*, state: dict | None = None, search: str = "", status: str = "", user=None):
    return booking_list_statement(state=state, search=search, status=status, user=user)


def booking_by_id_statement(booking_id: int, *, user=None):
    return bookings_by_ids_statement([int(booking_id)], user=user).limit(1)


def bookings_by_ids_statement(booking_ids, *, user):
    stmt = select(OperationsBooking).join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id).where(OperationsBooking.id.in_(booking_ids))
    if user is not None:
        stmt = _booking_cost_scope(apply_operations_scope(stmt, user), user)
    return _booking_relations(stmt)


def _bookable_line_base():
    # Sales Orders and ASN must discover the same active Operations lines.
    # Bookability is line-specific and is based on the canonical quantity
    # formula, never the independently persisted Remaining cache. Product /
    # Area / Type completeness is validated after the exact line is selected,
    # so incomplete source data produces a precise error instead of hiding its PO.
    stmt = (
        select(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
    )
    return (
        _join_bookable_totals(stmt)
        .where(
            OperationsOrderLine.is_active.is_(True), OperationsOrderLine.is_cancelled.is_(False), OperationsOrder.is_closed.is_(False), OperationsOrder.po_status == 'Active',
            _bookable_remaining_expression() > 0,
        )
        .options(
            with_expression(OperationsOrderLine.tracking_invoiced_qty, _bookable_invoiced_expression()),
            with_expression(OperationsOrderLine.tracking_historical_invoiced_qty, _BOOKABLE_INVOICE_TOTALS.c.historical_invoiced_qty),
            with_expression(OperationsOrderLine.tracking_doe_qty, func.coalesce(_BOOKABLE_DOE_TOTALS.c.doe_qty, 0)),
            with_expression(OperationsOrderLine.tracking_booked_qty, _bookable_booked_expression()),
            with_expression(OperationsOrderLine.tracking_on_hold_qty, _bookable_hold_expression()),
            with_expression(OperationsOrderLine.tracking_remaining_qty, _bookable_remaining_expression()),
        )
        .execution_options(populate_existing=True)
    )


def bookable_operations_pos_statement(search: str, *, limit: int = 20, user=None):
    """Return limited open Operations PO choices; search runs only on explicit request."""
    q = (search or "").strip()
    stmt = (
        select(OperationsOrder.external_po_number, func.count(OperationsOrderLine.id).label("open_line_count"))
        .join(OperationsOrderLine, OperationsOrderLine.operations_order_id == OperationsOrder.id)
    )
    stmt = _join_bookable_totals(stmt).where(
        OperationsOrderLine.is_active.is_(True), OperationsOrderLine.is_cancelled.is_(False), OperationsOrder.is_closed.is_(False), OperationsOrder.po_status == 'Active',
        _bookable_remaining_expression() > 0,
    )
    if q:
        stmt = stmt.where(OperationsOrder.external_po_number.ilike(f"%{q}%"))
    if user is not None:
        stmt = apply_operations_scope(stmt, user)
    return (
        stmt.group_by(OperationsOrder.external_po_number)
        .order_by(OperationsOrder.external_po_number.asc())
        .limit(max(1, min(int(limit), 20)))
    )


def bookable_operations_lines_statement(search: str, *, po_number: str | None = None, limit: int | None = 20, user=None):
    """Return eligible lines for one selected PO.

    ``limit`` remains capped for committed lookup/autocomplete callers.  The
    dedicated PO-first entry pages may pass ``None`` after one exact PO has
    already been authorized so every currently eligible line for that PO can be
    rendered without manual per-line searching.
    """
    q = (search or "").strip()
    stmt = _bookable_line_base().options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item))
    if po_number:
        stmt = stmt.where(OperationsOrder.external_po_number == str(po_number).strip())
    if user is not None:
        stmt = apply_operations_scope(stmt, user)
    if q:
        pattern = f"%{q}%"
        numeric_id = int(q) if q.isdigit() else None
        predicates = [
            OperationsOrderLine.line_number.ilike(pattern),
            (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
            Item.item_code.ilike(pattern),
            Item.item_name.ilike(pattern),
        ]
        if numeric_id is not None:
            predicates.append(OperationsOrderLine.id == numeric_id)
        stmt = stmt.where(or_(*predicates))
    from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
    stmt = stmt.order_by(*po_line_ordering())
    if limit is not None:
        stmt = stmt.limit(max(1, min(int(limit), 20)))
    return stmt


def booking_counts_for_entry(entry_id: int):
    return select(
        func.coalesce(func.sum(OperationsBooking.booked_qty).filter(OperationsBooking.status == "AWAITING_DELIVERY"), 0).label("active_booked"),
        func.coalesce(func.sum(OperationsBooking.booked_qty).filter(OperationsBooking.status.in_(("DELIVERED", "RETURNED"))), 0).label("delivered"),
    ).where(OperationsBooking.operations_entry_id == int(entry_id))
