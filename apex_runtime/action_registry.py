"""Workspace-local, authorized projections of existing human responsibilities.

Providers own the canonical query, action unit and destination. Direct module
filters and bounded committed-source reconciliation reuse those queries. The
Notification bell and reminders read only indexed existing Notification state.
This module contains no database/session globals and never writes or commits.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
import json
import re
from threading import RLock

from flask import abort, g, has_request_context, request
from sqlalchemy import String, cast, func, select, text


@dataclass(frozen=True)
class ActionProvider:
    id: str
    workspaces: tuple[str, ...]
    module_id: str
    module: str
    action: str
    icon: str
    permission_keys: tuple[str, ...]
    query: object
    endpoint: str | tuple[str, ...]
    record_endpoint: str | tuple[str, ...]
    record_argument: str
    targets: dict[str, str]
    params: dict = field(default_factory=dict)
    record_params: dict = field(default_factory=dict)
    unit: str = 'records'
    completion: str = 'The authorized source workflow no longer satisfies its pending predicate.'
    domain: str = 'business'
    destination_predicates: dict = field(default_factory=dict)


_PROVIDERS = {}
_INSTALLED = False
_REGISTRY_LOCK = RLock()


def register(provider):
    """Register a business provider once; every registered surface discovers it."""
    if not isinstance(provider, ActionProvider) or not re.fullmatch(r'[a-z][a-z0-9_.-]{1,100}', provider.id):
        raise ValueError('An action provider requires a stable technical identity.')
    with _REGISTRY_LOCK:
        if provider.id in _PROVIDERS and _PROVIDERS[provider.id] != provider:
            raise ValueError('The action provider identity is already registered.')
        _PROVIDERS[provider.id] = provider


def providers():
    global _INSTALLED
    with _REGISTRY_LOCK:
        if not _INSTALLED:
            from apex_runtime.action_providers import register_defaults
            previous = dict(_PROVIDERS)
            try:
                register_defaults(register)
            except Exception:
                _PROVIDERS.clear()
                _PROVIDERS.update(previous)
                raise
            _INSTALLED = True
        return tuple(_PROVIDERS.values())


class Context:
    def __init__(self, user, workspace, source_roots=None):
        if workspace not in ('healthcare', 'life'):
            raise PermissionError('Choose an authorized workspace.')
        self.user = user
        self.source_roots = source_roots or {}
        self.workspace = workspace
        self.package = 'SIERRA_HEALTHCARE' if workspace == 'healthcare' else 'SIERRA_LIFE'
        self.modules = {}
        self.memo = {}
        self.plans = {}
        self.building = 0
        self.db = self.module('extensions').db
        self.security = self.module('core.security')
        self.url_for = self.module('core.workspaces').workspace_url_for

    def source_ids(self, kind):
        """None for ordinary queues; an explicit bounded set for event updates."""
        return self.source_roots.get(kind)

    def module(self, name):
        if name not in self.modules:
            self.modules[name] = import_module(self.package + '.app.' + name)
        return self.modules[name]

    def permitted(self, key, action='edit'):
        permission = self.security.module_permissions(self.user, key)
        return bool(permission.view and (action == 'view' or permission.edit))

    def cached(self, key, factory):
        if key not in self.memo:
            self.memo[key] = factory()
        return self.memo[key]

    def endpoint_allowed(self, endpoint):
        if isinstance(endpoint, tuple):
            return any(self.endpoint_allowed(candidate) for candidate in endpoint)
        from apex_runtime.submodule_access import endpoint_access
        return endpoint_access(self.user, self.workspace, endpoint, method='GET')

    def resolve_endpoint(self, endpoint):
        if isinstance(endpoint, tuple):
            return next(candidate for candidate in endpoint if self.endpoint_allowed(candidate))
        return endpoint

    def execute(self, statement, domain='business'):
        if domain == 'factory' and self.workspace == 'life':
            # Life's ORM ownership fence positively selects customer Factory
            # demand for this server-owned, SELECT-only projection.
            statement = statement.execution_options(apex_factory_action_read=True)
        return self.db.session.execute(statement)

    def query(self, provider):
        if provider.id not in self.plans:
            self.building += 1
            try:
                if not self.endpoint_allowed(provider.endpoint) or not self.endpoint_allowed(provider.record_endpoint):
                    self.plans[provider.id] = None
                else:
                    from apex_runtime.submodule_access import endpoint_context
                    with endpoint_context(self.workspace, self.resolve_endpoint(provider.endpoint)):
                        if provider.domain == 'factory' and self.workspace == 'life':
                            # Retain the separate positive Factory ownership
                            # fence while building its canonical source query.
                            with self.module('independent.ownership').factory_projection_query():
                                from .action_factory import has_bounded_factory_sources
                                self.plans[provider.id] = (provider.query(self)
                                    if has_bounded_factory_sources(self, provider) else None)
                        else:
                            self.plans[provider.id] = provider.query(self)
            finally:
                self.building -= 1
        return self.plans[provider.id]

    def optimize_read(self):
        # These short, frequently refreshed aggregate projections do not benefit
        # from PostgreSQL's expensive per-query LLVM compilation. This setting
        # belongs only to the current transaction and expires on its rollback;
        # it changes no database-wide setting or business record.
        if not self.memo.get('projection_read_optimized'):
            self.db.session.execute(text('SET LOCAL jit = off'))
            self.memo['projection_read_optimized'] = True

    def active(self):
        user = self.user
        return bool(getattr(user, 'is_authenticated', False) and getattr(user, 'is_active', False)
            and getattr(user, 'access_status', None) == 'ACTIVE' and not getattr(user, 'must_change_password', False))


def context(user, workspace=None):
    if workspace is None:
        # The actual app/DB owns this value, never a browser query parameter.
        from flask import current_app
        workspace = current_app.config.get('APEX_WORKSPACE')
        if workspace not in ('healthcare', 'life'):
            workspace = 'life' if current_app.import_name.startswith('SIERRA_LIFE') else 'healthcare'
    key = ('action_projection', workspace, int(user.id))
    contexts = getattr(g, '_action_projection_contexts', None)
    if contexts is None:
        contexts = g._action_projection_contexts = {}
    if key not in contexts:
        contexts[key] = Context(user, workspace)
    result = contexts[key]
    if result.module('independent.database').target() != workspace:
        raise PermissionError('Action data belongs to another workspace.')
    return result


def identity(ctx):
    principal = getattr(g, 'shared_identity', ctx.user)
    return {'user_id': str(principal.id), 'workspace': ctx.workspace}


def _revision(count, identifier, stamp):
    return sha256(json.dumps([int(count), str(identifier or ''), str(stamp or '')], separators=(',', ':')).encode()).hexdigest()[:24]


def _selected(ctx, action_id):
    if action_id == 'stock_adjustment.approval' and not ctx.module('modules.stock_adjustment.services').reviewer(ctx.user):
        raise PermissionError('Stock Adjustment approval requires administrator Edit access.')
    provider = next((p for p in providers() if p.id == action_id and ctx.workspace in p.workspaces), None)
    if provider is None:
        raise LookupError('This action category is unavailable in the active workspace.')
    query = ctx.query(provider) if ctx.active() else None
    if query is None:
        raise PermissionError('This action category is not authorized for your account.')
    return provider, query


def records(user, action_id, *, page=1, per_page=10, workspace=None):
    ctx = context(user, workspace)
    provider, query = _selected(ctx, action_id)
    ctx.optimize_read()
    page = max(1, int(page)); per_page = min(25, max(1, int(per_page)))
    # The action unit is the provider identity even when a future provider
    # joins several source/history rows. PostgreSQL DISTINCT ON keeps details
    # and pagination reconciled with the summary's COUNT(DISTINCT id).
    source = query.order_by(None).order_by(query.selected_columns.id,
        query.selected_columns.stamp.desc().nulls_last()).distinct(query.selected_columns.id).subquery('action_details')
    aggregate = ctx.execute(select(func.count().label('count'), func.max(source.c.id).label('last_id'),
        func.max(cast(source.c.stamp, String)).label('stamp')).select_from(source), provider.domain).mappings().one()
    total = int(aggregate['count']); pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)
    result = []
    for row in ctx.execute(select(source).order_by(source.c.id.desc()).limit(per_page).offset((page - 1) * per_page), provider.domain).mappings():
        value = {key: row[key] for key in ('reference', 'status', 'responsible')}
        value.update(id=str(row['id']), action_id=f'{ctx.workspace}:{provider.id}:{row["id"]}:{row["cycle"] or "1"}',
            url=ctx.url_for(ctx.resolve_endpoint(provider.record_endpoint), **{provider.record_argument: row['navigation_id']}, **provider.record_params, action_required=provider.id),
            record_id=str(row['navigation_id']))
        result.append(value)
    return {'ok': True, **identity(ctx), 'action_id': action_id, 'total': total, 'page': page,
        'pages': pages, 'per_page': per_page, 'unit': provider.unit, 'records': result,
        'revision': _revision(total, aggregate['last_id'], aggregate['stamp'])}


def filter_statement(statement, user, entity, column, *, action_id=None, workspace=None):
    """Apply the provider's exact authorized work set before list pagination."""
    action_id = action_id if action_id is not None else (request.args.get('action_required') if has_request_context() else None)
    if not action_id:
        return statement
    ctx = context(user, workspace)
    if ctx.building:
        return statement
    try:
        provider, query = _selected(ctx, str(action_id))
    except LookupError:
        abort(404)
    except PermissionError:
        abort(403)
    projection = provider.targets.get(entity)
    if projection is None:
        abort(400, description='This action filter belongs to another business queue.')
    ctx.optimize_read()
    if entity in provider.destination_predicates:
        # Some existing queues already expose the canonical provider source.
        # Reuse the provider's own predicate over that projection so nested
        # copies of its named CTE graph cannot collide or repeat source scans.
        return statement.where(provider.destination_predicates[entity](ctx, statement.selected_columns))
    rows = query.order_by(None).subquery('authorized_action_filter')
    return statement.where(column.in_(select(rows.c[projection])))


def reminder_settings(user, *, workspace=None):
    ctx = context(user, workspace)
    value = ctx.module('core.presentation_preferences').read(user, 'delivery_request_alert', 'interval')
    minutes = value.get('minutes', 5)
    if minutes is None and user.is_admin:
        minutes = None
    elif type(minutes) is not int or not 1 <= minutes <= 10:
        minutes = 5
    version = value.get('version', 0)
    return {'ok': True, **identity(ctx), 'minutes': minutes,
        'version': version if type(version) is int and version >= 0 else 0, 'can_disable': bool(user.is_admin)}


def save_reminder_settings(user, *, minutes, expected_version, workspace=None):
    ctx = context(user, workspace)
    User = ctx.module('core.models').User
    owner = ctx.db.session.get(User, int(user.id), populate_existing=True)
    if owner is None or not owner.is_active or owner.access_status != 'ACTIVE' or owner.must_change_password:
        raise PermissionError('An active account in the current workspace is required.')
    if minutes == 'never':
        minutes = None
    if minutes is None:
        if not owner.is_admin:
            raise PermissionError('Only an administrator may select Never for their own reminders.')
    elif type(minutes) is not int or not 1 <= minutes <= 10:
        raise ValueError('Choose a whole reminder interval from 1 to 10 minutes.')
    if isinstance(expected_version, str) and re.fullmatch(r'[0-9]{1,19}', expected_version):
        expected_version = int(expected_version)
    ctx.module('core.presentation_preferences').save(owner, 'delivery_request_alert', 'interval',
        {'minutes': minutes}, expected_version)
    return reminder_settings(owner, workspace=ctx.workspace)


def destination(statement, entity, column, user=None):
    """Apply a registered projection to a reusable source-query boundary.

    Query builders are also called as subqueries by other workflows. Only the
    entity declared by the selected provider is constrained; the destination's
    outer query still intersects the exact registered source identities.
    """
    from .notification_projection import current_projection
    if current_projection() is not None or not has_request_context() or not request.args.get('action_required'):
        return statement
    if user is None:
        from flask_login import current_user
        user = current_user
    ctx = context(user)
    if ctx.building:
        return statement
    try:
        provider, _ = _selected(ctx, request.args['action_required'])
    except LookupError:
        abort(404)
    except PermissionError:
        abort(403)
    if entity not in provider.targets:
        return statement
    return filter_statement(statement, user, entity, column, workspace=ctx.workspace)


def destination_union(statement, branches, kind_column, id_column, user=None):
    """Constrain a heterogeneous queue to the provider's exact entity and kind."""
    from .notification_projection import current_projection
    if current_projection() is not None or not has_request_context() or not request.args.get('action_required'):
        return statement
    if user is None:
        from flask_login import current_user
        user = current_user
    ctx = context(user)
    if ctx.building:
        return statement
    try:
        provider, _ = _selected(ctx, request.args['action_required'])
    except LookupError:
        abort(404)
    except PermissionError:
        abort(403)
    for entity, kind in branches.items():
        if entity in provider.targets:
            return filter_statement(statement.where(kind_column == kind), user, entity, id_column)
    abort(400, description='This Action Required category belongs to another queue.')
