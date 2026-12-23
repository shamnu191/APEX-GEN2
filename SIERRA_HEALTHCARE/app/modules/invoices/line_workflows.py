"""Commercial identity and durable processing routes for issued invoice lines.

Only new invoice lines read a live Sales PO setting. Existing lines use their
issued snapshot until an authorized, confirmed PO correction adopts a new one.
The same source resolver supports imports and the set-based SQL projections.
"""
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from .models import InvoiceLine

SNAPSHOT_COLUMNS = ('po_type_id_snapshot', 'po_type_name_snapshot',
                    'operation_type_snapshot', 'workflow_family_snapshot')


def _ops():
    from . import operations_services
    return operations_services


def source_operation(source, po_type=None):
    if source is None:
        return 'direct_customers'
    po_type = po_type if po_type is not None else getattr(source, 'po_type', None)
    if po_type is not None:
        from SIERRA_HEALTHCARE.app.modules.po_types.services import is_celiac_po_type
        if is_celiac_po_type(po_type):
            return 'celiac_tender'
    key = _ops().operation_key(getattr(po_type, 'name', None) or getattr(source, 'type', None))
    # A local PO type outside the built-in invoice menus can still have a
    # definite ASN route. Its actual commercial ID and name stay on the line.
    if key == 'review':
        from .destination import line_destination
        if line_destination(source) == 'nupco':
            return 'other_po'
    return key


def canonical_operation(line):
    """Read issued commercial identity; a missing saved snapshot needs review."""
    if isinstance(line, OperationsOrderLine):
        return source_operation(line)
    value = getattr(line, 'operation_type_snapshot', None)
    if value:
        return value
    if getattr(line, 'id', None) is not None:
        return 'review'
    return source_operation(getattr(line, 'operations_line', None))


def snapshot_values(source=None, *, po_type=None, marketplace_asn_po=None):
    operation = source_operation(source, po_type)
    master = po_type if po_type is not None else getattr(source, 'po_type', None)
    from .destination import line_destination
    place = line_destination(source)
    family = _ops().OPERATION_BY_KEY.get(operation, {}).get('workflow', 'review')
    if place == 'nupco':
        family = 'asn'
    elif place == 'conflict':
        family = 'review'
    return dict(po_type_id_snapshot=getattr(master, 'id', None),
        po_type_name_snapshot='Direct Customers' if source is None else (
            getattr(master, 'name', None) or getattr(source, 'type', None) or ('Not Assigned' if operation=='other_po' else 'Review Required')),
        operation_type_snapshot=operation, workflow_family_snapshot=family)


def line_family(line):
    if isinstance(line, OperationsOrderLine):
        return snapshot_values(line)['workflow_family_snapshot']
    return getattr(line, 'workflow_family_snapshot', None) or 'review'


def routing_family(values):
    from .reference_workflow import families_for
    families = families_for(values)
    return families[0] if len(families) == 1 else 'mixed' if families else 'review'


def initialize_new_line_snapshots(session, flush_context, instances):
    """Safety net for all entry paths; one source batch per flush, never N+1.

    Normal bulk paths provide already-loaded snapshots, avoiding this query.
    Persisted rows are deliberately excluded: page reads cannot rewrite history.
    """
    pending = [line for line in session.new if isinstance(line, InvoiceLine)
        and not getattr(line, 'workflow_family_snapshot', None)]
    if not pending:
        return
    ids = {line.operations_order_line_id for line in pending if line.operations_order_line_id is not None}
    sources = {}
    if ids:
        statement = select(OperationsOrderLine).where(OperationsOrderLine.id.in_(ids)).options(
            joinedload(OperationsOrderLine.order),
            joinedload(OperationsOrderLine.po_type).joinedload(POType.canonical_type))
        sources = {source.id: source for source in session.scalars(statement).unique()}
    for line in pending:
        source = sources.get(line.operations_order_line_id) if line.operations_order_line_id is not None else getattr(line, 'operations_line', None)
        if source is None and line.operations_order_line_id is not None:
            raise ValueError('The canonical Sales PO line is missing; invoice routing cannot be established.')
        if source is not None:
            from .destination import validate_destination
            validate_destination(source)
        for key, value in snapshot_values(source).items():
            setattr(line, key, value)


def canonical_operation_expr():
    """Commercial identity never follows later mutable PO classifications."""
    return func.coalesce(InvoiceLine.operation_type_snapshot, 'review')


def canonical_type_expr():
    return func.coalesce(InvoiceLine.po_type_name_snapshot, 'Review Required')


def canonical_family_expr():
    return func.coalesce(InvoiceLine.workflow_family_snapshot, 'review')


def canonical_source_operation_expr():
    """Resolve an actual PO line's type independently of its invoice count."""
    celiac_alias = select(POType.id).where(POType.workflow_key == 'CELIAC_TENDER').correlate(None)
    return case((or_(POType.workflow_key == 'CELIAC_TENDER', POType.canonical_type_id.in_(celiac_alias)), 'celiac_tender'),
        else_=_ops()._operation_expr())


def source_operation_types(name, *, line_ids=None):
    """Compute normalization once per relevant PO line, shared by source views."""
    statement = (select(OperationsOrderLine.id.label('line_id'),
        canonical_source_operation_expr().label('operation_type'),
        func.coalesce(POType.name, OperationsOrderLine.type, 'Review Required').label('actual_type'))
        .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id))
    if line_ids is not None:
        statement = statement.where(OperationsOrderLine.id.in_(line_ids))
    return statement.cte(name, nesting=True).prefix_with('MATERIALIZED')
