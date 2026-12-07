"""Private, transaction-scoped context for bounded notification reconciliation.

This never grants a business permission. It supplies the existing permission
and ownership code with an explicit recipient and exact source IDs; tokens are
reset on every exit, including failed or rolled-back transactions.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class Projection:
    workspace: str
    user: object
    roots: dict
    cache: dict = field(default_factory=dict)


_active = ContextVar('apex_notification_projection', default=None)


def source_id_predicate(column, values):
    """Keep exact ID membership in one PostgreSQL array parameter.

    Source batches remain bounded by ``projection``. Repeating hundreds of
    expanded placeholders inside every canonical aggregate adds substantial
    client parsing work without changing the selected identities.
    """
    from sqlalchemy import BigInteger, any_, bindparam
    from sqlalchemy.dialects.postgresql import ARRAY
    return column == any_(bindparam(None, list(values), type_=ARRAY(BigInteger)))


def source_id_statement(values):
    """A typed SQL ID set for canonical helpers that accept a SELECT scope."""
    from sqlalchemy import BigInteger, bindparam, func, select
    from sqlalchemy.dialects.postgresql import ARRAY
    return select(func.unnest(bindparam(None, list(values), type_=ARRAY(BigInteger))))


def current_projection():
    from flask import current_app, has_app_context
    value = _active.get()
    if value is None or not has_app_context():
        return None
    workspace = current_app.config.get('APEX_WORKSPACE')
    if workspace not in ('healthcare', 'life'):
        workspace = 'life' if current_app.import_name.startswith('SIERRA_LIFE') else 'healthcare'
    # Signed in-process transport enters the peer's independent app context.
    # Numeric User IDs may coincide across DBs; a peer must never inherit this
    # recipient's permission cache or private Factory query capability.
    return value if value.workspace == workspace else None


def permission_cache(user):
    value = current_projection()
    return value.cache if value is not None and int(value.user.id) == int(user.id) else None


@contextmanager
def projection(workspace, user, roots, *, cache=None):
    if workspace not in ('healthcare', 'life') or not roots:
        raise ValueError('A notification projection needs its workspace and bounded source identities.')
    bounded = {key: tuple(sorted({int(value) for value in values})) for key, values in roots.items()}
    if any(not values or len(values) > 500 or any(value <= 0 for value in values) for values in bounded.values()):
        raise ValueError('Notification reconciliation is limited to 500 positive source identities per batch.')
    token = _active.set(Projection(workspace, user, bounded, {} if cache is None else cache))
    try:
        yield _active.get()
    finally:
        _active.reset(token)


class Recipient:
    """Nonpersistent policy projection of an explicitly checked recipient.

    Life's shared administrator status is authoritative over signed identity
    transport; it is never copied into the local User role or persisted here.
    """
    def __init__(self, user, access, workspace):
        self._user = user
        self.is_admin = bool(access.get('admin'))
        self.is_active = bool(user.is_active and access.get('active') and access.get(workspace))

    def __getattr__(self, name):
        return getattr(self._user, name)


def bound_stock_sources(statement, ctx):
    """Constrain physical-stock aggregate leaves to the changed exact receipts.

    The same canonical balance expressions are retained. Applying the bound to
    each contributing ledger SELECT prevents a final receipt filter from still
    aggregating every Transfer, return, reservation or location in the database.
    Only exact physical position facts are constrained, never their headers.
    """
    ids = ctx.source_ids('inventory')
    if not ids:
        return statement
    from sqlalchemy import or_, select
    from sqlalchemy.orm import with_loader_criteria
    models = ctx.module('modules.inventory.models')
    Receipt = models.InventoryReceipt
    Location = models.InventoryReceiptLocation
    positions = select(Location.id).where(Location.receipt_id.in_(ids))
    options = [with_loader_criteria(Receipt, Receipt.id.in_(ids), include_aliases=True),
        with_loader_criteria(Location, Location.receipt_id.in_(ids), include_aliases=True)]
    facts = {'InventoryStockRemoval', 'StockActivity', 'TransferOutLine', 'TransferOutReturnLocation',
        'OperationsBatchAllocationLine', 'DeliveryRequestOfferAllocationLine',
        'WarehouseStockHoldingPosition', 'DirectAllocationPosition'}
    for mapper in ctx.db.Model.registry.mappers:
        cls = mapper.class_
        if cls.__name__ not in facts:
            continue
        criteria = []
        for column in mapper.local_table.c:
            targets = {fk.target_fullname for fk in column.foreign_keys}
            if 'inventory_receipts.id' in targets:
                criteria.append(getattr(cls, column.key).in_(ids))
            elif 'inventory_receipt_locations.id' in targets:
                criteria.append(getattr(cls, column.key).in_(positions))
        if criteria:
            options.append(with_loader_criteria(cls, or_(*criteria), include_aliases=True))
    return statement.options(*options)
