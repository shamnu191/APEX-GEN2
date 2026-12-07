"""Canonical source type helpers. Legacy line workflow records remain immutable evidence."""
from sqlalchemy import case, func, or_, select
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
    return case((InvoiceLine.operations_order_line_id.is_(None),'direct_customers'),
        else_=canonical_source_operation_expr())


def canonical_source_operation_expr():
    """Resolve an actual PO line's type independently of its invoice count."""
    celiac_alias=select(POType.id).where(POType.workflow_key=='CELIAC_TENDER').correlate(None)
    return case((or_(POType.workflow_key=='CELIAC_TENDER',POType.canonical_type_id.in_(celiac_alias)),'celiac_tender'),
        else_=_ops()._operation_expr())


def source_operation_types(name, *, line_ids=None):
    """Compute normalization once per relevant PO line, shared by aggregates."""
    statement=(select(OperationsOrderLine.id.label('line_id'),
        canonical_source_operation_expr().label('operation_type'),
        func.coalesce(POType.name,OperationsOrderLine.type,'Review Required').label('actual_type'))
        .outerjoin(POType,POType.id==OperationsOrderLine.po_type_id))
    if line_ids is not None:statement=statement.where(OperationsOrderLine.id.in_(line_ids))
    return statement.cte(name,nesting=True).prefix_with('MATERIALIZED')


