"""Exact document identity reads shared by every delivery connection picker.

The identity lookup intentionally knows nothing about bookings, PO matching,
stock, coverage, registers or reconciliation projections. Those are validated
when an explicitly connected document is prepared and finally confirmed.
"""
from contextlib import contextmanager
from functools import wraps
from time import monotonic

from sqlalchemy import event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError, normalize_invoice_number

STATEMENT_TIMEOUT_MS = 5000
READ_BUDGET_SECONDS = 6.0
TIMEOUT_MESSAGE = 'The document check took too long. Please try again. Your selected documents and prepared stock are preserved.'


class DocumentLookupTimeout(InvoiceValidationError):
    """A cancelled read, safe to retry without changing a delivery draft."""


@contextmanager
def document_read_budget():
    """Bound this read only, restoring pooled connection settings afterwards.

    Each statement receives the lesser of five seconds and the remaining
    request budget. PostgreSQL cancels an overlong statement itself; rollback
    clears its failed transaction before the connection can be reused. No
    application-wide timeout or asynchronous cancellation of pooled sessions is
    introduced. Nested selected-document reads share the outer deadline.
    """
    marker = '_delivery_document_read_budget'
    if db.session.info.get(marker):
        yield
        return
    deadline = monotonic() + READ_BUDGET_SECONDS
    connection = db.session.connection()
    postgres = connection.dialect.name == 'postgresql'
    previous = None
    installed = False
    failed = False

    def before_statement(conn, cursor, statement, parameters, context, executemany):
        remaining = int((deadline - monotonic()) * 1000)
        if remaining <= 0:
            raise DocumentLookupTimeout(TIMEOUT_MESSAGE)
        # This is a constant SQL statement with a bound value, not user SQL.
        cursor.execute("SELECT set_config('statement_timeout', %s, true)",
                       (str(min(STATEMENT_TIMEOUT_MS, remaining)) + 'ms',))

    try:
        db.session.info[marker] = deadline
        if postgres:
            previous = connection.scalar(text("SELECT current_setting('statement_timeout')"))
            event.listen(connection, 'before_cursor_execute', before_statement)
            installed = True
        if monotonic() >= deadline:
            raise DocumentLookupTimeout(TIMEOUT_MESSAGE)
        yield
        if monotonic() >= deadline:
            raise DocumentLookupTimeout(TIMEOUT_MESSAGE)
    except DBAPIError as exc:
        failed = True
        db.session.rollback()
        original = exc.orig
        code = getattr(original, 'sqlstate', None) or getattr(original, 'pgcode', None)
        if code == '57014':
            raise DocumentLookupTimeout(TIMEOUT_MESSAGE) from None
        raise
    except Exception:
        failed = True
        db.session.rollback()
        raise
    finally:
        if installed:
            event.remove(connection, 'before_cursor_execute', before_statement)
        db.session.info.pop(marker, None)
        if postgres and not failed and not connection.closed:
            connection.execute(text("SELECT set_config('statement_timeout', :previous, true)"), {'previous': previous})


def _query(value, kind):
    label = 'Invoice' if kind == 'INVOICE' else 'Delivery Note'
    if value is not None and not isinstance(value, str):
        raise InvoiceValidationError(f'{label} Number must be text.')
    value = (value or '').strip()
    limit = 160 if kind == 'INVOICE' else 40
    if len(value) > limit:
        raise InvoiceValidationError(f'{label} Number must not exceed {limit} characters.')
    if any(ord(char) < 32 for char in value):
        raise InvoiceValidationError(f'{label} Number contains unsupported characters.')
    return value


def bounded_document_read(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        with document_read_budget():
            return handler(*args, **kwargs)
    return wrapped


def connected_invoice(user, invoice_id):
    """Load one explicitly chosen invoice and its lines, with batched joins."""
    from SIERRA_HEALTHCARE.app.modules.invoices.register_queries import authorized_ids
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
    authorize(user, 'invoices')
    invoice = db.session.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.is_deleted.is_(False)))
    if invoice is None or db.session.scalar(authorized_ids(user, bounded=True).where(Invoice.id == invoice_id)) is None:
        raise PermissionError('Invoice was not found in your authorized workspace and scope.')
    if invoice.status != 'ACTIVE':
        raise InvoiceValidationError('Fully cancelled invoices are read-only.')
    rows = list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == invoice_id)
        .order_by(InvoiceLine.id).options(joinedload(InvoiceLine.item),
            joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.order),
            joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.facility_type),
            joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.sales_area))))
    if not any(row.effective_qty > 0 for row in rows):
        raise InvoiceValidationError('Fully cancelled invoices are read-only.')
    return invoice, rows


def exact_document(user, kind, query):
    """Return zero or one authorized header, never document contents."""
    if kind not in ('INVOICE', 'DELIVERY_NOTE'):
        raise InvoiceValidationError('Choose Invoice or Delivery Note.')
    query = _query(query, kind)
    # Empty direct calls are deliberately query-free as well as empty in UI.
    if not query:
        return None
    with document_read_budget():
        if kind == 'INVOICE':
            authorize(user, 'invoices')
            from SIERRA_HEALTHCARE.app.modules.invoices.register_queries import authorized_ids, active_quantity_exists
            _, normalized = normalize_invoice_number(query)
            row = db.session.execute(select(Invoice.id, Invoice.invoice_number, Invoice.gr_status, Invoice.status)
                .where(Invoice.invoice_number_norm == normalized, Invoice.is_deleted.is_(False))).first()
            if row is None:
                return None
            # Preserve whole-document access, including cancelled line history.
            # Both EXISTS probes are correlated to this one permanent ID.
            access = db.session.execute(authorized_ids(user, bounded=True).where(Invoice.id == row.id)
                .add_columns(active_quantity_exists(bounded=True).label('has_quantity'))).first()
            if access is None:
                return None
            number, gr_status = row.invoice_number, row.gr_status
            has_quantity = access.has_quantity
        else:
            from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote, DeliveryNoteLine
            from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import authorize_notes, visible_statement
            authorize_notes(user)
            columns = (DeliveryNote.id, DeliveryNote.note_ref, DeliveryNote.status)
            row = db.session.execute(select(*columns).where(DeliveryNote.note_ref == query)).first()
            if row is None:
                matches = list(db.session.execute(select(*columns).where(
                    func.upper(func.btrim(DeliveryNote.note_ref)) == query.upper()).limit(2)))
                if len(matches) > 1:
                    raise InvoiceValidationError('More than one Delivery Note matches that spelling. Enter its complete number with the recorded letter case.')
                row = matches[0] if matches else None
            if row is None:
                return None
            quantity = select(DeliveryNoteLine.id).where(DeliveryNoteLine.delivery_note_id == row.id,
                DeliveryNoteLine.effective_qty > 0).limit(1).exists()
            visible = visible_statement(user, note_ids=[row.id]).with_only_columns(DeliveryNote.id, quantity.label('has_quantity'))
            access = db.session.execute(visible).first()
            if access is None:
                return None
            number, gr_status = row.note_ref, 'N/A'
            has_quantity = access.has_quantity
        return {'id': str(row.id), 'kind': kind, 'number': number, 'reference': number,
                **({'invoice_id': str(row.id), 'invoice_number': number} if kind == 'INVOICE' else {'note_ref': number}),
                'gr_status': gr_status, 'status': row.status, 'connectable': row.status == 'ACTIVE' and bool(has_quantity)}


def document_candidates(user, kind, query):
    row = exact_document(user, kind, query)
    rows = [row] if row else []
    label = 'Invoice' if kind == 'INVOICE' else 'Delivery Note'
    message = f'{label} Not Found. Please check the {label} Number.' if str(query or '').strip() and not row else ''
    pagination = {'page': 1, 'per_page': 1, 'pages': 1, 'total': len(rows)}
    return {'ok': True, 'rows': rows, 'items': rows, 'results': rows,
            'message': message, 'pagination': pagination, **pagination}
