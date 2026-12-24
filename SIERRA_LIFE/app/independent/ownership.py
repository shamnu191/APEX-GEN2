"""Separate customer Factory demand from independently purchased Life supply.

The legacy Factory aggregate uses PO-shaped tables. An explicit customer-order
mapping identifies those records. They never become Life purchasing demand.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from flask import has_request_context, request
from sqlalchemy import event, select
from sqlalchemy.orm import with_loader_criteria
from .database import IsolatedSession, target
from .models import LifeCustomerOrder


_factory_projection = ContextVar('life_factory_action_query', default=False)
_factory_sales = ContextVar('life_factory_sales_read',default=False)
_factory_document = ContextVar('life_factory_document_read',default=False)


@contextmanager
def document_record_read():
    """Only the Life resolver may enter the positive customer-order read fence."""
    if not has_request_context() or request.endpoint not in {
            'documents.slots','documents.upload_file','documents.document_file','documents.confirm'}:
        raise PermissionError('An attachment record action is required.')
    token = _factory_document.set(True)
    try:
        yield
    finally:
        _factory_document.reset(token)


def _factory_action_authorized():
    from flask_login import current_user
    from SIERRA_LIFE.app.core.security import module_permissions
    from apex_runtime.notification_projection import current_projection
    scoped = current_projection()
    if scoped is not None:
        actor = scoped.user
        for root, grant in (('life_dr','flow_dispatch_requests'),('life_qa','flow_quality')):
            if scoped.roots.get(root):
                return bool(scoped.workspace=='life' and actor.is_authenticated and actor.is_active
                    and actor.access_status=='ACTIVE' and not actor.must_change_password
                    and module_permissions(actor,grant).view)
        return bool(scoped.workspace == 'life' and scoped.roots.get('po')
            and actor.is_authenticated and actor.is_active and actor.access_status == 'ACTIVE'
            and not actor.must_change_password and any(module_permissions(actor, key).view
                for key in ('factory_order_requests', 'factory_confirmed_orders')))
    return bool(has_request_context()
        and request.endpoint in {'notifications.actions_summary_api', 'notifications.action_records_api'}
        and current_user.is_authenticated and current_user.is_active
        and current_user.access_status == 'ACTIVE' and not current_user.must_change_password
        and any(module_permissions(current_user, key).view for key in
            ('factory_order_requests', 'factory_confirmed_orders')))


def factory_projection_active():
    """SQL routing classification only; never an ORM ownership exemption."""
    return _factory_projection.get()


@contextmanager
def factory_projection_query():
    """Build a registered Factory read using its existing local-routing rules.

    The ORM execution still requires the separate SELECT option and positively
    scopes customer order IDs. Ordinary purchasing query construction never
    enters this context, and the token cannot survive the provider call.
    """
    if factory_context():
        yield
        return
    if not _factory_action_authorized():
        raise PermissionError('Factory action data is not authorized in this request.')
    token = _factory_projection.set(True)
    try:
        yield
    finally:
        _factory_projection.reset(token)


@contextmanager
def factory_sales_query():
    """Read the linked manufacturing Sales view inside its existing route only."""
    from ..modules.flow.common import require
    if not has_request_context() or request.endpoint!='operations.order_tracking' or request.method not in ('GET','HEAD'):
        raise PermissionError('Factory Sales reads require the authorized Sales page.')
    require(('orders','confirmed','planner','production','shipping','reports'))
    token=_factory_sales.set(True)
    try:yield
    finally:_factory_sales.reset(token)


_controlled_material_read = ContextVar('life_controlled_material_read', default=False)


@contextmanager
def controlled_material_projection(*, read_refresh=False):
    """Internal stock reconciliation reads local customer demand and native supply.

    This context only spans the controlled service's calculation and signed
    projection. Native Inventory routes retain their normal PO ownership scope.
    """
    if factory_context() and not _factory_sales.get():
        yield
        return
    from flask_login import current_user
    from ..core.security import module_permissions
    from ..modules.flow.common import require
    actions = {
        'inventory.add_receipt': 'direct_stock_entry',
        'inventory.confirm_upload': 'inventory',
        'inventory.relocate_inventory_api': 'inventory',
        'inventory.flag_inventory_stock_issue': 'inventory',
        'inventory.resolve_inventory_stock_issue': 'inventory',
        'stock_adjustment.decide': 'stock_adjustment',
        'stock_adjustment.submit': 'stock_adjustment',
        'inventory.update_inventory_popup': 'inventory',
        'inventory.clear_inventory_sfda': 'inventory',
        'inventory.allocate_direct_batch_route': 'pending_allocation',
        'inventory.allocate_pending_batch': 'pending_allocation',
        'inventory.allocate_pending_line': 'pending_allocation',
        'raw.receipt': 'warehouse_receipt',
        'warehouse_receipts.confirm_receipt': 'warehouse_receipt',
        'warehouse_receipts.confirm_allocation': 'warehouse_receipt',
        'warehouse_map.relocate_stock_api': 'inventory',
    }
    if not has_request_context() or not current_user.is_authenticated:
        raise PermissionError('Controlled stock reconciliation requires an inventory transaction.')
    if read_refresh and request.endpoint == 'stock_adjustment.index' and request.method in ('GET','HEAD'):
        # Only the adjustment picker can read a controlled batch, through the
        # positive Warehouse/customer predicate. POST never uses this grant.
        if not module_permissions(current_user, 'stock_adjustment').edit:
            raise PermissionError('Stock Adjustment Edit access is required.')
    elif request.endpoint == 'inventory.inventory_stock_action_context' and request.method in ('GET','HEAD'):
        if not module_permissions(current_user, 'inventory').edit:
            raise PermissionError('Stock-action context requires current Inventory Edit access.')
    elif read_refresh and request.endpoint == 'operations.order_tracking' and request.method in ('GET','HEAD'):
        require(('orders','confirmed','planner','production','shipping','reports'))
    elif (request.method != 'POST' or request.endpoint not in actions or
          not module_permissions(current_user, actions[request.endpoint]).edit):
        raise PermissionError('Material reconciliation requires the authorized stock operation.')
    token=_controlled_material_read.set(True)
    try:
        yield
    finally:
        _controlled_material_read.reset(token)


def factory_context():
    from apex_runtime.notification_projection import current_projection
    if current_projection() is not None:
        return False  # bounded reconciliation always uses an explicit domain fence
    if has_request_context() and _factory_sales.get() and request.endpoint=='operations.order_tracking' and request.method in ('GET','HEAD'):
        return True  # Scoped renderer still applies live Work/customer/line permissions.
    if has_request_context() and getattr(request, '_apex_signed_flow', False):
        return True  # server-only marker set after MAC, peer, stream and replay checks
    if not has_request_context():
        return True  # reviewed CLI/integration services use explicit record mappings
    return (request.endpoint or '').startswith(('flow.', 'factory.', 'factory_dispatch.', 'factory_documents.', 'factory_proposals.', 'factory_departments.'))


def customer_order_ids():
    return select(LifeCustomerOrder.purchase_order_id)


def register_ownership():
    if getattr(IsolatedSession, '_life_ownership', False): return
    IsolatedSession._life_ownership = True
    @event.listens_for(IsolatedSession, 'do_orm_execute')
    def scope(statement):
        if target() != 'life': return
        factory_action = bool(statement.execution_options.get('apex_factory_action_read'))
        metric = statement.execution_options.get('apex_factory_home_metric')
        sales_read=(_factory_sales.get() and not _controlled_material_read.get()
                    and has_request_context() and request.endpoint=='operations.order_tracking')
        if _factory_document.get():
            if not statement.is_select:
                raise PermissionError('The Factory attachment scope is read only.')
            # Apply the same positive customer-order criteria as Factory Sales.
            # doc_target independently checks the user, line, customer and grant.
            factory_action=True
        elif sales_read:
            if not statement.is_select:
                raise PermissionError('Factory Sales projection is read-only.')
            factory_action=True  # Positive local customer-order fence below; never a purchasing exemption.
        elif metric is not None:
            # Aggregate-only provider. This does not relax purchasing ownership:
            # the same customer-order fence below is mandatory for Home.
            from ..modules.home.factory_metrics import authorized_read
            if (factory_action or not statement.is_select or not authorized_read(metric)
                    or len(statement.statement.selected_columns) != 1
                    or getattr(next(iter(statement.statement.selected_columns)), 'name', None) != 'count'):
                raise PermissionError('This Factory metric is not authorized.')
            factory_action = True
        elif factory_action:
            # Only the server's registered Factory action SELECTs may read this
            # domain from the header API. This positively scopes customer work;
            # it is not a general exemption from purchasing ownership checks.
            if not statement.is_select or not _factory_action_authorized():
                raise PermissionError('Factory action data is not authorized in this request.')
        elif (_controlled_material_read.get() and statement.is_select) or factory_context() or statement.session.info.get('integration_suppress'):
            return
        from SIERRA_LIFE.app.extensions import db
        from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
        # Apply to ORM selects, aggregate projections, get(), and ORM DML. This
        # is a second fence; original per-user/action scopes remain mandatory.
        opts = [with_loader_criteria(PurchaseOrder,
            (lambda entity: entity.id.in_(select(LifeCustomerOrder.purchase_order_id))) if factory_action else
            (lambda entity: entity.id.not_in(select(LifeCustomerOrder.purchase_order_id))), include_aliases=True)]
        stock_projection=bool(sales_read and statement.execution_options.get('apex_factory_stock_projection'))
        from ..modules.inventory.models import InventoryReceipt
        for mapper in db.Model.registry.mappers:
            cls = mapper.class_
            if stock_projection and cls is InventoryReceipt:
                continue  # Canonical raw-lot SELECT joins exact physical lots; stock may be opening/native supply.
            if cls is LifeCustomerOrder: continue
            column = mapper.local_table.c.get('purchase_order_id')
            if column is not None and any(fk.target_fullname == 'purchase_orders.id' for fk in column.foreign_keys):
                opts.append(with_loader_criteria(cls,
                    (lambda entity: entity.purchase_order_id.in_(select(LifeCustomerOrder.purchase_order_id))) if factory_action else
                    (lambda entity: entity.purchase_order_id.not_in(select(LifeCustomerOrder.purchase_order_id)) | entity.purchase_order_id.is_(None)),
                    include_aliases=True))
        if factory_action:
            from apex_runtime.notification_projection import current_projection
            scoped = current_projection()
            if scoped is not None:
                # Source keys belong to different BIGINT namespaces. Never
                # reinterpret a batch or dispatch request as a customer PO.
                if scoped.roots.get('life_qa'):
                    from ..modules.flow.production_models import Batch
                    source_ids = tuple(scoped.roots['life_qa'])
                    opts.append(with_loader_criteria(Batch,
                        lambda entity: entity.id.in_(source_ids), include_aliases=True))
                elif scoped.roots.get('life_dr'):
                    from ..modules.flow.delivery import FactoryDeliveryRequest
                    source_ids = tuple(scoped.roots['life_dr'])
                    opts.append(with_loader_criteria(FactoryDeliveryRequest,
                        lambda entity: entity.id.in_(source_ids), include_aliases=True))
                elif scoped.roots.get('po'):
                    source_ids = tuple(scoped.roots['po'])
                    opts.append(with_loader_criteria(PurchaseOrder,
                        lambda entity: entity.id.in_(source_ids), include_aliases=True))
                else:
                    raise PermissionError('Factory projection needs a supported source scope.')
        statement.statement = statement.statement.options(*opts)
