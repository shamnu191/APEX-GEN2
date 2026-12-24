from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def order(user, pk):
    from .models import OperationsOrder as Order, OperationsOrderLine as Line
    from .sales_scope import operations_line_scope_predicate
    from sqlalchemy import func
    p = module_permissions(user, 'operations_order_tracking')
    if not p.view:
        abort(403)
    obj = db.session.get(Order, pk) or abort(404)
    # Attachments belong to the whole PO. A grant for only one of several
    # lines must never expose documents for the other sales representatives.
    visible = operations_line_scope_predicate(user)
    if visible is not None:
        counts = db.session.execute(select(func.count(Line.id),
            func.count(Line.id).filter(visible)).where(Line.operations_order_id == pk)).one()
        if not counts[0] or counts[0] != counts[1]:
            abort(403)
    return Owner(obj.external_po_number, p.edit, obj.created_at)


DOCUMENTS = (Module('sales_po', 'Sales PO', 'operations_orders', order, (
    Field('approval', 'Approval'), Field('attachments', 'Attachments', generic=True))),)
