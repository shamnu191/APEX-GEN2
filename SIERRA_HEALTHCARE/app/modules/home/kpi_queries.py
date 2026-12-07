"""Live KPI values and links use the destination's authorized query."""
from datetime import timedelta
from decimal import Decimal
from flask import url_for
from sqlalchemy import func, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today


def _count(statement, column):
    ids = statement.order_by(None).with_only_columns(column, maintain_column_froms=True).distinct().subquery()
    return int(db.session.scalar(select(func.count()).select_from(ids)) or 0)


def _sum(statement, column):
    values = statement.order_by(None).with_only_columns(column.label('amount'), maintain_column_froms=True).subquery()
    return db.session.scalar(select(func.coalesce(func.sum(values.c.amount), 0))) or 0


def kpi_payload(user, key, *, destination=None):
    params = {}
    if key.startswith('inventory_'):
        from SIERRA_HEALTHCARE.app.modules.inventory.queries import inventory_list_statement
        from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
        params = {'sfda_status': 'PENDING'} if key == 'inventory_sfda_pending' else {'flag_status': 'ACTIVE'}
        value = _count(inventory_list_statement(**params), InventoryReceipt.id)
        endpoint = 'inventory.list_inventory'
    elif key in {'po_open', 'po_pending', 'po_shortfall'}:
        from SIERRA_HEALTHCARE.app.modules.procurement.queries import open_purchase_orders_statement, pending_purchase_orders_statement, purchase_order_shortfalls_statement
        from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderShortfall
        if key == 'po_open':
            statement, column, endpoint = open_purchase_orders_statement(), PurchaseOrder.id, 'procurement.open_orders'
        elif key == 'po_pending':
            statement, column, endpoint = pending_purchase_orders_statement(), PurchaseOrder.id, 'procurement.pending_orders'
        else:
            statement, column, endpoint = purchase_order_shortfalls_statement(status='OPEN'), PurchaseOrderShortfall.id, 'procurement.shortfall_orders'
            params = {'status': 'OPEN'}
        value = _count(statement, column)
    elif key.startswith('shipment_'):
        from SIERRA_HEALTHCARE.app.modules.shipments.queries import upcoming_shipments_statement
        from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment
        params = {'status': {'shipment_active': 'ACTION_REQUIRED', 'shipment_in_transit': 'IN_TRANSIT',
            'shipment_arrived_port': 'ARRIVED_AT_PORT', 'shipment_cleared_port': 'CLEARED_FROM_PORT'}[key]}
        value = _count(upcoming_shipments_statement(**params), Shipment.id)
        endpoint = 'shipments.upcoming_shipments'
    elif key == 'ready_receiving':
        from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.queries import warehouse_receipt_queue_statement
        from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.local_factory import incoming_dispatch_statement
        from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment
        params = {'status': 'AWAITING_RECEIPT'}
        value = _count(warehouse_receipt_queue_statement(**params), Shipment.id)
        value += int(db.session.scalar(select(func.count()).select_from(incoming_dispatch_statement().order_by(None).subquery())) or 0)
        endpoint = 'warehouse_receipts.list_receipts'
    elif key == 'pending_allocation':
        from SIERRA_HEALTHCARE.app.modules.inventory.queries import pending_allocation_line_count
        value, endpoint = pending_allocation_line_count(), 'inventory.pending_allocation'
    elif key in {'warehouse_delivery_requests', 'ops_requests'}:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import delivery_request_statement, operations_delivery_request_statement
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest
        warehouse = key == 'warehouse_delivery_requests'
        query = delivery_request_statement if warehouse else operations_delivery_request_statement
        params = {'status': 'HOME_PENDING'}
        value = _count(query(user=user, **params), DeliveryRequest.id)
        endpoint = 'delivery_requests.list_requests' if warehouse else 'delivery_requests.operations_requests'
    elif key in {'ops_open', 'ops_due'}:
        from SIERRA_HEALTHCARE.app.modules.operations.queries import operations_line_statement
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        if key == 'ops_open': params = {'home_filter': 'open'}
        else: params = {'schedule_from': business_today().isoformat(), 'schedule_to': (business_today()+timedelta(days=7)).isoformat()}
        value = _count(operations_line_statement(params, user=user), OperationsOrderLine.id)
        endpoint = 'operations.order_tracking'
    elif key == 'ops_booked':
        from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import booking_list_statement
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
        params = {'status': 'AWAITING_DELIVERY'}
        from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import physical_booked_total
        value = physical_booked_total(user)
        endpoint = 'operations.booked_qty'
        params['home'] = '1'
    elif key.startswith('invoice_'):
        params = {'status': 'ACTIVE'}
        if key in {'invoice_paid', 'invoice_unpaid'}: params['payment_status'] = 'PAID' if key == 'invoice_paid' else 'UNPAID'
        if key.startswith('invoice_missing_'): params['missing'] = key.removeprefix('invoice_missing_')
        if key == 'invoice_receipt_pending': params['receipt'] = 'no'
        if key == 'invoice_value': params['currency']='SAR'
        from SIERRA_HEALTHCARE.app.modules.invoices.register_services import matching_query
        matches = matching_query(user, params).order_by(None).subquery('home_matching_invoices')
        if key == 'invoice_value':
            from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
            # Matching parents already enforce whole-Invoice authorization.
            # Sum the canonical financial expression without constructing
            # unrelated operation, delivery or Marketplace display metadata.
            value = db.session.scalar(select(func.coalesce(func.sum(InvoiceLine.effective_value), 0))
                .where(InvoiceLine.invoice_id.in_(select(matches.c.id)))) or 0
        else:
            value = int(db.session.scalar(select(func.count()).select_from(matches)) or 0)
        endpoint = 'invoices.list_invoices'
    elif key == 'open_tasks':
        from SIERRA_HEALTHCARE.app.modules.home.services import _home_task_counts
        value, _ = _home_task_counts(user)
        params, endpoint = {'tab': 'mine', 'status': 'ACTION_REQUIRED'}, 'tasks.list_tasks'
    elif key == 'unread_notifications':
        from SIERRA_HEALTHCARE.app.modules.home.customization import DashboardDataService
        value = DashboardDataService(user, {}).notifications()
        params, endpoint = {'state': 'UNREAD'}, 'notifications.list_notifications'
    else:
        raise ValueError('Unknown Home metric.')
    # Query/filter semantics stay with the actual provider; the destination is
    # resolved by the shared current module registration, including route changes.
    target = None
    if destination is None:
        target = url_for(endpoint, **params)
    elif destination.target_endpoint:
        target = url_for(destination.target_endpoint, **{**dict(destination.target_kwargs), **params})
        if destination.target_fragment:
            target += '#' + destination.target_fragment
    return {'kind': 'kpi', 'value': value, 'display': f'SAR {Decimal(value):,.0f}' if key == 'invoice_value' else f'{int(value):,}',
        'target_url': target}
