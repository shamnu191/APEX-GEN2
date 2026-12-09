"""Keep Home data widgets within their independently granted submodules.

The existing source permissions and record scopes remain required. These exact
endpoint checks prevent a former coarse Inventory grant from exposing a sibling
report after its own access has been removed. No data is queried here.
"""

_SUMMARY = ('inventory.inventory_summary',)
_MOVEMENT = ('inventory.movement_history', 'admin.stock_activity')
_ANALYSIS = ('inventory.item_analysis',)

WIDGET_SOURCE_ENDPOINTS = {
    'inventory_analytics': _SUMMARY,
    'lowest_available_stock': _SUMMARY,
    'highest_available_stock': _SUMMARY,
    'stock_by_warehouse': _SUMMARY,
    'stock_by_item_type': _SUMMARY,
    'top_moving_items': _MOVEMENT,
    'movement_trend': _MOVEMENT,
    'slow_moving_items': _MOVEMENT,
    'no_movement_items': _MOVEMENT,
    'item_requirement_vs_available': _ANALYSIS,
    'high_requirement_low_stock': _ANALYSIS,
    'high_stock_low_requirement': _ANALYSIS,
    'stock_coverage_allocation': _ANALYSIS,
    'expiry_allocation_opportunity': _ANALYSIS,
    'procurement_pipeline': _ANALYSIS,
    'procurement_gap_items': _ANALYSIS,
    'ordered_not_dispatched': _ANALYSIS,
    'waiting_arrival': _ANALYSIS,
    'projected_supply': _ANALYSIS,
}


def widget_source_allowed(user, workspace, key):
    endpoints = WIDGET_SOURCE_ENDPOINTS.get(key)
    if endpoints is None:
        return True
    from .submodule_access import endpoint_access
    return any(endpoint_access(user, workspace, endpoint, method='GET') for endpoint in endpoints)
