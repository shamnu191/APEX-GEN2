from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, distinct, exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload, with_expression
from SIERRA_HEALTHCARE.app.core.workflow_actionability import action_first_order
from .lifecycle import apply_request_status_filter, lifecycle_status_expression

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DELIVERY_REQUEST_ACCEPTED, DELIVERY_REQUEST_AWAITING_RESPONSE, DELIVERY_REQUEST_TERMINAL_STATUSES,
    DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE,
    OFFER_ACTIVE_ALLOCATION_STATUSES, REQUEST_TYPE_PRIVATE, REQUEST_TYPE_CELIAC, DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer,
    DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine, DeliveryRequestReopening,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.revision_models import DeliveryReplacementGroup, DeliveryReplacementItem, DeliveryReplacementMapping
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader, OperationsOrder, OperationsOrderLine, SalesArea
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery, bookable_qty_expression
from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine



def available_delivery_request_pos_statement(*, user, search: str = ""):
    """Server-side one-row-per-PO selector for Request for Delivery.

    Quantities are derived directly from authorized Operations lines. ``remaining_qty``
    and ``requestable_qty`` use the final Operations rule: Quantity - Opening Delivered - ACTIVE
    Invoiced - ACTIVE Booked - ACTIVE On Hold - DOE. Pending Delivery Request quantity
    is not subtracted separately; only an actual Warehouse hold consumes On Hold.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import ordinary_po_predicate
    invoice_totals = effective_invoiced_qty_subquery("drq_po_selector_invoice_totals")
    booking_totals = active_booked_qty_subquery("drq_po_selector_booking_totals")
    hold_totals = active_on_hold_qty_subquery("drq_po_selector_hold_totals")
    doe_totals = effective_doe_qty_subquery("drq_po_selector_doe_totals")
    remaining_expr = bookable_qty_expression(invoiced=invoice_totals.c.invoiced_qty, historical_invoiced=invoice_totals.c.historical_invoiced_qty,
        booked=booking_totals.c.booked_qty, held=hold_totals.c.on_hold_qty, doe=doe_totals.c.doe_qty)
    requestable_expr = case(
        (OperationsOrderLine.item_id.is_not(None), func.greatest(0, remaining_expr)),
        else_=0,
    )
    stmt = (
        select(
            OperationsOrder.id.label("operations_order_id"),
            OperationsOrder.external_po_number.label("po_number"),
            func.min(func.nullif(func.btrim(OperationsOrderLine.area), "")).label("area_value"),
            func.count(distinct(func.nullif(func.btrim(OperationsOrderLine.area), ""))).label("area_count"),
            func.min(func.nullif(func.btrim(OperationsOrderLine.hospital), "")).label("hospital_value"),
            func.count(distinct(func.nullif(func.btrim(OperationsOrderLine.hospital), ""))).label("hospital_count"),
            func.min(func.nullif(func.btrim(OperationsOrderLine.type), "")).label("type_value"),
            func.count(distinct(func.nullif(func.btrim(OperationsOrderLine.type), ""))).label("type_count"),
            func.coalesce(func.sum(OperationsOrderLine.quantity), 0).label("total_qty"),
            func.coalesce(func.sum(remaining_expr), 0).label("remaining_qty"),
            func.coalesce(func.sum(requestable_expr), 0).label("requestable_qty"),
            func.max(OperationsOrderLine.updated_at).label("last_activity_at"),
        )
        .select_from(OperationsOrder)
        .join(OperationsOrderLine, OperationsOrderLine.operations_order_id == OperationsOrder.id)
        .outerjoin(invoice_totals, invoice_totals.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(booking_totals, booking_totals.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(hold_totals, hold_totals.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(doe_totals, doe_totals.c.operations_order_line_id == OperationsOrderLine.id)
        .where(OperationsOrderLine.is_active.is_(True), OperationsOrderLine.is_cancelled.is_(False), OperationsOrder.is_closed.is_(False), OperationsOrder.po_status == 'Active', ordinary_po_predicate())
    )
    scope_predicate = operations_line_scope_predicate(user)
    if scope_predicate is not None:
        stmt = stmt.where(scope_predicate)
    clean_search = str(search or "").strip()
    search_having = None
    if clean_search:
        pattern = f"%{clean_search}%"
        # Search qualifies the summarized PO but does not trim its aggregation.
        # Therefore Total/Remaining always represent the whole authorized PO, not
        # just the individual Lines whose Area/Hospital/Type matched the search.
        search_having = or_(
            OperationsOrder.external_po_number.ilike(pattern),
            func.bool_or(OperationsOrderLine.area.ilike(pattern)),
            func.bool_or(OperationsOrderLine.hospital.ilike(pattern)),
            func.bool_or(OperationsOrderLine.type.ilike(pattern)),
        )
    grouped = (
        stmt.group_by(OperationsOrder.id, OperationsOrder.external_po_number)
        .having(func.coalesce(func.sum(requestable_expr), 0) > 0)
    )
    if search_having is not None:
        grouped = grouped.having(search_having)
    return grouped.order_by(func.max(OperationsOrderLine.updated_at).desc(), OperationsOrder.id.desc())

def delivery_request_statement(
    *,
    user=None,
    q: str = "",
    request_ref: str = "",
    order_ref: str = "",
    requester: str = "",
    salesman: str = "",
    supervisor: str = "",
    status: str = "",
    request_type: str = "",
    requested_date: date | None = None,
    requested_date_to: date | None = None,
    timezone_name: str = "Asia/Riyadh",
):
    from .approval_services import warehouse_approved_predicate, full_request_scope_predicate
    requester_user = User.__table__.alias("delivery_request_requester")
    stmt = (
        select(DeliveryRequest).execution_options(populate_existing=True)
        .where(warehouse_approved_predicate())
        .outerjoin(OperationsOrder, OperationsOrder.id == DeliveryRequest.operations_order_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == DeliveryRequest.source_order_id)
        .join(requester_user, requester_user.c.id == DeliveryRequest.requested_by_user_id)
        .options(
            with_expression(DeliveryRequest.lifecycle_status, lifecycle_status_expression()),
            joinedload(DeliveryRequest.requested_by),
            selectinload(DeliveryRequest.approval),
            joinedload(DeliveryRequest.celiac_area),
            joinedload(DeliveryRequest.cancelled_by),
            selectinload(DeliveryRequest.booking_header).selectinload(OperationsBookingHeader.lines),
            selectinload(DeliveryRequest.offer).options(
                joinedload(DeliveryRequestOffer.creator),
                joinedload(DeliveryRequestOffer.responder),
                selectinload(DeliveryRequestOffer.lines).options(
                    joinedload(DeliveryRequestOfferLine.replacement_group).selectinload(DeliveryReplacementGroup.items).selectinload(DeliveryReplacementItem.mappings).joinedload(DeliveryReplacementMapping.original),
                    joinedload(DeliveryRequestOfferLine.actual_item),
                    selectinload(DeliveryRequestOfferLine.allocation_lines).options(
                        joinedload(DeliveryRequestOfferAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
                        joinedload(DeliveryRequestOfferAllocationLine.location).joinedload(Location.warehouse),
                    ),
                ),
            ),
            joinedload(DeliveryRequest.operations_order),
            joinedload(DeliveryRequest.source_order).joinedload(PurchaseOrder.requester),
            joinedload(DeliveryRequest.operations_order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.item),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.po_type),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.source_order_line).joinedload(PurchaseOrderLine.item),
        )
    )

    if user is not None:
        stmt = stmt.where(full_request_scope_predicate(user))

    text_q = str(q or "").strip()
    if text_q:
        pattern = f"%{text_q}%"
        operations_line_match = DeliveryRequest.lines.any(
            DeliveryRequestLine.operations_entry.has(or_(
                OperationsOrderLine.line_number.ilike(pattern),
                OperationsOrderLine.item_code.ilike(pattern),
                OperationsOrderLine.product_description.ilike(pattern),
                OperationsOrderLine.med_rep.ilike(pattern),
                OperationsOrderLine.supervisor.ilike(pattern),
                OperationsOrderLine.item.has(or_(
                    Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern)
                )),
            ))
        )
        legacy_line_match = DeliveryRequest.lines.any(
            DeliveryRequestLine.source_order_line.has(
                PurchaseOrderLine.item.has(or_(
                    Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern)
                ))
            )
        )
        private_item_match = DeliveryRequest.lines.any(
            DeliveryRequestLine.item.has(or_(
                Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern)
            ))
        )
        stmt = stmt.where(or_(
            DeliveryRequest.request_ref.ilike(pattern),
            DeliveryRequest.id.in_(select(DeliveryRequestReopening.delivery_request_id).where(DeliveryRequestReopening.reopen_ref.ilike(pattern))),
            DeliveryRequest.hospital_name.ilike(pattern),
            DeliveryRequest.celiac_area.has(SalesArea.name.ilike(pattern)),
            DeliveryRequest.lines.any(
                DeliveryRequestLine.operations_entry.has(
                    OperationsOrderLine.order.has(OperationsOrder.external_po_number.ilike(pattern))
                )
            ),
            OperationsOrder.external_po_number.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern),
            requester_user.c.username.ilike(pattern),
            DeliveryRequest.status.ilike(pattern),
            operations_line_match,
            legacy_line_match,
            private_item_match,
        ))
    if request_ref:
        stmt = stmt.where(DeliveryRequest.request_ref.ilike(f"%{request_ref.strip()}%"))
    if order_ref:
        pattern = f"%{order_ref.strip()}%"
        stmt = stmt.where(or_(
            DeliveryRequest.lines.any(
                DeliveryRequestLine.operations_entry.has(
                    OperationsOrderLine.order.has(OperationsOrder.external_po_number.ilike(pattern))
                )
            ),
            OperationsOrder.external_po_number.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern),
        ))
    if requester:
        pattern = f"%{requester.strip()}%"
        stmt = stmt.where(or_(requester_user.c.username.ilike(pattern), requester_user.c.email.ilike(pattern)))
    if salesman:
        pattern = f"%{salesman.strip()}%"
        stmt = stmt.where(DeliveryRequest.lines.any(
            DeliveryRequestLine.operations_entry.has(OperationsOrderLine.med_rep.ilike(pattern))
        ))
    if supervisor:
        pattern = f"%{supervisor.strip()}%"
        stmt = stmt.where(DeliveryRequest.lines.any(
            DeliveryRequestLine.operations_entry.has(OperationsOrderLine.supervisor.ilike(pattern))
        ))
    stmt = apply_request_status_filter(stmt, status)
    if request_type:
        stmt = stmt.where(DeliveryRequest.request_type == request_type)
    if requested_date:
        local_tz = ZoneInfo(timezone_name)
        first,last=sorted((requested_date,requested_date_to or requested_date))
        start_local = datetime.combine(first, time.min, tzinfo=local_tz)
        end_local = datetime.combine(last+timedelta(days=1),time.min,tzinfo=local_tz)
        stmt = stmt.where(
            DeliveryRequest.created_at >= start_local.astimezone(timezone.utc),
            DeliveryRequest.created_at < end_local.astimezone(timezone.utc),
        )
    return action_destination((stmt.order_by(*action_first_order("delivery_requests", DeliveryRequest.status, DeliveryRequest.created_at, DeliveryRequest.id))), 'delivery_request', DeliveryRequest.id, user=user)


def delivery_request_by_id_statement(request_id: int, *, user=None):
    from .approval_services import warehouse_approved_predicate, full_request_scope_predicate
    from sqlalchemy import true
    return (
        select(DeliveryRequest).execution_options(populate_existing=True)
        .where(DeliveryRequest.id == int(request_id), warehouse_approved_predicate(),
               full_request_scope_predicate(user) if user is not None else true())
        .options(
            with_expression(DeliveryRequest.lifecycle_status, lifecycle_status_expression()),
            joinedload(DeliveryRequest.requested_by),
            selectinload(DeliveryRequest.approval),
            joinedload(DeliveryRequest.celiac_area),
            joinedload(DeliveryRequest.cancelled_by),
            selectinload(DeliveryRequest.booking_header).selectinload(OperationsBookingHeader.lines),
            selectinload(DeliveryRequest.offer).options(
                joinedload(DeliveryRequestOffer.creator),
                joinedload(DeliveryRequestOffer.responder),
                selectinload(DeliveryRequestOffer.lines).options(
                    joinedload(DeliveryRequestOfferLine.replacement_group).selectinload(DeliveryReplacementGroup.items).selectinload(DeliveryReplacementItem.mappings).joinedload(DeliveryReplacementMapping.original),
                    joinedload(DeliveryRequestOfferLine.actual_item),
                    selectinload(DeliveryRequestOfferLine.allocation_lines).options(
                        joinedload(DeliveryRequestOfferAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
                        joinedload(DeliveryRequestOfferAllocationLine.location).joinedload(Location.warehouse),
                    ),
                ),
            ),
            joinedload(DeliveryRequest.operations_order),
            joinedload(DeliveryRequest.source_order).joinedload(PurchaseOrder.requester),
            joinedload(DeliveryRequest.operations_order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.item),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.po_type),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.source_order_line).joinedload(PurchaseOrderLine.item),
        )
        .limit(1)
    )



def _operations_request_line_exists(user, *conditions):
    """Correlated EXISTS for an authorized Operations-rooted DRQ line."""
    line_stmt = (
        select(DeliveryRequestLine.id)
        .select_from(DeliveryRequestLine)
        .join(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
        .where(
            DeliveryRequestLine.delivery_request_id == DeliveryRequest.id,
            DeliveryRequestLine.operations_entry_id.is_not(None),
            OperationsOrderLine.is_active.is_(True),
        )
    )
    scope_predicate = operations_line_scope_predicate(user)
    if scope_predicate is not None:
        line_stmt = line_stmt.where(scope_predicate)
    for condition in conditions:
        if condition is not None:
            line_stmt = line_stmt.where(condition)
    return exists(line_stmt)


def _private_request_access_predicate(user):
    """Requester visibility for no-PO PRIVATE requests using current Sales hierarchy."""
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
    scope = scope_for_user(user)
    if not scope.restricted or bool(getattr(user, "is_admin", False)):
        return DeliveryRequest.request_type == REQUEST_TYPE_PRIVATE
    if scope.sales_role == "SALESMAN":
        return and_(DeliveryRequest.request_type == REQUEST_TYPE_PRIVATE, DeliveryRequest.requested_by_user_id == int(scope.user_id))
    allowed = tuple(dict.fromkeys((int(scope.user_id), *(int(value) for value in scope.direct_report_ids))))
    return and_(DeliveryRequest.request_type == REQUEST_TYPE_PRIVATE, DeliveryRequest.requested_by_user_id.in_(allowed))


def _request_access_predicate(user):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import celiac_request_access_predicate
    from .approval_services import request_cost_visibility_predicate
    return and_(request_cost_visibility_predicate(user), or_(
        and_(DeliveryRequest.request_type != REQUEST_TYPE_CELIAC, _operations_request_line_exists(user)),
        _private_request_access_predicate(user), celiac_request_access_predicate(user),
    ))


def operations_delivery_request_statement(
    *,
    user,
    q: str = "",
    request_ref: str = "",
    order_ref: str = "",
    requester: str = "",
    salesman: str = "",
    supervisor: str = "",
    status: str = "",
    request_type: str = "",
    requested_date: date | None = None,
    requested_date_to: date | None = None,
    timezone_name: str = "Asia/Riyadh",
):
    """Requester-facing DRQ query with Operations Sales scope applied before filters.

    Only requests containing at least one authorized Operations line are eligible.
    Line-derived search terms (PO/Product/Sales assignment) are matched inside the
    same authorized-line EXISTS, preventing unauthorized sibling lines in a mixed
    DRQ from causing a search hit.
    """
    requester_user = User.__table__.alias("operations_delivery_requester")
    stmt = (
        select(DeliveryRequest).execution_options(populate_existing=True)
        .join(requester_user, requester_user.c.id == DeliveryRequest.requested_by_user_id)
        .where(_request_access_predicate(user))
        .options(
            with_expression(DeliveryRequest.lifecycle_status, lifecycle_status_expression()),
            joinedload(DeliveryRequest.requested_by),
            selectinload(DeliveryRequest.approval),
            joinedload(DeliveryRequest.celiac_area),
            joinedload(DeliveryRequest.cancelled_by),
            selectinload(DeliveryRequest.booking_header).selectinload(OperationsBookingHeader.lines),
            selectinload(DeliveryRequest.offer).options(
                joinedload(DeliveryRequestOffer.creator),
                joinedload(DeliveryRequestOffer.responder),
                selectinload(DeliveryRequestOffer.lines).options(
                    joinedload(DeliveryRequestOfferLine.replacement_group).selectinload(DeliveryReplacementGroup.items).selectinload(DeliveryReplacementItem.mappings).joinedload(DeliveryReplacementMapping.original),
                    joinedload(DeliveryRequestOfferLine.actual_item),
                    selectinload(DeliveryRequestOfferLine.allocation_lines).options(
                        joinedload(DeliveryRequestOfferAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
                        joinedload(DeliveryRequestOfferAllocationLine.location).joinedload(Location.warehouse),
                    ),
                ),
            ),
            joinedload(DeliveryRequest.operations_order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.item),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.po_type),
        )
    )

    text_q = str(q or "").strip()
    if text_q:
        pattern = f"%{text_q}%"
        scoped_line_match = _operations_request_line_exists(
            user,
            or_(
                OperationsOrder.external_po_number.ilike(pattern),
                OperationsOrderLine.line_number.ilike(pattern),
                OperationsOrderLine.item_code.ilike(pattern),
                OperationsOrderLine.product_description.ilike(pattern),
                OperationsOrderLine.med_rep.ilike(pattern),
                OperationsOrderLine.supervisor.ilike(pattern),
                Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern),
                Item.nupco_code.ilike(pattern),
            ),
        )
        private_item_match = DeliveryRequest.lines.any(
            DeliveryRequestLine.item.has(or_(
                Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern)
            ))
        )
        stmt = stmt.where(or_(
            DeliveryRequest.request_ref.ilike(pattern),
            DeliveryRequest.id.in_(select(DeliveryRequestReopening.delivery_request_id).where(DeliveryRequestReopening.reopen_ref.ilike(pattern))),
            DeliveryRequest.hospital_name.ilike(pattern),
            DeliveryRequest.celiac_area.has(SalesArea.name.ilike(pattern)),
            requester_user.c.username.ilike(pattern),
            DeliveryRequest.status.ilike(pattern),
            DeliveryRequest.request_type.ilike(pattern),
            scoped_line_match,
            and_(DeliveryRequest.request_type == REQUEST_TYPE_PRIVATE, private_item_match),
        ))
    if request_ref:
        stmt = stmt.where(DeliveryRequest.request_ref.ilike(f"%{request_ref.strip()}%"))
    if order_ref:
        stmt = stmt.where(_operations_request_line_exists(
            user, OperationsOrder.external_po_number.ilike(f"%{order_ref.strip()}%")
        ))
    if requester:
        pattern = f"%{requester.strip()}%"
        stmt = stmt.where(or_(requester_user.c.username.ilike(pattern), requester_user.c.email.ilike(pattern)))
    if salesman:
        stmt = stmt.where(_operations_request_line_exists(
            user, OperationsOrderLine.med_rep.ilike(f"%{salesman.strip()}%")
        ))
    if supervisor:
        stmt = stmt.where(_operations_request_line_exists(
            user, OperationsOrderLine.supervisor.ilike(f"%{supervisor.strip()}%")
        ))
    stmt = apply_request_status_filter(stmt, status)
    if request_type:
        stmt = stmt.where(DeliveryRequest.request_type == request_type)
    if requested_date:
        local_tz = ZoneInfo(timezone_name)
        first,last=sorted((requested_date,requested_date_to or requested_date))
        start_local = datetime.combine(first, time.min, tzinfo=local_tz)
        end_local = datetime.combine(last+timedelta(days=1),time.min,tzinfo=local_tz)
        stmt = stmt.where(
            DeliveryRequest.created_at >= start_local.astimezone(timezone.utc),
            DeliveryRequest.created_at < end_local.astimezone(timezone.utc),
        )
    return action_destination((stmt.order_by(*action_first_order("delivery_requests", DeliveryRequest.status, DeliveryRequest.created_at, DeliveryRequest.id))), 'delivery_request', DeliveryRequest.id, user=user)


def operations_delivery_request_by_id_statement(request_id: int, *, user):
    return (
        select(DeliveryRequest).execution_options(populate_existing=True)
        .where(
            DeliveryRequest.id == int(request_id),
            _request_access_predicate(user),
        )
        .options(
            with_expression(DeliveryRequest.lifecycle_status, lifecycle_status_expression()),
            joinedload(DeliveryRequest.requested_by),
            selectinload(DeliveryRequest.approval),
            joinedload(DeliveryRequest.celiac_area),
            joinedload(DeliveryRequest.cancelled_by),
            selectinload(DeliveryRequest.booking_header).selectinload(OperationsBookingHeader.lines),
            selectinload(DeliveryRequest.offer).options(
                joinedload(DeliveryRequestOffer.creator),
                joinedload(DeliveryRequestOffer.responder),
                selectinload(DeliveryRequestOffer.lines).options(
                    joinedload(DeliveryRequestOfferLine.replacement_group).selectinload(DeliveryReplacementGroup.items).selectinload(DeliveryReplacementItem.mappings).joinedload(DeliveryReplacementMapping.original),
                    joinedload(DeliveryRequestOfferLine.actual_item),
                    selectinload(DeliveryRequestOfferLine.allocation_lines).options(
                        joinedload(DeliveryRequestOfferAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
                        joinedload(DeliveryRequestOfferAllocationLine.location).joinedload(Location.warehouse),
                    ),
                ),
            ),
            joinedload(DeliveryRequest.operations_order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.item),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.po_type),
        )
        .limit(1)
    )
