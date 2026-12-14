"""Shared non-quantity eligibility guard for inventory commitments.

Available quantity continues to come exclusively from canonical balances. This
function checks status/lineage again under the caller's inventory locks; it
never subtracts holds a second time.
"""
from SIERRA_LIFE.app.core.timezone import business_today
from SIERRA_LIFE.app.modules.inventory.sfda import SFDA_CLEARED, SFDA_ELIGIBLE


def ensure_receipt_eligible(receipt, location, *, allow_expired=False, today=None, error_type=ValueError):
    label = f'Batch {receipt.batch}'
    if receipt.stock_removal is not None or not receipt.item.is_active:
        raise error_type(f'{label} is no longer active inventory.')
    if not location.is_active:
        raise error_type(f'{label}: the selected location is inactive.')
    warehouse = getattr(location, 'warehouse', None)
    if warehouse is not None and not warehouse.is_active:
        raise error_type(f'{label}: the selected warehouse is inactive.')
    if receipt.sfda_status not in SFDA_ELIGIBLE:
        raise error_type(f'{label} is awaiting SFDA clearance.')
    if getattr(receipt, 'stock_issue_status', 'CLEAR') == 'ACTIVE':
        raise error_type(f'{label} has an active stock issue.')
    if not allow_expired and receipt.exp_date < (today or business_today()):
        raise error_type(f'{label} is expired.')
