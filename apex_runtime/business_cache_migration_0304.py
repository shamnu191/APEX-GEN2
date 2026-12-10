"""Frozen Build0304 PostgreSQL display revision infrastructure.

Statement triggers stage at most 256 permanent identities per transaction/source.
A deferred constraint trigger flushes every affected source in sorted order at
commit, after normal business mutations have finished. Independent business rows
cannot deadlock merely because their source tables were updated in reverse order.
Only identities and change kinds are staged; no business values or secrets are
copied. Pending rows disappear atomically on commit and roll back with the caller.
"""
from pathlib import Path
import json
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade(op, workspace):
    bind=op.get_bind()
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table('browser_cache_sources',
        sa.Column('id',sa.BigInteger(),primary_key=True,autoincrement=True),
        sa.Column('source_table',sa.String(120),nullable=False),
        sa.Column('identity_column',sa.String(120),nullable=True),
        sa.Column('revision',sa.BigInteger(),nullable=False,server_default='1'),
        sa.Column('transaction_id',sa.BigInteger(),nullable=False,server_default='0'),
        sa.Column('journal_count',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('changed_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.UniqueConstraint('source_table',name='uq_browser_cache_source_table'),
        sa.CheckConstraint('revision > 0',name='ck_browser_cache_positive_revision'))
    op.create_table('browser_cache_changes',
        sa.Column('id',sa.BigInteger(),primary_key=True,autoincrement=True),
        sa.Column('source_id',sa.BigInteger(),sa.ForeignKey('browser_cache_sources.id'),nullable=False),
        sa.Column('revision',sa.BigInteger(),nullable=False),
        sa.Column('record_id',sa.BigInteger(),nullable=True),
        sa.Column('operation',sa.String(1),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.CheckConstraint("operation IN ('I','U','D','R')",name='ck_browser_cache_change_operation'))
    op.create_index('ix_browser_cache_changes_revision','browser_cache_changes',['source_id','revision','id'])
    op.create_index('ix_browser_cache_changes_record','browser_cache_changes',['source_id','record_id','revision'])
    op.create_table('browser_cache_pending',
        sa.Column('id',sa.BigInteger(),primary_key=True,autoincrement=True),
        sa.Column('transaction_id',sa.BigInteger(),nullable=False),
        sa.Column('source_id',sa.BigInteger(),sa.ForeignKey('browser_cache_sources.id'),nullable=False),
        sa.Column('record_ids',postgresql.ARRAY(sa.BigInteger()),nullable=True),
        sa.Column('operations',postgresql.ARRAY(sa.String(1)),nullable=True),
        sa.UniqueConstraint('transaction_id','source_id',name='uq_browser_cache_pending_transaction_source'),
        sa.CheckConstraint('transaction_id > 0',name='ck_browser_cache_pending_transaction'),
        sa.CheckConstraint('''(record_ids IS NULL AND operations IS NULL) OR
          (record_ids IS NOT NULL AND operations IS NOT NULL
           AND cardinality(record_ids) BETWEEN 1 AND 256
           AND cardinality(record_ids)=cardinality(operations)
           AND array_position(record_ids,NULL) IS NULL
           AND array_position(operations,NULL) IS NULL
           AND operations <@ ARRAY['I','U','D']::varchar[])''',name='ck_browser_cache_pending_bounded'))
    op.create_index('ix_browser_cache_pending_source','browser_cache_pending',['source_id'])
    op.execute('''CREATE FUNCTION apex_business_cache_flush_0304() RETURNS trigger
       LANGUAGE plpgsql SET search_path=public,pg_temp AS $$
       DECLARE pending_row record; new_revision bigint; current_transaction bigint;
       BEGIN
         current_transaction := txid_current();
         -- Every queued event uses the final transaction-local staging state.
         -- The first event flushes all sources; later events see an empty set.
         FOR pending_row IN
           SELECT * FROM browser_cache_pending WHERE transaction_id=current_transaction
             ORDER BY source_id
         LOOP
           -- NO KEY UPDATE is compatible with the source FK's KEY SHARE locks
           -- held by other writers staging their own private transaction rows.
           PERFORM id FROM browser_cache_sources WHERE id=pending_row.source_id FOR NO KEY UPDATE;
           UPDATE browser_cache_sources SET revision=revision+1,
             transaction_id=current_transaction,
             journal_count=coalesce(cardinality(pending_row.record_ids),-1),
             changed_at=clock_timestamp()
             WHERE id=pending_row.source_id RETURNING revision INTO new_revision;
           IF new_revision IS NULL THEN RAISE EXCEPTION 'Missing APEX display revision source'; END IF;
           IF pending_row.record_ids IS NULL THEN
             INSERT INTO browser_cache_changes(source_id,revision,record_id,operation)
               VALUES(pending_row.source_id,new_revision,NULL,'R');
           ELSE
             INSERT INTO browser_cache_changes(source_id,revision,record_id,operation)
               SELECT pending_row.source_id,new_revision,changed.record_id,changed.operation
                 FROM unnest(pending_row.record_ids,pending_row.operations) AS changed(record_id,operation);
           END IF;
           DELETE FROM browser_cache_changes
             WHERE source_id=pending_row.source_id AND revision<=new_revision-128;
           DELETE FROM browser_cache_pending WHERE id=pending_row.id;
         END LOOP;
         RETURN NULL;
       END $$''')
    op.execute('''CREATE CONSTRAINT TRIGGER apex_bc_flush_0304
       AFTER INSERT ON browser_cache_pending DEFERRABLE INITIALLY DEFERRED
       FOR EACH ROW EXECUTE FUNCTION apex_business_cache_flush_0304()''')
    op.execute('''CREATE FUNCTION apex_business_cache_changed_0304() RETURNS trigger
       LANGUAGE plpgsql SET search_path=public,pg_temp AS $$
       DECLARE source_key bigint; pending_key bigint; changed_ids bigint[];
               prior_ids bigint[]; prior_operations varchar[]; change_kind varchar(1);
               relation_name text; current_transaction bigint; overflow_setting text;
       BEGIN
         current_transaction := txid_current();
         overflow_setting := 'apex_bc_0304.r_' || TG_RELID::text;
         -- Once an R marker covers this source, later statements cannot add
         -- useful identities. SET LOCAL is transaction/savepoint aware and the
         -- full transaction ID prevents reuse across pooled connections.
         IF current_setting(overflow_setting,true)=current_transaction::text THEN RETURN NULL; END IF;
         -- Ordinary mutations take no shared revision-row write lock. A pending
         -- row is private to this transaction and bounded by its unique key.
         SELECT s.id,p.id,p.record_ids,p.operations
           INTO source_key,pending_key,prior_ids,prior_operations
           FROM browser_cache_sources s LEFT JOIN browser_cache_pending p
             ON p.source_id=s.id AND p.transaction_id=current_transaction
           WHERE s.source_table=TG_TABLE_NAME;
         IF source_key IS NULL THEN RAISE EXCEPTION 'Missing APEX display revision source'; END IF;
         IF pending_key IS NOT NULL AND prior_ids IS NULL THEN
           PERFORM set_config(overflow_setting,current_transaction::text,true);
           RETURN NULL;
         END IF;
         IF TG_OP = 'TRUNCATE' OR TG_ARGV[0]='' THEN
           changed_ids := NULL;
         ELSE
           relation_name := CASE WHEN TG_OP='DELETE' THEN 'apex_old_rows' ELSE 'apex_new_rows' END;
           IF TG_OP='UPDATE' AND TG_TABLE_NAME='users' THEN
             -- Login/password/theme timestamps are not business display changes.
             -- Compare only public labels and account eligibility, storing IDs.
             SELECT array_agg(identity) INTO changed_ids FROM (
               SELECT coalesce(n.id,o.id) AS identity
               FROM apex_new_rows n FULL JOIN apex_old_rows o ON o.id=n.id
               WHERE ROW(n.id,n.username,n.email,n.is_active,n.access_status,
                         n.staff_access,n.is_admin,n.is_factory_account,n.must_change_password)
                  IS DISTINCT FROM
                     ROW(o.id,o.username,o.email,o.is_active,o.access_status,
                         o.staff_access,o.is_admin,o.is_factory_account,o.must_change_password)
               LIMIT 257) changed;
           ELSIF TG_OP='UPDATE' THEN
             EXECUTE format('SELECT array_agg(identity) FROM (SELECT %I::bigint AS identity FROM apex_new_rows UNION ALL SELECT %I::bigint FROM apex_old_rows LIMIT 257) s',TG_ARGV[0],TG_ARGV[0]) INTO changed_ids;
           ELSE
             EXECUTE format('SELECT array_agg(identity) FROM (SELECT %I::bigint AS identity FROM %I LIMIT 257) s',TG_ARGV[0],relation_name) INTO changed_ids;
           END IF;
           IF changed_ids IS NULL THEN RETURN NULL; END IF;
         END IF;
         change_kind := left(TG_OP,1);
         IF changed_ids IS NULL OR coalesce(cardinality(prior_ids),0)+cardinality(changed_ids)>256 THEN
           prior_ids := NULL; prior_operations := NULL;
         ELSE
           prior_ids := coalesce(prior_ids,ARRAY[]::bigint[]) || changed_ids;
           prior_operations := coalesce(prior_operations,ARRAY[]::varchar[]) ||
             array_fill(change_kind::varchar,ARRAY[cardinality(changed_ids)]);
         END IF;
         IF pending_key IS NULL THEN
           INSERT INTO browser_cache_pending(transaction_id,source_id,record_ids,operations)
             VALUES(current_transaction,source_key,prior_ids,prior_operations);
         ELSE
           UPDATE browser_cache_pending SET record_ids=prior_ids,operations=prior_operations WHERE id=pending_key;
         END IF;
         IF prior_ids IS NULL THEN
           PERFORM set_config(overflow_setting,current_transaction::text,true);
         END IF;
         RETURN NULL;
       END $$''')
    catalog=json.loads((Path(__file__).parent/'catalog_data/business_cache_sources_0304.json').read_text())
    available=set(sa.inspect(bind).get_table_names())
    for table in catalog[workspace]:
        if table not in available:
            raise RuntimeError('Required cache revision source missing: '+table)
        inspector=sa.inspect(bind)
        pk=inspector.get_pk_constraint(table).get('constrained_columns') or []
        columns={c['name']:c['type'] for c in inspector.get_columns(table)}
        # Existing one-to-one entities legitimately use their BIGINT FK as
        # their permanent PK (minimum_stock_levels.item_id, for example).
        # Preserve that identity. Legacy composite control records use only a
        # dataset revision marker; never invent a positional business identity.
        identity=pk[0] if len(pk)==1 and isinstance(columns[pk[0]],sa.Integer) else ''
        bind.execute(sa.text('INSERT INTO browser_cache_sources(source_table,identity_column) VALUES (:table,:identity)'),{'table':table,'identity':identity or None})
        quoted=bind.dialect.identifier_preparer.quote(table)
        for operation,reference in [('INSERT','REFERENCING NEW TABLE AS apex_new_rows'),
                                    ('UPDATE','REFERENCING OLD TABLE AS apex_old_rows NEW TABLE AS apex_new_rows'),
                                    ('DELETE','REFERENCING OLD TABLE AS apex_old_rows'),('TRUNCATE','')]:
            name='apex_bc_'+operation.lower()+'_0304'
            literal=identity.replace("'","''")
            op.execute(f"CREATE TRIGGER {name} AFTER {operation} ON {quoted} {reference} FOR EACH STATEMENT EXECUTE FUNCTION apex_business_cache_changed_0304('{literal}')")


def downgrade():
    raise RuntimeError('Retain cache revision history; use an authorized forward migration.')


def schema_problems(connection, workspace):
    """Read-only deployment contract; a stamped head is not schema proof."""
    problems=[]
    inspector=sa.inspect(connection)
    tables=set(inspector.get_table_names())
    for name,columns in {
        'browser_cache_sources': {'id','source_table','identity_column','revision','transaction_id','journal_count','changed_at'},
        'browser_cache_changes': {'id','source_id','revision','record_id','operation','created_at'},
        'browser_cache_pending': {'id','transaction_id','source_id','record_ids','operations'},
    }.items():
        if name not in tables:
            problems.append(name+': required display revision table missing')
            continue
        actual={c['name']:c['type'] for c in inspector.get_columns(name)}
        problems.extend(name+'.'+c+': required column missing' for c in sorted(columns-set(actual)))
        for c in {'id','revision','transaction_id','source_id','record_id'} & columns:
            if str(actual.get(c)).upper()!='BIGINT':
                problems.append(name+'.'+c+': expected BIGINT')
        if inspector.get_pk_constraint(name).get('constrained_columns')!=['id']:
            problems.append(name+': permanent BIGINT primary key missing')
        if name=='browser_cache_pending':
            ids_type=actual.get('record_ids');operations_type=actual.get('operations')
            if not isinstance(ids_type,postgresql.ARRAY) or not isinstance(ids_type.item_type,sa.BigInteger):
                problems.append(name+'.record_ids: expected bounded BIGINT array')
            if not isinstance(operations_type,postgresql.ARRAY) or not isinstance(operations_type.item_type,sa.String):
                problems.append(name+'.operations: expected bounded change-kind array')
    if problems:
        return problems
    uniques={tuple(u['column_names']) for u in inspector.get_unique_constraints('browser_cache_sources')}
    if ('source_table',) not in uniques:
        problems.append('browser_cache_sources: source uniqueness missing')
    pending_uniques={tuple(u['column_names']) for u in inspector.get_unique_constraints('browser_cache_pending')}
    if ('transaction_id','source_id') not in pending_uniques:
        problems.append('browser_cache_pending: transaction/source uniqueness missing')
    for table in ('browser_cache_changes','browser_cache_pending'):
        foreign={(tuple(f['constrained_columns']),f['referred_table'],tuple(f['referred_columns'])) for f in inspector.get_foreign_keys(table)}
        if (('source_id',),'browser_cache_sources',('id',)) not in foreign:
            problems.append(table+': source foreign key missing')
    indexes={i['name'] for i in inspector.get_indexes('browser_cache_changes')}
    for name in {'ix_browser_cache_changes_revision','ix_browser_cache_changes_record'}-indexes:
        problems.append('browser_cache_changes: required index '+name+' missing')
    if 'ix_browser_cache_pending_source' not in {i['name'] for i in inspector.get_indexes('browser_cache_pending')}:
        problems.append('browser_cache_pending: source index missing')
    for table,required in [('browser_cache_sources','ck_browser_cache_positive_revision'),('browser_cache_changes','ck_browser_cache_change_operation'),
                           ('browser_cache_pending','ck_browser_cache_pending_transaction'),('browser_cache_pending','ck_browser_cache_pending_bounded')]:
        if required not in {c['name'] for c in inspector.get_check_constraints(table)}:
            problems.append(table+': required check '+required+' missing')
    catalog=json.loads((Path(__file__).parent/'catalog_data/business_cache_sources_0304.json').read_text())
    expected=set(catalog[workspace])
    actual=set(connection.scalars(sa.text('SELECT source_table FROM browser_cache_sources')))
    for table in sorted(expected-actual):
        problems.append(table+': display revision source missing')
    functions=set(connection.scalars(sa.text("""SELECT p.proname FROM pg_proc p
        JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.pronargs=0 AND p.prorettype='trigger'::regtype
          AND p.proname IN ('apex_business_cache_changed_0304','apex_business_cache_flush_0304')""")))
    for name in {'apex_business_cache_changed_0304','apex_business_cache_flush_0304'}-functions:
        problems.append(name+': required revision function missing')
    flush=connection.execute(sa.text("""SELECT t.tgdeferrable,t.tginitdeferred,t.tgtype
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid
        WHERE n.nspname='public' AND c.relname='browser_cache_pending' AND t.tgname='apex_bc_flush_0304'
          AND NOT t.tgisinternal AND t.tgenabled IN ('O','A') AND p.proname='apex_business_cache_flush_0304'""")).one_or_none()
    if not flush or not flush[0] or not flush[1] or flush[2]!=5:
        problems.append('browser_cache_pending: deferred INSERT commit-flush trigger missing, immediate or disabled')
    triggers={(row[0],row[1],row[2]) for row in connection.execute(sa.text("""SELECT c.relname,t.tgname,t.tgtype
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid
        WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')
          AND p.proname='apex_business_cache_changed_0304'"""))}
    for table in sorted(expected):
        for kind,trigger_type in (('insert',4),('update',16),('delete',8),('truncate',32)):
            if (table,'apex_bc_'+kind+'_0304',trigger_type) not in triggers:
                problems.append(table+': '+kind+' display revision trigger missing or disabled')
    return problems
