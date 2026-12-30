"""Recipient-specific informational feed; the source notification history is immutable."""
from sqlalchemy import and_, exists, not_, or_, select


def informational_predicate(notification, task):
    # Acknowledgement and business completion are independent. Legacy history
    # and resolved responsibilities remain visible; only actively pending
    # responsibilities belong in the Action Required view. This predicate reads
    # Notification alone and never reconstructs source workflows on a feed GET.
    return notification.action_pending.is_(False)


_MODULE_DESTINATIONS = {
    'TASK_DETAIL': ('tasks.list_tasks',),
    'SALES_LINE_CHANGE': ('operations.order_tracking',),
    'SALES_ORDER_APPROVAL': ('operations.sales_approvals', 'operations.order_tracking'),
    'DELIVERY_WAREHOUSE_REVISION': ('delivery_requests.list_requests',),
    'DELIVERY_ASN_REQUEST': ('delivery_requests.asn_coordinator',),
    'DELIVERY_WAREHOUSE_REVIEW': ('delivery_requests.list_requests',),
    'DELIVERY_FIRST_APPROVAL': ('delivery_requests.approval_list',),
    'DELIVERY_REQUESTER_EDIT': ('delivery_requests.operations_requests',),
    'DELIVERY_REQUESTER_REVIEW': ('delivery_requests.operations_requests',),
    'WAREHOUSE_RECEIPT': ('warehouse_receipts.list_receipts',),
    'LOCAL_FACTORY_RECEIPT': ('local_factory_receiving.local_orders',),
    'PENDING_ALLOCATION': ('inventory.pending_allocation',),
    'INVENTORY_DETAIL': ('inventory.list_inventory',),
    'SHIPMENT_STATUS': ('shipments.upcoming_shipments',),
    'BOOKING_DETAIL': ('operations.booked_qty',),
    'TRANSFER_OUT': ('transfer_out.list_transfers',),
    'TRANSFER_RETURN': ('transfer_out.list_transfers',),
    'FACTORY_ORDER': ('factory.order_requests', 'factory.confirmed_orders'),
    'FACTORY_DISPATCH_REQUEST': ('flow.dispatch_requests',),
    'FACTORY_QUANTITY_PROPOSAL': ('procurement.my_orders', 'procurement.purchase_orders'),
    'PROCUREMENT_ORDER': ('procurement.purchase_orders', 'procurement.my_orders'),
    'PROCUREMENT_OPEN_ORDER': ('procurement.open_orders',),
    'PROCUREMENT_SHORTFALL': ('procurement.shortfall_orders',),
    'PROCUREMENT_MY_ORDER': ('procurement.my_orders',),
    'PROCUREMENT_RETURNED_ORDER': ('procurement.my_orders', 'procurement.purchase_orders'),
    'PROCUREMENT_CANCELLATION_REVIEW': ('procurement.purchase_orders', 'procurement.open_orders'),
}


def module_url(notification, user):
    """Resolve a saved event's module without inventing a client-side route.

    Record opening remains the existing notification target resolver. This
    optional companion link uses actual GET endpoint policies, in this app's
    business workspace, and is omitted when no authorized module is available.
    """
    from flask import current_app
    from .action_registry import context
    ctx = context(user)
    for endpoint in _MODULE_DESTINATIONS.get(notification.target_action, ()):
        if endpoint in current_app.view_functions and ctx.endpoint_allowed(endpoint):
            return ctx.url_for(endpoint)
    return None
