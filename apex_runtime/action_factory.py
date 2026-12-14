"""Life Factory responsibilities from the existing confirmation/Ready ledger.

Factory Confirmed Orders grants are an existing alternative to Procurement
Ready permissions. One parent order is one staging or dispatch responsibility:
the existing Factory forms submit selected lines within that order. Department
confirmation authority remains separate and must be complete before these
canonical Ready projections expose positive dispatch capacity.
"""
from sqlalchemy import exists, func, literal, select

from .action_providers import LIFE, columns


def _eligible_lines(ctx):
    def build():
        lines = ctx.module('modules.procurement.models').PurchaseOrderLine
        routing=ctx.module('modules.factory.routing')
        statement = routing.factory_lines_statement(ctx.user).where(
            *routing.factory_parent_conditions(ctx.user)).with_only_columns(lines.id).order_by(None)
        return statement.where(lines.purchase_order_id.in_(ctx.source_ids('po'))) if ctx.source_ids('po') else statement
    return ctx.cached('factory_ready_authorized_lines', build)


def _authorized(ctx):
    return ctx.workspace == 'life' and ctx.permitted('factory_confirmed_orders')


def has_bounded_factory_sources(ctx, provider):
    """Reject empty recipient scope before constructing balance aggregates.

    Commit-time notification reconciliation already has exact changed PO IDs.
    A module grant or administrator role does not mean this recipient belongs
    to any of those production lines. Check the existing full parent/line scope
    once for this recipient and source batch; no result is shared across users.
    Ordinary unbounded module reads retain their existing query behavior.
    """
    parent_scoped = {'factory.accept', 'factory.confirm', 'factory.revise',
                     'factory.stage', 'factory.dispatch'}
    if (ctx.workspace != 'life' or ctx.source_ids('po') is None
            or provider.id not in parent_scoped):
        return True
    return ctx.cached('factory_has_bounded_sources', lambda: bool(ctx.execute(
        select(_eligible_lines(ctx).exists()), 'factory').scalar()))


def factory_stage(ctx):
    if not _authorized(ctx):
        return None
    model = ctx.module('modules.procurement.models').PurchaseOrder
    ready = ctx.module('modules.procurement.ready_queries')
    # authoritative_line_values is shared with the staging write service. It
    # includes current issue/review, every active line's accepted response,
    # pending proposals/cancellations, receipt lineage and actual commitments.
    capacity = ctx.cached('factory_ready_capacity', lambda: ready.authoritative_line_values(
        line_ids=_eligible_lines(ctx)).cte('actions_factory_ready_capacity'))
    reserved = ctx.cached('factory_ready_reserved', lambda: ready.raw_ready_by_po_line(_eligible_lines(ctx)))
    pending = (select(capacity.c.po_id).outerjoin(reserved, reserved.c.line_id == capacity.c.line_id)
        .where(capacity.c.workflow == 'LOCAL', capacity.c.eligible.is_(True),
            capacity.c.remaining_capacity > func.coalesce(reserved.c.raw_ready_qty, 0)))
    return select(*columns(model.id, model.po_ref, literal('Ready to stage'), model.updated_at,
        cycle=model.issued_version, responsible=literal('Authorized Factory dispatch team'))).where(model.id.in_(pending))


def factory_dispatch(ctx):
    if not _authorized(ctx):
        return None
    model = ctx.module('modules.procurement.models').PurchaseOrder
    ready = ctx.module('modules.procurement.ready_queries')
    entries = ctx.cached('factory_ready_dispatch_entries', lambda: ready.ready_details_statement(
        po_line_ids=_eligible_lines(ctx)).cte('actions_factory_dispatch_entries'))
    # active_ready_qty is the existing FIFO/capacity projection. Released,
    # cancelled, voided and already consumed staging never becomes extra work.
    pending = exists(select(entries.c.ready_line_id).where(entries.c.po_id == model.id,
        entries.c.workflow == 'LOCAL', entries.c.eligible.is_(True), entries.c.active_ready_qty > 0)).correlate(model)
    return select(*columns(model.id, model.po_ref, literal('Ready to dispatch'), model.updated_at,
        cycle=model.issued_version, responsible=literal('Authorized Factory dispatch team'))).where(pending)


def register_factory(add):
    add('factory.stage', 'factory', 'Factory Orders', 'Stage confirmed Factory quantities', factory_stage,
        'factory.confirmed_orders', 'factory_dispatch.ready_stage_form', 'po_id', {'factory_order': 'id'},
        workspaces=LIFE, permission=('factory_confirmed_orders',), unit='orders', domain='factory')
    add('factory.dispatch', 'factory', 'Factory Orders', 'Dispatch staged Factory orders', factory_dispatch,
        'factory.confirmed_orders', 'factory_dispatch.ready_dispatch_form', 'po_id', {'factory_order': 'id'},
        workspaces=LIFE, permission=('factory_confirmed_orders',), unit='orders', domain='factory')
