"""Explicit reciprocal pairing diagnostics and reviewed, local-only repairs.

No operation here moves Factory history or changes a database UUID. A repair is
an administrator-reviewed compare-and-set on each local peer row, delivered to
Life through the existing authenticated transport. The durable operation UUID
makes a lost acknowledgement safe to retry. PostgreSQL remains authoritative.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import hmac
from importlib import import_module
import json
import secrets
from uuid import UUID, uuid4

from flask import current_app
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

PROTOCOL = 'pairing-repair-v1'
WORKSPACES = ('healthcare', 'life')
LABELS = {'healthcare': 'Sierra Healthcare', 'life': 'Sierra Life'}


class PairingError(ValueError):
    def __init__(self, message, code='pairing_invalid', status_code=409, details=None):
        super().__init__(message)
        self.code, self.status_code = code, status_code
        self.details = details or {}


def _parts():
    from apex_runtime.shipment_exchange import _modules
    return _modules()


def _store(store):
    return store() if hasattr(store, 'registry') and callable(store) else store


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def _digest(value):
    return sha256(_canonical(value)).hexdigest()


def _uuid(value, label):
    try:
        normalized = str(UUID(str(value)))
        if not isinstance(value, str) or normalized != value:
            raise ValueError()
        return normalized
    except (ValueError, TypeError, AttributeError):
        raise PairingError(f'{label} is missing or is not a canonical permanent UUID. No identity was changed.',
                           'identity_invalid') from None


def _sign(value):
    key = current_app.config.get('INTERCOMPANY_SIGNING_KEY', '')
    if not isinstance(key, str) or len(key) < 32 or key.startswith('KEEP_YOUR_EXISTING_') or 'CHANGE_ME' in key.upper():
        raise PairingError('INTERCOMPANY_SIGNING_KEY is missing or is a placeholder. Restore the existing signing key; do not rotate it to repair pairing.',
                           'event_signing_unavailable', 503)
    return hmac.new(key.encode(), b'apex-pairing-review-v1\n' + _canonical(value), sha256).hexdigest()


def _connection():
    """Bind a reviewed plan to its configured connection without revealing it."""
    url = make_url(current_app.config['SQLALCHEMY_DATABASE_URI'])
    return {'configured_database': url.database,
            'connection_fingerprint': _digest({'host': url.host, 'port': url.port or 5432,
                                               'database': url.database, 'role': url.username})}


def require_local_pair(store, *, fresh=False):
    """One indexed query per transaction scope, locking against re-pairing.

    There is no process-wide permission/pair cache. A commit or rollback always
    causes the next call to read the authoritative row again.
    """
    workspace, package, db, models, integration = _parts()
    destination = 'life' if workspace == 'healthcare' else 'healthcare'
    store = _store(store)
    transaction = store.get_transaction()
    nested = store.get_nested_transaction()
    cached = store.info.get('apex_pairing_transaction')
    if (not fresh and transaction is not None and cached and len(cached) == 3
            and cached[0] is transaction and cached[1] is nested):
        return cached[2]
    try:
        row = store.execute(text('''SELECT i.workspace, i.instance_id::text AS instance,
            (SELECT p.instance_id FROM public.intercompany_peers p WHERE p.workspace=:peer FOR SHARE NOWAIT) AS peer
            FROM public.apex_database_identity i WHERE i.id=1'''), {'peer': destination}).mappings().one_or_none()
    except DBAPIError as exc:
        if (getattr(exc.orig, 'sqlstate', None) or getattr(exc.orig, 'pgcode', None)) == '55P03':
            raise PairingError('The database pairing is currently being updated. Retry the original access operation after the reviewed repair completes.', 'pairing_busy') from exc
        raise
    if not row:
        raise PairingError(f'{LABELS[workspace]} has no permanent database identity row. Verify its migration history and connection; do not generate a replacement UUID.', 'identity_missing')
    if row['workspace'] != workspace:
        raise PairingError(f'{LABELS[workspace]} is connected to a database owned by {row["workspace"]}. Correct the configured connection; no permissions were saved.', 'workspace_owner_mismatch')
    instance = _uuid(row['instance'], LABELS[workspace] + ' database identity')
    if not row['peer']:
        raise PairingError(f'{LABELS[workspace]} database {instance} has no {LABELS[destination]} peer record. Run pairing diagnostics and apply a reviewed pairing-only repair; the Factory transition is not required.', 'peer_missing')
    peer = _uuid(row['peer'], LABELS[workspace] + ' peer identity')
    if peer == instance:
        raise PairingError(f'{LABELS[workspace]} peer incorrectly points to its own database UUID {instance}. Review the reciprocal pairing before saving Sierra Life access.', 'peer_is_self')
    value = (workspace, destination, instance, peer)
    # A savepoint rollback releases locks acquired after that savepoint.
    # Include its identity so an outer transaction cannot reuse an unlocked
    # pairing snapshot after a nested commit/rollback boundary.
    store.info['apex_pairing_transaction'] = (store.get_transaction(), store.get_nested_transaction(), value)
    return value


def local_snapshot(store=None):
    """Small metadata-only snapshot; never runs a business register query."""
    workspace, package, db, models, integration = _parts()
    store = _store(store or db.session)
    row = store.execute(text('''SELECT current_database() AS database, i.workspace,
        i.instance_id::text AS instance,
        COALESCE((SELECT jsonb_object_agg(p.workspace, jsonb_build_object(
          'instance',p.instance_id,'paired_at',to_char(p.paired_at AT TIME ZONE 'UTC',
          'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))) FROM public.intercompany_peers p), '{}'::jsonb) AS peers
        FROM public.apex_database_identity i WHERE i.id=1''')).mappings().one_or_none()
    if not row:
        raise PairingError(f'{LABELS[workspace]} has no permanent identity row. Check this database before using a pairing repair.', 'identity_missing')
    result = dict(row)
    result.update(_connection())
    result['configured_workspace'] = workspace
    result['schema'] = 1
    result['repair_schema_ready'] = bool(store.scalar(text("SELECT to_regclass('public.intercompany_pairing_operations') IS NOT NULL")))
    return result


def _validate_snapshot(value, expected):
    if not isinstance(value, dict) or value.get('configured_workspace') != expected or value.get('workspace') != expected:
        actual = value.get('workspace') if isinstance(value, dict) else 'unknown'
        raise PairingError(f'{LABELS[expected]} reports workspace owner {actual}; the connection does not belong to the expected workspace.', 'workspace_owner_mismatch')
    _uuid(value.get('instance'), LABELS[expected] + ' database identity')
    if value.get('database') != value.get('configured_database'):
        raise PairingError(f'{LABELS[expected]} opened database {value.get("database")} but its configuration names {value.get("configured_database")}. Correct the connection before repair.', 'database_target_mismatch')
    if not isinstance(value.get('peers'), dict) or set(value['peers']) - ({'life'} if expected == 'healthcare' else {'healthcare'}):
        raise PairingError(f'{LABELS[expected]} contains unexpected peer workspace records. Review these records; none were overwritten.', 'unexpected_peer_workspace')
    if not value.get('repair_schema_ready'):
        raise PairingError(f'{LABELS[expected]} is missing the reviewed pairing-operation schema. Run its packaged forward migration first.', 'repair_schema_missing', 503)


def _peer(snapshot):
    destination = 'life' if snapshot['workspace'] == 'healthcare' else 'healthcare'
    return (snapshot.get('peers') or {}).get(destination)


def _stable(snapshot):
    return {key: snapshot[key] for key in ('workspace', 'instance', 'database', 'configured_database',
                                          'connection_fingerprint', 'peers')}


def _history_conflicts(store, instance, peer):
    """Indexed, bounded evidence queries used only during an explicit review.

    A typo in an unused peer can be corrected. References to another actual
    database cannot be silently reassigned to the newly configured database.
    """
    workspace, package, db, models, integration = _parts()
    # B-tree range probes skip all correctly paired history. A NOT EQUAL scan
    # would inspect a complete matching ledger when no conflict exists.
    def probe(table, column, allowed):
        allowed = sorted(set(allowed))
        names = ['boundary_' + str(i) for i in range(len(allowed))]
        conditions = [f'{column} < :{names[0]}']
        conditions.extend(f'{column} > :{names[i]} AND {column} < :{names[i+1]}'
                          for i in range(len(names)-1))
        conditions.append(f'{column} > :{names[-1]}')
        branches = [f'(SELECT id::text AS id, {column} AS instance FROM {table} WHERE {condition} ORDER BY {column} LIMIT 1)'
                    for condition in conditions]
        return 'SELECT * FROM (' + ' UNION ALL '.join(branches) + ') candidates LIMIT 1', dict(zip(names, allowed))
    queries = [(name, *probe(name, column, allowed)) for name, column, allowed in (
        ('intercompany_mappings', 'origin_instance', (instance, peer)),
        ('intercompany_inbox', 'source_instance', (peer,)),
        ('intercompany_outbox', "(payload->>'destination_instance')", (peer,)),
    )]
    if workspace == 'life':
        queries.append(('life_factory_cutover', '''SELECT id::text AS id, source_instance AS instance
          FROM life_factory_cutover WHERE source_instance<>:peer LIMIT 1''', {'peer': peer}))
    problems = []
    for name, statement, parameters in queries:
        row = store.execute(text(statement), parameters).mappings().first()
        if row:
            problems.append({'table': name, 'record_id': row['id'], 'referenced_instance': row['instance']})
    return problems


def _active_admin(admin_id, *, expected_instance=None):
    workspace, package, db, models, integration = _parts()
    if not isinstance(admin_id, str) or not admin_id.isdecimal() or not 0 < int(admin_id) <= 9223372036854775807:
        raise PairingError('Supply the permanent BIGINT ID of the reviewing active Healthcare Administrator.', 'admin_required', 403)
    core = import_module(package + '.core.models')
    if workspace == 'healthcare':
        row = db.session.execute(select(core.User.id, core.User.is_admin, core.User.is_active,
            core.User.access_status).where(core.User.id == int(admin_id))).mappings().first()
        valid = bool(row and row['is_admin'] and row['is_active'] and row['access_status'] == 'ACTIVE')
    else:
        # This works before pairing is repaired: the existing service HMAC
        # authenticates the call, and the returned permanent source is checked.
        response = import_module(package + '.federation.transport').remote_call('identity/users', {'ids': [int(admin_id)]})
        if response.get('instance') != expected_instance:
            raise PairingError('The authenticated central Administrator response belongs to a different Healthcare database.', 'administrator_source_mismatch', 403)
        row = next((v for v in response.get('users', []) if str(v.get('id')) == admin_id), None)
        valid = bool(row and row.get('is_admin') and row.get('is_active') and row.get('access_status') == 'ACTIVE')
    if not valid:
        raise PairingError('Pairing repair requires an existing active Healthcare Administrator. No account or permissions were created.', 'admin_required', 403)
    return int(admin_id) if workspace == 'healthcare' else None


def status_response(payload):
    """Transport-authenticated status with independent event-signing proof."""
    challenge = payload.get('challenge')
    if not isinstance(challenge, str) or len(challenge) != 64 or any(c not in '0123456789abcdef' for c in challenge):
        raise PairingError('Invalid pairing diagnostic challenge.', 'challenge_invalid', 400)
    value = local_snapshot()
    if payload.get('history_for'):
        peer = _uuid(payload['history_for'], 'Reviewed opposite database identity')
        workspace, package, db, models, integration = _parts()
        db.session.execute(text("SET LOCAL statement_timeout = '10s'"))
        value['history_conflicts'] = _history_conflicts(db.session, value['instance'], peer)
    signed = {'protocol': PROTOCOL, 'challenge': challenge, 'snapshot': value}
    return {**signed, 'proof': _sign(signed)}


def _remote_snapshot(*, history_for=None):
    workspace, package, db, models, integration = _parts()
    challenge = secrets.token_hex(32)
    payload = {'challenge': challenge}
    if history_for:
        payload['history_for'] = history_for
    try:
        response = import_module(package + '.federation.transport').remote_call('pairing/status', payload)
    except Exception as exc:
        message = str(exc)
        if 'signature' in message.lower() or 'authenticated' in message.lower() or 'authentication' in message.lower():
            raise PairingError('The opposite workspace did not authenticate the pairing probe. Verify the existing FEDERATION_SERVICE_KEY configuration in both components; no pairing was changed.', 'transport_authentication_failed', 503) from exc
        raise PairingError('The opposite workspace could not complete pairing diagnostics. Verify its connection, migrations and integration service. ' +
                           (message[:500] if getattr(exc, 'status', None) else 'Inspect the application log for the connection failure.'), 'peer_unavailable', 503) from exc
    signed = {key: response.get(key) for key in ('protocol', 'challenge', 'snapshot')}
    if (signed['protocol'] != PROTOCOL or signed['challenge'] != challenge or
            not hmac.compare_digest(str(response.get('proof') or ''), _sign(signed))):
        raise PairingError('The authenticated workspaces have different INTERCOMPANY_SIGNING_KEY values, or the event-signing proof is invalid. Restore the existing matching key before repairing pairing.', 'event_signing_mismatch', 503)
    return response['snapshot']


def diagnose(*, include_history=False):
    workspace, package, db, models, integration = _parts()
    here = local_snapshot()
    _validate_snapshot(here, workspace)
    # Release the source read transaction before the destination's own request.
    db.session.rollback()
    there = _remote_snapshot(history_for=here['instance'] if include_history else None)
    destination = 'life' if workspace == 'healthcare' else 'healthcare'
    _validate_snapshot(there, destination)
    if here['instance'] == there['instance']:
        raise PairingError('Both configured databases have the same permanent UUID. Do not regenerate either identity; review the database connections and restore history.', 'database_identity_collision')
    if include_history:
        db.session.execute(text("SET LOCAL statement_timeout = '10s'"))
        here['history_conflicts'] = _history_conflicts(db.session, here['instance'], there['instance'])
        db.session.rollback()
    snapshots = {workspace: here, destination: there}
    issues = []
    for name in WORKSPACES:
        other = 'life' if name == 'healthcare' else 'healthcare'
        actual = (_peer(snapshots[name]) or {}).get('instance')
        expected = snapshots[other]['instance']
        if actual != expected:
            issues.append({'code': 'peer_missing' if actual is None else 'peer_mismatch', 'workspace': name,
                           'expected_instance': expected, 'actual_instance': actual,
                           'message': f'{LABELS[name]} must recognize {LABELS[other]} UUID {expected}; its peer record is {actual or "missing"}.'})
        for conflict in snapshots[name].get('history_conflicts', []):
            issues.append({'code': 'historical_identity_conflict', 'workspace': name, **conflict,
                           'message': f'{LABELS[name]} has existing {conflict["table"]} record {conflict["record_id"]} referencing another database UUID {conflict["referenced_instance"]}. A peer-only repair cannot remap this history.'})
    return {'protocol': PROTOCOL, 'reciprocal': not any(i['code'] in {'peer_missing','peer_mismatch'} for i in issues),
            'authenticated_transport': True, 'event_signing_verified': True,
            'snapshots': snapshots, 'issues': issues,
            'checked_at': datetime.now(timezone.utc).isoformat()}


def create_plan(*, admin_id, reason):
    workspace, package, db, models, integration = _parts()
    if workspace != 'healthcare':
        raise PairingError('Create the reviewed pairing plan from the central Healthcare application.', 'central_review_required', 403)
    _active_admin(str(admin_id))
    db.session.rollback()
    if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 1000:
        raise PairingError('Enter a review reason between 10 and 1,000 characters.', 'review_reason_required', 400)
    result = diagnose(include_history=True)
    blocked = [i for i in result['issues'] if i['code'] == 'historical_identity_conflict']
    if blocked:
        raise PairingError(blocked[0]['message'] + ' Existing mappings, events and permissions were preserved.', 'historical_identity_conflict', details={'issues': blocked})
    snapshots = result['snapshots']
    plan = {'protocol': PROTOCOL, 'version': 1, 'operation_key': str(uuid4()),
            'admin_id': str(admin_id), 'reason': reason.strip(), 'created_at': datetime.now(timezone.utc).isoformat(),
            'snapshots': {name: _stable(snapshots[name]) for name in WORKSPACES}}
    changes = []
    for name in WORKSPACES:
        other = 'life' if name == 'healthcare' else 'healthcare'
        previous = (_peer(snapshots[name]) or {}).get('instance')
        after = snapshots[other]['instance']
        changes.append({'workspace': name, 'before': previous, 'after': after,
                        'action': 'unchanged' if previous == after else 'create' if previous is None else 'replace_conflicting_peer'})
    plan['changes'] = changes
    return {'plan': plan, 'sha256': _digest(plan), 'review_signature': _sign(plan),
            'conflicts_require_approval': any(c['action'] == 'replace_conflicting_peer' for c in changes)}


def _validate_plan(value, confirm, approve_conflicts):
    if not isinstance(value, dict) or not isinstance(value.get('plan'), dict):
        raise PairingError('The pairing review file is invalid.', 'review_invalid', 400)
    plan = value['plan']
    digest = _digest(plan)
    if (plan.get('protocol') != PROTOCOL or plan.get('version') != 1 or digest != value.get('sha256')
            or digest != confirm or not hmac.compare_digest(str(value.get('review_signature') or ''), _sign(plan))):
        raise PairingError('The reviewed pairing digest or signature does not match. Generate and review a new plan; no peer was changed.', 'review_digest_mismatch')
    _uuid(plan.get('operation_key'), 'Pairing operation identity')
    snapshots = plan.get('snapshots')
    if not isinstance(snapshots, dict) or set(snapshots) != set(WORKSPACES):
        raise PairingError('The review must contain both database identities.', 'review_invalid', 400)
    for name in WORKSPACES:
        _uuid(snapshots[name].get('instance'), LABELS[name] + ' reviewed identity')
    if snapshots['healthcare']['instance'] == snapshots['life']['instance']:
        raise PairingError('A database cannot be paired to itself.', 'database_identity_collision')
    expected_changes = []
    for name in WORKSPACES:
        other = 'life' if name == 'healthcare' else 'healthcare'
        previous = (_peer(snapshots[name]) or {}).get('instance')
        after = snapshots[other]['instance']
        expected_changes.append({'workspace': name, 'before': previous, 'after': after,
            'action': 'unchanged' if previous == after else 'create' if previous is None else 'replace_conflicting_peer'})
    if plan.get('changes') != expected_changes:
        raise PairingError('The pairing changes do not match the reviewed identities.', 'review_invalid', 400)
    if any(c['action'] == 'replace_conflicting_peer' for c in expected_changes) and approve_conflicts is not True:
        raise PairingError('This plan contains an existing conflicting peer. Review its exact previous/new UUIDs and explicitly approve the conflict; nothing was automatically overwritten.', 'conflict_approval_required')
    return plan, digest


def _apply_local(value, *, confirm, approve_conflicts):
    workspace, package, db, models, integration = _parts()
    plan, digest = _validate_plan(value, confirm, approve_conflicts)
    actor_id = _active_admin(plan['admin_id'], expected_instance=plan['snapshots']['healthcare']['instance'])
    # Authorization makes a signed callback from Life. Do not hold a source
    # connection/lock during that call, then start the local repair transaction.
    db.session.rollback()
    store = db.session()
    store.execute(text("SET LOCAL lock_timeout = '3s'"))
    store.execute(text("SET LOCAL statement_timeout = '10s'"))
    store.execute(text("SELECT pg_advisory_xact_lock(3050511)"))
    row = store.scalar(select(models.IntercompanyPairingOperation).where(
        models.IntercompanyPairingOperation.operation_key == plan['operation_key']))
    if row:
        if row.plan_sha256 != digest:
            raise PairingError('This pairing operation identity is already used by another plan.', 'operation_identity_conflict')
        here = local_snapshot(store)
        _validate_snapshot(here, workspace)
        expected = plan['snapshots'][workspace]
        other = 'life' if workspace == 'healthcare' else 'healthcare'
        if (here['instance'] != expected['instance'] or here['connection_fingerprint'] != expected['connection_fingerprint']
                or (_peer(here) or {}).get('instance') != plan['snapshots'][other]['instance']):
            raise PairingError('The previously repaired pairing changed again. Review the current state; the old operation was not reapplied.', 'review_state_changed')
        result = {'ok': True, 'status': 'duplicate', 'operation_key': plan['operation_key'],
                  'operation_id': str(row.id), 'workspace': workspace, 'plan_sha256': digest}
        store.rollback()
        return result
    other = 'life' if workspace == 'healthcare' else 'healthcare'
    # Serializes missing-row creation and existing-row correction. Runtime
    # capture/apply obtains FOR SHARE, so in-flight work finishes before repair.
    peer_row = store.scalar(select(models.IntercompanyPeer).where(models.IntercompanyPeer.workspace == other).with_for_update())
    here = local_snapshot(store)
    _validate_snapshot(here, workspace)
    if _stable(here) != plan['snapshots'][workspace]:
        raise PairingError(f'{LABELS[workspace]} connection, identity or peer changed after review. Generate a new plan; no conflicting pairing was overwritten.', 'review_state_changed')
    destination = plan['snapshots'][other]['instance']
    conflicts = _history_conflicts(store, here['instance'], destination)
    if conflicts:
        raise PairingError(f'{LABELS[workspace]} has historical references to another database. Pairing-only repair cannot remap records or pending events.', 'historical_identity_conflict', details={'issues': conflicts})
    before = peer_row.instance_id if peer_row else None
    changed = before != destination
    now = datetime.now(timezone.utc)
    if peer_row is None:
        peer_row = models.IntercompanyPeer(workspace=other, instance_id=destination, paired_at=now)
        store.add(peer_row)
    elif changed:
        peer_row.instance_id = destination
        peer_row.paired_at = now
    operation = models.IntercompanyPairingOperation(operation_key=plan['operation_key'], plan_sha256=digest,
        admin_identity_id=int(plan['admin_id']), actor_id=actor_id, local_instance_id=here['instance'],
        peer_instance_id=destination, previous_instance_id=before, plan=plan, applied_at=now)
    store.add(operation)
    store.flush()
    import_module(package + '.core.audit').add_audit_event(module='admin', action='intercompany_pairing_review',
        actor_id=actor_id, entity_type='intercompany_pairing_operation', entity_id=operation.id,
        reference=plan['operation_key'], summary='Applied a reviewed reciprocal database pairing repair.' if changed else 'Verified the reviewed database pairing without changing its peer.',
        metadata={'workspace': workspace, 'central_admin_id': plan['admin_id'], 'reason': plan['reason'],
                  'before': before, 'after': destination, 'local_instance': here['instance'], 'plan_sha256': digest})
    result = {'ok': True, 'status': 'applied' if changed else 'verified', 'operation_key': plan['operation_key'],
              'operation_id': str(operation.id), 'workspace': workspace, 'plan_sha256': digest}
    store.commit()
    store.info.pop('apex_pairing_transaction', None)
    return result


def apply_response(payload):
    workspace, package, db, models, integration = _parts()
    if workspace != 'life':
        raise PairingError('The reviewed repair must originate from the central Healthcare application.', 'central_review_required', 403)
    return _apply_local(payload.get('review'), confirm=payload.get('confirm'),
                        approve_conflicts=payload.get('approve_conflicts') is True)


def apply_plan(value, *, confirm, approve_conflicts=False):
    workspace, package, db, models, integration = _parts()
    if workspace != 'healthcare':
        raise PairingError('Apply pairing reviews from the central Healthcare application.', 'central_review_required', 403)
    plan, digest = _validate_plan(value, confirm, approve_conflicts)
    _active_admin(plan['admin_id'])
    db.session.rollback()
    # Fresh signed challenge checks both signing keys, current remote identity,
    # connection and historical evidence before either peer can be modified.
    report = diagnose(include_history=True)
    if any(i['code'] == 'historical_identity_conflict' for i in report['issues']):
        raise PairingError('Existing records reference another database identity. No pairing-only repair was applied.', 'historical_identity_conflict')
    for name in WORKSPACES:
        here, expected = report['snapshots'][name], plan['snapshots'][name]
        if any(here[key] != expected[key] for key in ('workspace','instance','database','configured_database','connection_fingerprint')):
            raise PairingError('The reviewed database connection or permanent identity changed. Create a new plan.', 'review_state_changed')
    # Reject a stale source review before the destination can commit. An exact
    # already-applied local receipt permits a replay after a lost final response.
    prior = db.session.scalar(select(models.IntercompanyPairingOperation).where(
        models.IntercompanyPairingOperation.operation_key == plan['operation_key']))
    if prior and prior.plan_sha256 != digest:
        raise PairingError('This pairing operation identity belongs to another review.', 'operation_identity_conflict')
    if not prior and _stable(report['snapshots']['healthcare']) != plan['snapshots']['healthcare']:
        raise PairingError('Healthcare peer configuration changed after review. Create a new plan before either workspace is changed.', 'review_state_changed')
    db.session.rollback()
    remote = import_module(package + '.federation.transport').remote_call
    try:
        result = remote('pairing/apply', {'review': value, 'confirm': confirm, 'approve_conflicts': approve_conflicts})
    except Exception as exc:
        db.session.rollback()
        if type(exc).__name__ == 'RemoteError' and 400 <= getattr(exc, 'status', 503) < 500:
            raise PairingError('Sierra Life rejected this reviewed repair: ' + str(exc)[:700],
                               'remote_repair_rejected', getattr(exc, 'status', 409),
                               {'operation_key': plan['operation_key']}) from exc
        raise PairingError('The Sierra Life repair acknowledgement was interrupted. Sierra Life may already have applied this reviewed operation; Healthcare completion is unconfirmed. Retry the original review file and digest. Do not create a replacement operation or reset either peer.',
                           'repair_acknowledgement_pending', 503,
                           {'operation_key': plan['operation_key']}) from exc
    if (not isinstance(result, dict) or result.get('ok') is not True or result.get('operation_key') != plan['operation_key']
            or result.get('plan_sha256') != digest or result.get('workspace') != 'life' or not str(result.get('operation_id','')).isdecimal()):
        raise PairingError('The destination did not acknowledge this exact reviewed operation. Retry the original review file and digest; no event or identity should be replaced.', 'repair_acknowledgement_invalid', 503)
    try:
        local = _apply_local(value, confirm=confirm, approve_conflicts=approve_conflicts)
    except Exception as exc:
        db.session.rollback()
        message = str(exc) if isinstance(exc, PairingError) else 'The local repair transaction could not commit.'
        raise PairingError('Sierra Life acknowledged the reviewed pairing; Healthcare completion is pending. ' + message +
            ' Retry the same review file and digest. The completed Life operation will not be duplicated.', 'repair_completion_pending', 409,
            {'operation_key': plan['operation_key'], 'life_result': result}) from exc
    try:
        verified = diagnose()
    except Exception as exc:
        raise PairingError('Both databases acknowledged the reviewed pairing repair, but the final authenticated verification could not complete. Retry the same review file or run pairing status; do not repeat the Factory transition.',
                           'repair_final_verification_pending', 503,
                           {'operation_key': plan['operation_key'], 'results': {'healthcare': local, 'life': result}}) from exc
    if not verified['reciprocal']:
        raise PairingError('The repair was acknowledged but reciprocal verification changed. Review current diagnostics before retrying access updates.', 'repair_verification_failed')
    return {'ok': True, 'operation_key': plan['operation_key'], 'results': {'healthcare': local, 'life': result},
            'verification': verified, 'message': 'Both databases recognize the reviewed permanent identities. Existing access updates can be retried using their original operation IDs.'}


def recover_access(*, limit=25):
    """Explicit bounded recovery of existing immutable access-v1 outbox events."""
    workspace, package, db, models, integration = _parts()
    if workspace != 'healthcare' or type(limit) is not int or not 1 <= limit <= 100:
        raise PairingError('Recover 1 to 100 pending access operations from Healthcare.', 'recovery_limit_invalid', 400)
    report = diagnose()
    if not report['reciprocal']:
        raise PairingError(report['issues'][0]['message'], 'pairing_not_reciprocal')
    rows = list(db.session.execute(select(models.IntercompanyOutbox.event_id).where(
        models.IntercompanyOutbox.acknowledged_at.is_(None),
        models.IntercompanyOutbox.payload['protocol'].astext == 'access-v1')
        .order_by(models.IntercompanyOutbox.attempts, models.IntercompanyOutbox.id).limit(limit)).scalars())
    db.session.rollback()
    from apex_runtime.access_exchange import deliver_event
    results = [deliver_event(identifier) for identifier in rows]
    return {'processed': len(results), 'pending': sum(bool(v.get('pending')) for v in results),
            'rejected': sum(not v.get('pending') and isinstance(v.get('result'), dict)
                            and v['result'].get('ok') is False for v in results), 'results': results}
