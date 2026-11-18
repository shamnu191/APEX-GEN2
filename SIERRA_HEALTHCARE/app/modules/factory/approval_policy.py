"""Classify a line proposal without changing the accepted commitment."""
from SIERRA_HEALTHCARE.app.modules.procurement.planned_etd import resolve_order_planned_etd


def customer_proposal_change_type(po, state, line_id, proposed):
    """Quantity, known date and agreed response terms remain customer decisions.

    An order without a requested date has no date to silently override. A first
    ETA on such a legacy order follows the existing equal-quantity workflow.
    Revising an existing agreed ETA/response remarks always needs approval.
    """
    old = state['by_line'].get(line_id)
    if proposed['quantity'] != state['quantities'][line_id]:
        return 'QUANTITY'
    if old and old.response_recorded:
        if old.eta != proposed['eta']:
            return 'DATE'
        if str(old.remarks or '').strip() != str(proposed.get('remarks') or '').strip():
            return 'CONDITIONS'
        return None
    requested_date, _ = resolve_order_planned_etd(po)
    if requested_date is not None and requested_date != proposed['eta']:
        return 'DATE'
    # Nonempty initial line remarks can contain additional supply conditions;
    # do not adopt them as an agreed commitment without customer review.
    return 'CONDITIONS' if str(proposed.get('remarks') or '').strip() else None


def requires_customer_approval(po, state, line_id, proposed):
    return customer_proposal_change_type(po, state, line_id, proposed) is not None
