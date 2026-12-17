"""Explicit target checks and reviewed migrations. Never called by ordinary startup."""
import argparse
import hashlib
import importlib
from inspect import signature
import json
import os
from pathlib import Path
import sys
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from dotenv import load_dotenv
from sqlalchemy import inspect,text

from .application import ROOT,PACKAGES
from .configuration import database_url,validate_targets,workspace_config
from .migration_integrity import verify_sources


def workspace_app(workspace):
    load_dotenv(ROOT/'.env',override=False)
    validate_targets()
    module=importlib.import_module(PACKAGES[workspace])
    class Settings(module.Config):pass
    for key,value in workspace_config(workspace).items():setattr(Settings,key,value)
    Settings.INTERCOMPANY_AUTODELIVER=False
    return module.create_app(Settings)


def migration_profile(workspace):
    if workspace == 'life':
        return 'life'
    if workspace != 'healthcare':
        raise ValueError('Unknown database workspace.')
    value = os.getenv('HEALTHCARE_MIGRATION_PROFILE', '').strip().lower()
    if os.getenv('APEX_ENV', '').strip().lower() == 'production' and value != 'cloud':
        raise ValueError('Production requires HEALTHCARE_MIGRATION_PROFILE=cloud. The uploaded local history is different from the verified DigitalOcean history.')
    value = value or 'local'
    if value not in {'local', 'cloud'}:
        raise ValueError('HEALTHCARE_MIGRATION_PROFILE must be local or cloud.')
    return value


def migration_directory(workspace):
    profile = migration_profile(workspace)
    if workspace == 'life':
        return ROOT/'SIERRA_LIFE'/'migrations_life'
    return ROOT/'SIERRA_HEALTHCARE'/('migrations_cloud' if profile == 'cloud' else 'migrations')


def migration_config(workspace):
    directory=migration_directory(workspace)
    cfg=Config(str(directory/'alembic.ini') if (directory/'alembic.ini').is_file() else None)
    cfg.set_main_option('script_location',str(directory))
    return cfg


def source_digest(workspace):
    root=migration_directory(workspace)
    h=hashlib.sha256()
    # Include frozen schema SQL referenced by Life's initial migration.
    paths=[p for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in {'.pyc','.pyo'}]
    if workspace=='life':paths+=list((root.parent/'migrations/schema').glob('*.sql'))
    paths += sorted((ROOT/'apex_runtime').glob('*_0327.py'))
    paths += [ROOT/"apex_runtime/signal_schema_0330.py",ROOT/"apex_runtime/notification_schema_0337.py"]
    paths += [ROOT/'apex_runtime/database.py', ROOT/'apex_runtime/migration_integrity.py']
    paths += list((root.parent/'tools').glob('*.py'))
    for path in sorted(paths):
        h.update(str(path.relative_to(ROOT)).encode());h.update(path.read_bytes())
    return h.hexdigest()


def validate_source_integrity(workspace):
    """Offline source gate; no credentials or database connection are required."""
    source = verify_sources(ROOT)
    profile = migration_profile(workspace)
    key = 'life' if workspace == 'life' else 'healthcare_' + profile
    if key not in source['histories']:
        raise ValueError('The selected Healthcare migration profile is not included in this complete release.')
    return {'workspace': workspace, 'profile': profile, **source['histories'][key],
            'source_integrity': source['source_integrity'],
            'verified_file_count': source['verified_file_count'], 'source_digest': source_digest(workspace)}


def _schema_fingerprint(connection):
    """Hash catalog structure, not business records, to invalidate stale reviews."""
    queries = {
        'columns': "SELECT table_name,column_name,ordinal_position,data_type,udt_name,is_nullable,column_default,character_maximum_length,numeric_precision,numeric_scale,is_identity,identity_generation FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position",
        'constraints': "SELECT r.relname,c.conname,c.contype,c.convalidated,pg_get_constraintdef(c.oid,true) AS definition FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname='public' ORDER BY r.relname,c.conname",
        'indexes': "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY tablename,indexname",
        'triggers': "SELECT r.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid,true) AS definition FROM pg_trigger t JOIN pg_class r ON r.oid=t.tgrelid JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY r.relname,t.tgname",
    }
    catalog = {key: [dict(row) for row in connection.execute(text(sql)).mappings()] for key, sql in queries.items()}
    return digest(catalog)


def _revision_schema_problems(connection, scripts, revisions, pending, workspace):
    """Run retained read-only contracts where the history supplies them.

    PostgreSQL READ ONLY is already active. Each pending migration retains its
    own guards when applied. This does not replace a rehearsal on a restored DB.
    """
    problems = []
    base = str(migration_directory(workspace).parent)
    sys.path.insert(0, base)
    try:
        checks = [(revision, True) for revision in revisions]
        if revisions and pending:
            checks.append((pending[0], False))
        for revision, applied in checks:
            check = getattr(scripts.get_revision(revision).module, 'precheck', None)
            if check is not None:
                # The authentic compatibility migration has a pre-upgrade-only
                # contract. Running it as a postcheck would reject the schema
                # it deliberately creates; its frozen signature has no applied.
                if 'applied' in signature(check).parameters:
                    found = check(connection, applied=applied)
                elif not applied:
                    found = check(connection)
                else:
                    continue
                problems.extend(f'{revision}: {problem}' for problem in (found or []))
    finally:
        sys.path.remove(base)
    return sorted(set(problems))



def _access_schema_report(connection, workspace, names, pending):
    """Read-only checks of the installed permission/synchronization contract.

    Check real catalog metadata, never repair permissions or stamp revisions.
    Initial/older databases still follow their reviewed forward migration path.
    """
    tables = {
        'access_submodule_definitions': ('id', ('key',)),
        'user_submodule_grants': ('id', ('user_id', 'submodule_id')),
        'user_workspace_access_states': ('id', ('user_id', 'workspace')),
        'intercompany_outbox': ('id', ('event_id',), ('stream', 'revision')),
        'intercompany_inbox': ('id', ('event_id',), ('source_instance', 'stream', 'revision')),
        'intercompany_streams': ('key',),
        'intercompany_peers': ('workspace', ('instance_id',)),
    }
    if workspace == 'healthcare':
        tables['user_access_operations'] = ('id', ('actor_id', 'operation_key'))
    else:
        tables['life_identities'] = ('id', ('healthcare_identity_id',), ('user_id',))
    foreign_keys = {
        'user_submodule_grants': {'user_id': 'users', 'submodule_id': 'access_submodule_definitions', 'updated_by': 'users'},
        'user_workspace_access_states': {'user_id': 'users', 'pending_outbox_id': 'intercompany_outbox', 'updated_by': 'users'},
        'user_access_operations': {'actor_id': 'users', 'target_user_id': 'users'},
        'life_identities': {'user_id': 'users'},
    }
    check_names = {
        'user_submodule_grants': {'ck_user_submodule_grants_mode'},
        'user_workspace_access_states': {'ck_user_workspace_access_workspace', 'ck_user_workspace_access_revision', 'ck_user_workspace_access_status'},
    }
    required_indexes = {'user_submodule_grants': {'ix_user_submodule_grants_user'},
                        'intercompany_outbox': {'ix_intercompany_pending_delivery'}}
    other = 'life' if workspace == 'healthcare' else 'healthcare'
    inspector = inspect(connection)
    peer_present = 'intercompany_peers' in names
    peer_columns = ({row['name'] for row in inspector.get_columns('intercompany_peers')}
                    if peer_present else set())
    peer_complete = {'workspace', 'instance_id'}.issubset(peer_columns)
    peers = (connection.execute(text(
        'SELECT workspace, instance_id FROM intercompany_peers ORDER BY workspace LIMIT 3'
    )).mappings().all() if peer_complete else [])
    peer = next((row['instance_id'] for row in peers if row['workspace'] == other), None)
    peer_pk = (inspector.get_pk_constraint('intercompany_peers').get('constrained_columns') or []) if peer_present else []
    peer_unique = ({frozenset(row.get('column_names') or []) for row in inspector.get_unique_constraints('intercompany_peers')}
                   if peer_present else set())
    peer_indexes = inspector.get_indexes('intercompany_peers') if peer_present else []
    peer_unique |= {frozenset(row.get('column_names') or []) for row in peer_indexes
                    if row.get('unique') and not row.get('dialect_options', {}).get('postgresql_where')}
    report = {
        'peer_instance': str(peer) if peer else None,
        'peer_workspace': other, 'peer_table_present': peer_present,
        'peer_columns_present': peer_complete,
        'peer_workspace_indexed': peer_pk == ['workspace'] or frozenset({'workspace'}) in peer_unique,
        'peer_identity_unique': frozenset({'instance_id'}) in peer_unique,
        'unexpected_peer_workspaces': [row['workspace'] for row in peers if row['workspace'] != other],
        'schema_checked': not pending, 'problems': [],
    }
    if pending:
        return report
    problems = report['problems']
    for name, spec in tables.items():
        if name not in names:
            problems.append(f'{name}: required access table missing')
            continue
        columns = {row['name']: row['type'] for row in inspector.get_columns(name)}
        pk = inspector.get_pk_constraint(name).get('constrained_columns') or []
        if pk != [spec[0]]:
            problems.append(f'{name}: required primary key missing')
        bigint = ({'id'} if spec[0] == 'id' else set()) | set(foreign_keys.get(name, {}))
        bigint |= {'revision', 'applied_revision'} & set(columns)
        if name == 'life_identities':
            bigint.add('healthcare_identity_id')
        if name == 'user_access_operations':
            bigint |= {'actor_id', 'target_user_id'}
        for column in bigint:
            if str(columns.get(column)).upper() != 'BIGINT':
                problems.append(f'{name}.{column}: expected BIGINT')
        indexes = inspector.get_indexes(name)
        uniques = {frozenset(row.get('column_names') or []) for row in inspector.get_unique_constraints(name)}
        uniques |= {frozenset(row.get('column_names') or []) for row in indexes if row.get('unique') and not row.get('dialect_options', {}).get('postgresql_where')}
        for key in spec[1:]:
            if frozenset(key) not in uniques:
                problems.append(f'{name}: required unique key ({", ".join(key)}) missing')
        for index in sorted(required_indexes.get(name, set()) - {row['name'] for row in indexes}):
            problems.append(f'{name}: required index {index} missing')
        if name in foreign_keys:
            actual = {(tuple(row['constrained_columns']), row['referred_table'], tuple(row['referred_columns'])) for row in inspector.get_foreign_keys(name)}
            for column, target in foreign_keys[name].items():
                if ((column,), target, ('id',)) not in actual:
                    problems.append(f'{name}.{column}: required reference to {target}.id missing')
        if name in check_names:
            for check in sorted(check_names[name] - {row['name'] for row in inspector.get_check_constraints(name)}):
                problems.append(f'{name}: required check {check} missing')
    report['problems'] = sorted(problems)
    return report


def status(workspace, app=None):
    source = validate_source_integrity(workspace)
    app=app or workspace_app(workspace)
    scripts=ScriptDirectory.from_config(migration_config(workspace))
    with app.app_context():
        db=app.extensions['sqlalchemy']
        with db.engine.connect() as c:
            c.execute(text('SET TRANSACTION READ ONLY'))
            info=dict(c.execute(text('SELECT current_database() AS database, current_user AS username, inet_server_addr()::text AS server_address, inet_server_port() AS server_port')).mappings().one())
            names=set(c.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public'")))
            version='alembic_version' if workspace=='healthcare' else 'alembic_version_life'
            revisions=list(c.scalars(text('SELECT version_num FROM '+version))) if version in names else []
            opposite = 'alembic_version_life' if workspace == 'healthcare' else 'alembic_version'
            if opposite in names:
                raise ValueError('The target contains the opposite workspace migration table. Verify database ownership before continuing.')
            if not revisions and names-{version}:
                raise ValueError('The target is nonempty but has no migration revision. Refusing to initialize, stamp or overwrite existing data.')
            identity=None
            if 'apex_database_identity' in names:
                identity_row=c.execute(text('SELECT workspace, instance_id::text FROM apex_database_identity WHERE id=1')).mappings().one_or_none()
                if identity_row is None:
                    raise ValueError(f'{workspace}: apex_database_identity is missing its permanent row id=1. Verify the existing database and connection; do not recreate or replace its identity.')
                identity=dict(identity_row)
                if identity['workspace']!=workspace:raise ValueError('Database identity belongs to the opposite workspace.')
            if workspace=='life' and identity is None and names-{version}:
                raise ValueError('Life initial migration requires an empty database, or an existing verified Life identity.')
            heads=scripts.get_heads()
            for revision in revisions:
                if not revision or scripts.get_revision(revision) is None:
                    raise ValueError('The target has an invalid migration revision.')
            if len(revisions)>1 or len(heads)!=1:raise ValueError('Unexpected migration branch; reconcile the lineage first.')
            pending=[r.revision for r in scripts.iterate_revisions(heads,revisions or 'base')][::-1]
            schema_problems = _revision_schema_problems(c, scripts, revisions, pending, workspace)
            from .overlap import PRIOR, TARGET, capabilities, compatible
            previous = revisions == [PRIOR[workspace]] and pending == [TARGET[workspace]]
            if compatible(workspace, revisions, pending, True):
                cap = c.execute(capabilities(workspace)).one()
                if not cap.base_ok or (not previous and not cap.new_ok):
                    schema_problems.append('Missing required ledger, notification or stock adjustment capabilities.')
            access_schema = _access_schema_report(c, workspace, names, [] if previous else pending)
            schema_problems = sorted(set(schema_problems + access_schema['problems']))
            schema_fingerprint = _schema_fingerprint(c)
            columns={}
            for row in c.execute(text("SELECT table_name,column_name FROM information_schema.columns WHERE table_schema='public'")):
                columns.setdefault(row.table_name,set()).add(row.column_name)
            excluded={'federation_auth_codes','federation_login_sessions'} if workspace=='life' else {n for n in db.metadata.tables if n.startswith('life_')}
            missing=[]
            if previous:excluded.update({"stock_adjustment_requests","stock_adjustment_lines"})
            if previous or not pending:
                for name,table in db.metadata.tables.items():
                    if name in excluded:continue
                    for column in table.columns:
                        if column.name not in columns.get(name,set()):missing.append(f'{name}.{column.name}')
            cutover=False
            if workspace=='life' and 'life_factory_cutover' in names:
                cutover=bool(c.scalar(text('SELECT EXISTS(SELECT 1 FROM life_factory_cutover WHERE id=1)')))
            expected_env='HEALTHCARE_EXPECTED_DATABASE' if workspace=='healthcare' else 'LIFE_EXPECTED_DATABASE'
            expected=os.getenv(expected_env)
            if expected and info['database']!=expected:raise ValueError(f'Database name differs from {expected_env}.')
    return {'format':155,'workspace':workspace,**info,'identity':identity,'revisions':revisions,'source_heads':heads,
            'migration_profile':source['profile'],'revision_count':source['revision_count'],
            'source_integrity':source['source_integrity'],
            'pending':pending,'missing_columns':sorted(missing),'source_digest':source['source_digest'],
            'schema_fingerprint':schema_fingerprint,'schema_problems':schema_problems,'user_access_schema':access_schema,
            'factory_cutover_verified':cutover if workspace=='life' else None,
            'schema_ready':not pending and not missing and not schema_problems and identity is not None}


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def preview(workspace, path):
    report=status(workspace)
    manifest={'review':report,'sha256':digest(report)}
    path=Path(path)
    with path.open('x',encoding='utf-8') as f:json.dump(manifest,f,indent=2)
    return manifest


def apply(workspace,path,confirmation,expected_database,allow_remote=False):
    manifest=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    report=manifest['review']
    if manifest.get('sha256')!=digest(report) or confirmation!=manifest['sha256']:
        raise ValueError('Confirmation must match the unmodified reviewed preview digest.')
    if report['workspace']!=workspace:raise ValueError('Preview belongs to the other workspace.')
    if expected_database!=report['database']:raise ValueError('--expected-database must match the actual reviewed database name.')
    app=workspace_app(workspace)
    current=status(workspace,app)
    if current!=report:raise ValueError('Database identity, schema or migration source changed; create and review a fresh preview.')
    url=database_url(workspace)
    if url.host not in {'localhost','127.0.0.1','::1'} and not allow_remote:
        raise ValueError('Remote apply is disabled. Separately authorize deployment maintenance before using --allow-remote.')
    if report['missing_columns'] or report.get('schema_problems'):
        raise ValueError('Applied schema is incompatible. Resolve the reported schema contracts; do not stamp or conceal missing columns.')
    if not report['pending']:return {'status':'already_current','workspace':workspace}
    # Alias frozen historical imports only in this single-target CLI process.
    from .legacy import install
    install(workspace)
    base=migration_directory(workspace).parent
    sys.path.insert(0,str(base))
    os.chdir(base)
    with app.app_context():
        cfg=migration_config(workspace)
        cfg.attributes['apex_reviewed_target']=expected_database
        with app.extensions['sqlalchemy'].engine.connect() as lock:
            if lock.scalar(text('SELECT current_database()'))!=expected_database:
                raise ValueError('The connected migration database changed after review.')
            if not lock.scalar(text("SELECT pg_try_advisory_lock(hashtext('apex_reviewed_migration'))")):
                raise ValueError('Another reviewed migration is running for this database.')
            lock.commit()
            try:
                if status(workspace,app)!=report:
                    raise ValueError('Database/source changed while acquiring the migration lock. Review a fresh preview.')
                if workspace=='healthcare':cfg.attributes['connection']=lock
                command.upgrade(cfg,'head')
            finally:
                lock.rollback()
                lock.execute(text("SELECT pg_advisory_unlock(hashtext('apex_reviewed_migration'))"))
                lock.commit()
    final=status(workspace,app)
    if not final['schema_ready']:raise ValueError('Migration ended but required schema verification did not pass.')
    return final


def main(argv=None):
    parser=argparse.ArgumentParser(description='Explicit Healthcare/Life PostgreSQL checks and reviewed forward migrations.')
    parser.add_argument('workspace',choices=['healthcare','life'])
    parser.add_argument('command',choices=['check','status','preview','apply','verify'])
    parser.add_argument('--file')
    parser.add_argument('--confirm')
    parser.add_argument('--expected-database')
    parser.add_argument('--allow-remote',action='store_true')
    args=parser.parse_args(argv)
    try:
        if args.command=='preview':
            if not args.file:parser.error('preview requires --file')
            result=preview(args.workspace,args.file)
        elif args.command=='apply':
            if not (args.file and args.confirm and args.expected_database):parser.error('apply requires --file, --confirm and --expected-database')
            result=apply(args.workspace,args.file,args.confirm,args.expected_database,args.allow_remote)
        else:result=status(args.workspace)
        print(json.dumps(result,indent=2))
        if args.command in {'check','verify'} and not result['schema_ready']:return 3
        return 0
    except Exception as exc:
        # SQLAlchemy/driver exceptions may contain connection arguments or SQL data.
        from sqlalchemy.exc import SQLAlchemyError
        message='Connection/schema check failed ('+type(exc).__name__+'). Verify this target, credentials and PostgreSQL availability.' if isinstance(exc,SQLAlchemyError) else str(exc)
        print('STOP:',message,file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
