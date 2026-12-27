from dataclasses import dataclass
from functools import partial

from flask import abort
from sqlalchemy import and_, or_, select
from apex_runtime.documents.graph import required
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def _receipt_parts(pk, reference, choice):
    """Use the same permanent line ordering as invoice details. No text joins."""
    from ..operations.models import OperationsOrder, OperationsOrderLine
    from .models import Invoice, InvoiceLine
    lines = (select(InvoiceLine.operations_order_id, InvoiceLine.operations_order_line_id,
                    OperationsOrder.external_po_number, OperationsOrderLine.hospital_internal_po)
             .select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
             .outerjoin(OperationsOrderLine, and_(
                 OperationsOrderLine.id == InvoiceLine.operations_order_line_id,
                 OperationsOrderLine.operations_order_id == InvoiceLine.operations_order_id))
             .outerjoin(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
             .where(InvoiceLine.invoice_id == pk,
                    or_(Invoice.status == 'CANCELLED', InvoiceLine.effective_qty > 0))
             .order_by(InvoiceLine.id))
    parts = [reference]
    seen = set()
    for order_id, line_id, external, internal in db.session.execute(lines):
        if order_id is None and line_id is None:
            continue
        external = (external or '').strip()
        internal = (internal or '').strip()
        required(external and external.casefold() != 'multiple' and internal.casefold() != 'multiple',
                 'Check the linked Sales PO line and its references before uploading this document.')
        if (external, internal) in seen:
            continue
        seen.add((external, internal))
        parts.append(external)
        if internal:
            parts.append(internal)
    return [*parts, choice.upper()]


@dataclass(frozen=True)
class InvoiceOwner(Owner):
    direct: bool = False
    receipt: str = 'NO'
    cancelled: bool = False

    def applies_at_confirmation(self, field, choice):
        # Confirm documents follows the saved receipt stage. Existing files
        # remain accessible even when the workflow moves to another stage.
        return self.permits_upload(field, choice)

    def permits_upload(self, field, choice):
        if field == 'documents' and choice in ('pod', 'gr'):
            return not self.cancelled and self.permits_type(field, choice) and choice.upper() == self.receipt
        return True

    def permits_type(self, field, choice):
        return not (self.direct and field == 'documents' and choice == 'gr')

    def filename_rule(self, field, choice):
        if field == 'documents' and choice in ('pod', 'gr'):
            return _receipt_parts


def invoice(user, pk, *, reserve=False):
    from .models import Invoice
    from .register_queries import authorized_ids, operation_rows
    p = module_permissions(user, 'invoices')
    if not p.view:
        abort(403)
    category = operation_rows([pk])
    stmt = (select(Invoice.invoice_number, Invoice.created_at, category.c.operation_type,
                   Invoice.gr_status, Invoice.status, category.c.total_qty)
        .join(category, category.c.id == Invoice.id).where(Invoice.id == pk,
        Invoice.id.in_(authorized_ids(user, bounded=True).where(Invoice.id == pk).order_by(None))))
    if reserve:
        # Serialize admission with a receipt correction. The reservation transaction
        # finishes before the first Microsoft request.
        stmt = stmt.with_for_update(read=True, of=Invoice)
    obj = db.session.execute(stmt).one_or_none()
    if obj is None:
        abort(404)
    return InvoiceOwner(obj.invoice_number, p.edit, obj.created_at,
                        direct=obj.operation_type == 'direct_customers',
                        receipt=obj.gr_status, cancelled=obj.status == 'CANCELLED' or not obj.total_qty)


DOCUMENTS = (Module('invoices', 'Invoices', 'invoices', invoice, (
    Field('documents', 'Invoice documents', (('invoice', 'Invoice'), ('pod', 'POD'), ('gr', 'GR'))),
    Field('attachments', 'Additional attachments', generic=True),
), resolve_for_reservation=partial(invoice, reserve=True)),)
