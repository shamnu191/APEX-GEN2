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


def _factory_action_authorized():
    from flask_login import current_user
    from SIERRA_LIFE.app.core.security import module_permissions
    from apex_runtime.notification_projection import current_projection
    scoped = current_projection()
    if scoped is not None:
        actor = scoped.user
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


def factory_context():
    from apex_runtime.notification_projection import current_projection
    if current_projection() is not None:
        return False  # bounded reconciliation always uses an explicit domain fence
    if not has_request_context():
        return True  # reviewed CLI/integration services use explicit record mappings
    return (request.endpoint or '').startswith(('factory.', 'factory_dispatch.', 'factory_documents.', 'factory_proposals.', 'factory_departments.'))


def customer_order_ids():
    return select(LifeCustomerOrder.purchase_order_id)


def register_ownership():
    if getattr(IsolatedSession, '_life_ownership', False): return
    IsolatedSession._life_ownership = True
    @event.listens_for(IsolatedSession, 'do_orm_execute')
    def scope(statement):
        if target() != 'life': return
        factory_action = bool(statement.execution_options.get('apex_factory_action_read'))
        if factory_action:
            # Only the server's registered Factory action SELECTs may read this
            # domain from the header API. This positively scopes customer work;
            # it is not a general exemption from purchasing ownership checks.
            if not statement.is_select or not _factory_action_authorized():
                raise PermissionError('Factory action data is not authorized in this request.')
        elif factory_context() or statement.session.info.get('integration_suppress'):
            return
        from SIERRA_LIFE.app.extensions import db
        from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
        # Apply to ORM selects, aggregate projections, get(), and ORM DML. This
        # is a second fence; original per-user/action scopes remain mandatory.
        opts = [with_loader_criteria(PurchaseOrder,
            (lambda entity: entity.id.in_(select(LifeCustomerOrder.purchase_order_id))) if factory_action else
            (lambda entity: entity.id.not_in(select(LifeCustomerOrder.purchase_order_id))), include_aliases=True)]
        for mapper in db.Model.registry.mappers:
            cls = mapper.class_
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
                source_ids = tuple(scoped.roots['po'])
                opts.append(with_loader_criteria(PurchaseOrder,
                    lambda entity: entity.id.in_(source_ids), include_aliases=True))
        statement.statement = statement.statement.options(*opts)
