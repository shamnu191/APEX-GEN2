from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def purchase(user, pk):
    from .services import po_statement_by_id
    p=module_permissions(user,'procurement_purchase_orders')
    if not p.view:
        abort(403)
    obj=db.session.execute(po_statement_by_id(pk)).scalar_one_or_none() or abort(404)
    return Owner(obj.po_ref, p.edit, obj.created_at)


DOCUMENTS = (Module('purchases', 'Purchase Orders', 'purchase_orders', purchase, (
    Field('approval', 'Approval'), Field('attachments', 'Attachments', generic=True))),)
