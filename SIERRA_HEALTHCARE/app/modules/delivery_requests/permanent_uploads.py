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
    if w.view and not scope_for_user(user).restricted:
        obj = db.session.scalars(delivery_request_by_id_statement(pk, user=user)).unique().one_or_none() or abort(404)
        edit = w.edit
    elif o.view:
        obj = db.session.scalars(operations_delivery_request_by_id_statement(pk, user=user)).unique().one_or_none() or abort(404)
        scoped = operations_delivery_request_view(user,obj,scope=scope_for_user(user))
        if len(scoped.lines) != len(obj.lines) or (not scoped.lines and not obj.is_celiac):
            abort(403)
        edit = o.edit
    else:
        abort(403)
    return Owner(obj.request_ref, edit, obj.created_at)


DOCUMENTS = (Module('delivery', 'Delivery Requests', 'delivery_requests', delivery, (
    Field('delivery', 'Delivery document'), Field('attachments', 'Attachments', generic=True))),)
