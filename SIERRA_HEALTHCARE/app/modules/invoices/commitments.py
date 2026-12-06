"""Invoice source availability alongside the unchanged Sales PO quantity formula.

Delivery Notes are not invoices or bookings. Their remaining unbilled commitment
is checked separately. A validated note conversion or explicit booking invoice
can transfer its own commitment, inside the same transaction, without charging it
twice. No client can submit the credits held in this process-local context.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SourceCredits:
    note_credits: dict = field(default_factory=dict)
    booking_header_id: int | None = None
    financial_invoiceability: bool = False


_credits = ContextVar('invoice_source_credits', default=SourceCredits())


@contextmanager
def invoice_source_credits(*, note_credits=None, booking_header_id=None, financial_invoiceability=None):
    """Internal trusted caller context, scoped to preview or one final transaction."""
    previous = _credits.get()
    notes = previous.note_credits if note_credits is None else {
        int(identity): int(qty) for identity, qty in note_credits.items() if int(qty) > 0
    }
    booking = previous.booking_header_id if booking_header_id is None else int(booking_header_id)
    financial = previous.financial_invoiceability if financial_invoiceability is None else bool(financial_invoiceability)
    token = _credits.set(SourceCredits(notes, booking, financial))
    try:
        yield _credits.get()
    finally:
        _credits.reset(token)


def current_source_context():
    return _credits.get()


@contextmanager
def financial_invoiceability(enabled=True):
    """Reviewed new invoice entry uses the financial PO balance only.

    An explicit booking selection separately validates its own uninvoiced line
    coverage. Neither path releases or guesses any operational commitment.
    Excel imports use the same financial balance explicitly. Delivery Note
    conversion contexts retain their existing source commitment checks.
    """
    with invoice_source_credits(financial_invoiceability=enabled):
        yield


def booking_id_from_payload(payload):
    from .services import InvoiceValidationError
    value = payload.get('booking_header_id') if hasattr(payload, 'get') else None
    if value is None or value == '':
        return None
    raw = str(value)
    if not raw.isascii() or not raw.isdigit() or len(raw) > 19 or not 0 < int(raw) <= 9223372036854775807:
        raise InvoiceValidationError('Choose a valid active delivery booking.')
    return int(raw)


def financial_capacity_by_line_ids(tracking):
    """Signed financial availability from authoritative effective invoiced Qty.

    Bookings, holds, DOE and physical allocations remain operational quantities;
    they do not reduce this independent financial limit. Opening balance matches
    are already accounted for by the canonical effective invoiced aggregate.
    """
    return {int(identity): int(snapshot.quantity) - int(snapshot.invoiced_qty)
        for identity, snapshot in tracking.items()}


def source_capacity_by_line_ids(user, tracking, *, lock=False, financial=None):
    """Signed available capacity; callers retain canonical Remaining separately."""
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import unbilled_note_commitments_by_line_ids
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import booking_invoice_credits
    ids = sorted({int(identity) for identity in tracking})
    if not ids:
        return {}
    context = _credits.get()
    use_financial = context.financial_invoiceability if financial is None else financial
    if use_financial:
        return financial_capacity_by_line_ids(tracking)
    notes = unbilled_note_commitments_by_line_ids(ids)
    booking = booking_invoice_credits(user, context.booking_header_id, ids, lock=lock) if context.booking_header_id else {}
    return {
        identity: int(tracking[identity].remaining_qty) + int(booking.get(identity, 0))
        - int(notes.get(identity, 0)) + min(int(notes.get(identity, 0)), int(context.note_credits.get(identity, 0)))
        for identity in ids
    }
