"""Reviewed absolute DOE targets for the established Sales PO Excel protocol.

The entries/reversals remain the authoritative business ledger. This adapter
only plans its append-only corrections; it never updates aggregate counters,
invoice quantities, stock, or an existing DOE transaction in place.
"""
from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP, localcontext

from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from .fulfillment_models import SalesDOEEntry, SalesDOEReversal
from .fulfillment_services import (FulfillmentValidationError, calculate_doe_value,
                                   _rate, validate_doe_capacity)

DOE_FIELDS = frozenset({'doe_qty', 'doe_unit_price_difference', 'doe_value'})


def active_entries_by_line(line_ids):
    """Bounded scalar reads, with permanent entry identity in every snapshot."""
    result = {}
    ids = sorted({int(value) for value in line_ids})
    for offset in range(0, len(ids), 500):
        for row in db.session.execute(select(SalesDOEEntry.id,
                SalesDOEEntry.operations_order_line_id, SalesDOEEntry.doe_reference,
                SalesDOEEntry.quantity, SalesDOEEntry.unit_price_difference,
                SalesDOEEntry.doe_value, SalesDOEEntry.effective_date)
                .outerjoin(SalesDOEReversal, SalesDOEReversal.doe_entry_id == SalesDOEEntry.id)
                .where(SalesDOEEntry.operations_order_line_id.in_(ids[offset:offset + 500]),
                       SalesDOEReversal.id.is_(None))
                .order_by(SalesDOEEntry.operations_order_line_id, SalesDOEEntry.id)):
            result.setdefault(int(row.operations_order_line_id), []).append({
                'id': str(row.id), 'reference': row.doe_reference,
                'quantity': int(row.quantity), 'rate': str(row.unit_price_difference),
                'value': str(row.doe_value), 'effective_date': row.effective_date.isoformat()})
    return result


def plan_target(source, entries, *, permissions):
    """Pure absolute target: omitted cells retain the existing business value."""
    if not DOE_FIELDS.intersection(source.get('provided_fields', [])):
        return None
    old_qty = sum(entry['quantity'] for entry in entries)
    rates = {Decimal(entry['rate']) for entry in entries}
    with localcontext() as context:
        context.prec = 50
        old_value = sum((Decimal(entry['value']) for entry in entries), Decimal('0.000'))
        old_rate = (old_value / old_qty).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP) if old_qty else None
    qty = old_qty if source.get('doe_qty') is None else int(source['doe_qty'])
    rate = _rate(source['doe_unit_price_difference']) if source.get('doe_unit_price_difference') is not None else old_rate
    if qty and rate is None:
        raise FulfillmentValidationError('Enter DOE Unit Price Difference with DOE Quantity for the first DOE entry; include 0 when no difference applies.')
    if not old_qty and not qty and source.get('doe_qty') is None and rate is not None:
        raise FulfillmentValidationError('Enter DOE Quantity with DOE Unit Price Difference; this PO line has no existing DOE quantity to preserve.')
    # The exported average is only an aggregate display. Multiplying it back
    # would rewrite the value of mixed-rate history (including rounding).
    if len(rates) > 1 and qty == 0:
        # Explicit zero identifies every active entry unambiguously, without
        # imposing any one rate on mixed historical transactions.
        value = Decimal('0.000')
        reverse_ids, additions = [entry['id'] for entry in entries], []
    elif len(rates) > 1:
        if qty != old_qty or (source.get('doe_unit_price_difference') is not None and rate != old_rate):
            raise FulfillmentValidationError('This PO line has multiple active DOE transactions with different Unit Price Differences. Use Record DOE or reverse the specific DOE reference in Sales PO details; one aggregate Excel target cannot identify which historical rate to correct.')
        value = old_value
        reverse_ids, additions = [], []
    else:
        value = calculate_doe_value(qty, rate) if qty else Decimal('0.000')
        reverse_ids, additions = [], []
        if qty == old_qty and (not qty or rate == old_rate):
            pass
        elif qty > old_qty and (not old_qty or rate == old_rate):
            additions.append({'quantity': qty - old_qty, 'rate': str(rate), 'effective_date': None})
        elif qty < old_qty and (not qty or rate == old_rate):
            # Undo newest evidence only as far as needed, preserving all older
            # records and the untouched portion's original rate/date.
            remove = old_qty - qty
            for entry in reversed(entries):
                if not remove:
                    break
                reverse_ids.append(entry['id'])
                taken = min(remove, entry['quantity'])
                if entry['quantity'] > taken:
                    additions.append({'quantity': entry['quantity'] - taken, 'rate': entry['rate'],
                                      'effective_date': entry['effective_date']})
                remove -= taken
        else:
            # All existing rates are identical. An explicit aggregate rate
            # correction reverses each old entry, retaining original evidence.
            reverse_ids = [entry['id'] for entry in entries]
            if qty:
                additions.append({'quantity': qty, 'rate': str(rate),
                                  'effective_date': entries[0]['effective_date'] if len(entries) == 1 else None})
    supplied_value = source.get('doe_value')
    if supplied_value is not None and Decimal(supplied_value) != value:
        raise FulfillmentValidationError(f'DOE Value must equal the authoritative calculated value {value:.3f}; the supplied value is {supplied_value}. Leave DOE Value blank to calculate it automatically.')
    changed = bool(reverse_ids or additions)
    if changed and additions and not permissions.get('post_doe'):
        raise FulfillmentValidationError('Your account is not authorized to record DOE through Excel (Record DOE permission is required).')
    if changed and reverse_ids and not permissions.get('reverse_doe'):
        raise FulfillmentValidationError('Your account is not authorized to correct or reverse existing DOE through Excel (Reverse DOE permission is required).')
    action = ('REVERSE' if changed and not qty else 'CORRECT' if reverse_ids else 'ADD' if changed else 'UNCHANGED')
    return dict(old_quantity=old_qty, quantity=qty,
        old_unit_price_difference=str(old_rate) if old_rate is not None else None,
        unit_price_difference=str(rate) if qty and rate is not None else None,
        old_value=str(old_value), value=str(value), quantity_difference=qty - old_qty,
        action=action, changed=changed, requires_reason=bool(reverse_ids),
        message=('All active DOE references will be reversed with their original rates and history retained.' if len(rates) > 1 and not qty
                 else 'Mixed historical DOE rates retained; aggregate checked without rewriting transactions.' if len(rates) > 1
                 else 'Existing DOE records remain in history; only the confirmed difference changes the effective balance.' if changed
                 else 'DOE values already match. No additional deduction will be recorded.'),
        entries=entries, reverse_ids=reverse_ids, additions=additions)


def proposed_context(context, plan):
    """Validate combined quantity/DOE edits against the final canonical balance."""
    if not plan:
        return context
    snap = context['snapshot']; delta = plan['quantity_difference']
    return {**context, 'snapshot': replace(snap, doe_qty=plan['quantity'],
        remaining_qty=snap.remaining_qty - delta,
        historical_remaining_qty=snap.historical_remaining_qty - delta)}


def validate_target(plan, *, line, proposed, snapshot, context):
    if not plan or not plan['changed']:
        return
    if proposed.get('line_type') != 'NORMAL' or not proposed.get('item_id'):
        raise FulfillmentValidationError('DOE requires a normal Sales PO line linked to its canonical Item; it cannot be recorded as a Penalty.')
    if proposed.get('is_cancelled') or proposed.get('po_status') != 'Active' or (line and (not line.is_active or line.order.is_closed or line.is_cancelled or line.order.po_status != 'Active')):
        raise FulfillmentValidationError('DOE requires an active open PO and line. Complete the authorized activation workflow before this DOE correction.')
    if snapshot and plan['old_quantity'] != snapshot.doe_qty:
        raise FulfillmentValidationError('The DOE ledger changed during comparison. Compare this workbook again.')
    if plan['reverse_ids'] and snapshot and snapshot.remaining_qty < 0:
        raise FulfillmentValidationError('The line has inconsistent fulfilment or commitment quantities. Review those records before reversing DOE.')
    if snapshot:
        correction = proposed.get('_quantity_correction')
        invoiced = correction['invoiced'] if correction else snapshot.invoiced_qty
        historical = correction['historical_invoiced'] if correction else snapshot.historical_invoiced_qty
        from .tracking_quantities import remaining_qty_value
        remaining = remaining_qty_value(proposed.get('quantity'), invoiced, snapshot.booked_qty,
            snapshot.on_hold_qty, plan['quantity'], snapshot.opening_delivered_qty,
            proposed.get('historical_remaining_adjustment'), proposed.get('opening_invoiced_overlap_qty'),
            snapshot.delivered_qty, historical)
        projected = replace(snapshot, quantity=int(proposed['quantity']), invoiced_qty=invoiced,
            doe_qty=plan['quantity'], remaining_qty=remaining,
            delivered_uninvoiced_qty=max(0, historical + snapshot.delivered_qty - invoiced - snapshot.opening_delivered_qty))
        # A zero additional DOE request validates the completed proposed state.
        validate_doe_capacity(line, projected, int(context.get('pending', 0)), 0)
    else:
        from .tracking_quantities import TrackingQuantitySnapshot
        projected = TrackingQuantitySnapshot(quantity=int(proposed.get('quantity') or 0),
            invoiced_qty=int(proposed.get('historical_invoiced_qty') or 0), booked_qty=0, on_hold_qty=0,
            doe_qty=plan['quantity'], remaining_qty=int(proposed.get('remaining') or 0))
        validate_doe_capacity(None, projected, 0, 0)


def public_plan(plan):
    return {key: value for key, value in plan.items() if key not in {'entries', 'reverse_ids', 'additions'}} if plan else None
