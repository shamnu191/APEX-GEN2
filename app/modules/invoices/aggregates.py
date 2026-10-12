from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, select

from app.extensions import db
from app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine


def effective_invoiced_qty_subquery(name: str = "effective_invoice_qty"):
    """One row per canonical Operations line with ACTIVE committed Invoice Qty.

    Invoice cancellation is represented on the Invoice header, so joining the
    header and filtering ACTIVE makes create/edit/cancel visible immediately to
    all readers without a synchronized Operations-side total column.
    """
    return (
        select(
            InvoiceLine.operations_order_line_id.label("operations_order_line_id"),
            func.coalesce(func.sum(InvoiceLine.invoice_qty), 0).label("invoiced_qty"),
        )
        .select_from(InvoiceLine)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .where(Invoice.status == INVOICE_STATUS_ACTIVE)
        .group_by(InvoiceLine.operations_order_line_id)
        .subquery(name)
    )


def effective_invoiced_qty_by_operations_line_ids(line_ids: Iterable[int]) -> dict[int, int]:
    """Batch-load ACTIVE Invoice Qty using exact BIGINT Operations-line lineage."""
    ids = sorted({int(value) for value in line_ids if value is not None and int(value) > 0})
    if not ids:
        return {}
    rows = db.session.execute(
        select(
            InvoiceLine.operations_order_line_id,
            func.coalesce(func.sum(InvoiceLine.invoice_qty), 0),
        )
        .select_from(InvoiceLine)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .where(
            Invoice.status == INVOICE_STATUS_ACTIVE,
            InvoiceLine.operations_order_line_id.in_(ids),
        )
        .group_by(InvoiceLine.operations_order_line_id)
    ).all()
    return {int(line_id): int(qty or 0) for line_id, qty in rows}


def operational_remaining_qty(quantity, invoiced_qty: int, booked_qty: int = 0, on_hold_qty: int = 0) -> int:
    """Final Operations Remaining rule; deliberately does not clamp negatives."""
    return (
        int(quantity or 0)
        - int(invoiced_qty or 0)
        - int(booked_qty or 0)
        - int(on_hold_qty or 0)
    )
