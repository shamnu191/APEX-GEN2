"""Separate customer Factory demand from independently purchased Life supply.

The legacy Factory aggregate uses PO-shaped tables. An explicit customer-order
mapping identifies those records. They never become Life purchasing demand.
"""
from flask import has_request_context, request
from sqlalchemy import event, select
from sqlalchemy.orm import with_loader_criteria
from .database import IsolatedSession, target
from .models import LifeCustomerOrder


def factory_context():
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
        if target() != 'life' or factory_context() or statement.session.info.get('integration_suppress'): return
        from SIERRA_LIFE.app.extensions import db
        from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
        # Apply to ORM selects, aggregate projections, get(), and ORM DML. This
        # is a second fence; original per-user/action scopes remain mandatory.
        opts = [with_loader_criteria(PurchaseOrder, lambda entity: entity.id.not_in(select(LifeCustomerOrder.purchase_order_id)), include_aliases=True)]
        for mapper in db.Model.registry.mappers:
            cls = mapper.class_
            if cls is LifeCustomerOrder: continue
            column = mapper.local_table.c.get('purchase_order_id')
            if column is not None and any(fk.target_fullname == 'purchase_orders.id' for fk in column.foreign_keys):
                opts.append(with_loader_criteria(cls, lambda entity: entity.purchase_order_id.not_in(select(LifeCustomerOrder.purchase_order_id)) | entity.purchase_order_id.is_(None), include_aliases=True))
        statement.statement = statement.statement.options(*opts)
