"""Console-only full backup generation and actual isolated restore rehearsal.

The source is read through one exported REPEATABLE READ snapshot. The command
never resets/deletes source business data, creates databases, or drops schemas.
It restores only into a separately supplied, empty, loopback apex_restore_* DB.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4

from flask import current_app, has_request_context
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from apex_runtime.safe_update import backup_environment, pg_tools, UpdateStopped
from .backup import (APP_ROOT, METHOD, MAX_BACKUP_AGE, MODES, BackupVerificationError,
                     canonical_digest, file_digest, private_backup_root, sign_evidence,
                     target_identity, validate_backup)

USER_SCHEMA = "n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%'"

# pg_dump reparses CHECK/index predicates. PostgreSQL moves the text[] cast of
# a constant varchar array onto each element on restore. These forms have the
# same typed text[] value; compare that one well-defined semantic form while
# leaving every other expression byte-for-byte intact.
_STRING_LITERAL = r"'(?:[^']|'')*'"
_TEXT_ELEMENT = rf"\(?{_STRING_LITERAL}::character varying\)?(?:::text)?"
_TEXT_ELEMENTS = rf"{_TEXT_ELEMENT}(?:, {_TEXT_ELEMENT})*"
_TEXT_ARRAY = re.compile(rf"\(ARRAY\[(?P<wrapped>{_TEXT_ELEMENTS})\]\)::text\[\]|ARRAY\[(?P<cast>{_TEXT_ELEMENTS})\]::text\[\]|ARRAY\[(?P<elements>{_TEXT_ELEMENTS})\]")


def _normalize_restored_expression(value):
    def array(match):
        body = match.group('wrapped') or match.group('cast') or match.group('elements')
        parts = re.findall(rf"\(?({_STRING_LITERAL})::character varying\)?(?P<cast>::text)?", body)
        if match.group('elements') is not None and not all(cast for _, cast in parts):
            return match.group(0)
        return 'ARRAY[' + ', '.join(literal + '::text' for literal, _ in parts) + ']'
    return _TEXT_ARRAY.sub(array, value)


def _configure(connection):
    connection.execute(text("SET LOCAL TimeZone='UTC'"))
    connection.execute(text("SET LOCAL DateStyle='ISO, YMD'"))
    connection.execute(text("SET LOCAL extra_float_digits=3"))
    connection.execute(text("SET LOCAL bytea_output='hex'"))
    connection.execute(text("SET LOCAL search_path=pg_catalog,public"))


def _catalog(connection):
    """Portable semantic schema, omitting restore-user ownership/ACL differences.

    The archive itself retains ownership and ACL statements. Rehearsal uses
    --no-owner/--no-privileges so no production role/grant is applied locally.
    """
    queries = {
        'schemas': f"SELECT n.nspname FROM pg_namespace n WHERE {USER_SCHEMA} ORDER BY 1",
        'extensions': "SELECT e.extname,e.extversion,n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace ORDER BY 1",
        'relations': f"SELECT n.nspname,c.relname,c.relkind,c.relpersistence,c.relrowsecurity,c.relforcerowsecurity,c.relreplident,c.relispartition,pg_get_partkeydef(c.oid) AS partition_key,pg_get_expr(c.relpartbound,c.oid) AS partition_bound FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {USER_SCHEMA} AND c.relkind IN ('r','p','m','v','S','f') ORDER BY 1,2",
        'columns': f"SELECT n.nspname,c.relname,row_number() OVER (PARTITION BY c.oid ORDER BY a.attnum) AS ordinal_position,a.attname,format_type(a.atttypid,a.atttypmod) AS type,a.attnotnull,a.attidentity,a.attgenerated,pg_get_expr(d.adbin,d.adrelid) AS default_expression FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum WHERE {USER_SCHEMA} AND c.relkind IN ('r','p','m','v','f') AND a.attnum>0 AND NOT a.attisdropped ORDER BY 1,2,3",
        'constraints': f"SELECT n.nspname,COALESCE(r.relname,t.typname) AS parent,c.conname,c.contype,c.convalidated,pg_get_constraintdef(c.oid,true) AS definition FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace LEFT JOIN pg_class r ON r.oid=c.conrelid LEFT JOIN pg_type t ON t.oid=c.contypid WHERE {USER_SCHEMA} ORDER BY 1,2,3",
        'indexes': f"SELECT n.nspname,c.relname,i.relname AS index_name,pg_get_indexdef(i.oid) AS definition FROM pg_index x JOIN pg_class c ON c.oid=x.indrelid JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {USER_SCHEMA} ORDER BY 1,2,3",
        'triggers': f"SELECT n.nspname,c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid,true) AS definition FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {USER_SCHEMA} AND NOT t.tgisinternal ORDER BY 1,2,3",
        'functions': f"SELECT n.nspname,p.proname,pg_get_function_identity_arguments(p.oid) AS arguments,pg_get_functiondef(p.oid) AS definition FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE {USER_SCHEMA} AND p.prokind IN ('f','p') AND NOT EXISTS(SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e') ORDER BY 1,2,3",
        'views': f"SELECT n.nspname,c.relname,c.relkind,c.relispopulated,pg_get_viewdef(c.oid,true) AS definition FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {USER_SCHEMA} AND c.relkind IN ('v','m') ORDER BY 1,2",
        'enum_values': f"SELECT n.nspname,t.typname,e.enumsortorder,e.enumlabel FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace JOIN pg_enum e ON e.enumtypid=t.oid WHERE {USER_SCHEMA} ORDER BY 1,2,3",
        'domains': f"SELECT n.nspname,t.typname,format_type(t.typbasetype,t.typtypmod) AS base_type,t.typnotnull,t.typdefault FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE {USER_SCHEMA} AND t.typtype='d' ORDER BY 1,2",
        'policies': f"SELECT n.nspname,c.relname,p.polname,p.polpermissive,p.polcmd,ARRAY(SELECT rolname FROM pg_roles WHERE oid=ANY(p.polroles) ORDER BY rolname) AS roles,pg_get_expr(p.polqual,p.polrelid) AS expression,pg_get_expr(p.polwithcheck,p.polrelid) AS check_expression FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {USER_SCHEMA} ORDER BY 1,2,3",
        'event_triggers': "SELECT evtname,evtevent,evtfoid::regprocedure::text AS function,evtenabled,evttags FROM pg_event_trigger ORDER BY 1",
        'sequence_definitions': f"SELECT n.nspname,c.relname,format_type(s.seqtypid,NULL) AS type,s.seqstart,s.seqincrement,s.seqmax,s.seqmin,s.seqcache,s.seqcycle FROM pg_sequence s JOIN pg_class c ON c.oid=s.seqrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {USER_SCHEMA} ORDER BY 1,2",
        'partition_parents': f"SELECT n.nspname,c.relname,pn.nspname AS parent_schema,p.relname AS parent_name,i.inhseqno FROM pg_inherits i JOIN pg_class c ON c.oid=i.inhrelid JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_class p ON p.oid=i.inhparent JOIN pg_namespace pn ON pn.oid=p.relnamespace WHERE {USER_SCHEMA} ORDER BY 1,2,5",
    }
    result = {key: [dict(row) for row in connection.execute(text(query)).mappings()] for key, query in queries.items()}
    for kind in ('constraints', 'indexes'):
        for row in result[kind]:
            row['definition'] = _normalize_restored_expression(row['definition'])
    if any(row['relkind'] == 'f' for row in result['relations']):
        raise BackupVerificationError('Foreign-table data exists outside the Healthcare database. A complete recoverable backup cannot be established by this verifier.', 'backup_unsupported_source')
    return result


def _qualified(connection, schema, name):
    quote = connection.dialect.identifier_preparer.quote_identifier
    return quote(schema) + '.' + quote(name)


def _sequences(connection, catalog):
    result = {}
    for row in catalog['sequence_definitions']:
        name = _qualified(connection, row['nspname'], row['relname'])
        state = dict(connection.execute(text(f'SELECT last_value,is_called FROM {name}')).mappings().one())
        result[row['nspname'] + '.' + row['relname']] = state
    return result


def _contents(connection, catalog, progress):
    result = {}
    relations = [row for row in catalog['relations'] if row['relkind'] in ('r', 'm')]
    for index, row in enumerate(relations, 1):
        name = _qualified(connection, row['nspname'], row['relname'])
        if row['relkind'] == 'm':
            view = next(v for v in catalog['views'] if v['nspname'] == row['nspname'] and v['relname'] == row['relname'])
            if not view['relispopulated']:
                result[row['nspname'] + '.' + row['relname']] = {'rows': 0, 'sha256': hashlib.sha256().hexdigest(), 'unpopulated': True}
                continue
        digest, count = hashlib.sha256(), 0
        # One sorted streaming cursor per actual physical table. No SUM of
        # unlike quantities, no table-specific omissions and no row values in proof.
        sql = f'SELECT value FROM (SELECT row_to_json(record)::text AS value FROM ONLY {name} AS record) AS snapshot_rows ORDER BY value COLLATE "C"'
        cursor = connection.execute(text(sql), execution_options={"stream_results": True})
        for entry in cursor:
            value = entry.value.encode('utf-8')
            digest.update(len(value).to_bytes(8, 'big')); digest.update(value)
            count += 1
        cursor.close()
        result[row['nspname'] + '.' + row['relname']] = {'rows': count, 'sha256': digest.hexdigest()}
        if index % 50 == 0 or index == len(relations):
            progress(f'Verified content for {index} of {len(relations)} database tables/views.')
    return result


def _large_objects(connection):
    digest, count, size = hashlib.sha256(), 0, 0
    for oid in connection.scalars(text('SELECT oid FROM pg_largeobject_metadata ORDER BY oid')):
        digest.update(int(oid).to_bytes(8, 'big'))
        offset = 0
        while True:
            value = bytes(connection.scalar(text('SELECT lo_get(:oid,:offset,1048576)'), {'oid': oid, 'offset': offset}) or b'')
            if not value:
                break
            digest.update(len(value).to_bytes(8, 'big')); digest.update(value)
            offset += len(value); size += len(value)
        count += 1
    return {'objects': count, 'bytes': size, 'sha256': digest.hexdigest()}


def _restore_url(value, expected_database, source_url):
    from apex_runtime.configuration import normalize_postgres_url
    try:
        url = normalize_postgres_url('INVENTORY_RESET_RESTORE_DATABASE_URL', value)
    except Exception:
        raise BackupVerificationError('Configure a valid explicit disposable local restore-verification database.', 'restore_target_invalid') from None
    if url.host not in {'127.0.0.1', 'localhost', '::1'} or not re.fullmatch(r'apex_restore_[a-z0-9_]{1,45}', str(url.database or '')):
        raise BackupVerificationError('Restore verification requires a loopback database named apex_restore_*.', 'restore_target_invalid')
    if expected_database != url.database or url.database == source_url.database:
        raise BackupVerificationError('The explicitly confirmed restore database must be distinct from Healthcare.', 'restore_target_invalid')
    life = os.getenv('SIERRA_LIFE_DATABASE_URL', '')
    try:
        if life and url.database == make_url(life).database:
            raise BackupVerificationError('Sierra Life can never be used as a restore target.', 'restore_target_invalid')
    except BackupVerificationError:
        raise
    except Exception:
        raise BackupVerificationError('The configured Life target could not be excluded safely.', 'restore_target_invalid') from None
    return url


def _empty_restore_target(connection, expected):
    current = connection.execute(text('SELECT current_database(),inet_server_addr()::text')).one()
    if current[0] != expected or str(current[1]).split('/')[0] not in {'127.0.0.1', '::1'}:
        raise BackupVerificationError('The connected restore database is not the confirmed loopback target.', 'restore_target_invalid')
    catalog = _catalog(connection)
    if catalog['relations'] or catalog['functions'] or catalog['enum_values'] or catalog['domains'] or catalog['event_triggers'] or any(row['nspname'] != 'public' for row in catalog['schemas']):
        raise BackupVerificationError('The restore-verification database must be empty. Existing data will never be overwritten.', 'restore_target_not_empty')
    if connection.scalar(text('SELECT count(*) FROM pg_largeobject_metadata')):
        raise BackupVerificationError('The restore-verification database contains existing large objects.', 'restore_target_not_empty')
    if connection.scalar(text('SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()')):
        raise BackupVerificationError('The disposable restore target has other connected users. Use an isolated empty target.', 'restore_target_busy')


def _run(command, env, label, timeout=3600):
    try:
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, timeout=timeout, cwd=APP_ROOT)
    except (OSError, subprocess.TimeoutExpired):
        raise BackupVerificationError(f'{label} could not complete. No reset is authorized.', 'backup_tool_failure') from None
    if result.returncode:
        # Never echo pg utilities' SQL/data/connection-bearing stderr.
        raise BackupVerificationError(f'{label} failed. Check tools, privileges, capacity and database compatibility. No reset is authorized.', 'backup_tool_failure')


def _private_run_directory(root, reference):
    path = root / reference
    path.mkdir(mode=0o700)
    if os.name == 'nt':
        try:
            result = subprocess.run(['whoami', '/user', '/fo', 'csv', '/nh'], capture_output=True, text=True, timeout=10)
            sid = re.search(r'S-1-5-[0-9-]+', result.stdout or '')
            if result.returncode or not sid:
                raise ValueError()
            result = subprocess.run(['icacls', str(path), '/inheritance:r', '/grant:r', '*' + sid.group(0) + ':(OI)(CI)F'], capture_output=True, text=True, timeout=10)
            if result.returncode:
                raise ValueError()
        except (OSError, ValueError, subprocess.TimeoutExpired):
            raise BackupVerificationError('A private Windows backup directory ACL could not be established.', 'backup_unavailable') from None
    return path


def _operator(session, actor_id, password):
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.core.security import verify_current_password
    if isinstance(actor_id, bool) or not str(actor_id).isdigit() or not 0 < int(actor_id) < 2**63:
        raise BackupVerificationError('An active central administrator is required.', 'backup_operator_invalid')
    user = session.get(User, int(actor_id))
    if not user or not user.is_admin or not user.is_active or user.access_status != 'ACTIVE' or user.must_change_password:
        raise BackupVerificationError('An active central administrator with current authentication is required.', 'backup_operator_invalid')
    if not isinstance(password, str) or not 0 < len(password) <= 256 or not verify_current_password(user, password):
        raise BackupVerificationError('Administrator password verification failed.', 'backup_operator_invalid')
    return user


def create_verified_backup(*, mode, actor_id, password, expected_digest, restore_database_url,
                           expected_restore_database, pg_bin=None, progress=None):
    """Generate evidence only from actual full dump + verified isolated restore.

    Entry is intentionally unavailable inside an HTTP request. No browser-sent
    file path, raw SQL, evidence checkbox or arbitrary existing dump is accepted.
    """
    if has_request_context():
        raise BackupVerificationError('Backup verification is available only through the secured administrator console.', 'backup_console_only')
    if mode not in MODES:
        raise BackupVerificationError('Explicitly choose INVENTORY_ONLY or COMPLETE_OPERATIONS.', 'mode_required')
    if not re.fullmatch(r'[0-9a-f]{64}', str(expected_digest or '')):
        raise BackupVerificationError('Supply the exact reviewed diagnostic snapshot digest.', 'backup_snapshot_stale')
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    from .models import InventoryResetBackup
    from .constants import SCOPE_VERSION
    from .diagnostics import _diagnose_inventory
    progress = progress or (lambda _message: None)
    source_engine = db.engine
    source_url = source_engine.url
    restore_url = _restore_url(restore_database_url, expected_restore_database, source_url)
    root = private_backup_root(create=True)
    try:
        dump, restore, client_version = pg_tools(pg_bin)
    except UpdateStopped:
        raise BackupVerificationError('Matching PostgreSQL pg_dump/pg_restore tools are unavailable.', 'backup_unavailable') from None
    with Session(source_engine) as auth_session:
        identity = target_identity(auth_session)
        user = _operator(auth_session, actor_id, password)
        actor_id, auth_version = user.id, user.auth_version
    password = None
    created = datetime.now(timezone.utc)
    reference = 'IRB-' + uuid4().hex
    directory = _private_run_directory(root, reference)
    artifact = directory / 'healthcare.dump'
    restore_engine = create_engine(restore_url, pool_size=2, max_overflow=0, connect_args={'connect_timeout': 10})
    stage = 'restore_target'
    try:
        with restore_engine.connect() as guard:
            guard.execute(text("SELECT pg_advisory_lock(hashtext('apex_inventory_reset_restore_verification'))"))
            _empty_restore_target(guard, expected_restore_database)
            guard.commit()
            with source_engine.connect().execution_options(isolation_level='REPEATABLE READ') as source:
                transaction = source.begin()
                source.execute(text('SET TRANSACTION READ ONLY'))
                _configure(source)
                if source.scalar(text('SELECT pg_is_in_recovery()')):
                    raise BackupVerificationError('Backups for reset must come from the Healthcare primary, not a standby.', 'backup_unsupported_source')
                with Session(bind=source) as snapshot_session:
                    if target_identity(snapshot_session) != identity:
                        raise BackupVerificationError('The Healthcare target changed during verification.', 'wrong_database')
                    diagnostic = _diagnose_inventory(snapshot_session, mode=mode)
                    if diagnostic['snapshot_digest'] != expected_digest or diagnostic['target'] != identity:
                        raise BackupVerificationError('The reviewed reset snapshot changed before backup. Run fresh diagnostics.', 'backup_snapshot_stale')
                    if diagnostic.get('blockers'):
                        raise BackupVerificationError('Resolve reset blockers before preparing its verified backup.', 'backup_preflight_blocked')
                    snapshot_id = source.scalar(text('SELECT pg_export_snapshot()'))
                    catalog = _catalog(source)
                    sequences = _sequences(source, catalog)
                    source_version = str(source.scalar(text('SHOW server_version_num')))
                    if int(client_version.split('.')[0]) < int(source_version) // 10000:
                        raise BackupVerificationError('pg_dump is older than the Healthcare PostgreSQL server.', 'backup_tool_failure')
                    stage = 'full_dump'
                    progress('Creating the complete Healthcare database backup from the reviewed consistent snapshot.')
                    with artifact.open('xb'):
                        pass
                    if os.name != 'nt':
                        artifact.chmod(0o600)
                    env = backup_environment(source_url, source_url.username or '')
                    _run([str(dump), '--no-password', '--format=custom', '--snapshot=' + snapshot_id,
                          '--file', str(artifact)], env, 'Full Healthcare backup')
                    with artifact.open('rb') as signature_stream:
                        signature = signature_stream.read(5)
                    if artifact.stat().st_size < 32 or signature != b'PGDMP':
                        raise BackupVerificationError('The generated backup is not a complete custom-format archive.', 'backup_artifact_changed')
                    _run([str(restore), '--list', str(artifact)], env, 'Backup archive inspection')
                    stage = 'source_content'
                    progress('Computing full database structure, table-content and large-object verification.')
                    contents = _contents(source, catalog, progress)
                    large_objects = _large_objects(source)
                    if sequences != _sequences(source, catalog):
                        raise BackupVerificationError('Sequence values changed during capture. Pause writes and verify a fresh backup.', 'backup_snapshot_stale')
                    stage = 'isolated_restore'
                    progress('Restoring only into the confirmed empty disposable local verification database.')
                    _run([str(restore), '--no-password', '--exit-on-error', '--single-transaction',
                          '--no-owner', '--no-privileges', '--dbname', restore_url.database, str(artifact)],
                         backup_environment(restore_url, restore_url.username or ''), 'Isolated restore rehearsal')
                    stage = 'restore_comparison'
                    with restore_engine.connect() as restored:
                        restored.execute(text('SET TRANSACTION READ ONLY'))
                        _configure(restored)
                        restored_identity = restored.execute(text('SELECT workspace,instance_id::text FROM public.apex_database_identity WHERE id=1')).mappings().one_or_none()
                        if not restored_identity or dict(restored_identity) != {'workspace': 'healthcare', 'instance_id': identity['instance_id']}:
                            raise BackupVerificationError('The restored backup identity does not match Healthcare.', 'backup_restore_mismatch')
                        restored_catalog = _catalog(restored)
                        if restored_catalog != catalog:
                            raise BackupVerificationError('Full restored schema verification failed.', 'backup_restore_mismatch')
                        restored_contents = _contents(restored, restored_catalog, progress)
                        if restored_contents != contents or _large_objects(restored) != large_objects:
                            raise BackupVerificationError('Full restored table/large-object content verification failed.', 'backup_restore_mismatch')
                        if _sequences(restored, restored_catalog) != sequences:
                            raise BackupVerificationError('Restored sequence values do not match the backup snapshot.', 'backup_restore_mismatch')
                transaction.rollback()
            guard.execute(text("SELECT pg_advisory_unlock(hashtext('apex_inventory_reset_restore_verification'))"))
            guard.commit()
        stage = 'register_evidence'
        # Revalidate all source contents in another consistent snapshot, not
        # only Inventory. A concurrent financial/master/security write during
        # rehearsal must not be represented as part of this verified backup.
        # Backup/audit evidence is appended only after these comparisons.
        with Session(source_engine.execution_options(isolation_level='REPEATABLE READ')) as register:
            _configure(register.connection())
            current = _diagnose_inventory(register, mode=mode)
            if current['snapshot_digest'] != expected_digest or current['target'] != identity:
                raise BackupVerificationError('Stock or operational dependencies changed during verification. This backup cannot authorize the reset.', 'backup_snapshot_stale')
            current_catalog = _catalog(register.connection())
            if (current_catalog != catalog
                    or _contents(register.connection(), current_catalog, progress) != contents
                    or _large_objects(register.connection()) != large_objects
                    or _sequences(register.connection(), current_catalog) != sequences):
                raise BackupVerificationError('Healthcare database contents changed during backup verification. Pause writes, rerun diagnostics and verify a fresh backup.', 'backup_snapshot_stale')
            verified = datetime.now(timezone.utc)
            if verified - created >= MAX_BACKUP_AGE:
                raise BackupVerificationError('Backup verification exceeded the maximum accepted age. No reset is authorized.', 'backup_expired')
            proof = {'format': 1, 'full_database': True, 'restore_verified': True, 'schema_match': True,
                'data_match': True, 'sequences_match': True, 'source_server_version': source_version,
                'client_version': client_version, 'schema_sha256': canonical_digest(catalog),
                'table_contents': contents, 'sequence_state': sequences, 'large_objects': large_objects,
                'restore_target': {'database': restore_url.database, 'location': 'loopback disposable database'},
                'database_documents': 'All database bytea/large-object documents are included in full content verification.',
                'external_master_files': 'Preserved external Item Master/product images are not deleted by either reset mode.',
                'ownership_rehearsal': 'Rehearsal uses no-owner/no-privileges; original ownership/ACL statements remain in the full archive.'}
            row = InventoryResetBackup(reference=reference, workspace='healthcare', mode=mode,
                scope_version=SCOPE_VERSION, database_name=identity['database'], database_instance_id=identity['instance_id'],
                preflight_digest=expected_digest, operator_id=actor_id, operator_auth_version=auth_version,
                created_at=created, verified_at=verified, expires_at=created + MAX_BACKUP_AGE,
                artifact_path=str(artifact), artifact_sha256=file_digest(artifact), artifact_size=artifact.stat().st_size,
                verification_method=METHOD, schema_fingerprint=canonical_digest(catalog), proof=proof, status='VERIFIED', proof_hmac='')
            row.proof_hmac = sign_evidence(row)
            register.add(row); register.flush()
            validate_backup(register, row.id, identity, expected_digest, mode=mode, scope_version=SCOPE_VERSION)
            register.add(AuditEvent(actor_id=actor_id, module='inventory_reset', entity_type='inventory_reset_backup',
                entity_id=row.id, reference=reference, action='backup_restore_verified',
                summary='Full Healthcare backup restored and verified in an isolated local database.',
                event_metadata={'mode': mode, 'scope_version': SCOPE_VERSION, 'snapshot_digest': expected_digest,
                    'artifact_sha256': row.artifact_sha256, 'method': METHOD, 'tables_verified': len(contents)}))
            result = {'backup_id': str(row.id), 'reference': reference, 'mode': mode, 'scope_version': SCOPE_VERSION,
                'database': identity['database'], 'workspace': 'healthcare', 'instance_id': identity['instance_id'],
                'snapshot_digest': expected_digest, 'created_at': created.isoformat(), 'verified_at': verified.isoformat(),
                'expires_at': row.expires_at.isoformat(), 'verification_method': METHOD,
                'artifact_sha256': row.artifact_sha256, 'artifact_size': row.artifact_size,
                'verified_tables': len(contents), 'verified_sequences': len(sequences), 'reset_executed': False}
            manifest = directory / 'verification.json'
            with manifest.open('x', encoding='utf-8') as stream:
                json.dump(result | {'artifact_filename': artifact.name, 'proof': proof, 'proof_hmac': row.proof_hmac}, stream, indent=2)
                stream.flush(); os.fsync(stream.fileno())
            if os.name != 'nt':
                manifest.chmod(0o600); artifact.chmod(0o400)
            register.commit()
            progress('Full backup restore verification completed. No operational reset was executed.')
            return result
    except Exception as exc:
        # Preserve any private generated artifact for the operator, but it is
        # never approved after failure. No raw SQL/driver error is audited.
        try:
            with Session(source_engine) as failed:
                failed.add(AuditEvent(actor_id=actor_id, module='inventory_reset', reference=reference,
                    action='backup_verification_failed', summary='Healthcare backup verification failed; reset remains blocked.',
                    event_metadata={'mode': mode, 'stage': stage, 'error_type': type(exc).__name__}))
                failed.commit()
        except Exception:
            pass
        if isinstance(exc, BackupVerificationError):
            raise
        raise BackupVerificationError(f'Backup verification failed at {stage}. No reset is authorized; inspect the private verification environment.', 'backup_verification_failed') from None
    finally:
        restore_engine.dispose()
