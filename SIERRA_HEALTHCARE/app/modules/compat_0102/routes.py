from flask import Blueprint, abort, redirect, url_for
from flask_login import current_user, login_required

bp = Blueprint('compat_0102', __name__)


@bp.get('/experience/records/<kind>/<int:record_id>')
@login_required
def legacy_record_link(kind, record_id):
    """Old email/bookmark links use current views and their existing permissions."""
    targets = {
        'receipt': ('warehouse_receipts.list_receipts', 'open_shipment'),
        'inventory': ('inventory.list_inventory', 'open_inventory'),
        'movement': ('inventory.movement_history', 'open_activity'),
        'shipment': ('shipments.upcoming_shipments', 'open'),
        'booking': ('operations.booked_qty', 'open_booking'),
        'transfer': ('transfer_out.list_transfers', 'open_transfer'),
        'purchase-order': ('procurement.purchase_orders', 'open'),
        'shortfall': ('procurement.shortfall_orders', 'open_shortfall'),
        'order-request': ('procurement.my_orders', 'open'),
        'sales-order': ('operations.order_tracking', 'open_line'),
    }
    if kind not in targets:
        abort(404)
    endpoint, parameter = targets[kind]
    if kind == 'purchase-order':
        from SIERRA_HEALTHCARE.app.core.security import module_permissions
        if not module_permissions(current_user, 'procurement_purchase_orders').view:
            endpoint = 'procurement.open_orders' if module_permissions(current_user, 'procurement_open_orders').view else 'procurement.pending_orders'
    return redirect(url_for(endpoint, **{parameter: record_id}), code=302)
