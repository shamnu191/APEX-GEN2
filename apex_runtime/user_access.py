"""One shared User Access editor, independent local grants and signed Life saves.

Only explicit touched submodules change. Legacy activity snapshots are retained
per row; labels, broad role flags and raw activity strings never grant access.
"""
from __future__ import annotations

from hashlib import sha256
from importlib import import_module
import json
from uuid import UUID

from flask import current_app, g, has_request_context
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import object_session, lazyload

WORKSPACES = ('healthcare', 'life')


class AccessError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message); self.status_code = status_code


def _parts(workspace=None):
    workspace = workspace or current_app.config.get('APPLICATION_WORKSPACE')
    if workspace not in WORKSPACES:
        workspace = 'life' if current_app.import_name.startswith('SIERRA_LIFE.') else 'healthcare'
    package = 'SIERRA_LIFE.app' if workspace == 'life' else 'SIERRA_HEALTHCARE.app'
    return workspace, package, import_module(package + '.extensions').db, import_module(package + '.core.access_models'), import_module(package + '.core.models')


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def _catalog(workspace=None, *, session=None):
    from apex_runtime.submodule_access import rows
    workspace, package, db, models, core = _parts(workspace)
    # Registry values are cached in code. Only the matrix/editor needs these IDs.
    store = session or db.session
    identities = dict(store.execute(select(models.AccessSubmoduleDefinition.key, models.AccessSubmoduleDefinition.id)).all())
    result = []
    for row in rows(workspace):
        value = dict(row)
        value['id'] = str(identities[value['key']]) if value['key'] in identities else None
        result.append(value)
    return result


def _catalog_digest(catalog):
    return _digest([{k: row[k] for k in ('key', 'view_keys', 'edit_keys', 'legacy_view_keys', 'legacy_edit_keys')} for row in catalog])


def _state(store, user_id, workspace, *, create=False, lock=False):
    local_workspace, package, db, models, core = _parts()
    if create:
        store.execute(insert(models.UserWorkspaceAccessState).values(user_id=int(user_id), workspace=workspace,
            revision=0, applied_revision=0, status='READY').on_conflict_do_nothing(
                constraint='uq_user_workspace_access_user_workspace'))
    stmt = select(models.UserWorkspaceAccessState).where(models.UserWorkspaceAccessState.user_id == int(user_id),
        models.UserWorkspaceAccessState.workspace == workspace).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return store.scalar(stmt)


def local_grants(user, *, session=None, principal=None):
    """One local query, request-scoped cache; never read a peer database."""
    workspace, package, db, models, core = _parts()
    store = session or object_session(user) or db.session
    cache_key = 'submodule_grants_' + workspace + '_' + str(user.id)
    if principal is None and has_request_context():
        principal = getattr(g, 'shared_identity', None)
    use_cache = has_request_context() and session is None
    if use_cache and hasattr(g, cache_key):
        return getattr(g, cache_key)
    values = {}
    statement = select(models.UserSubmoduleGrant).where(models.UserSubmoduleGrant.user_id == int(user.id))
    if workspace == 'life':
        statement = select(models.UserSubmoduleGrant, models.UserWorkspaceAccessState.remote_snapshot).outerjoin(
            models.UserWorkspaceAccessState,
            (models.UserWorkspaceAccessState.user_id == models.UserSubmoduleGrant.user_id)
            & (models.UserWorkspaceAccessState.workspace == 'life')).where(models.UserSubmoduleGrant.user_id == int(user.id))
        records = store.execute(statement)
    else:
        records = ((grant, None) for grant in store.scalars(statement))
    for grant, saved_identity in records:
        capabilities = grant.legacy_capabilities or {}
        if workspace == 'life' and grant.mode == 'LEGACY':
            saved = saved_identity or {}
            signed_legacy = bool(getattr(principal, 'life_legacy_entitled', False)) if principal is not None else None
            # Unverified old Factory grants cannot awaken in background work.
            # A signed current principal may initialize the first evidence, but
            # cannot override a durable dormant-legacy fence.
            legacy = saved.get('legacy_identity_entitled', signed_legacy)
            if not legacy or signed_legacy is False:
                capabilities = {}
        values[grant.definition.key] = {'id': str(grant.id), 'submodule_id': str(grant.submodule_id),
            'mode': grant.mode, 'legacy_capabilities': capabilities}
    if use_cache:
        setattr(g, cache_key, values)
    return values


def remember_life_legacy(store, user, principal, *, state=None):
    """Record signed migration eligibility once without promoting dormant rows."""
    workspace, package, db, models, core = _parts()
    if workspace != 'life' or principal is None:
        return False
    state = state or _state(store, user.id, 'life')
    if state is None:
        state = _state(store, user.id, 'life', create=True)
    snapshot = dict(state.remote_snapshot or {})
    signed = bool(getattr(principal, 'life_legacy_entitled', False))
    previous = snapshot.get('legacy_identity_entitled')
    if previous is None or (previous is True and not signed):
        snapshot['legacy_identity_entitled'] = signed
        state.remote_snapshot = snapshot
        store.info['access_legacy_changed'] = True
        invalidate_user(user.id)
        return True
    return False


def invalidate_user(user_id):
    if has_request_context():
        for prefix in ('workspace_access_', 'user_permission_map_', 'remote_access_', 'submodule_grants_healthcare_',
                       'submodule_grants_life_', 'submodule_effective_healthcare_', 'submodule_effective_life_'):
            g.pop(prefix + str(user_id), None)
    # Quick Modules caches carry a permission fingerprint from current grants.
    # No unrelated user/process cache is invalidated by this operation.


def _local_entitled(user, grants=None, *, principal=None):
    from apex_runtime.submodule_access import effective_capabilities, rows
    workspace, package, db, models, core = _parts()
    if (workspace == 'healthcare' and getattr(user, 'is_admin', False)) or bool(principal and principal.is_admin):
        return True
    grants = local_grants(user, principal=principal) if grants is None else grants
    return any(any(bool(value.get('view') or value.get('edit')) for value in effective_capabilities(row, grants.get(row['key'])).values())
        for row in rows(workspace) if not row.get('protected') and not row.get('self_service'))


def _active(user):
    return bool(user and user.is_active and user.access_status == 'ACTIVE')


def _require_admin(actor):
    workspace, package, db, models, core = _parts()
    if workspace != 'healthcare':
        raise AccessError('Manage the shared user account from the central User Access screen.', 403)
    fresh = db.session.scalar(select(core.User).options(lazyload('*')).where(core.User.id == getattr(actor, 'id', None)).execution_options(populate_existing=True))
    if not fresh or not _active(fresh) or not fresh.is_admin:
        raise AccessError('Only an active Administrator can manage user access.', 403)
    return fresh


def _remote(operation, payload):
    workspace, package, db, models, core = _parts()
    return import_module(package + '.federation.transport').remote_call(operation, payload)


def _access_pair(store):
    # One indexed identity/peer read per transaction. The reviewed pairing
    # service reports the failing direction without exposing connection secrets.
    from apex_runtime.pairing import PairingError, require_local_pair
    try:
        return require_local_pair(store)
    except PairingError as exc:
        error = AccessError(str(exc), exc.status_code)
        error.code = exc.code
        error.details = exc.details
        raise error from exc


def _verified_catalog(workspace, token_ids=None):
    # Old pending operations may predate persisted catalog metadata. A code-owned
    # catalog is safe for displaying a locked pending draft, never for granting it.
    from apex_runtime.submodule_access import rows
    return [dict(row, id=(token_ids or {}).get(row['key'])) for row in rows(workspace)]


def _local_snapshot(user, *, principal=None):
    from apex_runtime.submodule_access import describe_grant, explicit_admin_row
    workspace, package, db, models, core = _parts()
    catalog = _catalog()
    protected = bool(workspace == 'healthcare' and user and user.is_admin) or bool(principal and principal.is_admin)
    grants = local_grants(user, principal=principal) if user else {}
    levels = {row['key']: ({'level': 'edit', 'view': True, 'edit': True, 'mixed': False, 'protected': True}
        if protected and not explicit_admin_row(workspace,row['key']) else describe_grant(row, grants.get(row['key']), workspace)) for row in catalog}
    if protected and 'stock_adjustment.index' in levels and 'stock_adjustment.index' not in grants:
        levels['stock_adjustment.index'] = {'level':'edit', 'view':True, 'edit':True, 'mixed':False}
    state = _state(db.session, user.id, workspace) if user else None
    identity = import_module(package + '.independent.database').database_identity(db.session.connection(), workspace)
    legacy = bool(getattr(principal, 'life_legacy_entitled', getattr(principal, 'is_factory_account', False))) if principal else None
    return {'catalog': catalog, 'catalog_digest': _catalog_digest(catalog), 'levels': levels,
        'grants': grants, 'version': int(state.revision) if state else 0,
        'instance': identity, 'entitled': bool(protected or _local_entitled(user, grants, principal=principal)) if user else False,
        'protected_admin': protected, 'legacy_identity_entitled': legacy,
        'local_user_id': str(user.id) if user else None}


def _central_legacy(user, state):
    stored = (state.remote_snapshot or {}) if state else {}
    if 'legacy_identity_entitled' in stored:
        return bool(stored['legacy_identity_entitled'])
    return bool(user.is_factory_account)


def central_access_state(user, *, bootstrap=True, session=None):
    """Live local grants plus an acknowledged, revision-fenced Life snapshot."""
    workspace, package, db, models, core = _parts()
    if workspace != 'healthcare':
        raise AccessError('The central access state belongs to the login workspace.', 403)
    if not user:
        return {'active': False, 'admin': False, 'healthcare': False, 'life': False}
    store = session or object_session(user) or db.session
    active = _active(user); admin = bool(active and user.is_admin)
    grants = local_grants(user, session=session)
    healthcare = bool(active and (admin or _local_entitled(user, grants)))
    state = _state(store, user.id, 'life')
    legacy = _central_legacy(user, state)
    # One bounded authenticated bootstrap resolves actual legacy Life rights.
    # An unverified Factory flag is never sufficient authorization.
    if state is None and bootstrap and active and legacy and not admin:
        try:
            value = _remote('control/access/entitlements', {'identity_ids': [int(user.id)]})
            remote = value['users'].get(str(user.id))
            if isinstance(remote, dict):
                _cache_remote_snapshot(user.id, {**remote, 'legacy_identity_entitled': legacy})
                state = _state(store, user.id, 'life')
        except Exception as exc:
            current_app.logger.warning('Life access verification pending: user=%s error_type=%s', user.id, type(exc).__name__)
    snapshot = state.remote_snapshot or {} if state else {}
    ready = bool(state and state.status == 'READY' and state.revision == state.applied_revision)
    life = bool(active and (admin or (ready and snapshot.get('entitled'))))
    return {'active': active, 'admin': admin, 'healthcare': healthcare, 'life': life,
        'life_access_revision': int(state.revision) if state else 0,
        'life_access_initialized': state is not None,
        'life_legacy_entitled': legacy,
        'life_access_status': state.status if state else 'UNVERIFIED'}


def local_life_authorized(actor, principal, *, record_legacy=False):
    workspace, package, db, models, core = _parts()
    if workspace != 'life' or not _active(principal) or not actor or not actor.is_active:
        return False
    # Browser login and live authentication need both the legacy evidence
    # and the current local grant revision. Use one fresh read in this
    # transaction, never a value retained from another request.
    if principal.is_admin and not record_legacy:
        return True
    state = _state(db.session, actor.id, 'life')
    if record_legacy:
        remember_life_legacy(db.session, actor, principal, state=state)
    if principal.is_admin:
        return True
    revision = int(state.revision) if state else 0
    if (not getattr(principal, 'life_access', False)
            or getattr(principal, 'life_access_status', 'UNVERIFIED') != 'READY'
            or revision != int(getattr(principal, 'life_access_revision', -1))):
        return False
    return _local_entitled(actor, local_grants(actor, principal=principal), principal=principal)


def _signer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='apex-user-access-matrix-v1')


def _empty_workspace(catalog, *, error=None, protected=False):
    return {'version': 0, 'status': 'UNAVAILABLE' if error else 'READY', 'error': error,
        'writable': not error and not protected, 'protected_admin': protected,
        'levels': {row['key']: {'level': 'none', 'view': False, 'edit': False, 'mixed': False} for row in catalog},
        'pending_operation_id': None, 'retryable': False}


def initial_snapshot():
    """Code-owned new-user editor shell; no permission or peer database reads.

    Only a fresh authenticated snapshot can supply a review token and enable
    the controls. Static definitions keep the approved grouped layout stable
    while the editor is closed and before its explicit verification request.
    """
    from apex_runtime.submodule_access import matrix_catalog, rows
    catalogs = {workspace: [dict(row, id=None) for row in rows(workspace)] for workspace in WORKSPACES}
    workspaces = {workspace: {**_empty_workspace(catalogs[workspace]),
        'status': 'UNVERIFIED', 'writable': False} for workspace in WORKSPACES}
    return {'catalog': matrix_catalog(catalogs), 'workspaces': workspaces,
        'review_token': None, 'target_user_id': None, 'can_edit': False, 'protected_admin': False}


def snapshot(user, actor, *, refresh_remote=True):
    """Fetch one batched local/remote view for this editor, never per checkbox."""
    actor = _require_admin(actor)
    workspace, package, db, models, core = _parts()
    from apex_runtime.submodule_access import matrix_catalog
    actor_id = int(actor.id)
    user_id = int(user.id) if user else None
    protected = bool(user and user.is_admin)
    local = _local_snapshot(user)
    hc_state = _state(db.session, user.id, 'healthcare') if user else None
    healthcare = {**_empty_workspace(local['catalog'], protected=local['protected_admin']),
        'version': int(hc_state.revision) if hc_state else 0, 'levels': local['levels']}
    life_state = _state(db.session, user.id, 'life') if user else None
    cached = dict(life_state.remote_snapshot or {}) if life_state else {}
    life_catalog = cached.get('catalog', [])
    remote = None; error = None
    if refresh_remote and (not life_state or life_state.status != 'PENDING'):
        try:
            _, _, instance, peer = _access_pair(db.session)
            # No source connection/transaction may be held while Life makes its
            # signed callback to Healthcare (small production connection pools).
            _release_control_read(db)
            remote = _remote('control/access/read' if user_id else 'control/access/catalog',
                {'admin_id': actor_id, **({'identity_id': user_id} if user_id else {})})
            if remote.get('instance') != peer:
                raise AccessError('Healthcare expects Sierra Life instance ' + peer
                    + ', but the authenticated Sierra Life connection reports '
                    + str(remote.get('instance') or 'no instance identity')
                    + '. Review the configured connection and pairing; no peer was changed.', 409)
            if remote.get('peer_instance') != instance:
                raise AccessError('Sierra Life recognizes Healthcare instance '
                    + str(remote.get('peer_instance') or 'no peer identity')
                    + ', but the connected Healthcare instance is ' + instance
                    + '. Run the read-only pairing diagnosis and reviewed repair before saving Life access.', 409)
            life_catalog = remote['catalog']
            if user_id:
                _cache_remote_snapshot(user_id, remote)
                life_state = _state(db.session, user_id, 'life')
                cached = dict(life_state.remote_snapshot or {}) if life_state else remote
                remote = cached
        except Exception as exc:
            error = _sync_error(exc, 'verify')
            current_app.logger.warning('Access editor Life read unavailable: user=%s error_type=%s', user_id, type(exc).__name__)
            db.session.rollback()
            life_state = _state(db.session, user_id, 'life') if user_id else None
            remote = None
    elif not refresh_remote and (not life_state or not cached.get('catalog_digest')):
        error = 'Reload Saved Access to verify Sierra Life permissions.'
    if not life_catalog:
        life_catalog = _verified_catalog('life')
    if remote is None:
        remote = cached
    life = {**_empty_workspace(life_catalog, error=error, protected=False),
        'version': int(life_state.revision) if life_state else 0,
        'levels': remote.get('levels', _empty_workspace(life_catalog)['levels'])}
    if life_state and life_state.status in {'PENDING', 'FAILED'}:
        life.update(status=life_state.status, error=life_state.last_error or error,
            writable=life_state.status == 'FAILED' and refresh_remote and not error,
            retryable=life_state.status == 'PENDING')
        if life_state.pending_outbox_id:
            outbox = import_module(package + '.independent.models').IntercompanyOutbox
            pending = db.session.get(outbox, life_state.pending_outbox_id)
            life['pending_operation_id'] = pending.event_id if pending else None
            if pending:
                requested = dict(pending.payload.get('payload', {}).get('changes', {}))
                if life_state.status == 'PENDING':
                    life['error'] = pending.last_error or 'Sierra Life synchronization is pending. Retry this saved operation.'
                    from apex_runtime.submodule_access import describe_grant
                    by_key = {row['key']: row for row in life_catalog}
                    life['levels'] = dict(life['levels'])
                    for key, level in requested.items():
                        if key in by_key:
                            life['levels'][key] = describe_grant(by_key[key], {'mode': level.upper()}, 'life')
                else:
                    # A signed business rejection is terminal for this event.
                    # Keep its intended changes separate from actual saved grants.
                    life['rejected_changes'] = requested
                    life['error'] = (life['error'] or 'Sierra Life rejected the change.') + ' Review the actual saved permissions before submitting a corrected change.'
            elif life_state.status == 'PENDING':
                life['retryable'] = False
                life['error'] = 'The pending access operation is missing. An administrator must review the access outbox; no new Life access has been enabled.'
    if protected:
        healthcare['writable'] = True  # editable_admin_submodules still limits this to Stock Adjustment
    token = {'admin': str(actor_id), 'user': str(user_id) if user_id else None,
        'healthcare': {'version': healthcare['version'], 'catalog': local['catalog_digest']},
        'life': {'version': life['version'], 'applied_version': int(life_state.applied_revision) if life_state else 0,
            'remote_version': int(remote.get('version', 0)), 'identity_generation': remote.get('identity_generation'), 'catalog': remote.get('catalog_digest'),
            'instance': remote.get('instance'), 'writable': bool(life['writable']),
            'keys': [row['key'] for row in life_catalog],
            'definition_ids': {row['key']: row.get('id') for row in life_catalog}}}
    return {'catalog': matrix_catalog({'healthcare': local['catalog'], 'life': life_catalog}),
        'workspaces': {'healthcare': healthcare, 'life': life}, 'review_token': _signer().dumps(token),
        'target_user_id': str(user_id) if user_id else None, 'can_edit': True,
        'editable_admin_submodules': {'life':['flow.quality','stock_adjustment.index'],'healthcare':['stock_adjustment.index']},
        'protected_admin': protected}


def _review(user, actor, payload, *, creating):
    try:
        token = _signer().loads(payload.get('review_token', ''), max_age=3600)
    except (BadSignature, TypeError):
        raise AccessError('Reload User Access before saving; its reviewed permissions have expired.', 409) from None
    if str(token.get('admin')) != str(actor.id) or token.get('user') != (None if creating else str(user.id)):
        raise AccessError('The permission review belongs to another user or administrator.', 403)
    return token


def _changes(payload):
    value = payload.get('changes', {})
    if not isinstance(value, dict) or set(value) - set(WORKSPACES):
        raise AccessError('Choose valid workspace-specific submodule permissions.')
    result = {}
    for workspace in WORKSPACES:
        values = value.get(workspace, {})
        if not isinstance(values, dict) or len(values) > 500:
            raise AccessError('The submodule permission changes are invalid.')
        if any(not isinstance(k, str) or v not in ('none', 'view', 'edit') for k, v in values.items()):
            raise AccessError('Each changed submodule must be No Access, View or Edit.')
        result[workspace] = values
    return result


def _write_grants(store, user, changes, actor, *, workspace=None, default_admin=False):
    workspace, package, db, models, core = _parts(workspace)
    from apex_runtime.submodule_access import rows_by_key, describe_grant
    catalog = rows_by_key(workspace)
    unknown = set(changes) - set(catalog)
    if unknown:
        raise AccessError('One or more selected submodules are not installed in this workspace.', 409)
    definitions = dict(store.execute(select(models.AccessSubmoduleDefinition.key, models.AccessSubmoduleDefinition.id)
        .where(models.AccessSubmoduleDefinition.key.in_(changes))).all()) if changes else {}
    for key in set(changes) - set(definitions):
        value = store.execute(insert(models.AccessSubmoduleDefinition).values(key=key).on_conflict_do_nothing(
            index_elements=['key']).returning(models.AccessSubmoduleDefinition.id)).scalar_one_or_none()
        definitions[key] = value or store.scalar(select(models.AccessSubmoduleDefinition.id).where(models.AccessSubmoduleDefinition.key == key))
    grants = {grant.definition.key: grant for grant in store.scalars(select(models.UserSubmoduleGrant)
        .where(models.UserSubmoduleGrant.user_id == int(user.id), models.UserSubmoduleGrant.submodule_id.in_(definitions.values())).with_for_update(of=models.UserSubmoduleGrant))} if changes else {}
    audit = []
    now = import_module(package + '.core.timezone').utcnow()
    for key, level in changes.items():
        grant = grants.get(key)
        inherited = key == 'stock_adjustment.index' and grant is None and (
            default_admin or (workspace == 'healthcare' and user.is_admin))
        before = describe_grant(catalog[key], {'mode':'EDIT'} if inherited else grant, workspace)
        previous = {'mode': grant.mode, 'legacy_capabilities': grant.legacy_capabilities} if grant else {'mode': 'NONE', 'legacy_capabilities': {}}
        # Choosing a level explicitly clears only that row's legacy overlay;
        # the old snapshot remains in the audit event and old activity table.
        if grant is None:
            grant = models.UserSubmoduleGrant(user_id=user.id, submodule_id=definitions[key]); store.add(grant)
        grant.mode = level.upper(); grant.legacy_capabilities = {}
        grant.updated_by = actor.id; grant.updated_at = now
        audit.append({'submodule_id': str(definitions[key]), 'submodule_key': key,
            'before': before, 'after': describe_grant(catalog[key], grant, workspace), 'previous_grant': previous,
            'effective_capabilities': __import__('apex_runtime.submodule_access', fromlist=['effective_capabilities']).effective_capabilities(catalog[key], grant)})
    store.flush(); invalidate_user(user.id)
    return audit


def _operation_key(value):
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError):
        raise AccessError('A stable Save Access operation identity is required.') from None


def _fingerprint(user_id, payload, *, creating):
    return _digest({'user': str(user_id), 'creating': creating, 'changes': _changes(payload),
        'reason': str(payload.get('change_reason') or '').strip(), 'review_token': payload.get('review_token')})


def committed_create_operation(actor, payload, username, email):
    if not isinstance(payload, dict) or not payload.get('operation_key'):
        return None
    actor = _require_admin(actor)
    workspace, package, db, models, core = _parts()
    key = _operation_key(payload['operation_key'])
    prior = db.session.scalar(select(models.UserAccessOperation).where(models.UserAccessOperation.actor_id == actor.id,
        models.UserAccessOperation.operation_key == key))
    if prior is None:
        return None
    user = db.session.get(core.User, prior.target_user_id)
    if (not user or prior.payload_sha256 != _fingerprint(prior.target_user_id, payload, creating=True)
            or user.username != username or str(user.email or '').casefold() != str(email or '').strip().casefold()):
        raise AccessError('This create operation was already used with different account information. Reload User Access.', 409)
    result = {**dict(prior.result), 'operation_id': str(prior.id), 'replayed': True}
    db.session.rollback()
    return result


def recover_commit(result):
    """Resolve an ambiguous commit using the durable operation in Healthcare only."""
    if not result or not result.get('operation_id'):
        return False
    workspace, package, db, models, core = _parts()
    try:
        db.session.rollback()
        with import_module(package + '.independent.database').new_session(workspace) as store:
            operation = store.get(models.UserAccessOperation, int(result['operation_id']))
            return bool(operation and str(operation.target_user_id) == result['target_user_id']
                and operation.result.get('event_id') == result.get('event_id'))
    except Exception:
        current_app.logger.exception('Access commit verification failed: operation=%s', result['operation_id'])
        return False


def _stage(user, actor, payload, *, creating=False):
    actor = _require_admin(actor)
    workspace, package, db, models, core = _parts()
    if not isinstance(payload, dict):
        raise AccessError('The unified access selection is required.')
    key = _operation_key(payload.get('operation_key'))
    changes = _changes(payload)
    reason = str(payload.get('change_reason') or '').strip()
    if len(reason) > 2000:
        raise AccessError('The access change reason must be 2,000 characters or fewer.')
    fingerprint = _fingerprint(user.id, payload, creating=creating)
    db.session.execute(text('select pg_advisory_xact_lock(hashtext(:key))'),
        {'key': 'user-access-save:' + str(actor.id) + ':' + key})
    prior = db.session.scalar(select(models.UserAccessOperation).where(models.UserAccessOperation.actor_id == actor.id,
        models.UserAccessOperation.operation_key == key))
    if prior:
        if prior.target_user_id != user.id or prior.payload_sha256 != fingerprint:
            raise AccessError('This Save Access operation was already used with different changes.', 409)
        return {**dict(prior.result), 'operation_id': str(prior.id), 'replayed': True}
    token = _review(user, actor, payload, creating=creating)
    # The existing account route owns the identity row; serialize access saves
    # on that same local identity before reading either workspace control row.
    db.session.scalar(select(core.User.id).where(core.User.id == user.id).with_for_update())
    if user.is_admin and (set(changes['healthcare']) - {'stock_adjustment.index'}
                          or set(changes['life']) - {'flow.quality','stock_adjustment.index'}):
        raise AccessError('Administrator role access is protected. Only Stock Adjustment and Sierra Life Quarantine can be changed here.', 403)
    hc = _state(db.session, user.id, 'healthcare', create=True, lock=True)
    life = _state(db.session, user.id, 'life', lock=True)
    local_catalog = _catalog()
    if changes['healthcare'] and (int(token['healthcare']['version']) != int(hc.revision)
            or token['healthcare']['catalog'] != _catalog_digest(local_catalog)):
        raise AccessError('Healthcare permissions changed after review. Reload before saving.', 409)
    if changes['life']:
        if set(changes['life']) - set(token['life'].get('keys', ())):
            raise AccessError('One or more selected submodules are not installed in Sierra Life.', 409)
        if not token['life'].get('writable') or not token['life'].get('instance'):
            raise AccessError('Sierra Life permissions have not been verified. Retry its connection before changing them.', 409)
        if life and life.status == 'PENDING':
            raise AccessError('A Sierra Life access update is still pending. Retry that operation first.', 409)
        if int(token['life']['version']) != (int(life.revision) if life else 0):
            raise AccessError('Sierra Life permissions changed after review. Reload before saving.', 409)
        _, _, _, peer = _access_pair(db.session)
        if peer != token['life']['instance']:
            raise AccessError('The paired Sierra Life database changed after review. Reload Saved Access.', 409)
        signing_key = current_app.config.get('INTERCOMPANY_SIGNING_KEY') or ''
        if len(signing_key) < 32:
            raise AccessError('The intercompany signing key is not configured. Configure the existing shared signing key before saving Life access.', 409)
    hc_changes = _write_grants(db.session, user, changes['healthcare'], actor) if changes['healthcare'] else []
    if changes['healthcare']:
        hc.revision += 1; hc.applied_revision = hc.revision; hc.status = 'READY'; hc.updated_by = actor.id
    event = None
    if changes['life']:
        life = _state(db.session, user.id, 'life', create=True, lock=True)
        legacy = _central_legacy(user, life) if not creating else False
        cached = dict(life.remote_snapshot or {})
        cached['legacy_identity_entitled'] = legacy
        if not cached.get('catalog'):
            cached.update(catalog=_verified_catalog('life', token['life'].get('definition_ids')),
                catalog_digest=token['life']['catalog'], instance=token['life']['instance'],
                version=int(token['life'].get('remote_version', 0)))
        life.remote_snapshot = cached
        life.revision += 1; life.status = 'PENDING'; life.last_error = None; life.updated_by = actor.id
        command = {'admin_id': int(actor.id), 'identity_id': int(user.id), 'revision': int(life.revision),
            'expected_revision': int(token['life'].get('remote_version', 0)), 'catalog_digest': token['life']['catalog'],
            'destination_instance': token['life']['instance'], 'changes': changes['life'], 'reason': reason,
            'legacy_identity_entitled': legacy, 'identity_generation': token['life'].get('identity_generation')}
        from apex_runtime.identity_binding import principal_stamp
        command.update(identity_created_at=principal_stamp(user), admin_created_at=principal_stamp(actor))
        from apex_runtime.access_exchange import enqueue
        event = enqueue(db.session, command, identity_id=user.id, operation_key=key)
        life.pending_outbox_id = event.id
    result = {'operation_id': None, 'target_user_id': str(user.id), 'event_id': event.event_id if event else None,
        'healthcare_status': 'READY', 'life_status': 'PENDING' if event else (life.status if life else 'READY')}
    operation = models.UserAccessOperation(actor_id=actor.id, target_user_id=user.id,
        operation_key=key, payload_sha256=fingerprint, result=dict(result))
    db.session.add(operation); db.session.flush(); result['operation_id'] = str(operation.id); operation.result = dict(result)
    db.session.add(core.AuditEvent(module='admin', action='user_access_saved', actor_id=actor.id,
        entity_type='user', entity_id=user.id, summary='Saved reviewed workspace-specific submodule permissions.',
        event_metadata={'operation_id': operation.id, 'target_user_id': user.id, 'reason': reason,
            'healthcare': {'revision': int(hc.revision), 'changes': hc_changes, 'status': 'READY'},
            'life': {'revision': int(life.revision) if life else 0, 'changes': changes['life'], 'status': result['life_status'],
                'outbox_id': event.id if event else None}}))
    invalidate_user(user.id); db.session.flush()
    return result


def stage_update(user, actor, payload):
    return _stage(user, actor, payload, creating=False)


def stage_create(user, actor, payload):
    return _stage(user, actor, payload, creating=True)


def _sync_error(exc, phase='synchronize'):
    # Only explicit service messages are exposed. SQL/driver exceptions may
    # include connection details, statement parameters, and user information.
    if isinstance(exc, AccessError):
        return str(exc)[:500]
    from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeout
    if isinstance(exc, PoolTimeout):
        return 'Database connections are busy. Retry the same saved access operation when capacity is available.'
    if isinstance(exc, DBAPIError):
        code = getattr(exc.orig, 'sqlstate', None) or getattr(exc.orig, 'pgcode', None)
        if code in {'42P01', '42703', '42704'}:
            return 'Required User Access database objects are missing. Verify and apply the Healthcare and Sierra Life migrations using the existing PRE_DEPLOY process.'
        if code in {'40001', '40P01', '55P03', '57014'}:
            return 'The database operation was interrupted by a concurrent change or timeout. Retry the same saved operation.'
    if phase == 'stage':
        return 'The Healthcare database could not complete the access transaction. Review its database connection, required migrations and server log.'
    if type(exc).__name__ == 'RemoteError':
        message = str(exc)
        if 'authenticated response' in message:
            return 'Sierra Life did not return a signed response. Verify both applications are running the required migrations and share the configured integration key; retry the saved operation.'
        if 'unavailable' in message.lower():
            return 'Sierra Life is unavailable. Check its database/application connection and retry the same saved operation.'
        # This is an authenticated remote error (or an explicit transport check).
        if '://' not in message and '\n' not in message:
            return message[:400]
    return ('Sierra Life permission verification could not complete. Check the application logs and required migrations, then reload Saved Access.' if phase == 'verify' else
            'Sierra Life synchronization could not be verified. Check the application logs and required migrations, then retry the same saved operation.')


def _release_control_read(db):
    # complete_update is called only after the account transaction commits;
    # retries are control-only requests. Do not hold an idle source connection
    # while the destination verifies the responsible shared administrator.
    if db.session.new or db.session.dirty or db.session.deleted:
        raise AccessError('Commit the account changes before synchronizing workspace access.', 409)
    db.session.rollback()


def complete_update(result, actor):
    actor = _require_admin(actor)
    workspace, package, db, models, core = _parts()
    operation = db.session.get(models.UserAccessOperation, int(result['operation_id']))
    if not operation or operation.actor_id != actor.id:
        raise AccessError('The saved access operation is unavailable to this administrator.', 403)
    event = (operation.result or {}).get('event_id')
    target_id, actor_id = int(operation.target_user_id), int(actor.id)
    if event:
        _release_control_read(db)
        from apex_runtime.access_exchange import deliver_event
        delivery = deliver_event(event)
    else:
        delivery = {}
    user = db.session.get(core.User, target_id)
    actor = db.session.get(core.User, actor_id)
    # The acknowledgement already contains the authoritative Life snapshot.
    # A post-commit response never waits for an unrelated remote re-read, even
    # after a signed rejection or a Healthcare-only save. Rejected Life drafts
    # stay visible but require explicit Reload Saved Access before editing.
    matrix = snapshot(user, actor, refresh_remote=False)
    if delivery.get('pending') and matrix['workspaces']['life']['status'] == 'PENDING' and delivery.get('error'):
        matrix['workspaces']['life']['error'] = delivery['error']
    return matrix


def retry_update(user, actor, operation_id=None):
    actor = _require_admin(actor)
    workspace, package, db, models, core = _parts()
    state = _state(db.session, user.id, 'life')
    if not state or state.status != 'PENDING' or not state.pending_outbox_id:
        return snapshot(user, actor)
    integration = import_module(package + '.independent.models')
    row = db.session.get(integration.IntercompanyOutbox, state.pending_outbox_id)
    if not row or (operation_id is not None and str(operation_id) not in (str(row.id), row.event_id)):
        raise AccessError('The pending access operation changed. Reload User Access.', 409)
    target_id, actor_id, event_id = int(user.id), int(actor.id), str(row.event_id)
    _release_control_read(db)
    from apex_runtime.access_exchange import deliver_event
    delivery = deliver_event(event_id)
    matrix = snapshot(db.session.get(core.User, target_id), db.session.get(core.User, actor_id), refresh_remote=False)
    if delivery.get('pending') and matrix['workspaces']['life']['status'] == 'PENDING' and delivery.get('error'):
        matrix['workspaces']['life']['error'] = delivery['error']
    return matrix


def read_life_access(payload, *, catalog_only=False):
    workspace, package, db, models, core = _parts()
    if workspace != 'life':
        raise AccessError('The requested permission snapshot belongs to Sierra Life.', 400)
    _, _, _, peer = _access_pair(db.session)
    _release_control_read(db)
    from_module = import_module(package + '.federation.identity')
    admin_id = int(payload.get('admin_id') or 0); identity_id = int(payload.get('identity_id') or admin_id)
    principals = from_module.remote_identities([admin_id, identity_id])
    admin = principals.get(admin_id); principal = principals.get(identity_id)
    if not admin or not _active(admin) or not admin.is_admin:
        raise PermissionError('An active shared Administrator is required.')
    if not principal:
        raise AccessError('The shared user identity was not found.')
    if catalog_only:
        value = _local_snapshot(None); value['protected_admin'] = False
        value['peer_instance'] = peer
        return value
    checked_actor = import_module(package + '.independent.identity').checked_actor
    _, user = checked_actor(db.session, principal)
    if user and remember_life_legacy(db.session, user, principal):
        db.session.commit()
    value = _local_snapshot(user, principal=principal)
    value['legacy_identity_entitled'] = bool(getattr(principal, 'life_legacy_entitled', principal.is_factory_account))
    value['peer_instance'] = peer
    from apex_runtime.identity_repair import generation
    value['identity_generation'] = generation(db.session, identity_id)
    return value


def life_entitlements(payload):
    workspace, package, db, models, core = _parts()
    if workspace != 'life':
        raise AccessError('The entitlement destination is invalid.', 400)
    identities = payload.get('identity_ids')
    if (not isinstance(identities, list) or len(identities) > 500
            or any(type(value) is not int or value <= 0 for value in identities)):
        raise AccessError('Choose a bounded list of permanent shared User IDs.')
    principals = import_module(package + '.federation.identity').remote_identities(identities)
    mapping = import_module(package + '.independent.models').LifeIdentity
    bindings = {int(row.healthcare_identity_id): row for row in db.session.scalars(select(mapping).where(mapping.healthcare_identity_id.in_(identities)))}
    pairs = {key: row.user_id for key,row in bindings.items()}
    users = {user.id: user for user in db.session.scalars(select(core.User).where(core.User.id.in_(pairs.values())))} if pairs else {}
    # One joined grant query for all requested identities.
    by_user = {user_id: {} for user_id in pairs.values()}
    for grant in db.session.scalars(select(models.UserSubmoduleGrant).where(models.UserSubmoduleGrant.user_id.in_(pairs.values()))):
        by_user[grant.user_id][grant.definition.key] = {'mode': grant.mode, 'legacy_capabilities': grant.legacy_capabilities}
    states = {state.user_id: state for state in db.session.scalars(select(models.UserWorkspaceAccessState).where(
        models.UserWorkspaceAccessState.user_id.in_(pairs.values()), models.UserWorkspaceAccessState.workspace == 'life'))}
    result = {}; remembered = False
    for identity_id in identities:
        principal = principals.get(identity_id); user = users.get(pairs.get(identity_id)); grants = by_user.get(pairs.get(identity_id), {})
        from apex_runtime.identity_binding import binding_problem
        if user and binding_problem(bindings.get(identity_id), user, principal):
            result[str(identity_id)] = {'entitled': False, 'version': 0, 'legacy_identity_entitled': False}
            continue
        legacy = bool(principal and getattr(principal, 'life_legacy_entitled', principal.is_factory_account))
        if not legacy:
            grants = {key: ({**value, 'legacy_capabilities': {}} if value['mode'] == 'LEGACY' else value) for key, value in grants.items()}
        state = states.get(getattr(user, 'id', None))
        if user and principal:
            remembered = remember_life_legacy(db.session, user, principal, state=state) or remembered
        result[str(identity_id)] = {'entitled': bool(principal and (principal.is_admin or (user and _local_entitled(user, grants, principal=principal)))),
            'version': int(state.revision) if state else 0, 'legacy_identity_entitled': legacy}
    if remembered:
        db.session.commit()
    return {'users': result}


def apply_life_command(payload, *, identity_id, event_id, source_instance):
    workspace, package, db, models, core = _parts()
    if workspace != 'life' or int(payload.get('identity_id') or 0) != identity_id:
        raise AccessError('The Life permission command targets another user.', 403)
    principals = import_module(package + '.federation.identity').remote_identities([int(payload.get('admin_id') or 0), identity_id])
    admin = principals.get(int(payload.get('admin_id') or 0)); principal = principals.get(identity_id)
    if not admin or not _active(admin) or not admin.is_admin:
        raise PermissionError('The responsible shared Administrator is no longer authorized.')
    if not principal:
        raise AccessError('The target identity is unavailable.', 403)
    if principal.is_admin and set((payload.get('changes') or {}).keys()) - {'flow.quality','stock_adjustment.index'}:
        raise AccessError('Protected Administrator access may only change Stock Adjustment or Quarantine.', 403)
    if payload.get('destination_instance') != import_module(package + '.independent.database').database_identity(db.session.connection(), workspace):
        raise AccessError('The destination database identity changed.', 409)
    catalog = _catalog()
    if payload.get('catalog_digest') != _catalog_digest(catalog):
        raise AccessError('The Sierra Life submodule catalog changed. Review permissions again.', 409)
    changes = _changes({'changes': {'life': payload.get('changes')}})['life']
    from apex_runtime.identity_binding import check_command_binding
    from apex_runtime.identity_repair import generation, lock_identity
    # Same lock as reviewed retirement; old event payloads cannot cross its fence.
    lock_identity(db.session, identity_id)
    check_command_binding(payload, principal, admin, generation(db.session, identity_id))
    local_actor = import_module(package + '.independent.identity').local_actor
    from apex_runtime.identity_binding import IdentityConflict
    try:
        actor = local_actor(db.session, principal)
    except IdentityConflict as exc:
        raise IdentityConflict(f'Target user {identity_id}: {exc}') from exc
    try:
        administrator = local_actor(db.session, admin)
    except IdentityConflict as exc:
        raise IdentityConflict(f'Reviewing Administrator {admin.id}: {exc} Use tools.admin_identity_repair status for Administrator-specific review.') from exc
    db.session.flush()
    db.session.scalar(select(core.User.id).where(core.User.id == actor.id).with_for_update())
    state = _state(db.session, actor.id, 'life', create=True, lock=True)
    revision = payload.get('revision'); expected = payload.get('expected_revision')
    if type(revision) is not int or type(expected) is not int or revision <= int(state.revision) or expected != int(state.revision):
        raise AccessError('Sierra Life permissions changed after review. Reload before saving.', 409)
    changes_audit = _write_grants(db.session, actor, changes, administrator, default_admin=principal.is_admin)
    state.revision = state.applied_revision = revision; state.status = 'READY'; state.updated_by = administrator.id
    signed_legacy = bool(getattr(principal, 'life_legacy_entitled', False))
    if bool(payload.get('legacy_identity_entitled')) != signed_legacy:
        raise AccessError('The shared legacy entitlement changed. Review permissions again.', 409)
    saved_legacy = (state.remote_snapshot or {}).get('legacy_identity_entitled', signed_legacy)
    state.remote_snapshot = {'legacy_identity_entitled': bool(saved_legacy and signed_legacy)}
    actor.is_factory_account = bool(_local_entitled(actor, local_grants(actor, principal=principal)))
    db.session.add(core.AuditEvent(module='admin', action='central_submodule_access', actor_id=administrator.id,
        entity_type='user', entity_id=actor.id, summary='Applied authorized workspace-specific Life submodule permissions.',
        event_metadata={'central_admin_id': admin.id, 'central_user_id': identity_id, 'source_instance': source_instance,
            'event_id': event_id, 'revision': revision, 'reason': str(payload.get('reason') or ''), 'changes': changes_audit}))
    db.session.flush()
    result = _local_snapshot(actor, principal=principal)
    result['legacy_identity_entitled'] = bool(payload.get('legacy_identity_entitled'))
    result['identity_generation'] = payload.get('identity_generation')
    return result


def apply_life_ack(outbox, result):
    workspace, package, db, models, core = _parts()
    command = outbox.payload['payload']; identity_id = int(command['identity_id'])
    db.session.scalar(select(core.User.id).where(core.User.id == identity_id).with_for_update())
    state = _state(db.session, identity_id, 'life', lock=True)
    if not state or state.pending_outbox_id != outbox.id or state.revision != int(command['revision']):
        raise AccessError('The Life acknowledgement does not match the pending access revision.', 409)
    if result.get('ok') is True:
        if (type(result.get('version')) is not int or result['version'] != int(state.revision)
                or result.get('instance') != command['destination_instance']
                or result.get('catalog_digest') != command['catalog_digest']
                or result.get('identity_generation') != command.get('identity_generation')
                or not isinstance(result.get('levels'), dict)
                or not isinstance(result.get('catalog'), list)
                or _catalog_digest(result['catalog']) != command['catalog_digest']
                or not str(result.get('local_user_id') or '').isdecimal()
                or not isinstance(result.get('entitled'), bool)
                or any(result['levels'].get(key, {}).get('level') != level for key, level in command['changes'].items())):
            raise AccessError('The Sierra Life acknowledgement does not match the reviewed permissions, database or revision. Retry the original operation.', 409)
        state.remote_snapshot = {**result, 'legacy_identity_entitled': bool(command.get('legacy_identity_entitled'))}
        state.applied_revision = state.revision; state.status = 'READY'; state.last_error = None
        state.pending_outbox_id = None
        user = db.session.get(core.User, identity_id)
        user.is_factory_account = bool(result.get('entitled'))  # Compatibility metadata only.
    elif result.get('ok') is False:
        state.status = 'FAILED'; state.last_error = str(result.get('error') or 'Sierra Life rejected this access update.')[:2000]
    else:
        raise AccessError('The Sierra Life acknowledgement has no valid result. Retry the original operation.', 409)
    db.session.add(core.AuditEvent(module='admin', action='life_access_acknowledged', actor_id=command['admin_id'],
        entity_type='user', entity_id=identity_id, summary='Received the authoritative Life access synchronization result.',
        event_metadata={'revision': state.revision, 'outbox_id': outbox.id, 'workspace': 'life', 'status': state.status,
            'error': state.last_error, 'operation_event_id': outbox.event_id}))
    invalidate_user(identity_id); db.session.flush()


def _cache_remote_snapshot(user_id, remote):
    """Persist only a verified control snapshot in its own local transaction."""
    workspace, package, db, models, core = _parts()
    if workspace != 'healthcare':
        raise AccessError('Only the shared identity workspace caches acknowledged Life access.', 403)
    database = import_module(package + '.independent.database')
    with database.new_session('healthcare') as store:
        user = store.scalar(select(core.User).options(lazyload('*')).where(core.User.id == int(user_id)).with_for_update(of=core.User))
        if not user:
            raise AccessError('The shared identity no longer exists.', 409)
        state = _state(store, user_id, 'life', create=True, lock=True)
        if state.status == 'PENDING':
            store.rollback(); return
        legacy = _central_legacy(user, state)
        if int(remote.get('version', 0)) < int(state.applied_revision):
            store.rollback(); return
        state.remote_snapshot = {**(state.remote_snapshot or {}), **remote, 'legacy_identity_entitled': legacy}
        if state.status != 'FAILED':
            state.revision = state.applied_revision = int(remote.get('version', 0))
            state.status = 'READY'; state.last_error = None
            user.is_factory_account = bool(remote.get('entitled'))
        store.commit()
    invalidate_user(user_id)


def central_access_states(users, *, session=None):
    """Bounded batch for signed identity lookups; no per-user remote requests."""
    workspace, package, db, models, core = _parts()
    if workspace != 'healthcare':
        raise AccessError('The central identity snapshot belongs to Healthcare.', 403)
    users = list(users)
    if not users:
        return {}
    store = session or object_session(users[0]) or db.session
    ids = [int(user.id) for user in users]
    by_user = {identity: {} for identity in ids}
    for grant in store.scalars(select(models.UserSubmoduleGrant).where(models.UserSubmoduleGrant.user_id.in_(ids))):
        by_user[grant.user_id][grant.definition.key] = {'mode': grant.mode, 'legacy_capabilities': grant.legacy_capabilities}
    states = {state.user_id: state for state in store.scalars(select(models.UserWorkspaceAccessState).where(
        models.UserWorkspaceAccessState.user_id.in_(ids), models.UserWorkspaceAccessState.workspace == 'life'))}
    result = {}
    for user in users:
        state = states.get(user.id); snapshot = (state.remote_snapshot or {}) if state else {}
        active = _active(user); admin = bool(active and user.is_admin)
        ready = bool(state and state.status == 'READY' and state.revision == state.applied_revision)
        result[user.id] = {'active': active, 'admin': admin,
            'healthcare': bool(active and (admin or _local_entitled(user, by_user[user.id]))),
            'life': bool(active and (admin or (ready and snapshot.get('entitled')))),
            'life_access_revision': int(state.revision) if state else 0,
            'life_access_initialized': state is not None,
            'life_legacy_entitled': _central_legacy(user, state),
            'life_access_status': state.status if state else 'UNVERIFIED'}
    return result


def summaries(users, actor=None):
    """User-register counts from two bounded local queries, no peer calls."""
    if actor is not None:
        _require_admin(actor)
    workspace, package, db, models, core = _parts()
    from apex_runtime.submodule_access import rows, describe_grant
    users = list(users); ids = [int(user.id) for user in users]
    if not ids:
        return {}
    grants = {identity: {} for identity in ids}
    for grant in db.session.scalars(select(models.UserSubmoduleGrant).where(models.UserSubmoduleGrant.user_id.in_(ids))):
        grants[grant.user_id][grant.definition.key] = {'mode': grant.mode, 'legacy_capabilities': grant.legacy_capabilities}
    life = {state.user_id: state for state in db.session.scalars(select(models.UserWorkspaceAccessState).where(
        models.UserWorkspaceAccessState.user_id.in_(ids), models.UserWorkspaceAccessState.workspace == 'life'))}
    catalog = rows('healthcare'); result = {}
    for user in users:
        levels = {row['key']: describe_grant(row, grants[user.id].get(row['key']), 'healthcare') for row in catalog}
        state = life.get(user.id); snapshot = (state.remote_snapshot or {}) if state else {}
        remote_levels = snapshot.get('levels')
        result[user.id] = {'healthcare_count': len(catalog) if user.is_admin else sum(bool(value['view']) for value in levels.values()),
            'life_count': sum(bool(value['view']) for value in remote_levels.values()) if isinstance(remote_levels, dict) else None,
            'life_status': state.status if state else 'UNVERIFIED', 'healthcare_levels': levels}
    return result
