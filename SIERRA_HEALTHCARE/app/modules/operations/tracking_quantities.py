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

    @property
    def bookable_qty(self):
        """Unissued requirement; physical evidence is a fulfilment guard, not a second Sales PO deduction."""
        return self.remaining_qty - self.delivered_uninvoiced_qty


def _value_request():
    from ..delivery_requests.models import DeliveryRequest as Request
    return select(Request.id).where(Request.celiac_note_id.is_not(None),
        Request.celiac_calculation_snapshot['mode'].astext=='VALUE')


def _value_lines():
    return select(DeliveryRequestLine.id).where(DeliveryRequestLine.delivery_request_id.in_(_value_request()))


def _value_issued():
    b=OperationsBooking
    return select(func.coalesce(func.sum(case((b.status=='DELIVERED',b.booked_qty),
        else_=b.delivered_coverage_qty)),0)).where(b.operations_entry_id==OperationsOrderLine.id,
        b.source_delivery_request_line_id.in_(_value_lines()),b.status!='RETURNED').correlate(OperationsOrderLine).scalar_subquery()


def active_booked_qty_subquery(name: str = "active_booked_qty", *, line_ids=None):
    """One row per Operations line with effective ACTIVE Booking Quantity."""
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import booking_invoiced_subquery
    invoiced = booking_invoiced_subquery(name + '_invoice_overlap', operations_line_ids=line_ids, pending=True)
    stmt = (
        select(
            OperationsBooking.operations_entry_id.label("operations_order_line_id"),
            func.coalesce(func.sum(func.greatest(0, OperationsBooking.booked_qty
                - OperationsBooking.delivered_coverage_qty - func.coalesce(invoiced.c.invoiced_qty, 0))), 0).label("booked_qty"),
        )
        .outerjoin(invoiced, invoiced.c.booking_id == OperationsBooking.id)
        .where(OperationsBooking.status == ACTIVE_BOOKING_STATUS,
               OperationsBooking.source_delivery_request_line_id.is_(None) |
               OperationsBooking.source_delivery_request_line_id.not_in(_value_lines()))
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
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import booking_invoice_allocation_subquery
    selected_offer_lines = (select(DeliveryRequestOfferLine.id)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .join(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .where(DeliveryRequestLine.operations_entry_id.is_not(None), active_offer_header_predicate()))
    if line_ids is not None:
        selected_offer_lines = selected_offer_lines.where(DeliveryRequestLine.operations_entry_id.in_(line_ids))
    invoice_rows = booking_invoice_allocation_subquery(name + '_invoice_rows', offer_line_ids=selected_offer_lines)
    overlap = (select(invoice_rows.c.delivery_request_offer_line_id.label('offer_line_id'),
        func.sum(invoice_rows.c.effective_qty).label('quantity'))
        .where(invoice_rows.c.delivery_request_offer_line_id.is_not(None))
        .group_by(invoice_rows.c.delivery_request_offer_line_id)).subquery(name + '_invoice_overlap')
    stmt = (
        select(
            DeliveryRequestLine.operations_entry_id.label("operations_order_line_id"),
            func.coalesce(func.sum(func.greatest(0, DeliveryRequestOfferLine.original_qty_consumed
                - func.coalesce(overlap.c.quantity, 0))), 0).label("on_hold_qty"),
        )
        .select_from(DeliveryRequestOfferLine)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .join(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .outerjoin(overlap, overlap.c.offer_line_id == DeliveryRequestOfferLine.id)
        .where(
            DeliveryRequestLine.operations_entry_id.is_not(None),
            active_offer_header_predicate(),
            DeliveryRequestLine.delivery_request_id.not_in(_value_request()),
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
    """Sales PO balance: effective invoices, active commitments, DOE and authorized adjustment.

    Legacy delivery arguments remain accepted for callers projecting history;
    physical delivery is protected separately by bookable_qty, never deducted twice.
    """
    return (int(quantity or 0) - int(invoiced_qty or 0) - int(booked_qty or 0)
            - int(on_hold_qty or 0) - int(doe_qty or 0) + int(historical_remaining_adjustment or 0))


def remaining_qty_expression(*, invoiced=0, booked=0, held=0, doe=0, historical=False, historical_invoiced=None):
    """SQL equivalent of the authoritative Sales PO balance."""
    line = OperationsOrderLine
    balance = (func.coalesce(line.quantity, 0) - func.coalesce(invoiced, 0)
        - func.coalesce(booked, 0) - func.coalesce(held, 0) - func.coalesce(doe, 0)
        + func.coalesce(line.historical_remaining_adjustment, 0))
    return balance if historical else case((line.is_cancelled.is_(True), 0), else_=balance)


def value_issued_totals(line_ids):
    # Set-based equivalent of _value_issued for the PO selector.
    b = OperationsBooking
    return select(b.operations_entry_id.label('line_id'),
        func.sum(case((b.status=='DELIVERED',b.booked_qty),else_=b.delivered_coverage_qty)).label('qty')
    ).where(b.operations_entry_id.in_(line_ids),b.source_delivery_request_line_id.in_(_value_lines()),
            b.status!='RETURNED').group_by(b.operations_entry_id)


def bookable_qty_expression(*, invoiced=0, historical_invoiced=0, value_issued=None, **kwargs):
    """Protect committed physical issues pending invoicing at every fulfilment entry point."""
    line = OperationsOrderLine
    issues = _value_issued() if value_issued is None else func.coalesce(value_issued,0)
    uninvoiced = func.greatest(0, func.coalesce(line.delivered, 0) - issues
        - func.coalesce(line.opening_delivered_qty, 0)
        - func.coalesce(invoiced, 0) + func.coalesce(historical_invoiced, 0))
    return remaining_qty_expression(invoiced=invoiced, **kwargs) - uninvoiced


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
            OperationsOrderLine.opening_invoiced_overlap_qty, OperationsOrderLine.delivered, _value_issued().label("value_issued"),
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
            delivered_uninvoiced_qty=max(0, int(row.historical_invoiced_qty or 0) + int(row.delivered or 0) - int(row.value_issued) - invoiced - int(row.opening_delivered_qty or 0)),
            historical_invoiced_qty=int(row.historical_invoiced_qty or 0),
        )
    return result
