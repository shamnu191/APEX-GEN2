"""Physical delivery projections independent of invoice financial workflow."""
from sqlalchemy import case, func, select
from .models import InvoiceLine


DELIVERY_LABELS = {
    'PENDING_TRANSFER_OUT': 'Pending Transfer Out',
    'PARTIALLY_COVERED': 'Partially Covered',
    'FULLY_COVERED': 'Fully Covered',
    'HISTORICAL_EXEMPT': 'Historical Exempt',
    'REVIEW': 'Delivery Classification Review',
    'CANCELLED': 'Cancelled',
}


def required_qty_expression():
    # An increase to a historical issued line is a new obligation, while its
    # original upload classification and issued snapshot remain unchanged.
    return case((InvoiceLine.delivery_classification == 'NEW', InvoiceLine.effective_qty),
        (InvoiceLine.delivery_classification == 'HISTORICAL',
            func.greatest(0, InvoiceLine.effective_qty - InvoiceLine.invoice_qty)), else_=0)


def delivery_register_subquery(invoice_ids=None):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_coverage_subquery
    # Bound the physical source calculations before any aggregation. Applying
    # this condition only to the final invoice totals still reconciles every
    # delivery in the workspace when the register requests a single page.
    line_ids = (select(InvoiceLine.id).where(InvoiceLine.invoice_id.in_(invoice_ids))
        if invoice_ids is not None else None)
    coverage = invoice_coverage_subquery('invoice_register_exact_coverage', line_ids=line_ids)
    required = required_qty_expression()
    stmt = select(InvoiceLine.invoice_id,
        func.sum(required).label('delivery_required_qty'),
        func.sum(func.least(required, func.coalesce(coverage.c.covered_qty, 0))).label('delivery_covered_qty'),
        func.sum(func.least(InvoiceLine.effective_qty, func.coalesce(coverage.c.covered_qty, 0))).label('delivery_total_covered_qty'),
        func.sum(case((InvoiceLine.delivery_classification == 'HISTORICAL',
            func.least(InvoiceLine.effective_qty, InvoiceLine.invoice_qty)), else_=0)).label('delivery_exempt_qty'),
        func.count().filter((InvoiceLine.delivery_classification == 'REVIEW') & (InvoiceLine.effective_qty > 0)).label('delivery_review_lines'),
    ).outerjoin(coverage, coverage.c.invoice_line_id == InvoiceLine.id)
    if invoice_ids is not None:
        stmt = stmt.where(InvoiceLine.invoice_id.in_(invoice_ids))
    return stmt.group_by(InvoiceLine.invoice_id).subquery('invoice_register_physical_delivery')


def delivery_status_expression(columns):
    return case(
        (columns.total_qty == 0, 'CANCELLED'),
        (columns.delivery_review_lines > 0, 'REVIEW'),
        (columns.delivery_required_qty == 0, 'HISTORICAL_EXEMPT'),
        (columns.delivery_covered_qty >= columns.delivery_required_qty, 'FULLY_COVERED'),
        (columns.delivery_covered_qty > 0, 'PARTIALLY_COVERED'),
        else_='PENDING_TRANSFER_OUT')
