from __future__ import annotations
from collections.abc import Iterable
from sqlalchemy import func, select, union_all, literal
from sqlalchemy.sql.selectable import SelectBase
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.historical_openings.models import HistoricalOpening, OpeningInvoiceMatch


def actual_invoiced_qty_subquery(name='actual_invoice_qty', *, line_ids=None):
    """Real ACTIVE Invoice Lines only. Counts/money must never use openings."""
    stmt = (select(InvoiceLine.operations_order_line_id.label('operations_order_line_id'),
                   func.sum(InvoiceLine.effective_qty).label('invoiced_qty'))
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .where(Invoice.status == INVOICE_STATUS_ACTIVE, InvoiceLine.operations_order_line_id.is_not(None)))
    if line_ids is not None:
        stmt = stmt.where(InvoiceLine.operations_order_line_id.in_(line_ids))
    return stmt.group_by(InvoiceLine.operations_order_line_id).subquery(name)


def effective_invoiced_qty_subquery(name: str = 'effective_invoice_qty', *, line_ids=None):
    """Canonical quantity = opening + ACTIVE actual - ACTIVE explicit matches.

    UNION ALL aggregates independent legs; no multiplicative invoice/match joins.
    Cancellation restores unmatched historical Quantity rather than silently erasing
    the original opening. There is no invented Invoice, date, count or value.
    Optional line_ids bounds write-validation/import aggregates to their chunk.
    """
    actual = (select(InvoiceLine.operations_order_line_id.label('line_id'),
                     InvoiceLine.effective_qty.label('qty'), literal(0).label('historical_qty'))
              .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
              .where(Invoice.status == INVOICE_STATUS_ACTIVE, InvoiceLine.operations_order_line_id.is_not(None)))
    opening = select(HistoricalOpening.operations_line_id.label('line_id'),
                     HistoricalOpening.historical_invoiced_qty.label('qty'), HistoricalOpening.historical_invoiced_qty.label('historical_qty'))
    matched = (select(HistoricalOpening.operations_line_id.label('line_id'),
                      (-func.least(OpeningInvoiceMatch.matched_qty, InvoiceLine.effective_qty)).label('qty'), literal(0).label('historical_qty'))
               .select_from(OpeningInvoiceMatch)
               .join(HistoricalOpening, HistoricalOpening.id == OpeningInvoiceMatch.opening_id)
               .join(InvoiceLine, InvoiceLine.id == OpeningInvoiceMatch.invoice_line_id)
               .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
               .where(Invoice.status == INVOICE_STATUS_ACTIVE,
                      InvoiceLine.operations_order_line_id == HistoricalOpening.operations_line_id))
    if line_ids is not None:
        ids = line_ids if isinstance(line_ids, SelectBase) else list(line_ids)
        actual = actual.where(InvoiceLine.operations_order_line_id.in_(ids))
        opening = opening.where(HistoricalOpening.operations_line_id.in_(ids))
        matched = matched.where(HistoricalOpening.operations_line_id.in_(ids))
    legs = union_all(actual, opening, matched).subquery(name + '_legs')
    return (select(legs.c.line_id.label('operations_order_line_id'),
                   func.sum(legs.c.qty).label('invoiced_qty'), func.sum(legs.c.historical_qty).label('historical_invoiced_qty'))
            .group_by(legs.c.line_id).subquery(name))


def effective_invoiced_qty_by_operations_line_ids(line_ids: Iterable[int]) -> dict[int, int]:
    ids = sorted({int(v) for v in line_ids if v is not None and int(v) > 0})
    result = {}
    for start in range(0, len(ids), 500):
        totals = effective_invoiced_qty_subquery('effective_line_batch', line_ids=ids[start:start+500])
        result.update({int(line_id): int(qty or 0) for line_id, qty in db.session.execute(
            select(totals.c.operations_order_line_id, totals.c.invoiced_qty))})
    return result


def operational_remaining_qty(quantity, invoiced_qty: int, booked_qty: int = 0, on_hold_qty: int = 0, doe_qty: int = 0) -> int:
    """Shared Operations formula; DOE remains separate from effective invoicing."""
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_value
    return remaining_qty_value(quantity, invoiced_qty, booked_qty, on_hold_qty, doe_qty)
