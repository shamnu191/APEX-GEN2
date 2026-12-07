"""Canonical source type helpers. Legacy line workflow records remain immutable evidence."""
from sqlalchemy import case, or_, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from .models import InvoiceLine

def _ops():
    from . import operations_services
    return operations_services

def canonical_operation(line):
    """Resolve the actual linked source, including stable Celiac master aliases."""
    source=getattr(line,'operations_line',None)
    if source is None and getattr(line,'operations_order_line_id',None):
        source=db.session.get(OperationsOrderLine,line.operations_order_line_id)
    # Importers may already hold the exact canonical OperationsOrderLine.
    if isinstance(line,OperationsOrderLine):source=line
    if source is None:return 'direct_customers'
    po_type=getattr(source,'po_type',None)
    if po_type is not None:
        from SIERRA_HEALTHCARE.app.modules.po_types.services import is_celiac_po_type
        if is_celiac_po_type(po_type):return 'celiac_tender'
    return _ops().operation_key(getattr(po_type,'name',None) or getattr(source,'type',None))


def canonical_operation_expr():
    """Expression used wherever InvoiceLine/OperationsOrderLine/POType are joined."""
    celiac_alias=select(POType.id).where(POType.workflow_key=='CELIAC_TENDER').correlate(None)
    return case((InvoiceLine.operations_order_line_id.is_(None),'direct_customers'),
        (or_(POType.workflow_key=='CELIAC_TENDER',POType.canonical_type_id.in_(celiac_alias)),'celiac_tender'),
        else_=_ops()._operation_expr())


