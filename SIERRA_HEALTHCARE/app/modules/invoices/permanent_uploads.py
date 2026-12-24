from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def invoice(user, pk):
    from .models import Invoice
    from .register_queries import authorized_ids
    p = module_permissions(user, 'invoices')
    if not p.view:
        abort(403)
    obj = db.session.scalar(select(Invoice).where(Invoice.id == pk,
        Invoice.id.in_(authorized_ids(user, bounded=True).where(Invoice.id == pk).order_by(None)))) or abort(404)
    return Owner(obj.invoice_number, p.edit, obj.created_at)


DOCUMENTS = (Module('invoices', 'Invoices', 'invoices', invoice, (
    Field('documents', 'Invoice documents', (('invoice', 'Invoice'), ('pod', 'POD'), ('gr', 'GR'))),
    Field('attachments', 'Additional attachments', generic=True),
)),)
