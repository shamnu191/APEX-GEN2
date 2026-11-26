"""Presentation policy for live stock in Delivery Request intake.

Sales scope remains authoritative regardless of which intake URL is used.
This does not govern stock eligibility or the Warehouse's prepared proposal.
"""
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user


def can_view_request_stock(user):
    return not scope_for_user(user).restricted


ORIGINAL_STOCK_UNAVAILABLE = (
    "This delivery request cannot be submitted with Replacement Not Allowed "
    "because eligible original stock is unavailable. Select Replacement Allowed to continue."
)

ORIGINAL_STOCK_INSUFFICIENT = (
    "This delivery request cannot be submitted with Replacement Not Allowed "
    "because eligible original stock is insufficient for the requested quantities. "
    "Reduce the requested quantities or select Replacement Allowed to continue."
)
