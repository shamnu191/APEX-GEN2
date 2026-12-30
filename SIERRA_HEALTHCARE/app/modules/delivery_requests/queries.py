from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, distinct, exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload, with_expression
from SIERRA_HEALTHCARE.app.core.workflow_actionability import action_first_order
from .lifecycle import apply_request_status_filter, apply_warehouse_status_filter, lifecycle_status_expression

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



def ordinary_request_lines(user):
    """Used for both qualification and totals so area/employee scope cannot leak."""
    from .celiac import ordinary_po_predicate
    line, order = OperationsOrderLine, OperationsOrder
    stmt = select(line).join(order,order.id==line.operations_order_id).where(
        line.is_active.is_(True),line.is_cancelled.is_(False),order.is_closed.is_(False),
        order.po_status=='Active',ordinary_po_predicate())
    scope = operations_line_scope_predicate(user)
    return stmt.where(scope) if scope is not None else stmt


def available_delivery_request_pos_statement(*, user, search: str = ""):
    """Filter on authorized PO identities first. A hit qualifies all their eligible lines."""
    from apex_runtime.sql_cte import materialized_cte
    from ..operations.tracking_quantities import value_issued_totals
    line, order = OperationsOrderLine, OperationsOrder
    eligible = ordinary_request_lines(user)
    term = str(search or '').strip()
    if term:
        pattern = f"%{term}%"
        hits = eligible.with_only_columns(line.operations_order_id).where(or_(
            order.external_po_number.ilike(pattern),line.area.ilike(pattern),line.hospital.ilike(pattern),
            line.facility_name.ilike(pattern),line.type.ilike(pattern))).distinct().correlate(None)
        eligible = eligible.where(order.id.in_(hits))
    from sqlalchemy import literal, union_all
    candidates = materialized_cte(eligible.with_only_columns(line.id).cte("drq_candidates"))
    ids = select(candidates.c.id)
    inv = effective_invoiced_qty_subquery("drq_invoices",line_ids=ids)
    booked = active_booked_qty_subquery("drq_bookings",line_ids=ids)
    held = active_on_hold_qty_subquery("drq_holds",line_ids=ids)
    doe = effective_doe_qty_subquery("drq_doe",line_ids=ids)
    issued = value_issued_totals(ids).subquery("drq_issued")

    # Stack the independently grouped measures. A base row includes zero-activity
    # lines. Unlike successive outer joins, this cannot multiply records or
    # rescan an entire aggregate for every line on a broad search.
    keys = ('invoice','historical','booking','hold','doe','issued')
    def measure(identity, **values):
        return select(identity.label('id'),*(values.get(key,literal(0)).label(key) for key in keys))
    amounts = union_all(measure(candidates.c.id),
        measure(inv.c.operations_order_line_id,invoice=inv.c.invoiced_qty,historical=inv.c.historical_invoiced_qty),
        measure(booked.c.operations_order_line_id,booking=booked.c.booked_qty),
        measure(held.c.operations_order_line_id,hold=held.c.on_hold_qty),
        measure(doe.c.operations_order_line_id,doe=doe.c.doe_qty),
        measure(issued.c.line_id,issued=issued.c.qty)).subquery()
    sums = select(amounts.c.id,*(func.sum(amounts.c[k]).label(k) for k in keys)).group_by(amounts.c.id).subquery()
    remaining = bookable_qty_expression(invoiced=sums.c.invoice,
        historical_invoiced=sums.c.historical,booked=sums.c.booking,held=sums.c.hold,
        doe=sums.c.doe,value_issued=sums.c.issued)
    data = materialized_cte(select(order.id.label('po_id'),order.external_po_number.label('po_number'),
        line.area,line.hospital,line.type,line.updated_at,line.quantity,line.item_id,remaining.label('balance'))
        .select_from(sums).join(line,line.id==sums.c.id).join(order,order.id==line.operations_order_id)
        .cte("drq_balances"))
    c = data.c
    requestable = func.coalesce(func.sum(case((c.item_id.is_not(None),func.greatest(0,c.balance)),else_=0)),0)
    summaries = []
    for key in ('area','hospital','type'):
        value = func.nullif(func.btrim(c[key]),'')
        summaries.extend((func.min(value).label(key+'_value'),func.count(distinct(value)).label(key+'_count')))
    return (select(c.po_id.label('operations_order_id'),c.po_number,*summaries,
            func.coalesce(func.sum(c.quantity),0).label('total_qty'),
            func.coalesce(func.sum(c.balance),0).label('remaining_qty'),
            requestable.label('requestable_qty'),func.max(c.updated_at).label('last_activity_at'))
        .group_by(c.po_id,c.po_number).having(requestable>0)
        .order_by(func.max(c.updated_at).desc(),c.po_id.desc()))


def selector_page(stmt, page, size):
    """One PostgreSQL snapshot for results, exact count and out-of-range fallback."""
    data = stmt.order_by(None).subquery()
    order = (data.c.last_activity_at.desc(),data.c.operations_order_id.desc())
    ranked = select(data,func.count().over().label('total'),
        func.row_number().over(order_by=order).label('rn')).subquery()
    start = min(page-1, (2**63-1)//size)*size
    offset = case((ranked.c.total>start,start),else_=0)
    return select(ranked).where(ranked.c.rn>offset,ranked.c.rn<=offset+size).order_by(ranked.c.rn)


def _request_card_options():
    """Only scalar parent relationships used by a current-page request card."""
    return (
        joinedload(DeliveryRequest.asn_task), joinedload(DeliveryRequest.requested_by), joinedload(DeliveryRequest.celiac_area),
        joinedload(DeliveryRequest.operations_order), joinedload(DeliveryRequest.source_order),
        selectinload(DeliveryRequest.approval), selectinload(DeliveryRequest.offer),
        selectinload(DeliveryRequest.booking_header),
    )


def _request_detail_options():
    return (
            joinedload(DeliveryRequest.asn_task),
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
    include_details: bool = True,
):
    from .approval_services import warehouse_approved_predicate, full_request_scope_predicate
    requester_user = User.__table__.alias("delivery_request_requester")
    stmt = (
        select(DeliveryRequest).execution_options(populate_existing=True)
        .where(warehouse_approved_predicate(), ~DeliveryRequest.asn_task.has())
        .outerjoin(OperationsOrder, OperationsOrder.id == DeliveryRequest.operations_order_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == DeliveryRequest.source_order_id)
        .join(requester_user, requester_user.c.id == DeliveryRequest.requested_by_user_id)
        .options(*(_request_detail_options() if include_details else _request_card_options()))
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
                    Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))
                )),
            ))
        )
        legacy_line_match = DeliveryRequest.lines.any(
            DeliveryRequestLine.source_order_line.has(
                PurchaseOrderLine.item.has(or_(
                    Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))
                ))
            )
        )
        private_item_match = DeliveryRequest.lines.any(
            DeliveryRequestLine.item.has(or_(
                Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))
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
    stmt = apply_warehouse_status_filter(stmt, status)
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
               ~DeliveryRequest.asn_task.has(source="REQUEST"),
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
    include_details: bool = True,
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
        .options(*(_request_detail_options() if include_details else _request_card_options()))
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
                (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),
            ),
        )
        private_item_match = DeliveryRequest.lines.any(
            DeliveryRequestLine.item.has(or_(
                Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))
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
    if request_type == 'ASN_REQUEST':
        stmt = stmt.where(DeliveryRequest.asn_task.has(source='REQUEST'))
        request_type = 'PO_DELIVERY'
    elif request_type == 'PO_DELIVERY':
        stmt = stmt.where(~DeliveryRequest.asn_task.has(source='REQUEST'))
    if request_type:
        stmt = stmt.where(DeliveryRequest.request_type == request_type)
    # "Requested Date" here is the requester's date/window displayed in the
    # queue, independent of submission, warehouse confirmation and booking.
    # A legacy row with no recorded window cannot satisfy a date search.
    if requested_date or requested_date_to:
        first, last = sorted((requested_date or requested_date_to, requested_date_to or requested_date))
        stmt = stmt.where(DeliveryRequest.requested_delivery_from <= last,
                          DeliveryRequest.requested_delivery_to >= first)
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
