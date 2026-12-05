"""One invoice-line visibility rule for real PO and Direct Customers records."""
from sqlalchemy import and_, exists, false, or_, select, true

from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import assignment_ids_for_scope
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from .models import InvoiceLine, InvoiceWorkflow


def invoice_line_scope_predicate(user):
    """Use with InvoiceLine and Item; PO scope keeps its actual joined line.

    Direct invoices are explicit document records. Restricted Sales users see
    their own assigned records, and supervisors their existing Sales team.
    A missing PO alone never grants access or reclassifies an old document.
    """
    scope = scope_for_user(user)
    po_scope = operations_line_scope_predicate(user)
    po = and_(InvoiceLine.operations_order_id.is_not(None),
        InvoiceLine.operations_order_line_id == OperationsOrderLine.id,
        InvoiceLine.operations_order_id == OperationsOrderLine.operations_order_id,
        po_scope if po_scope is not None else true())
    direct = and_(InvoiceLine.operations_order_id.is_(None), InvoiceLine.operations_order_line_id.is_(None),
        exists(select(InvoiceWorkflow.id).where(InvoiceWorkflow.invoice_id == InvoiceLine.invoice_id,
            InvoiceWorkflow.resolved_operation_type == 'direct_customers')).correlate(InvoiceLine))
    if scope.restricted:
        direct = and_(direct, false() if scope.account_type == 'SALES_DISABLED' else
            InvoiceLine.sales_rep_user_id.in_(assignment_ids_for_scope(scope)))
    return and_(or_(po, direct), item_cost_visibility_predicate(user))
