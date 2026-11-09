"""Original Only shortage policy for non-committing alternatives.

This policy never authorizes a physical substitute or creates a hold/booking.
Only final Warehouse submission uses normalized canonical BIGINT relationships.
"""


def original_only_suggestion_eligible(request_mode, request_type, available_stock, outstanding_requirement):
    """True only if an Original Only PO line has genuine eligible stock shortage."""
    try:
        return (request_mode == 'ORIGINAL_ONLY' and request_type in {'PO_DELIVERY', 'CELIAC'}
                and int(outstanding_requirement) > 0
                and max(0, int(available_stock)) < int(outstanding_requirement))
    except (TypeError, ValueError, OverflowError):
        return False
