"""Indexed notification action state, updated with the owning business commit.

The bell and reminders read only existing Notification rows. Canonical business
queries are confined to bounded source changes or explicit maintenance batches;
reading a page, opening the bell, acknowledging a message and reading a count
never reconcile or scan operational modules.
"""
from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace
from datetime import datetime, timezone
from sqlalchemy import String, case, cast
from sqlalchemy.orm import load_only
from hashlib import sha256
from importlib import import_module
import json
import os

from flask import current_app, g, has_request_context
from sqlalchemy import and_, func, literal, or_, select, text, true, union_all, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import lazyload

from .action_registry import Context, providers, identity, reminder_settings
from .notification_projection import projection, Recipient, source_id_predicate

ROOT_TABLES = {
    'damage_samples': 'damage_sample_requests',
    'stock_adjustment': 'stock_adjustment_requests', 'life_dr':'flow_delivery_request','life_qa':'flow_batch',
    'task': 'tasks', 'drq': 'delivery_requests', 'po': 'purchase_orders',
    'shipment': 'shipments', 'incoming_shipment': 'incoming_shipment_handovers', 'inbound': 'inbound_receipt_lines',
    'inventory': 'inventory_receipts', 'invoice': 'invoices',
    'asn': 'asn_booking_headers', 'booking': 'operations_bookings',
    'draft': 'auto_allocation_drafts', 'sales_approval': 'sales_order_approvals',
    'sales_change': 'operations_order_lines', 'access': 'users',
}
BRIDGE = os.getenv('APEX_ROLLOUT_STAGE','').strip().lower()=='bridge'


def signal_bridge(session, payload):
    # The first compatibility release runs on the unchanged 0336 schema.
    # If 0337 triggers already exist PostgreSQL coalesces the identical hint.
    if BRIDGE:
        session.execute(text("SELECT pg_notify('apex_actions_0337',:value)"),dict(value=payload))


DATE_PROVIDERS = frozenset(('procurement.etd', 'shipments.confirm', 'inventory.expired'))


def _workspace():
    return 'life' if current_app.import_name.startswith('SIERRA_LIFE') else 'healthcare'


def module(name, workspace=None):
    package = 'SIERRA_LIFE' if (workspace or _workspace()) == 'life' else 'SIERRA_HEALTHCARE'
    return import_module(package + '.app.' + name)


def provider_root(provider):
    key = provider.id
    if key == 'flow.quarantine':return 'life_qa','id'
    if key == 'flow.dispatch_request':return 'life_dr','id'
    if key == 'damage_samples.approval':return 'damage_samples','id'
    if key == 'stock_adjustment.approval':return 'stock_adjustment','id'
    if key.startswith('tasks.'): return 'task', 'id'
    if key.startswith('delivery_requests.'): return 'drq', 'id'
    if key.startswith(('procurement.', 'ready.', 'factory.')) or key == 'warehouse.local_receive':
        return 'po', 'parent_id' if ('parent_id' in provider.targets.values() or key in ('ready.dispatch', 'ready.review')) else 'id'
    if key in ('shipments.confirm', 'warehouse.receive'): return 'shipment', 'id'
    if key == 'warehouse.incoming_life': return 'incoming_shipment', 'id'
    if key == 'inventory.allocate': return 'inbound', 'id'
    if key.startswith('inventory.'): return 'inventory', 'id'
    if key.startswith('invoices.'): return 'invoice', 'id'
    if key.startswith('asn.'): return 'asn', 'id'
    if key == 'bookings.delivery': return 'booking', 'id'
    if key == 'auto_allocation.drafts': return 'draft', 'id'
    if key == 'sales.approval': return 'sales_approval', 'id'
    if key == 'sales.changes': return 'sales_change', 'parent_id'
    if key == 'admin.access_requests': return 'access', 'id'
    raise ValueError('No authoritative notification source is registered for ' + key)


def _catalog(workspace):
    return {p.id: p for p in providers() if workspace in p.workspaces}


def _active(user):
    return bool(user and user.is_authenticated and user.is_active and user.access_status == 'ACTIVE'
                and not user.must_change_password)


def _clear_authorization(user):
    from .user_access import invalidate_user
    invalidate_user(user.id)
    g.pop('sales_profile_' + str(user.id), None)


def _visible_catalog(user, workspace):
    if not _active(user): raise PermissionError('An active authenticated account is required.')
    ctx = Context(user, workspace)
    if ctx.module('independent.database').target() != workspace:
        raise PermissionError('Notifications belong to another workspace.')
    # Endpoint policy metadata and request-cached grants are small. No provider
    # query is built or executed on this path.
    available = {key: p for key, p in _catalog(workspace).items()
        if ctx.endpoint_allowed(p.endpoint) and ctx.endpoint_allowed(p.record_endpoint)}
    # A retained inventory history can be visible after review rights
    # are revoked. Never expose its old pending actions to View-only users.
    if 'damage_samples.approval' in available and not ctx.module('modules.damage_samples.services').grants(user)['edit']:
        available.pop('damage_samples.approval')
    if 'stock_adjustment.approval' in available and not ctx.module(
            'modules.stock_adjustment.services').reviewer(user):
        available.pop('stock_adjustment.approval')
    return ctx, available


def _revision(rows):
    return sha256(json.dumps(rows, default=str, separators=(',', ':')).encode()).hexdigest()[:24]


def acknowledgement_scope(user, workspace=None, visible=None):
    """Apply exactly the same recipient, workspace and provider grants as the feed."""
    ctx, catalog = visible or _visible_catalog(user, workspace or _workspace())
    N = ctx.module('modules.notifications.models').Notification
    scope = ctx.module('modules.notifications.workspace_scope').notification_workspace_predicate(user)
    return and_(N.recipient_user_id == user.id, scope,
                N.action_provider.in_(tuple(catalog)), N.action_pending==true())


def in_bell(N):
    """Acknowledgement applies to this occurrence only. Reopened work can reuse its ID."""
    return or_(N.is_read.is_(False), N.read_at.is_(None), N.read_at < N.action_updated_at)


def acknowledgement_statement(N):
    """PostgreSQL evaluates the occurrence boundary on the locked row."""
    return select(N, in_bell(N)).options(load_only(
        N.id, N.source_id, N.target_action, N.action_provider, N.task_id, N.task_message_id,
        N.source_type, N.category, N.is_read, N.notification_type))


def signal_acknowledgement(session, user):
    # The projection trigger watches business changes only. This hint carries
    # no business event or alert and PostgreSQL releases it on outer COMMIT.
    session.execute(text("SELECT pg_notify('apex_actions_0337', :hint)"),
                    dict(hint='a:' + str(int(user.id))))


def clear_bell(user, boundary=None):
    """Acknowledge all authorized pages in a single recipient-scoped UPDATE."""
    from datetime import datetime, timezone, timedelta
    ctx, catalog = _visible_catalog(user, _workspace())
    N = ctx.module('modules.notifications.models').Notification
    session = ctx.db.session
    conditions = [acknowledgement_scope(user, visible=(ctx, catalog)), in_bell(N),
                  N.target_action != 'SALES_PO_NEW']
    if boundary is not None:
        if not isinstance(boundary, dict) or any(boundary.get(k) != v for k, v in identity(ctx).items()):
            raise PermissionError('Notification account or workspace changed.')
        try:
            limit = int(boundary['through_id'])
            stamp = int(boundary['as_of'])
            if not (0 <= limit < 2**63 and 0 < stamp < 2**53):
                raise ValueError
            cutoff = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=stamp)
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError('Reload the notifications and try again.') from None
        # Do not clear work created or reactivated after the displayed snapshot,
        # including on a double click or retry after a lost response.
        conditions.extend([N.id <= limit, func.coalesce(N.action_updated_at, N.created_at) <= cutoff])
    lock_acknowledgements(user)
    changed = session.execute(update(N).where(*conditions).values(
        is_read=True, read_at=func.statement_timestamp()).execution_options(synchronize_session=False))
    updated = int(changed.rowcount or 0)
    if updated:
        signal_acknowledgement(session, user)
    result = count_payload(user)
    session.commit()
    return dict(result, updated=updated, all_read=True, unread_count=result['bell_count'],
                unread_version=result['as_of'])


def unread_snapshot(user, workspace=None, visible=None):
    ctx, catalog = visible or _visible_catalog(user, workspace or _workspace())
    N = ctx.module('modules.notifications.models').Notification
    # Use the database's statement time to reject late responses across workers.
    # No clock comparisons with a user's browser are required.
    total, stamp = ctx.db.session.execute(select(func.count(N.id), func.statement_timestamp()).where(
        in_bell(N), acknowledgement_scope(user, visible=(ctx, catalog)))).one()
    return {"unread_count": int(total), "unread_version": int(stamp.timestamp()*1000000)}


def lock_acknowledgements(user):
    # Only explicit acknowledgements for the same recipient serialize. The
    # normal count endpoint has no write or locking side effects.
    ctx, _ = _visible_catalog(user, _workspace())
    User = ctx.module('core.models').User
    ctx.db.session.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()


def count_payload(user, workspace=None):
    workspace = workspace or _workspace()
    ctx, catalog = _visible_catalog(user, workspace)
    N = ctx.module('modules.notifications.models').Notification
    from .task_inbox import summary
    n,last,stamp,unseen,observed,inbox = ctx.db.session.execute(select(
        func.count(N.id), func.max(N.id), cast(func.max(N.action_updated_at), String),
        func.count(N.id).filter(in_bell(N)), func.statement_timestamp(), summary(workspace, user))
        .where(N.recipient_user_id==user.id,N.action_pending==true(),
               N.action_provider.in_(tuple(catalog)))).one()
    # Checkpoints for newly granted historical work can run in parallel. Never
    # hide already-authorized current actions just because backfill is pending.
    ready = user.notification_actions_reconciled_at is not None
    return {'ok': True, **identity(ctx), 'ready': ready, 'pending_count':int(n),
            'bell_count':int(unseen), 'through_id':str(last or 0),
            'task_count':int(inbox[0]), 'task_updated':inbox[1],
            'as_of':int(observed.timestamp()*1000000),
            'revision':_revision([n,last,stamp,ready,unseen])}


def feed_statement(user, view='actions', group=None, workspace=None):
    workspace = workspace or _workspace()
    ctx, catalog = _visible_catalog(user, workspace)
    N = ctx.module('modules.notifications.models').Notification
    stmt = select(N).where(N.recipient_user_id == user.id)
    if view in ('actions','activity'):  # old activity bookmarks show pending work
        stmt = stmt.where(N.action_pending == true(), N.action_provider.in_(tuple(catalog)))
        if group:
            if group not in catalog: raise PermissionError('This notification group is unavailable.')
            stmt = stmt.where(N.action_provider == group)
        stmt = stmt.order_by(N.action_updated_at.desc(), N.id.desc())
    else:
        raise ValueError('Choose Action Required.')
    return stmt, ctx, catalog


def notification_links(row, user, workspace=None):
    workspace = workspace or _workspace()
    ctx = Context(user, workspace)
    if row.action_provider:
        p = _catalog(workspace).get(row.action_provider)
        if not p or not ctx.endpoint_allowed(p.endpoint) or not ctx.endpoint_allowed(p.record_endpoint):
            raise PermissionError('This notification destination is no longer authorized.')
        if not row.source_id or row.source_id < 0:
            # An incomplete historical link may open only the authorized queue.
            queue = ctx.url_for(ctx.resolve_endpoint(p.endpoint), **p.params, action_required=p.id)
            return queue, queue
        return (ctx.url_for(ctx.resolve_endpoint(p.record_endpoint),
            **{p.record_argument: int(row.source_id)}, **p.record_params, action_required=p.id),
            ctx.url_for(ctx.resolve_endpoint(p.endpoint), **p.params, action_required=p.id))
    target = ctx.module('modules.notifications.targets').notification_target_url
    from .notification_feed import module_url
    destination = ctx.module('modules.notifications.workspace_scope').notification_destination_workspace(row) or workspace
    return (target(target_action=row.target_action, source_id=row.source_id, task_id=row.task_id,
        task_message_id=row.task_message_id, external=False, workspace=destination), module_url(row, user))


def pending_page(stmt, page, *, workspace=None, feed_size=None):
    """Page an already authorized statement. Never hydrate the event history or related documents."""
    workspace = workspace or _workspace()
    N = module('modules.notifications.models', workspace).Notification
    session = module('extensions', workspace).db.session
    size = (module('core.list_pagination', workspace).list_size() if feed_size is None
            else min(25, max(1, int(feed_size))))
    count_source = stmt.with_only_columns(N.id).order_by(None).subquery()
    total = int(session.scalar(select(func.count()).select_from(count_source)))
    pages = max(1, (total + size - 1) // size)
    page = max(1, int(page))
    if page > pages:
        page = 1 if feed_size is None else pages
    # Keep sentinel dates in PostgreSQL. Only dates representable in both UTC and
    # Riyadh may cross the driver boundary for display. Never change stored dates.
    created = case((N.created_at.between(datetime(1, 1, 2, tzinfo=timezone.utc),
                                        datetime(9999, 12, 30, tzinfo=timezone.utc)), N.created_at))
    fields = [N.id, N.title, N.message, N.reference, N.category, N.notification_type,
              N.event_key, created.label('created_at'), in_bell(N).label('in_bell'),
              N.source_type, N.source_id]
    if feed_size is not None:
        fields.extend([N.presentation_type, N.target_action, N.action_identity, N.action_provider,
                       N.action_pending, N.is_read, cast(N.action_updated_at, String).label('action_updated_at')])
    query = stmt.with_only_columns(*fields).limit(size).offset((page - 1) * size)
    rows = [SimpleNamespace(**data) for data in session.execute(query).mappings()] if total else []
    if workspace == 'healthcare':
        _receipt_labels(session, rows)
    return module('core.pagination', workspace).Page(rows, page, size, total)


def _receipt_labels(session, rows):
    """Resolve exact typed receipt references once for this page, including missing links."""
    inventory = [r for r in rows if r.source_type == 'INVENTORY' and (r.source_id or 0) > 0]
    if not inventory:
        return
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as R
    from SIERRA_HEALTHCARE.app.core.reference_presentation import reference_text, replace_reference
    refs = dict(session.execute(select(R.id, R.inventory_ref).where(
        R.id.in_({r.source_id for r in inventory}))).all())
    for row in inventory:
        stored = refs.get(row.source_id)
        if stored:
            visible = reference_text(stored, record_type='inventory')
            for attr in ('title', 'message', 'reference'):
                setattr(row, attr, replace_reference(getattr(row, attr), stored, visible))


def feed_payload(user, *, view='actions', group=None, page=1, per_page=10, workspace=None, bell_only=False):
    if view=='activity': view='actions'
    stmt, ctx, _catalogue = feed_statement(user, view, group, workspace)
    if bell_only:
        stmt = stmt.where(in_bell(ctx.module('modules.notifications.models').Notification))
    result = pending_page(stmt, page, workspace=ctx.workspace, feed_size=per_page)
    total, page, pages, per_page, rows = result.total, result.page, result.pages, result.per_page, result.items
    records = []
    for row in rows:
        try:
            _target, destination = notification_links(row, user, ctx.workspace)
        except PermissionError:
            destination = None
        records.append({'id': str(row.id), 'title': row.title,
            'message': row.message,
            'reference': row.reference,
            'created_at': row.created_at.isoformat() if row.created_at else None, 'is_read': not row.in_bell,
            'presentation_type': row.presentation_type, 'category': row.category,
            'url': ctx.url_for('notifications.open_notification', notification_id=row.id),
            'read_url': None if row.target_action == 'SALES_PO_NEW' else ctx.url_for('notifications.mark_read', notification_id=row.id),
            'module_url': destination, 'action_id': row.action_identity,
            'group_id': row.action_provider, 'pending': bool(row.action_pending), 'actor_name': None})
    return {'ok': True, **identity(ctx), 'ready': user.notification_actions_reconciled_at is not None, 'view': view, 'total': total, 'page': page,
        'pages': pages, 'per_page': per_page, 'records': records,
        'revision': _revision([(row.id, row.action_pending, row.action_updated_at, row.is_read) for row in rows])}


def _source_metadata(provider):
    root, _ = provider_root(provider)
    if provider.id == 'procurement.proposal':
        return 'FACTORY_QUANTITY_PROPOSAL', 'PROCUREMENT', 'PROCUREMENT_ACTION', 'FACTORY_QUANTITY_PROPOSAL'
    if provider.id == 'procurement.cancellation':
        return 'PURCHASE_ORDER', 'PROCUREMENT', 'PROCUREMENT_ACTION', 'PROCUREMENT_CANCELLATION_REVIEW'
    if provider.id == 'procurement.shortfall':
        return 'PURCHASE_ORDER', 'PROCUREMENT', 'PROCUREMENT_ACTION', 'PROCUREMENT_SHORTFALL'
    return {
        'task': ('TASK', 'TASK', 'TASK_ASSIGNMENT', 'TASK_DETAIL'),
        'drq': ('DELIVERY_REQUEST', 'DELIVERY_REQUEST', 'DELIVERY_REQUEST', {
            'delivery_requests.asn':'DELIVERY_ASN_REQUEST',
            'delivery_requests.sales':'DELIVERY_REQUESTER_REVIEW', 'delivery_requests.approval':'DELIVERY_FIRST_APPROVAL',
            'delivery_requests.warehouse':'DELIVERY_WAREHOUSE_REVIEW'}.get(provider.id, 'BOOKING_DETAIL')),
        'po': ('PURCHASE_ORDER', 'PROCUREMENT', 'PROCUREMENT_ACTION', 'FACTORY_ORDER' if provider.domain == 'factory' else 'PROCUREMENT_ORDER'),
        'shipment': ('SHIPMENT', 'WAREHOUSE' if provider.id == 'warehouse.receive' else 'SHIPMENT', 'WAREHOUSE_RECEIVING', 'WAREHOUSE_RECEIPT' if provider.id == 'warehouse.receive' else 'SHIPMENT_STATUS'),
        # The provider and source root qualify this handover identity; the
        # existing broad Shipment category needs no new notification enum.
        'incoming_shipment': ('SHIPMENT', 'WAREHOUSE', 'WAREHOUSE_RECEIVING', 'NOTIFICATION_ACTION'),
        'inbound': ('WAREHOUSE_RECEIPT', 'WAREHOUSE', 'WAREHOUSE_RECEIVING', 'PENDING_ALLOCATION'),
        'life_dr': ('FACTORY_DISPATCH_REQUEST','WAREHOUSE','WAREHOUSE_RECEIVING','NOTIFICATION_ACTION'),
        'life_qa': ('INVENTORY','INVENTORY','OPERATIONS_ACTION','NOTIFICATION_ACTION'),
        'damage_samples': ('INVENTORY','INVENTORY','OPERATIONS_ACTION','NOTIFICATION_ACTION'),
        'stock_adjustment': ('INVENTORY','INVENTORY','OPERATIONS_ACTION','NOTIFICATION_ACTION'),
        'inventory': ('INVENTORY', 'INVENTORY', 'OPERATIONS_ACTION', 'INVENTORY_DETAIL'),
        'invoice': ('OPERATIONS', 'OPERATIONS', 'OPERATIONS_ACTION', 'NOTIFICATION_ACTION'),
        'asn': ('BOOKING', 'BOOKING', 'OPERATIONS_ACTION', 'NOTIFICATION_ACTION'),
        'booking': ('BOOKING', 'BOOKING', 'OPERATIONS_ACTION', 'BOOKING_DETAIL'),
        'draft': ('OPERATIONS', 'OPERATIONS', 'OPERATIONS_ACTION', 'NOTIFICATION_ACTION'),
        'sales_approval': ('SALES_ORDER_REQUEST', 'OPERATIONS', 'OPERATIONS_ACTION', 'SALES_ORDER_APPROVAL'),
        'sales_change': ('OPERATIONS', 'OPERATIONS', 'OPERATIONS_ACTION', 'SALES_LINE_CHANGE'),
        'access': ('SYSTEM', 'SYSTEM', 'SYSTEM', 'NOTIFICATION_ACTION'),
    }[root]


def _action_digest(provider_id, source_id, cycle):
    raw = [provider_id, str(source_id), str(cycle or 1)]
    return sha256(json.dumps(raw, separators=(',', ':')).encode()).hexdigest()


def _action_identity(provider, row):
    return provider.id + ':' + _action_digest(provider.id, row['id'], row['cycle'])


def asn_response_hint(source_id, cycle):
    # Opaque invalidation key only. Access and responses are always rechecked.
    return str(int(_action_digest('delivery_requests.asn', source_id, cycle), 16))


def _apply_rows(ctx, provider, source_ids, rows, existing=None):
    N = ctx.module('modules.notifications.models').Notification
    root, projection_column = provider_root(provider)
    stamp = ctx.module('core.timezone').utcnow()
    desired = {_action_identity(provider, row): row for row in rows}
    if existing is None:
        existing = dict(ctx.db.session.execute(select(N.action_identity, N.id).where(
            N.recipient_user_id == ctx.user.id, N.action_provider == provider.id,
            source_id_predicate(N.action_parent_id, source_ids), N.action_pending == true())).all())
    removed = set(existing) - set(desired)
    changes = len(removed)
    if removed:
        ctx.db.session.execute(update(N).where(N.id.in_([existing[key] for key in removed])).values(
            action_pending=False, action_resolved_at=stamp, action_updated_at=stamp))
    source_type, category, notification_type, target_action = _source_metadata(provider)
    for key in sorted(set(desired) - set(existing)):
        row = desired[key]; parent_id = int(row.get(projection_column, row['id']))
        reference = str(row['reference'] or '')[:64] or None
        values = dict(action_identity=key, action_provider=provider.id,
            action_unit_id=int(row['id']), action_parent_id=parent_id, action_pending=True,
            action_updated_at=stamp, action_resolved_at=None)
        # Reactivate the permanent identity first, even if a new event arrived
        # while it was resolved. Otherwise adopt an actual existing actionable
        # event where its source and
        # recipient match. Its text, timestamp, event identity and read state
        # remain untouched. Separate line responsibilities get separate notices.
        candidate = ctx.db.session.scalar(select(N.id).where(
            N.recipient_user_id == ctx.user.id,
            or_(N.action_identity == key, and_(N.action_provider.is_(None),
                N.source_type == source_type, N.source_id == int(row['navigation_id']),
                N.target_action == target_action, N.presentation_type == 'ACTION_REQUIRED')))
            .order_by((N.action_identity == key).desc().nulls_last(), N.created_at.desc(), N.id.desc())
            .limit(1).with_for_update())
        if candidate is not None:
            ctx.db.session.execute(update(N).where(N.id == candidate).values(**values))
        else:
            statement = insert(N).values(**values, recipient_user_id=int(ctx.user.id),
                notification_type=notification_type, category=category, presentation_type='ACTION_REQUIRED',
                title=provider.action[:160], message=str(row['status'] or provider.action)[:2000],
                reference=reference, source_type=source_type, source_id=int(row['navigation_id']),
                target_action=target_action, task_id=int(row['id']) if root == 'task' else None,
                event_key='pending-action:v1:' + sha256(key.encode()).hexdigest(), is_read=False, created_at=stamp)
            ctx.db.session.execute(statement.on_conflict_do_update(
                index_elements=['recipient_user_id', 'action_identity'],
                index_where=N.action_identity.is_not(None), set_=values))
        changes += 1
    if changes:
        if provider.id == 'delivery_requests.asn':
            # A recipient-only invalidation. No request data travels on the channel.
            token = '0'
            if changes == 1 and len(removed) == 1:
                digest = str(next(iter(removed))).rsplit(':', 1)[-1]
                if len(digest) == 64 and all(c in '0123456789abcdef' for c in digest):
                    token = str(int(digest, 16))
            ctx.db.session.execute(text("SELECT pg_notify('apex_actions_0337',:hint || txid_current())"),
                dict(hint=f'q:{int(ctx.user.id)}:{token}:'))
        if root=='stock_adjustment' and not ctx.db.session.info.get('adjustment_backfill'):
            # PostgreSQL coalesces the same requester's own reviewer hint.
            for parent in source_ids:
                ctx.db.session.execute(text("SELECT pg_notify('apex_actions_0337',:hint || txid_current())"),
                    dict(hint=f's:{int(ctx.user.id)}:{int(parent)}:'))
        signal_bridge(ctx.db.session,'a:'+str(ctx.user.id))
        ctx.db.session.info['notification_state_changed'] = True
    return changes


def _project_provider(ctx, provider, ids):
    root, field = provider_root(provider)
    query = ctx.query(provider) if ctx.active() else None
    if query is None: return []
    column = query.selected_columns.get(field)
    if column is None: raise ValueError('Missing notification source projection for ' + provider.id)
    query = query.where(source_id_predicate(column, ids)).order_by(None)
    from .notification_projection import bound_stock_sources
    query = bound_stock_sources(query, ctx)
    return list(ctx.execute(query, provider.domain).mappings())


def reconcile_sources(user, roots, *, workspace=None, provider_ids=None):
    """Reconcile exact source IDs, without commit, email, or cross-DB writes."""
    workspace = workspace or _workspace()
    changes = 0
    permission_cache = {}
    for root, all_ids in roots.items():
        values = sorted({int(value) for value in all_ids if value is not None and int(value) > 0})
        selected = [p for p in _catalog(workspace).values() if provider_root(p)[0] == root
            and (provider_ids is None or p.id in provider_ids)]
        if not selected: continue
        for offset in range(0, len(values), 250):
            ids = tuple(values[offset:offset + 250])
            if not ids: continue
            _clear_authorization(user)
            with projection(workspace, user, {root: ids}, cache=permission_cache) as scope:
                access = module('core.workspaces', workspace).access_state(user)
                actor = Recipient(user, access, workspace)
                scope.user = actor
                ctx = Context(actor, workspace, {root: ids})
                ctx.optimize_read()
                N = ctx.module('modules.notifications.models').Notification
                existing = defaultdict(dict)
                for pkey, action_key, row_id in ctx.db.session.execute(select(
                        N.action_provider, N.action_identity, N.id).where(
                        N.recipient_user_id == user.id, N.action_provider.in_([p.id for p in selected]),
                        source_id_predicate(N.action_parent_id, ids), N.action_pending == true())):
                    existing[pkey][action_key] = row_id
                if root == 'invoice':
                    # Every Healthcare stage shares one materialized, source-ID
                    # bounded register. One SQL statement evaluates that graph
                    # once, rather than once per possible stage/provider.
                    branches = []
                    for provider in selected:
                        query = ctx.query(provider) if ctx.active() else None
                        if query is not None:
                            branches.append(query.add_columns(literal(provider.id).label('provider_key'))
                                .where(source_id_predicate(query.selected_columns.id, ids)).order_by(None))
                    grouped = defaultdict(list)
                    if branches:
                        statement = union_all(*branches) if len(branches) > 1 else branches[0]
                        for row in ctx.execute(statement).mappings():
                            grouped[row['provider_key']].append(row)
                    for provider in selected:
                        changes += _apply_rows(ctx, provider, ids, grouped[provider.id], existing[provider.id])
                else:
                    for provider in selected:
                        rows = _project_provider(ctx, provider, ids)
                        changes += _apply_rows(ctx, provider, ids, rows, existing[provider.id])
    return changes


def install_pending_notifications(app):
    from .notification_changes import install_change_capture
    install_change_capture(app)

    @app.after_request
    def pending_notification_commit_header(response):
        if getattr(g, 'notification_state_committed', False):
            response.headers['X-APEX-Notifications-Changed'] = '1'
        return response


def reconcile_pending_batch(*, workspace=None, source_limit=100, user_limit=1, include_dates=False):
    """Commit one bounded, resumable maintenance batch in the owning database.

    Run from deployment/maintenance, never a request. The existing User JSON
    cursor records a high-water ID for each source, so interruption resumes the
    same finite pass. New business commits reconcile their own sources. A daily
    bounded pass handles due-date predicates that can change without a write.
    This function deliberately creates no email event and commits only its own
    Notification state plus the account checkpoint.
    """
    if has_request_context():
        raise RuntimeError('Notification reconciliation is a maintenance operation, not a request operation.')
    workspace = workspace or _workspace()
    source_limit = max(1, min(500, int(source_limit)))
    user_limit = max(1, min(20, int(user_limit)))
    db = module('extensions', workspace).db
    session = db.session()
    if session.new or session.dirty or session.deleted:
        raise RuntimeError('Finish the owning business transaction before notification maintenance.')
    User = module('core.models', workspace).User
    N = module('modules.notifications.models', workspace).Notification
    now = module('core.timezone', workspace).utcnow()
    day = module('core.timezone', workspace).business_today().isoformat()
    from .notification_changes import GUARD
    if session.info.get(GUARD):
        raise RuntimeError('Notification reconciliation is already running in this session.')
    session.info[GUARD] = True
    session.info['adjustment_backfill'] = True
    processed = changes = completed = 0
    selected_users = []
    try:
        needs_history = User.notification_actions_reconciled_at.is_(None)
        needs_dates = and_(User.is_active.is_(True), User.access_status == 'ACTIVE',
            func.coalesce(User.notification_actions_cursor['date_completed'].astext, '') != day)
        # Upgrade the two additional Life action roots with a resumable,
        # per-account pass. Existing users already have a 0336 history marker.
        predicate = or_(needs_history, needs_dates) if include_dates else needs_history
        if workspace=='life':
            predicate=or_(predicate,func.coalesce(User.notification_actions_cursor['life_0337'].astext,'')!='done')
        # Lock users before the projection lock. An in-flight permission change
        # owns its User row first too. Only non-key checkpoint fields change.
        # FOR NO KEY UPDATE still excludes a second writer, while allowing
        # an in-flight ASN notification to verify its recipient FK (KEY SHARE)
        # before releasing the projection lock this job is waiting for.
        users = session.scalars(select(User).options(lazyload('*')).where(predicate)
            .order_by(User.notification_actions_reconciled_at.is_not(None), User.id)
            .limit(user_limit).with_for_update(key_share=True,skip_locked=True)).all()
        if users:
            session.execute(text('SELECT pg_advisory_xact_lock(250055, 1)'))
        for user in users:
            selected_users.append(int(user.id))
            history = user.notification_actions_reconciled_at is None
            _clear_authorization(user)
            with projection(workspace, user, {'access': (int(user.id),)}) as policy_scope:
                access = module('core.workspaces', workspace).access_state(user)
                actor = Recipient(user, access, workspace)
                policy_scope.user = actor
                catalogue = _visible_catalog(actor, workspace)[1] if _active(actor) else {}
            provider_ids = set(catalogue) if history else set(catalogue) & DATE_PROVIDERS
            if workspace=='life' and (user.notification_actions_cursor or {}).get('life_0337')!='done':
                provider_ids.update(set(catalogue) & {'flow.quarantine','flow.dispatch_request','inventory.allocate'})
            roots = sorted({provider_root(p)[0] for p in catalogue.values() if p.id in provider_ids})
            signature = _revision(sorted(provider_ids))
            saved = dict(user.notification_actions_cursor or {})
            cursor = dict(saved.get('history' if history else 'date') or {})
            if cursor.get('version') != 1 or cursor.get('providers') != signature or (not history and cursor.get('day') != day):
                cursor = {'version': 1, 'providers': signature, 'day': day, 'root': 0, 'after': 0, 'high_water': {}}
            if not _active(actor):
                changed = session.execute(update(N).where(N.recipient_user_id == user.id,
                    N.action_pending == true()).values(action_pending=False,
                    action_resolved_at=now, action_updated_at=now)).rowcount or 0
                changes += changed
                cursor['root'] = len(roots)
            while int(cursor['root']) < len(roots) and processed < source_limit:
                root = roots[int(cursor['root'])]
                table = db.metadata.tables[ROOT_TABLES[root]]
                if root not in cursor['high_water']:
                    cursor['high_water'][root] = int(session.scalar(select(func.max(table.c.id))) or 0)
                upper = int(cursor['high_water'][root])
                remaining = source_limit - processed
                source_ids = select(table.c.id).where(table.c.id > int(cursor['after']), table.c.id <= upper)
                if root == 'task':
                    assignment = db.metadata.tables['task_assignments']
                    assigned = select(assignment.c.task_id).where(assignment.c.user_id == user.id,
                        assignment.c.removed_at.is_(None))
                    source_ids = source_ids.where(or_(table.c.created_by_user_id == user.id,
                        table.c.id.in_(assigned)), table.c.status.in_(('OPEN', 'IN_PROGRESS', 'RESOLVED')))
                ids = list(session.scalars(source_ids.order_by(table.c.id).limit(remaining)))
                if ids:
                    changes += reconcile_sources(user, {root: ids}, workspace=workspace, provider_ids=provider_ids)
                    processed += len(ids)
                    cursor['after'] = int(ids[-1])
                if not ids or len(ids) < remaining or int(cursor['after']) >= upper:
                    # A previously recorded source may have been physically
                    # deleted before upgrade. Resolve that exact missing-source
                    # history without reclassifying or deleting the event.
                    keys = [p.id for p in catalogue.values() if provider_root(p)[0] == root
                        and (provider_ids is None or p.id in provider_ids)]
                    changed = session.execute(update(N).where(N.recipient_user_id == user.id,
                        N.action_provider.in_(keys), N.action_pending == true(),
                        ~select(table.c.id).where(table.c.id == N.action_parent_id).exists())
                        .values(action_pending=False, action_resolved_at=now, action_updated_at=now)).rowcount or 0
                    changes += changed
                    cursor['root'] = int(cursor['root']) + 1
                    cursor['after'] = 0
            saved['history' if history else 'date'] = cursor
            if int(cursor['root']) >= len(roots):
                if history:
                    user.notification_actions_reconciled_at = now
                    signal_bridge(session,'a:'+str(user.id))
                if workspace=='life':
                    saved['life_0337']='done'
                saved['date_completed'] = day
                completed += 1
            user.notification_actions_cursor = saved
        if changes:
            session.info['notification_state_changed'] = True
        session.commit()
        # Complete means no outstanding account checkpoint. Locked concurrent
        # work remains visible in this count and cannot be mistaken for done.
        pending = int(session.scalar(select(func.count(User.id)).where(predicate)))
        session.rollback()
        return {'ok': True, 'workspace': workspace, 'complete': pending == 0,
            'remaining_users': pending, 'users': selected_users, 'completed_users': completed,
            'sources': processed, 'changes': changes, 'source_limit': source_limit}
    except Exception:
        session.rollback()
        raise
    finally:
        session.info.pop('adjustment_backfill',None)
        session.info.pop(GUARD, None)
