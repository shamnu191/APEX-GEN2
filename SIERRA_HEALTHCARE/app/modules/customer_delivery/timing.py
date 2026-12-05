"""Booked arrival dates remain separate from actual physical issue dates."""
from datetime import date, timedelta

from SIERRA_HEALTHCARE.app.core.timezone import business_today


FUTURE_DELIVERY_MESSAGE = (
    'The scheduled delivery date is more than 10 days in the future. '
    'Transfer Out is permitted up to 10 calendar days before the scheduled delivery date.'
)


def booking_delivery_timing(*, bookings=(), request=None):
    """Read the existing schedule; never reschedule or invent an unknown date.

    An approved request range is one arrival window. Its actual start determines
    the earliest dispatch, while both endpoints remain displayed and unchanged.
    Ordinary independently dated booking lines each keep their own date.
    """
    bookings = list(bookings)
    if request is None and bookings:
        header = getattr(bookings[0], 'booking_header', None)
        request = getattr(header, 'source_delivery_request', None) if header else None
        if request is None:
            source = getattr(bookings[0], 'source_delivery_request_line', None)
            request = getattr(source, 'delivery_request', None) if source else None
    window = None
    if request is not None:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing import finalized_delivery_window
        window = finalized_delivery_window(request)
    dates = sorted({row.delivery_date for row in bookings if row.delivery_date is not None})
    if window:
        first, last = date.fromisoformat(window['from']), date.fromisoformat(window['to'])
        scheduled = {'mode': window['mode'], 'from': first.isoformat(), 'to': last.isoformat(),
            'dates': [first.isoformat()] if first == last else [first.isoformat(), last.isoformat()]}
        # Bookings converted from this approved range may retain either bound;
        # the range itself is the authoritative scheduling relationship.
        eligibility_dates = [first]
    else:
        scheduled = {'mode': 'SINGLE' if len(dates) == 1 else 'MULTIPLE' if dates else 'UNKNOWN',
            'from': dates[0].isoformat() if len(dates) == 1 else None,
            'to': dates[0].isoformat() if len(dates) == 1 else None,
            'dates': [value.isoformat() for value in dates]}
        eligibility_dates = dates
    today = business_today()
    latest = today + timedelta(days=10)
    allowed = all(value <= latest for value in eligibility_dates)
    return {'scheduled_delivery': scheduled, 'scheduled_delivery_dates': scheduled['dates'],
        'scheduled_delivery_date': scheduled['from'] if scheduled['mode'] == 'SINGLE' else None,
        'scheduled_delivery_from': scheduled['from'], 'scheduled_delivery_to': scheduled['to'],
        'scheduled_eligibility_dates': [value.isoformat() for value in eligibility_dates],
        'scheduled_date_limit': latest.isoformat(), 'scheduled_delivery_eligible': allowed,
        'scheduled_delivery_error': '' if allowed else FUTURE_DELIVERY_MESSAGE,
        'business_today': today.isoformat(), 'transfer_date': today.isoformat()}


def validate_booking_delivery_window(*, bookings=(), request=None, error_type=ValueError):
    """Additional upper bound only; existing source lifecycle rules still apply."""
    timing = booking_delivery_timing(bookings=bookings, request=request)
    if not timing['scheduled_delivery_eligible']:
        raise error_type(FUTURE_DELIVERY_MESSAGE)
    return timing
