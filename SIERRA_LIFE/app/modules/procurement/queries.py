from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from sqlalchemy import case, exists, func, literal, or_, select
from sqlalchemy.orm import joinedload, selectinload
from SIERRA_LIFE.app.core.workflow_actionability import filter_workflow_status, action_first_order

from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.delivery_requests.access import order_request_owner_ids
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from SIERRA_LIFE.app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS,
    CANCEL_ACTION_APPROVE_FULL,
    CANCEL_ACTION_APPROVE_PARTIAL,
    CANCEL_ACTION_CANNOT,
    CANCEL_ACTION_DIRECT_FULL,
    CANCEL_ACTION_DIRECT_PARTIAL,
    CANCEL_REQUEST_PENDING,
    CANCEL_STATE_CANCELLED,
    CANCEL_STATE_CANNOT,
    CANCEL_STATE_NONE,
    CANCEL_STATE_PARTIAL,
    CANCEL_STATE_REQUESTED,
    PurchaseOrder,
    PurchaseOrderCancellationAction,
    PurchaseOrderCancellationRequest,
    PurchaseOrderCancellationRequestLine,
    PurchaseOrderDispatch,
    PurchaseOrderDispatchLine,
    PurchaseOrderLine,
    PurchaseOrderShortfall,
    SupplierResponse,
    SupplierResponseLine,
)


def _with_po_relations(stmt):
    return stmt.options(
        joinedload(PurchaseOrder.requester),
        joinedload(PurchaseOrder.supplier),
        selectinload(PurchaseOrder.lines).joinedload(PurchaseOrderLine.item),
        selectinload(PurchaseOrder.dispatches).joinedload(PurchaseOrderDispatch.shipment),
        joinedload(PurchaseOrder.supplier_response).joinedload(SupplierResponse.recorder),
        joinedload(PurchaseOrder.supplier_response).joinedload(SupplierResponse.updater),
        joinedload(PurchaseOrder.supplier_response).selectinload(SupplierResponse.lines).joinedload(SupplierResponseLine.purchase_order_line).joinedload(PurchaseOrderLine.item),
        selectinload(PurchaseOrder.email_attempts),
        selectinload(PurchaseOrder.cancellation_requests).joinedload(PurchaseOrderCancellationRequest.requester),
        selectinload(PurchaseOrder.cancellation_requests).joinedload(PurchaseOrderCancellationRequest.line).joinedload(PurchaseOrderLine.item),
        selectinload(PurchaseOrder.cancellation_requests)
        .selectinload(PurchaseOrderCancellationRequest.request_lines)
        .joinedload(PurchaseOrderCancellationRequestLine.item),
        selectinload(PurchaseOrder.cancellation_requests)
        .selectinload(PurchaseOrderCancellationRequest.request_lines)
        .joinedload(PurchaseOrderCancellationRequestLine.line)
        .joinedload(PurchaseOrderLine.item),
        selectinload(PurchaseOrder.cancellation_requests)
        .selectinload(PurchaseOrderCancellationRequest.actions)
        .joinedload(PurchaseOrderCancellationAction.actor),
        selectinload(PurchaseOrder.cancellation_actions).joinedload(PurchaseOrderCancellationAction.actor),
        selectinload(PurchaseOrder.cancellation_actions).joinedload(PurchaseOrderCancellationAction.line).joinedload(PurchaseOrderLine.item),
    )


def _with_po_card_relations(stmt):
    """Only parent metadata; item/history graphs belong to the selected PO."""
    return stmt.options(joinedload(PurchaseOrder.requester), joinedload(PurchaseOrder.supplier),
                        joinedload(PurchaseOrder.supplier_response))


def pending_cancellation_po_ids(po_ids):
    from SIERRA_LIFE.app.extensions import db
    ids = tuple(po_ids)
    if not ids:
        return set()
    return set(db.session.scalars(select(PurchaseOrderCancellationRequest.purchase_order_id)
        .where(PurchaseOrderCancellationRequest.purchase_order_id.in_(ids),
               PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING).distinct()))


def _pending_cancellation_exists():
    return exists(
        select(1).select_from(PurchaseOrderCancellationRequest).where(
            PurchaseOrderCancellationRequest.purchase_order_id == PurchaseOrder.id,
            PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING,
        )
    )


def _any_cancellation_request_exists():
    return exists(
        select(1).select_from(PurchaseOrderCancellationRequest).where(
            PurchaseOrderCancellationRequest.purchase_order_id == PurchaseOrder.id
        )
    )


def _any_cancellation_action_exists():
    return exists(
        select(1).select_from(PurchaseOrderCancellationAction).where(
            PurchaseOrderCancellationAction.purchase_order_id == PurchaseOrder.id
        )
    )


def _latest_action_type_scalar():
    return (
        select(PurchaseOrderCancellationAction.action_type)
        .where(PurchaseOrderCancellationAction.purchase_order_id == PurchaseOrder.id)
        .order_by(PurchaseOrderCancellationAction.id.desc())
        .limit(1)
        .scalar_subquery()
    )


def _apply_cancellation_filter(stmt, cancellation: str):
    if not cancellation:
        return stmt
    pending = _pending_cancellation_exists()
    any_request = _any_cancellation_request_exists()
    any_action = _any_cancellation_action_exists()
    latest_action_type = _latest_action_type_scalar()
    if cancellation == CANCEL_STATE_NONE:
        return stmt.where(~any_request, ~any_action)
    if cancellation == CANCEL_STATE_REQUESTED:
        return stmt.where(pending)
    if cancellation == CANCEL_STATE_PARTIAL:
        return stmt.where(
            ~pending,
            latest_action_type.in_((CANCEL_ACTION_APPROVE_PARTIAL, CANCEL_ACTION_DIRECT_PARTIAL)),
        )
    if cancellation == CANCEL_STATE_CANCELLED:
        return stmt.where(
            ~pending,
            latest_action_type.in_((CANCEL_ACTION_APPROVE_FULL, CANCEL_ACTION_DIRECT_FULL)),
        )
    if cancellation == CANCEL_STATE_CANNOT:
        return stmt.where(~pending, latest_action_type == CANCEL_ACTION_CANNOT)
    return stmt


def _filter_latest_po_status(stmt, status, *, current=None):
    """Use the same current operational status as lists, details and exports."""
    if not status:
        return stmt
    if current is None:
        from SIERRA_LIFE.app.modules.factory.current_status import current_status_statement
        current = current_status_statement().subquery('latest_po_filter')
    scoped = select(PurchaseOrder.id).join(current, current.c.po_id == PurchaseOrder.id)
    scoped = filter_workflow_status(scoped, 'purchase_orders', current.c.status, status)
    return stmt.where(PurchaseOrder.id.in_(scoped))


def purchase_orders_statement(search: str = "", *, status: str = "", email_status: str = "", cancellation: str = "", supplier: str = "", include_details=True):
    stmt = select(PurchaseOrder)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        line_match = exists(
            select(1)
            .select_from(PurchaseOrderLine)
            .join(Item, Item.id == PurchaseOrderLine.item_id)
            .where(
                PurchaseOrderLine.purchase_order_id == PurchaseOrder.id,
                or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern), Item.manufacturer.ilike(pattern)),
            )
        )
        cancellation_request_match = exists(
            select(1).select_from(PurchaseOrderCancellationRequest).where(
                PurchaseOrderCancellationRequest.purchase_order_id == PurchaseOrder.id,
                or_(
                    PurchaseOrderCancellationRequest.request_ref.ilike(pattern),
                    PurchaseOrderCancellationRequest.status.ilike(pattern),
                    PurchaseOrderCancellationRequest.remarks.ilike(pattern),
                ),
            )
        )
        cancellation_action_match = exists(
            select(1).select_from(PurchaseOrderCancellationAction).where(
                PurchaseOrderCancellationAction.purchase_order_id == PurchaseOrder.id,
                or_(
                    PurchaseOrderCancellationAction.action_ref.ilike(pattern),
                    PurchaseOrderCancellationAction.action_type.ilike(pattern),
                    PurchaseOrderCancellationAction.remarks.ilike(pattern),
                ),
            )
        )
        stmt = stmt.where(or_(
            PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrder.supplier.has(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern))),
            PurchaseOrder.status.ilike(pattern),
            PurchaseOrder.email_status.ilike(pattern),
            PurchaseOrder.requester.has(User.username.ilike(pattern)),
            PurchaseOrder.supplier_response.has(or_(SupplierResponse.response_ref.ilike(pattern), SupplierResponse.supplier_reference.ilike(pattern))),
            line_match,
            cancellation_request_match,
            cancellation_action_match,
        ))
    stmt = _filter_latest_po_status(stmt, status)
    if email_status:
        stmt = stmt.where(PurchaseOrder.email_status == email_status)
    supplier_q = (supplier or "").strip()
    if supplier_q:
        supplier_pattern = f"%{supplier_q}%"
        stmt = stmt.where(PurchaseOrder.supplier.has(or_(
            Supplier.name.ilike(supplier_pattern), Supplier.email.ilike(supplier_pattern)
        )))
    stmt = _apply_cancellation_filter(stmt, cancellation)
    return action_destination(((_with_po_relations(stmt) if include_details else _with_po_card_relations(stmt)).order_by(*action_first_order("purchase_orders", PurchaseOrder.status, PurchaseOrder.created_at, PurchaseOrder.id))), 'purchase_order', PurchaseOrder.id)


def accessible_requester_orders_statement(user, search: str = "", *, status: str = "", cancellation: str = "", summary_only: bool = False):
    """Requester Order workspace scoped by the current Sales hierarchy.

    Staff keeps the existing own-requester view. Salesman sees own Orders;
    Supervisor sees own + current direct Salesmen. Admin sees all canonical PO rows,
    matching existing direct-detail authorization. Authorization is by User BIGINT.
    """
    # Keep one canonical PurchaseOrder row. Admin direct access already permits
    # every PO in can_access_order_request(); the list must use the same rule or
    # user-created POs disappear from Admin's Order Request workspace. Normal
    # Staff/Sales users remain requester/hierarchy scoped by BIGINT requester_id.
    if getattr(user, "is_admin", False):
        stmt = select(PurchaseOrder)
    else:
        owner_ids = order_request_owner_ids(user)
        stmt = select(PurchaseOrder).where(PurchaseOrder.requester_id.in_(owner_ids))
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        line_match = exists(
            select(1)
            .select_from(PurchaseOrderLine)
            .join(Item, Item.id == PurchaseOrderLine.item_id)
            .where(
                PurchaseOrderLine.purchase_order_id == PurchaseOrder.id,
                or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.manufacturer.ilike(pattern)),
            )
        )
        stmt = stmt.where(or_(
            PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrder.supplier.has(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern))),
            PurchaseOrder.status.ilike(pattern),
            PurchaseOrder.supplier_response.has(or_(SupplierResponse.response_ref.ilike(pattern), SupplierResponse.supplier_reference.ilike(pattern))),
            line_match,
        ))
    stmt = _filter_latest_po_status(stmt, status)
    stmt = _apply_cancellation_filter(stmt, cancellation)
    if summary_only:
        # Main-list cells use only these relations; histories are loaded on demand.
        stmt = _with_po_card_relations(stmt)
    else:
        stmt = _with_po_relations(stmt)
    return action_destination((stmt.order_by(*action_first_order("purchase_orders", PurchaseOrder.status, PurchaseOrder.created_at, PurchaseOrder.id))), 'purchase_order', PurchaseOrder.id)


def requester_orders_statement(requester_id: int, search: str = "", *, status: str = "", cancellation: str = ""):
    stmt = select(PurchaseOrder).where(PurchaseOrder.requester_id == requester_id)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        line_match = exists(
            select(1)
            .select_from(PurchaseOrderLine)
            .join(Item, Item.id == PurchaseOrderLine.item_id)
            .where(
                PurchaseOrderLine.purchase_order_id == PurchaseOrder.id,
                or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.manufacturer.ilike(pattern)),
            )
        )
        stmt = stmt.where(or_(PurchaseOrder.po_ref.ilike(pattern), PurchaseOrder.supplier.has(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern))), PurchaseOrder.status.ilike(pattern), PurchaseOrder.supplier_response.has(or_(SupplierResponse.response_ref.ilike(pattern), SupplierResponse.supplier_reference.ilike(pattern))), line_match))
    stmt = _filter_latest_po_status(stmt, status)
    stmt = _apply_cancellation_filter(stmt, cancellation)
    return _with_po_relations(stmt).order_by(*action_first_order("purchase_orders", PurchaseOrder.status, PurchaseOrder.created_at, PurchaseOrder.id))



def purchase_order_list_aggregates_statement(po_ids):
    """Page-scoped PO summary aggregation for main order lists.

    Returns Product count plus the quantity bases used by the existing list pages in
    ONE PostgreSQL statement for the current paginated PO ids.  No duplicate summary
    fields are stored and no per-PO query is issued.
    """
    ids = tuple({int(po_id) for po_id in po_ids if po_id is not None})
    if not ids:
        return None

    line_agg = (
        select(
            PurchaseOrderLine.purchase_order_id.label("purchase_order_id"),
            func.count(PurchaseOrderLine.id).label("product_count"),
            func.coalesce(func.sum(PurchaseOrderLine.ordered_qty), 0).label("ordered_qty"),
        )
        .where(PurchaseOrderLine.purchase_order_id.in_(ids))
        .group_by(PurchaseOrderLine.purchase_order_id)
        .subquery()
    )

    from .confirmation_queries import accepted_confirmed_summary_statement
    accepted = accepted_confirmed_summary_statement(ids).subquery('po_list_accepted_answers')
    confirmed_agg = select(accepted.c.po_id.label('purchase_order_id'),
        accepted.c.confirmed_qty, accepted.c.responded_lines,
        accepted.c.display_confirmed_qty).subquery('po_list_confirmed_quantities')

    cancelled_by_line = (
        select(
            PurchaseOrderCancellationAction.purchase_order_line_id.label("purchase_order_line_id"),
            func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0).label("cancelled_qty"),
        )
        .where(
            PurchaseOrderCancellationAction.purchase_order_id.in_(ids),
            PurchaseOrderCancellationAction.purchase_order_line_id.is_not(None),
            PurchaseOrderCancellationAction.action_type.in_(APPROVED_CANCELLATION_ACTIONS),
        )
        .group_by(PurchaseOrderCancellationAction.purchase_order_line_id)
        .subquery()
    )

    # Match canonical po_line_progress: confirmations already refer to the
    # current supplier order. Cap at uncancelled ordered quantity; do not
    # subtract cancellation from the confirmation a second time.
    confirmed_after_cancel = func.least(
        func.coalesce(SupplierResponseLine.approved_qty, 0),
        func.greatest(0, PurchaseOrderLine.ordered_qty - func.coalesce(cancelled_by_line.c.cancelled_qty, 0)),
    )
    operational_agg = (
        select(
            PurchaseOrderLine.purchase_order_id.label("purchase_order_id"),
            func.coalesce(
                func.sum(case((confirmed_after_cancel > 0, confirmed_after_cancel), else_=0)),
                0,
            ).label("operational_qty"),
        )
        .join(SupplierResponseLine, SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id)
        .outerjoin(cancelled_by_line, cancelled_by_line.c.purchase_order_line_id == PurchaseOrderLine.id)
        .where(PurchaseOrderLine.purchase_order_id.in_(ids))
        .group_by(PurchaseOrderLine.purchase_order_id)
        .subquery()
    )

    # Effective open PO supply is Ordered minus approved cancellations, not the
    # separate Supplier-confirmed dispatch ceiling. Keep both metrics independent.
    cancelled_by_po = (
        select(
            PurchaseOrderLine.purchase_order_id.label("purchase_order_id"),
            func.sum(cancelled_by_line.c.cancelled_qty).label("cancelled_qty"),
        )
        .join(cancelled_by_line, cancelled_by_line.c.purchase_order_line_id == PurchaseOrderLine.id)
        .where(PurchaseOrderLine.purchase_order_id.in_(ids))
        .group_by(PurchaseOrderLine.purchase_order_id)
        .subquery()
    )
    return (
        select(
            line_agg.c.purchase_order_id,
            line_agg.c.product_count,
            line_agg.c.ordered_qty,
            (line_agg.c.ordered_qty - func.coalesce(cancelled_by_po.c.cancelled_qty, 0)).label("effective_order_qty"),
            func.coalesce(confirmed_agg.c.confirmed_qty, 0).label("confirmed_qty"),
            func.coalesce(confirmed_agg.c.responded_lines, 0).label("responded_lines"),
            confirmed_agg.c.display_confirmed_qty,
            func.coalesce(operational_agg.c.operational_qty, 0).label("operational_qty"),
        )
        .outerjoin(confirmed_agg, confirmed_agg.c.purchase_order_id == line_agg.c.purchase_order_id)
        .outerjoin(cancelled_by_po, cancelled_by_po.c.purchase_order_id == line_agg.c.purchase_order_id)
        .outerjoin(operational_agg, operational_agg.c.purchase_order_id == line_agg.c.purchase_order_id)
    )


def purchase_order_product_counts_statement(po_ids):
    """Backward-compatible count-only projection over the centralized list aggregate."""
    statement = purchase_order_list_aggregates_statement(po_ids)
    if statement is None:
        return None
    aggregate_rows = statement.subquery()
    return select(aggregate_rows.c.purchase_order_id, aggregate_rows.c.product_count)


def purchase_order_shortfalls_statement(search: str = "", *, status: str = "OPEN"):
    stmt = select(PurchaseOrderShortfall).options(
        joinedload(PurchaseOrderShortfall.purchase_order),
        joinedload(PurchaseOrderShortfall.item),
        joinedload(PurchaseOrderShortfall.reordered_po),
    )
    # 0106 created placeholder shortfalls for unanswered lines. Preserve their
    # historical rows, but never expose them as actionable supplier Shortfalls.
    stmt=stmt.where(or_(PurchaseOrderShortfall.supplier_response_line_id.is_(None),
        exists(select(1).where(SupplierResponseLine.id==PurchaseOrderShortfall.supplier_response_line_id,
                              SupplierResponseLine.response_recorded.is_(True)))))
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            PurchaseOrderShortfall.shortfall_ref.ilike(pattern),
            PurchaseOrderShortfall.supplier_name_snapshot.ilike(pattern),
            PurchaseOrderShortfall.item.has(or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern))),
            PurchaseOrderShortfall.purchase_order.has(PurchaseOrder.po_ref.ilike(pattern)),
        ))
    if status:
        stmt = stmt.where(PurchaseOrderShortfall.status == status)
    return action_destination((stmt.order_by(*action_first_order("purchase_order_shortfalls", PurchaseOrderShortfall.status, PurchaseOrderShortfall.created_at, PurchaseOrderShortfall.id))), 'shortfall', PurchaseOrderShortfall.id)



def open_purchase_orders_statement(search: str = "", *, status="", supplier="", sort="", include_details=True):
    """POs with at least one explicit supplier answer, including zero."""
    from flask import has_request_context, request
    if has_request_context() and request.args.get('action_required'):
        return purchase_orders_statement(search, status=status, supplier=supplier, include_details=include_details)
    positive = exists(
        select(1)
        .select_from(SupplierResponseLine)
        .join(SupplierResponse, SupplierResponse.id == SupplierResponseLine.supplier_response_id)
        .where(
            SupplierResponse.purchase_order_id == PurchaseOrder.id,
            SupplierResponseLine.response_recorded.is_(True),
        )
    )
    # Open Orders is an operational queue, not PO history. Reuse the same
    # canonical effective-quantity + active-dispatch eligibility used by the
    # Multi-PO dispatch picker while dispatched goods remain visible until receipt.
    # Completed quantities remain available in Purchase Orders history.
    from .confirmation_queries import waiting_confirmation_exists, shortfall_confirmation_exists
    from .open_progress import filter_progress, STATUS_LABELS, outstanding_dispatch_orders
    from ..flow.master_models import FactoryItem
    raw = exists(select(1).select_from(PurchaseOrderLine).join(FactoryItem,FactoryItem.item_id==PurchaseOrderLine.item_id)
                 .where(PurchaseOrderLine.purchase_order_id==PurchaseOrder.id,FactoryItem.kind=='RAW'))
    stmt = select(PurchaseOrder).where(positive, ~PurchaseOrder.status.in_(("CANCELLED", "CLOSED")),
        ~(raw & (PurchaseOrder.status=='RECEIVED_IN_WAREHOUSE')))
    if status not in STATUS_LABELS:
        stmt = stmt.where(or_(raw, _dispatchable_open_line_exists(), _local_receivable_open_line_exists(),
            PurchaseOrder.id.in_(outstanding_dispatch_orders()),
            waiting_confirmation_exists(), shortfall_confirmation_exists()))
    stmt = filter_progress(stmt, status)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        line_match = exists(
            select(1).select_from(PurchaseOrderLine).join(Item, Item.id == PurchaseOrderLine.item_id).where(
                PurchaseOrderLine.purchase_order_id == PurchaseOrder.id,
                or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern)),
            )
        )
        stmt = stmt.where(or_(
            PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrder.supplier.has(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern))),
            line_match,
        ))
    if supplier:
        pattern = f"%{str(supplier).strip()}%"
        stmt = stmt.where(PurchaseOrder.supplier.has(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern))))
    order = (PurchaseOrder.created_at.asc(), PurchaseOrder.id.asc()) if sort == 'oldest' else (PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
    return action_destination(((_with_po_relations(stmt) if include_details else _with_po_card_relations(stmt)).order_by(*order)), 'purchase_order', PurchaseOrder.id)



def pending_purchase_orders_statement(search: str = "", *, include_details=True):
    """Pre-confirmation Procurement queue; positive Supplier Review belongs in Open Orders."""
    from flask import has_request_context, request
    if has_request_context() and request.args.get('action_required'):
        return purchase_orders_statement(search, include_details=include_details)
    positive = exists(
        select(1).select_from(SupplierResponseLine)
        .join(SupplierResponse, SupplierResponse.id == SupplierResponseLine.supplier_response_id)
        .where(SupplierResponse.purchase_order_id == PurchaseOrder.id, SupplierResponseLine.response_recorded.is_(True))
    )
    stmt = select(PurchaseOrder).where(
        ~positive,
        PurchaseOrder.status.in_(("DRAFT", "EMAIL_FAILED", "OPEN", "WAITING_SUPPLIER_REVIEW", "CANCELLATION_REQUESTED")),
    )
    q = (search or "").strip()
    if q:
        pattern=f"%{q}%"
        line_match = exists(select(1).select_from(PurchaseOrderLine).join(Item, Item.id==PurchaseOrderLine.item_id).where(
            PurchaseOrderLine.purchase_order_id==PurchaseOrder.id,
            or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern))))
        stmt=stmt.where(or_(
            PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrder.supplier.has(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern))),
            line_match,
        ))
    return action_destination(((_with_po_relations(stmt) if include_details else _with_po_card_relations(stmt)).order_by(*action_first_order("purchase_orders", PurchaseOrder.status, PurchaseOrder.created_at, PurchaseOrder.id))), 'purchase_order', PurchaseOrder.id)


def _local_receivable_open_line_exists():
    """Confirmed local supply stays in Open Orders until actual receiving."""
    from .confirmation_queries import confirmation_lines_statement
    from .receiving_balance import receipt_totals_by_po_line
    active=confirmation_lines_statement().subquery("local_open_confirmation")
    receipts=receipt_totals_by_po_line()
    return exists(select(1).select_from(PurchaseOrderLine)
        .join(active,active.c.line_id==PurchaseOrderLine.id)
        .outerjoin(receipts,receipts.c.line_id==PurchaseOrderLine.id)
        .where(PurchaseOrderLine.purchase_order_id==PurchaseOrder.id,
            PurchaseOrderLine.procurement_route=="LOCAL_FACTORY",
            PurchaseOrderLine.added_version<=PurchaseOrder.issued_version,
            active.c.responded.is_(True),active.c.confirmed>0,
            func.least(active.c.ordered,active.c.confirmed)>func.coalesce(receipts.c.received,0)))


def _dispatchable_open_line_exists():
    """At least one positively confirmed PO line still has dispatchable quantity.

    This remains fully relational and is evaluated in PostgreSQL so the Multi PO
    Supplier/PO pickers never load completed historical orders into Python.
    """
    cancelled_qty = (
        select(func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0))
        .where(
            PurchaseOrderCancellationAction.purchase_order_line_id == PurchaseOrderLine.id,
            PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
        )
        .correlate(PurchaseOrderLine)
        .scalar_subquery()
    )
    dispatched_qty = (
        select(func.coalesce(func.sum(PurchaseOrderDispatchLine.dispatched_qty), 0))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(
            PurchaseOrderDispatchLine.purchase_order_line_id == PurchaseOrderLine.id,
            PurchaseOrderDispatch.is_active.is_(True),
        )
        .correlate(PurchaseOrderLine)
        .scalar_subquery()
    )
    current_uncancelled_qty = func.greatest(0, PurchaseOrderLine.ordered_qty - cancelled_qty)
    effective_shippable_qty = func.least(SupplierResponseLine.approved_qty, current_uncancelled_qty)
    return exists(
        select(1)
        .select_from(PurchaseOrderLine)
        .join(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrderLine.purchase_order_id)
        .join(
            SupplierResponseLine,
            (SupplierResponseLine.supplier_response_id == SupplierResponse.id)
            & (SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id),
        )
        .where(
            PurchaseOrderLine.purchase_order_id == PurchaseOrder.id,
            SupplierResponseLine.approved_qty > 0,
            PurchaseOrderLine.procurement_route == "INTERNATIONAL",
            (effective_shippable_qty - dispatched_qty) > 0,
        )
    )


def open_order_suppliers_statement(search: str = ""):
    """Eligible Suppliers keyed exclusively by canonical Supplier BIGINT id."""
    dispatchable = _dispatchable_open_line_exists()
    stmt = (
        select(
            Supplier.id.label("supplier_id"),
            Supplier.name.label("supplier_name"),
            Supplier.email.label("supplier_email"),
            func.count(func.distinct(PurchaseOrder.id)).label("po_count"),
        )
        .join(PurchaseOrder, PurchaseOrder.supplier_id == Supplier.id)
        .where(Supplier.is_active.is_(True), dispatchable)
        .group_by(Supplier.id, Supplier.name, Supplier.email)
    )
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern)))
    return stmt.order_by(Supplier.name.asc(), Supplier.id.asc())


def supplier_open_purchase_orders_statement(supplier_id: int):
    dispatchable = _dispatchable_open_line_exists()
    return _with_po_relations(
        select(PurchaseOrder).where(
            PurchaseOrder.supplier_id == int(supplier_id),
            dispatchable,
        )
    ).order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())


def purchase_orders_export_statement(search: str = "", *, status: str = "", email_status: str = "", cancellation: str = "", supplier: str = ""):
    dispatched = (
        select(PurchaseOrderDispatchLine.purchase_order_line_id, func.sum(PurchaseOrderDispatchLine.dispatched_qty).label("dispatched_qty"))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(PurchaseOrderDispatch.is_active.is_(True))
        .group_by(PurchaseOrderDispatchLine.purchase_order_line_id)
        .subquery()
    )
    cancelled = (
        select(
            PurchaseOrderCancellationAction.purchase_order_line_id,
            func.sum(PurchaseOrderCancellationAction.approved_cancel_qty).label("cancelled_qty"),
        )
        .where(
            PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
            PurchaseOrderCancellationAction.purchase_order_line_id.is_not(None),
        )
        .group_by(PurchaseOrderCancellationAction.purchase_order_line_id)
        .subquery()
    )
    latest_action = (
        select(
            PurchaseOrderCancellationAction.purchase_order_id,
            func.max(PurchaseOrderCancellationAction.id).label("latest_action_id"),
        )
        .group_by(PurchaseOrderCancellationAction.purchase_order_id)
        .subquery()
    )
    latest_action_row = PurchaseOrderCancellationAction.__table__.alias("latest_cancel_action")
    action_request_row = PurchaseOrderCancellationRequest.__table__.alias("cancel_action_request")
    cancel_actor = User.__table__.alias("cancel_actor")
    latest_pending = (
        select(
            PurchaseOrderCancellationRequest.purchase_order_id,
            func.max(PurchaseOrderCancellationRequest.id).label("latest_pending_id"),
        )
        .where(PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING)
        .group_by(PurchaseOrderCancellationRequest.purchase_order_id)
        .subquery()
    )
    pending_row = PurchaseOrderCancellationRequest.__table__.alias("latest_pending_cancel")

    action_state = case(
        (latest_action_row.c.action_type.in_((CANCEL_ACTION_APPROVE_PARTIAL, CANCEL_ACTION_DIRECT_PARTIAL)), literal(CANCEL_STATE_PARTIAL)),
        (latest_action_row.c.action_type.in_((CANCEL_ACTION_APPROVE_FULL, CANCEL_ACTION_DIRECT_FULL)), literal(CANCEL_STATE_CANCELLED)),
        (latest_action_row.c.action_type == CANCEL_ACTION_CANNOT, literal(CANCEL_STATE_CANNOT)),
        else_=literal(CANCEL_STATE_NONE),
    )
    cancellation_state = case(
        (pending_row.c.id.is_not(None), literal(CANCEL_STATE_REQUESTED)),
        else_=action_state,
    )
    legacy_downstream = or_(
        exists(select(1).select_from(PurchaseOrderDispatch).where(PurchaseOrderDispatch.purchase_order_id == PurchaseOrder.id)),
        exists(select(1).select_from(PurchaseOrderCancellationRequest).where(PurchaseOrderCancellationRequest.purchase_order_id == PurchaseOrder.id)),
        exists(select(1).select_from(PurchaseOrderCancellationAction).where(PurchaseOrderCancellationAction.purchase_order_id == PurchaseOrder.id)),
    )
    confirmed_base = case(
        (SupplierResponseLine.id.is_not(None), SupplierResponseLine.approved_qty),
        (legacy_downstream, PurchaseOrderLine.ordered_qty),
        else_=literal(0),
    )
    current_ordered = func.greatest(0, PurchaseOrderLine.ordered_qty - func.coalesce(cancelled.c.cancelled_qty, 0))
    actual_confirmed = func.coalesce(SupplierResponseLine.approved_qty, 0)
    from SIERRA_LIFE.app.modules.factory.current_status import current_status_statement
    lifecycle = current_status_statement().subquery("export_current_po_status")
    effective_status = lifecycle.c.status
    current_status_label = lifecycle.c.status_label
    response_recorded = func.coalesce(SupplierResponseLine.response_recorded,False)
    waiting_confirmation = case((response_recorded,0),else_=current_ordered)
    supplier_shortfall = case((response_recorded,func.greatest(0,current_ordered-actual_confirmed)),else_=0)
    effective = func.least(func.greatest(0, confirmed_base), current_ordered)
    from SIERRA_LIFE.app.modules.shipments.models import WarehouseReceipt
    local_received = (select(WarehouseReceipt.purchase_order_line_id.label("line_id"),
        func.sum(WarehouseReceipt.received_qty).label("qty"))
        .where(WarehouseReceipt.shipment_id.is_(None),WarehouseReceipt.purchase_order_line_id.is_not(None))
        .group_by(WarehouseReceipt.purchase_order_line_id).subquery("po_export_local_received"))
    remaining = func.greatest(0, effective - func.coalesce(dispatched.c.dispatched_qty, 0) - func.coalesce(local_received.c.qty,0))
    stmt = (
        select(
            PurchaseOrder.po_ref,
            PurchaseOrder.supplier_name_snapshot.label("supplier_name"),
            User.username.label("requester_username"),
            Item.item_code,
            Item.nupco_code,
            Item.item_name,
            PurchaseOrderLine.ordered_qty.label("original_ordered_qty"),
            func.coalesce(cancelled.c.cancelled_qty, 0).label("cancelled_qty"),
            effective.label("effective_qty"),
            func.coalesce(dispatched.c.dispatched_qty, 0).label("dispatched_qty"),
            remaining.label("remaining_qty"),
            effective_status.label("status"),
            current_status_label.label("current_status_label"),
            PurchaseOrder.email_status,
            cancellation_state.label("cancellation_state"),
            pending_row.c.request_ref.label("pending_cancel_request_ref"),
            pending_row.c.remarks.label("pending_cancel_request_reason"),
            latest_action_row.c.action_ref.label("latest_cancel_action_ref"),
            latest_action_row.c.action_type.label("latest_cancel_action_type"),
            latest_action_row.c.approved_cancel_qty.label("latest_cancel_action_qty"),
            latest_action_row.c.remarks.label("latest_cancel_action_remarks"),
            cancel_actor.c.username.label("latest_cancel_actor"),
            action_request_row.c.request_ref.label("action_request_ref"),
            action_request_row.c.remarks.label("action_request_reason"),
            PurchaseOrder.created_at,
            PurchaseOrder.id.label("purchase_order_id"),
            PurchaseOrderLine.id.label("purchase_order_line_id"),
            current_ordered.label("current_ordered_qty"),
            actual_confirmed.label("supplier_confirmed_qty"),
            waiting_confirmation.label("waiting_confirmation_qty"),
            supplier_shortfall.label("supplier_shortfall_qty"),
            response_recorded.label("supplier_response_recorded"),
            PurchaseOrderLine.line_number,PurchaseOrderLine.procurement_route,SupplierResponseLine.eta,
            func.coalesce(local_received.c.qty,0).label("local_received_qty"),
            PurchaseOrder.document_version,PurchaseOrder.issued_version,
        )
        .select_from(PurchaseOrder)
        .join(lifecycle, lifecycle.c.po_id == PurchaseOrder.id)
        .join(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)
        .join(Item, Item.id == PurchaseOrderLine.item_id)
        .outerjoin(User, User.id == PurchaseOrder.requester_id)
        .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
        .outerjoin(
            SupplierResponseLine,
            (SupplierResponseLine.supplier_response_id == SupplierResponse.id)
            & (SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id),
        )
        .outerjoin(dispatched, dispatched.c.purchase_order_line_id == PurchaseOrderLine.id)
        .outerjoin(local_received,local_received.c.line_id == PurchaseOrderLine.id)
        .outerjoin(cancelled, cancelled.c.purchase_order_line_id == PurchaseOrderLine.id)
        .outerjoin(latest_action, latest_action.c.purchase_order_id == PurchaseOrder.id)
        .outerjoin(latest_action_row, latest_action_row.c.id == latest_action.c.latest_action_id)
        .outerjoin(action_request_row, action_request_row.c.id == latest_action_row.c.cancellation_request_id)
        .outerjoin(cancel_actor, cancel_actor.c.id == latest_action_row.c.performed_by)
        .outerjoin(latest_pending, latest_pending.c.purchase_order_id == PurchaseOrder.id)
        .outerjoin(pending_row, pending_row.c.id == latest_pending.c.latest_pending_id)
    )
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            PurchaseOrder.po_ref.ilike(pattern),
            PurchaseOrder.supplier_name_snapshot.ilike(pattern),
            User.username.ilike(pattern),
            Item.item_code.ilike(pattern),
            Item.item_name.ilike(pattern),
            Item.nupco_code.ilike(pattern),
            PurchaseOrder.status.ilike(pattern),
            SupplierResponse.response_ref.ilike(pattern),
            SupplierResponse.supplier_reference.ilike(pattern),
            pending_row.c.request_ref.ilike(pattern),
            pending_row.c.remarks.ilike(pattern),
            latest_action_row.c.action_ref.ilike(pattern),
            latest_action_row.c.remarks.ilike(pattern),
        ))
    stmt = filter_workflow_status(stmt,"purchase_orders",effective_status,status)
    if email_status:
        stmt = stmt.where(PurchaseOrder.email_status == email_status)
    supplier_q = (supplier or "").strip()
    if supplier_q:
        supplier_pattern = f"%{supplier_q}%"
        stmt = stmt.where(or_(
            PurchaseOrder.supplier_name_snapshot.ilike(supplier_pattern),
            PurchaseOrder.supplier_email_snapshot.ilike(supplier_pattern),
        ))
    if cancellation:
        stmt = stmt.where(cancellation_state == cancellation)
    return stmt.order_by(*action_first_order("purchase_orders", PurchaseOrder.status, PurchaseOrder.created_at, PurchaseOrder.id))
