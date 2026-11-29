from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import case, func, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    OFFER_ACTIVE_ALLOCATION_STATUSES, active_offer_header_predicate,
    OFFER_LINE_STOCK_PROPOSED,
    DeliveryRequestLine,
    DeliveryRequestOffer,
    DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsOrderLine

from .fulfillment_aggregates import effective_doe_qty_subquery

ACTIVE_BOOKING_STATUS = "AWAITING_DELIVERY"


@dataclass(frozen=True)
class TrackingQuantitySnapshot:
    quantity: int
    invoiced_qty: int
    booked_qty: int
    on_hold_qty: int
    remaining_qty: int
    doe_qty: int = 0
    opening_delivered_qty: int = 0
    historical_remaining_qty: int = 0
    historical_remaining_adjustment: int = 0
    opening_invoiced_overlap_qty: int = 0
    delivered_qty: int = 0
    delivered_uninvoiced_qty: int = 0
    historical_invoiced_qty: int = 0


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
    return stmt.subquery(name)


def active_on_hold_qty_subquery(name: str = "active_on_hold_qty", *, line_ids=None, exclude_offer_id=None):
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
            DeliveryRequestOffer.id != int(exclude_offer_id) if exclude_offer_id is not None else True,
            DeliveryRequestOfferLine.disposition == OFFER_LINE_STOCK_PROPOSED,
        )
        .group_by(DeliveryRequestLine.operations_entry_id)
    )
    if line_ids is not None:
        stmt = stmt.where(DeliveryRequestLine.operations_entry_id.in_(line_ids))
    return stmt.subquery(name)


def remaining_qty_value(quantity, invoiced_qty=0, booked_qty=0, on_hold_qty=0, doe_qty=0,
                        opening_delivered_qty=0, historical_remaining_adjustment=0,
                        opening_invoiced_overlap_qty=0, delivered_qty=0, historical_invoiced_qty=0) -> int:
    """One signed balance; historical overlap is explicit, physical issues stay protected."""
    fulfilled = max(int(invoiced_qty or 0) + int(opening_delivered_qty or 0)
                    - int(opening_invoiced_overlap_qty or 0),
                    int(historical_invoiced_qty or 0) + int(delivered_qty or 0) - int(opening_invoiced_overlap_qty or 0))
    return (int(quantity or 0) - fulfilled - int(booked_qty or 0)
            - int(on_hold_qty or 0) - int(doe_qty or 0) + int(historical_remaining_adjustment or 0))


def remaining_qty_expression(*, invoiced=0, booked=0, held=0, doe=0, historical=False, historical_invoiced=None):
    """SQL equivalent of remaining_qty_value, including delivered/uninvoiced commitments."""
    line = OperationsOrderLine
    if historical_invoiced is None:
        from SIERRA_HEALTHCARE.app.modules.historical_openings.models import HistoricalOpening
        historical_invoiced = select(HistoricalOpening.historical_invoiced_qty).where(HistoricalOpening.operations_line_id == line.id).correlate(line).scalar_subquery()
    fulfilled = func.greatest(func.coalesce(invoiced, 0)
        + func.coalesce(line.opening_delivered_qty, 0) - func.coalesce(line.opening_invoiced_overlap_qty, 0),
        func.coalesce(historical_invoiced, 0) + func.coalesce(line.delivered, 0) - func.coalesce(line.opening_invoiced_overlap_qty, 0))
    balance = (func.coalesce(line.quantity, 0) - fulfilled - func.coalesce(booked, 0)
        - func.coalesce(held, 0) - func.coalesce(doe, 0)
        + func.coalesce(line.historical_remaining_adjustment, 0))
    return balance if historical else case((line.is_cancelled.is_(True), 0), else_=balance)


def tracking_quantity_snapshots_by_line_ids(line_ids: Iterable[int], *, exclude_offer_id=None) -> dict[int, TrackingQuantitySnapshot]:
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
    holds = active_on_hold_qty_subquery("tracking_snapshot_holds", line_ids=ids, exclude_offer_id=exclude_offer_id)
    does = effective_doe_qty_subquery("tracking_snapshot_doe", line_ids=ids)
    rows = db.session.execute(
        select(
            OperationsOrderLine.id,
            func.coalesce(OperationsOrderLine.quantity, 0).label("quantity"),
            func.coalesce(OperationsOrderLine.opening_delivered_qty, 0).label("opening_delivered_qty"),
            OperationsOrderLine.historical_remaining_adjustment, OperationsOrderLine.is_cancelled,
            OperationsOrderLine.opening_invoiced_overlap_qty, OperationsOrderLine.delivered,
            func.coalesce(invoices.c.invoiced_qty, 0).label("invoiced_qty"),
            func.coalesce(invoices.c.historical_invoiced_qty, 0).label("historical_invoiced_qty"),
            func.coalesce(bookings.c.booked_qty, 0).label("booked_qty"),
            func.coalesce(holds.c.on_hold_qty, 0).label("on_hold_qty"),
            func.coalesce(does.c.doe_qty, 0).label("doe_qty"),
        )
        .select_from(OperationsOrderLine)
        .outerjoin(invoices, invoices.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(bookings, bookings.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(holds, holds.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(does, does.c.operations_order_line_id == OperationsOrderLine.id)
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
            remaining_qty=0 if row.is_cancelled else remaining_qty_value(qty, invoiced, booked, hold, row.doe_qty, row.opening_delivered_qty, row.historical_remaining_adjustment, row.opening_invoiced_overlap_qty, row.delivered, row.historical_invoiced_qty),
            historical_remaining_qty=remaining_qty_value(qty, invoiced, booked, hold, row.doe_qty, row.opening_delivered_qty, row.historical_remaining_adjustment, row.opening_invoiced_overlap_qty, row.delivered, row.historical_invoiced_qty),
            historical_remaining_adjustment=int(row.historical_remaining_adjustment or 0),
            doe_qty=int(row.doe_qty or 0),
            opening_delivered_qty=int(row.opening_delivered_qty or 0),
            opening_invoiced_overlap_qty=int(row.opening_invoiced_overlap_qty or 0),
            delivered_qty=int(row.delivered or 0),
            delivered_uninvoiced_qty=max(0, int(row.historical_invoiced_qty or 0) + int(row.delivered or 0) - invoiced - int(row.opening_delivered_qty or 0)),
            historical_invoiced_qty=int(row.historical_invoiced_qty or 0),
        )
    return result
