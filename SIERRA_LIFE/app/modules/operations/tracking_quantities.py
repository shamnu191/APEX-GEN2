from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import func, select, union_all

from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.delivery_requests.models import (
    OFFER_ACTIVE_ALLOCATION_STATUSES, active_offer_header_predicate,
    OFFER_LINE_STOCK_PROPOSED,
    DeliveryRequestLine,
    DeliveryRequestOffer,
    DeliveryRequestOfferLine,
)
from SIERRA_LIFE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_LIFE.app.modules.operations.models import OperationsBooking, OperationsOrderLine

ACTIVE_BOOKING_STATUS = "AWAITING_DELIVERY"


@dataclass(frozen=True)
class TrackingQuantitySnapshot:
    quantity: int
    invoiced_qty: int
    booked_qty: int
    on_hold_qty: int
    remaining_qty: int


def active_booked_qty_subquery(name: str = "active_booked_qty", *, line_ids=None):
    """One row per Operations line with effective ACTIVE Booking Quantity."""
    stmt = (
        select(
            OperationsBooking.operations_entry_id.label("operations_order_line_id"),
            func.coalesce(func.sum(OperationsBooking.booked_qty), 0).label("booked_qty"),
        )
        .where(OperationsBooking.status == ACTIVE_BOOKING_STATUS)
        .group_by(OperationsBooking.operations_entry_id)
    )
    if line_ids is not None:
        stmt = stmt.where(OperationsBooking.operations_entry_id.in_(line_ids))
    # Manufacturing commitments are stored on the existing Sales line, with
    # their exact schedule ledger in flow_production_order. The factory service
    # synchronizes these columns under the same transaction as every transition.
    from ..flow.models import Work
    factory=select(Work.sales_line_id.label('operations_order_line_id'),
        func.coalesce(OperationsOrderLine.booked,0).label('booked_qty')).join(OperationsOrderLine,
            OperationsOrderLine.id==Work.sales_line_id)
    if line_ids is not None:factory=factory.where(Work.sales_line_id.in_(line_ids))
    source=union_all(stmt,factory).subquery(name+'_sources')
    return select(source.c.operations_order_line_id,func.sum(source.c.booked_qty).label('booked_qty')).group_by(source.c.operations_order_line_id).subquery(name)


def active_on_hold_qty_subquery(name: str = "active_on_hold_qty", *, line_ids=None):
    """One row per Operations line with genuine current Delivery-Request hold Quantity.

    A hold exists only while the Warehouse Offer is in the canonical active hold
    status and the Offer Line is a positive stock proposal. Accepted/auto-approved,
    rejected, cancelled, expired and unable offers therefore contribute zero.
    """
    stmt = (
        select(
            DeliveryRequestLine.operations_entry_id.label("operations_order_line_id"),
            func.coalesce(func.sum(DeliveryRequestOfferLine.original_qty_consumed), 0).label("on_hold_qty"),
        )
        .select_from(DeliveryRequestOfferLine)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .join(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .where(
            DeliveryRequestLine.operations_entry_id.is_not(None),
            active_offer_header_predicate(),
            DeliveryRequestOfferLine.disposition == OFFER_LINE_STOCK_PROPOSED,
        )
        .group_by(DeliveryRequestLine.operations_entry_id)
    )
    if line_ids is not None:
        stmt = stmt.where(DeliveryRequestLine.operations_entry_id.in_(line_ids))
    return stmt.subquery(name)


def remaining_qty_value(quantity, invoiced_qty=0, booked_qty=0, on_hold_qty=0) -> int:
    """Final Operations Remaining rule; deliberately does not clamp negatives."""
    return (
        int(quantity or 0)
        - int(invoiced_qty or 0)
        - int(booked_qty or 0)
        - int(on_hold_qty or 0)
    )


def tracking_quantity_snapshots_by_line_ids(line_ids: Iterable[int]) -> dict[int, TrackingQuantitySnapshot]:
    """Batch-load all four canonical quantities using exact BIGINT lineage.

    Locked write workflows use this for final revalidation. List/detail/export
    display uses the same immutable snapshot for the authorized visible IDs (or
    bounded export chunk), independent of expirable ORM query_expression state.
    SQL filters and sorting retain the matching joined aggregate expressions.
    """
    ids = sorted({int(value) for value in line_ids if value is not None and int(value) > 0})
    if not ids:
        return {}

    invoices = effective_invoiced_qty_subquery("tracking_snapshot_invoices", line_ids=ids)
    bookings = active_booked_qty_subquery("tracking_snapshot_bookings", line_ids=ids)
    holds = active_on_hold_qty_subquery("tracking_snapshot_holds", line_ids=ids)
    rows = db.session.execute(
        select(
            OperationsOrderLine.id,
            func.coalesce(OperationsOrderLine.quantity, 0).label("quantity"),
            func.coalesce(invoices.c.invoiced_qty, 0).label("invoiced_qty"),
            func.coalesce(bookings.c.booked_qty, 0).label("booked_qty"),
            func.coalesce(holds.c.on_hold_qty, 0).label("on_hold_qty"),
        )
        .select_from(OperationsOrderLine)
        .outerjoin(invoices, invoices.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(bookings, bookings.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(holds, holds.c.operations_order_line_id == OperationsOrderLine.id)
        .where(OperationsOrderLine.id.in_(ids))
    ).all()
    result: dict[int, TrackingQuantitySnapshot] = {}
    for row in rows:
        qty = int(row.quantity or 0)
        invoiced = int(row.invoiced_qty or 0)
        booked = int(row.booked_qty or 0)
        hold = int(row.on_hold_qty or 0)
        result[int(row.id)] = TrackingQuantitySnapshot(
            quantity=qty,
            invoiced_qty=invoiced,
            booked_qty=booked,
            on_hold_qty=hold,
            remaining_qty=remaining_qty_value(qty, invoiced, booked, hold),
        )
    return result
