"""Pure, integer-only opening/reconciliation rules. No database or UI totals."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

MAX_QUANTITY = 2147483647  # existing APEX input contract
MAX_IMPORT_ROWS = 100000
MAX_IMPORT_BYTES = 50 * 1024 * 1024
CHUNK_SIZE = 500
EXISTING_MODES = frozenset({'UNCLASSIFIED', 'ALL_INCLUDED', 'ALL_ADDITIONAL', 'SELECTED'})
INVOICE_MODES = frozenset({'NEW', 'HISTORICAL'})


class OpeningValidationError(ValueError):
    pass


def quantity(value, label, *, optional=False, positive=False, signed=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if optional:
            return None
        raise OpeningValidationError(f'{label} is required.')
    if isinstance(value, bool):
        raise OpeningValidationError(f'{label} must be numeric and a whole number.')
    try:
        number = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, ValueError, TypeError):
        raise OpeningValidationError(f'{label} must be numeric and a whole number.') from None
    if not number.is_finite():
        raise OpeningValidationError(f'{label} must be numeric and finite.')
    if number < 0 and not signed:
        raise OpeningValidationError(f'{label} cannot be negative.')
    if number != number.to_integral_value():
        raise OpeningValidationError(f'{label} must be a whole number.')
    if abs(number) > MAX_QUANTITY:
        raise OpeningValidationError(f'{label} exceeds the supported whole-number range.')
    if positive and number == 0:
        raise OpeningValidationError(f'{label} must be greater than zero.')
    return int(number)


def historical_quantity(po_qty, imported_remaining):
    qty = quantity(po_qty, 'PO Quantity')
    remaining = quantity(imported_remaining, 'Remaining Quantity', optional=True, signed=True)
    if remaining is None:
        return None
    if remaining > qty:
        raise OpeningValidationError('Remaining Quantity cannot exceed PO Quantity.')
    return qty - remaining


def invoice_mode(value, *, has_opening):
    mode = str(value or '').strip().upper()
    if not mode and not has_opening:
        return 'NEW'  # backwards-compatible ordinary invoices, no opening to overlap
    if mode not in INVOICE_MODES:
        raise OpeningValidationError('Choose Invoice Mode NEW or HISTORICAL explicitly for a line with a historical opening balance.')
    if mode == 'HISTORICAL' and not has_opening:
        raise OpeningValidationError('Historical reconciliation requires an existing opening balance for this exact PO Line.')
    return mode


def effective_quantity(historical, actual, matched_active):
    if min(historical, actual, matched_active) < 0 or matched_active > min(historical, actual):
        raise OpeningValidationError('Historical reconciliation quantities are inconsistent; Admin review is required.')
    return historical - matched_active + actual


@dataclass(frozen=True)
class Projection:
    historical: int | None
    effective: int
    remaining: int
    matched: int
    action: str
    issues: tuple[str, ...] = ()


def project_opening(*, po_qty, imported_remaining, actual=0, effective=0,
                    booked=0, held=0, existing_opening=None,
                    existing_mode='UNCLASSIFIED', commitments_acknowledged=False, selected_match_qty=0):
    """The imported remaining is a snapshot, never the live remaining override.

    existing_opening is (original_po_qty, imported_remaining_qty). An unchanged
    reupload is a no-op even if NEW invoices/bookings were created subsequently.
    """
    hist = historical_quantity(po_qty, imported_remaining)
    qty = quantity(po_qty, 'PO Quantity')
    if hist is None:
        return Projection(None, effective, qty-effective-booked-held, 0, 'NO_OPENING')
    if existing_opening is not None:
        if tuple(existing_opening) == (qty, quantity(imported_remaining, 'Remaining Quantity', signed=True)):
            return Projection(hist, effective, qty-effective-booked-held, 0, 'UNCHANGED')
        return Projection(hist, effective, qty-effective-booked-held, 0, 'RECONCILIATION',
            ('A different historical opening already exists. Use Admin opening correction with a reason; reupload cannot overwrite it.',))
    issues = []
    matched = 0
    if actual:
        if existing_mode == 'UNCLASSIFIED':
            issues.append('Existing active Invoice Lines may overlap this opening. Explicitly classify them before confirmation.')
        elif existing_mode == 'ALL_INCLUDED':
            matched = actual
            if actual > hist:
                issues.append('Existing active Invoice Quantity exceeds historical opening Quantity; it cannot all be included.')
        elif existing_mode == 'SELECTED':
            matched = int(selected_match_qty)
            if matched < 0 or matched > min(actual, hist):
                issues.append('Selected historical match quantity exceeds active invoices or the opening.')
        elif existing_mode != 'ALL_ADDITIONAL':
            issues.append('Invalid existing-invoice reconciliation mode.')
    result = hist + actual - matched
    live_remaining = qty - result - booked - held
    if booked or held:
        if not commitments_acknowledged:
            issues.append(f'Active Booked Quantity {booked} / Operations On Hold Quantity {held}: imported Remaining {imported_remaining}, projected live Remaining {live_remaining}. Admin reconciliation acknowledgement is required.')
    # Signed historical remaining is intentional. Existing invoice classification
    # and commitment acknowledgement still apply; NEW invoice capacity does not change.
    return Projection(hist, result, live_remaining, matched,
                      'RECONCILIATION' if issues else 'ADD_OPENING', tuple(issues))
