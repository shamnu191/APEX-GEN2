"""Use Life's own invoice scope and saved receipt stage for attachments."""
from dataclasses import dataclass
from functools import partial

from flask import abort
from sqlalchemy import select

from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db
from .models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
from .queries import visible_lines_statement


@dataclass(frozen=True)
class LifeInvoiceOwner(Owner):
    received: bool = False

    def permits_upload(self, field, choice):
        return self.upload and (choice != 'gr' or self.received)

    def applies_at_confirmation(self, field, choice):
        return self.permits_upload(field, choice)


def invoice(user, pk, *, reserve=False):
    permissions = module_permissions(user, 'invoices')
    if not permissions.view:
        abort(403)
    lines = visible_lines_statement(user, [pk]).with_only_columns(InvoiceLine.id).order_by(None)
    stmt = select(Invoice.invoice_number, Invoice.created_at, Invoice.status, Invoice.receipt).where(
        Invoice.id == pk, lines.exists())
    if reserve:
        stmt = stmt.with_for_update(read=True, of=Invoice)
    saved = db.session.execute(stmt).one_or_none()
    if saved is None:
        abort(404)
    return LifeInvoiceOwner(saved.invoice_number, permissions.edit, saved.created_at,
                            upload=saved.status == INVOICE_STATUS_ACTIVE, received=saved.receipt)


# Life has a receipt flag, no independent POD stage. Never infer one from GR.
DOCUMENTS = (Module('invoices', 'Invoices', 'invoices', invoice, (
    Field('documents', 'Invoice documents', (('invoice', 'Invoice'), ('gr', 'GR'))),
    Field('attachments', 'Additional attachments', generic=True),
), resolve_for_reservation=partial(invoice, reserve=True)),)

