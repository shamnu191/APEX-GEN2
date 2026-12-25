from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def delivery(user, pk):
    from .queries import operations_delivery_request_by_id_statement, delivery_request_by_id_statement
    from .access import operations_delivery_request_view
    from ..operations.sales_scope import scope_for_user
    w = module_permissions(user, 'warehouse_delivery_requests')
    o = module_permissions(user, 'operations_delivery_request')
    scope = scope_for_user(user)
    warehouse = None
    if w.view and not scope.restricted:
        warehouse = db.session.scalars(delivery_request_by_id_statement(pk, user=user)).unique().one_or_none()
    operations = None
    # An operations editor who also has a Warehouse read grant must still prove
    # complete operations visibility of this exact request before removing a file.
    if o.view and (warehouse is None or (not w.edit and o.edit)):
        candidate = db.session.scalars(operations_delivery_request_by_id_statement(pk, user=user)).unique().one_or_none()
        if candidate:
            scoped = operations_delivery_request_view(user, candidate, scope=scope)
            if len(scoped.lines) == len(candidate.lines) and (scoped.lines or candidate.is_celiac):
                operations = candidate
            elif warehouse is None:
                abort(403)
    obj = warehouse or operations
    if obj is None:
        abort(404 if w.view or o.view else 403)
    edit = w.edit if warehouse else o.edit
    removable = bool((warehouse and w.edit) or (operations and o.edit))
    return Owner(obj.request_ref, edit, obj.created_at,
                 remove_fields=frozenset(('delivery','attachments')) if removable else frozenset())


DOCUMENTS = (Module('delivery', 'Delivery Requests', 'delivery_requests', delivery, (
    Field('delivery', 'Delivery document'), Field('attachments', 'Attachments', generic=True))),)
