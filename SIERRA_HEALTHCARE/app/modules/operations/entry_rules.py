"""Canonical Sales Orders entry exceptions (not warehouse/invoice validators).

All monetary inputs are Decimal. Historical Remaining is a snapshot input;
normal live Remaining is NEVER overwritten. Penalties carry zero quantity.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MONEY_QUANTUM = Decimal('0.001')
MAX_MONEY = Decimal('999999999999999.999')
LINE_TYPES = frozenset({'NORMAL', 'PENALTY'})


class EntryValidationError(ValueError):
    pass


def blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def line_type(value):
    kind = str(value or 'NORMAL').strip().upper()
    if kind not in LINE_TYPES:
        raise EntryValidationError('LINE TYPE must be NORMAL or PENALTY.')
    return kind


def money(value, label='Value', *, signed=False, optional=True):
    if blank(value):
        if optional:
            return None
        raise EntryValidationError(f'{label} is required.')
    if isinstance(value, bool):
        raise EntryValidationError(f'{label} must be a valid number.')
    try:
        amount = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, ValueError, TypeError):
        raise EntryValidationError(f'{label} must be a valid number.') from None
    if not amount.is_finite():
        raise EntryValidationError(f'{label} must be finite.')
    if abs(amount) > MAX_MONEY:
        raise EntryValidationError(f'{label} exceeds the supported monetary precision.')
    if not signed and amount < 0:
        raise EntryValidationError(f'{label} cannot be negative for a NORMAL line.')
    return amount.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class EntryAmounts:
    line_type: str
    quantity: int
    remaining_snapshot: int | None
    historical_invoiced: int | None
    unit_price: Decimal | None
    vat_rate: int
    unit_price_with_vat: Decimal | None
    value: Decimal | None
    vat_amount: Decimal | None
    adjustment_value: Decimal | None
    adjustment_description: str | None
    indicator: str


def validate_entry(*, kind=None, qty=None, remaining=None, unit_price=None,
                   vat_rate=None, value=None, vat_amount=None, description=None):
    # Import here avoids a dependency from the pure historical rules into models.
    from SIERRA_HEALTHCARE.app.modules.historical_openings.rules import quantity, historical_quantity
    kind = line_type(kind)
    qty = quantity(qty, 'PO Quantity')
    remaining = quantity(remaining, 'Remaining Quantity', optional=True, signed=True)
    historical = historical_quantity(qty, remaining)
    supplied_value = money(value, 'Value', signed=True)
    supplied_vat = money(vat_amount, 'VAT Amount', signed=True)
    price = money(unit_price, 'Unit Price', signed=True)
    if kind == 'PENALTY':
        if qty != 0 or remaining not in (None, 0):
            raise EntryValidationError('A PENALTY must have QUANTITY 0 and REMAINING QUANTITY 0 or blank; quantity and stock impact must be zero.')
        if supplied_value is None or supplied_value >= 0:
            raise EntryValidationError('An explicit PENALTY requires a negative VALUE.')
        if not blank(vat_rate) and str(vat_rate).strip().replace('%', '') not in ('0', '0.0', '0.00', '0.000'):
            raise EntryValidationError('A PENALTY requires VAT RATE 0; nonzero VAT is not supported.')
        if supplied_vat not in (None, Decimal(0)):
            raise EntryValidationError('A PENALTY requires VAT AMOUNT 0.')
        if price not in (None, Decimal(0)):
            raise EntryValidationError('PENALTY VALUE is entered independently; leave Unit Price blank or zero.')
        description = str(description or '').strip()
        if not description or len(description) > 500:
            raise EntryValidationError('Provide a PENALTY DESCRIPTION of 1–500 characters.')
        return EntryAmounts(kind, 0, remaining, historical, Decimal('0.000'), 0,
            Decimal('0.000'), supplied_value, Decimal('0.000'), supplied_value,
            description, 'PENALTY ADJUSTMENT')
    # Signed NORMAL prices/values are explicitly allowed. A supplied value must
    # still equal quantity x the VAT-inclusive signed price; a zero-quantity
    # independent penalty still requires LINE TYPE PENALTY.
    if qty == 0 and supplied_value is not None and supplied_value < 0:
        raise EntryValidationError('A negative independent value with zero quantity requires LINE TYPE PENALTY.')
    if blank(vat_rate):
        raise EntryValidationError('VAT % must be explicitly selected as 0 or 15 for a NORMAL line.')
    try:
        rate = Decimal(str(vat_rate).strip().replace('%', ''))
    except (InvalidOperation, ValueError):
        raise EntryValidationError('VAT % must be either 0 or 15.') from None
    if rate not in (Decimal(0), Decimal(15)):
        raise EntryValidationError('VAT % must be either 0 or 15.')
    rate = int(rate)
    gross = (price * (Decimal(1) + Decimal(rate) / Decimal(100))).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP) if price is not None else None
    total = (gross * qty).quantize(MONEY_QUANTUM) if gross is not None else Decimal('0.000') if qty == 0 else None
    tax = ((gross - price) * qty).quantize(MONEY_QUANTUM) if gross is not None else Decimal('0.000') if qty == 0 else None
    if gross is not None and (abs(gross) > MAX_MONEY or abs(total) > MAX_MONEY):
        raise EntryValidationError('Calculated value exceeds the supported monetary precision.')
    if supplied_value is not None and supplied_value != total:
        raise EntryValidationError('VALUE on a NORMAL line must equal QUANTITY × calculated Unit Price With VAT; it is not an independent adjustment.')
    if supplied_vat is not None and supplied_vat != tax:
        raise EntryValidationError('VAT AMOUNT does not match the canonical quantity/unit-price/VAT calculation.')
    indicator = 'OVER-INVOICED HISTORICAL LINE' if remaining is not None and remaining < 0 else 'ZERO-QUANTITY LINE' if qty == 0 else 'NORMAL'
    return EntryAmounts(kind, qty, remaining, historical, price, rate, gross, total,
        tax, None, None, indicator)
