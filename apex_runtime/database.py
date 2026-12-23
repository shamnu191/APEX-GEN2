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
    paths += [ROOT/'apex_runtime'/name for name in ('database.py','migration_integrity.py',
        'evolution.py','proof.py','overlap.py','release.py')]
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
            c.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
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
            # Never pass an unknown database label to Alembic's prefix
            # resolver. It can only be a verified forward-compatible rollback.
            from .evolution import additions, plan
            from .overlap import capabilities
            from .proof import accepts
            chain = plan(workspace)[0]
            if len(revisions)>1 or heads!=[chain[-1]]:
                raise ValueError('Unexpected migration branch. Reconcile the lineage first.')
            current = revisions[0] if revisions else None
            history = {r.revision for r in scripts.walk_revisions()}
            ahead = bool(revisions and current not in history)
            active = current in chain or ahead
            if active:
                pending = [] if ahead else list(chain[chain.index(current)+1:])
                cap = c.execute(capabilities(workspace)).one()
                if (cap.heads != revisions or not identity or cap.identity != identity['instance_id']
                        or not accepts(workspace,cap,allow_pending=True)):
                    raise ValueError('Unverified database revision or missing ledger, notification, inventory or delivery capability.')
                # Snapshot consistency and exact predecessor checks include
                # every pending addition when jumping multiple releases.
                schema_problems = [] if ahead else _revision_schema_problems(c,scripts,revisions,pending,workspace)
                extra_tables,extra_columns,extra_indexes = additions(workspace,pending)
            else:
                # Preserve the separately reviewed local initialization route.
                # This path is never authorized by the production gate.
                pending=[r.revision for r in scripts.iterate_revisions(heads,revisions or 'base')][::-1]
                schema_problems = _revision_schema_problems(c,scripts,revisions,pending,workspace)
                extra_tables,extra_columns,extra_indexes = set(),set(),set()
            access_schema = _access_schema_report(c, workspace, names, [] if active else pending)
            schema_problems = sorted(set(schema_problems + access_schema['problems']))
            schema_fingerprint = _schema_fingerprint(c)
            columns={}
            for row in c.execute(text("SELECT table_name,column_name FROM information_schema.columns WHERE table_schema='public'")):
                columns.setdefault(row.table_name,set()).add(row.column_name)
            if active and pending:
                collisions = extra_tables.intersection(columns)
                collisions.update(f'{t}.{col}' for t,col in extra_columns if col in columns.get(t,set()))
                if extra_indexes:
                    collisions.update(extra_indexes.intersection(c.scalars(text(
                        "SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace"))))
                if collisions:
                    schema_problems.append('Objects already exist before their migration: ' + ', '.join(sorted(collisions)[:5]))
            excluded={'federation_auth_codes','federation_login_sessions'} if workspace=='life' else {n for n in db.metadata.tables if n.startswith('life_')}
            missing=[]
            if active or not pending:
                for name,table in db.metadata.tables.items():
                    if name in excluded or name in extra_tables:continue
                    for column in table.columns:
                        if (name,column.name) in extra_columns:continue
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
            'online_contract':active, 'verified_ahead':ahead, 'pending':pending,'missing_columns':sorted(missing),'source_digest':source['source_digest'],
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


def _claim_ddl_window(connection, workspace, revision):
    """Try a short lock window without forming a blocking queue behind users."""
    from .evolution import INVENTORY, NOTES, GL_HISTORY, GL_DELETE, additions
    tables,columns,_ = additions(workspace,[revision])
    alter = {table for table,_ in columns} - tables
    # Existing FK targets / trigger hosts for the frozen multi-statement SQL.
    # Read traffic may continue on these targets. A conflicting writer wins.
    share = {
        GL_DELETE: {'audit_events','healthcare_guarantee_letters','hc_gl_link_history',
                    'healthcare_guarantee_letter_asns','healthcare_guarantee_letter_asn_allocations'},
        GL_HISTORY: {'audit_events','healthcare_guarantee_letters','healthcare_guarantee_letter_asns',
                     'healthcare_guarantee_letter_asn_allocations'},
        INVENTORY['healthcare']: {'items','users','inventory_receipts','inventory_receipt_locations',
            'locations','warehouses','stock_activities','sales_areas','hospitals','operations_order_lines'},
        NOTES: {'celiac_hospitals','sales_areas','operations_orders','users','invoices','invoice_lines',
                'operations_order_lines','items','transfer_outs','customer_delivery_coverages'},
    }.get(revision,set())
    if revision == GL_DELETE:
        alter.add('hc_gl_link_history')
    for group,mode in ((share,'SHARE ROW EXCLUSIVE'),(alter,'ACCESS EXCLUSIVE')):
        if group:
            names = ','.join('public.'+connection.dialect.identifier_preparer.quote(name)
                             for name in sorted(group))
            connection.exec_driver_sql(f'LOCK TABLE {names} IN {mode} MODE NOWAIT')



def _upgrade_online(workspace, connection, cfg, report):
    """Never expose an unverified head, including between two pending steps."""
    from .overlap import capabilities
    from .proof import accepts, publish, VERSION
    from .evolution import plan
    from .configuration import production
    cfg.attributes['connection']=connection
    chain=plan(workspace)[0]
    identity=report['identity']['instance_id']
    peer=report['user_access_schema']['peer_instance']
    scripts=ScriptDirectory.from_config(cfg)
    from sqlalchemy.exc import DBAPIError
    from time import monotonic, sleep
    def verify_coordinator():
        # An interrupted PRE_DEPLOY process must not leave an orphan CLI
        # advancing more revisions. PostgreSQL owns the lifetime of the lease.
        if production():
            from .configuration import boolean_setting
            if (not boolean_setting('APEX_AUTO_MIGRATE',False)
                    or not connection.scalar(text("""
                    SELECT EXISTS (SELECT FROM pg_locks l
                      JOIN pg_stat_activity a ON a.pid=l.pid AND a.datid=l.database
                      WHERE l.locktype='advisory' AND l.granted AND l.mode='ExclusiveLock'
                        AND l.classid=337 AND l.objid=20261217 AND l.objsubid=2
                        AND a.datname=current_database() AND a.usename=current_user
                        AND a.application_name='apex-migration-coordinator' AND a.pid=:coordinator)
                    """),{'coordinator':cfg.attributes.get('coordinator',0)})):
                raise ValueError('No active paired PRE_DEPLOY coordinator for this database.')

    def apply_one(revision):
        parent=chain[chain.index(revision)-1]
        with connection.begin():
            connection.exec_driver_sql("SET LOCAL lock_timeout='4s'")
            connection.exec_driver_sql("SET LOCAL statement_timeout='90s'")
            connection.exec_driver_sql(f"SELECT version_num FROM public.{VERSION[workspace]} FOR UPDATE")
            def read(expected):
                row = connection.execute(capabilities(workspace)).one()
                if not (row.dbname == report['database'] and row.workspace == workspace
                        and row.identity == identity and row.heads == [expected] and row.peer == peer
                        and (not production() or (row.peers == 1 and peer and peer != identity))):
                    raise ValueError('Database identity, pairing or version changed while applying the approved path.')
                return row
            verify_coordinator()
            before = read(parent)
            if not accepts(workspace,before,allow_pending=True):
                raise ValueError('The predecessor contract changed before upgrade.')
            problems = _revision_schema_problems(connection,scripts,[parent],[revision],workspace)
            if problems:
                raise ValueError('Predecessor precheck failed for '+revision)
            _claim_ddl_window(connection,workspace,revision)
            connection.exec_driver_sql("SET LOCAL lock_timeout='150ms'")
            connection.exec_driver_sql("SET LOCAL statement_timeout='4s'")
            command.upgrade(cfg,revision)
            after=read(revision)
            if (not accepts(workspace,after,allow_pending=True,signing=True)
                    or _revision_schema_problems(connection,scripts,[revision],[],workspace)):
                raise ValueError('Schema contract failed before commit for '+revision)
            publish(connection,after)
            if not accepts(workspace,read(revision),allow_pending=True):
                raise ValueError('Schema ancestry verification failed before commit.')
            verify_coordinator()



    for revision in report['pending']:
        end = monotonic()+4.0
        while True:
            try:
                apply_one(revision)
                break
            except DBAPIError as error:
                if getattr(error.orig,'sqlstate',None) != '55P03':
                    raise
                if monotonic() >= end:
                    raise ValueError(f'{workspace} is busy. No changes committed for {revision}. Retry this deployment.') from None
                # The transaction and ALL its table locks have been released.
                sleep(.18)


def apply(workspace,path,confirmation,expected_database,allow_remote=False,coordinator=None):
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
        cfg.attributes['coordinator']=coordinator
        with app.extensions['sqlalchemy'].engine.connect() as lock:
            if lock.scalar(text('SELECT current_database()'))!=expected_database:
                raise ValueError('The connected migration database changed after review.')
            if not lock.scalar(text("SELECT pg_try_advisory_lock(hashtext('apex_reviewed_migration'))")):
                raise ValueError('Another reviewed migration is running for this database.')
            lock.commit()
            try:
                if status(workspace,app)!=report:
                    raise ValueError('Database/source changed while acquiring the migration lock. Review a fresh preview.')
                if report['online_contract']:
                    _upgrade_online(workspace,lock,cfg,report)
                else:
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
    parser.add_argument('--coordinator',type=int,help=argparse.SUPPRESS)
    args=parser.parse_args(argv)
    try:
        if args.command=='preview':
            if not args.file:parser.error('preview requires --file')
            result=preview(args.workspace,args.file)
        elif args.command=='apply':
            if not (args.file and args.confirm and args.expected_database):parser.error('apply requires --file, --confirm and --expected-database')
            result=apply(args.workspace,args.file,args.confirm,args.expected_database,args.allow_remote,args.coordinator)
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
