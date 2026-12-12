"""Frozen local-only pairing repair schema. Never pairs or changes an identity."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


def upgrade(op, workspace):
    if workspace not in {'healthcare', 'life'}:
        raise ValueError('An explicit workspace is required.')
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table('intercompany_pairing_operations',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('operation_key', sa.String(36), nullable=False),
        sa.Column('plan_sha256', sa.String(64), nullable=False),
        sa.Column('admin_identity_id', sa.BigInteger(), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT')),
        sa.Column('local_instance_id', sa.String(36), nullable=False),
        sa.Column('peer_instance_id', sa.String(36), nullable=False),
        sa.Column('previous_instance_id', sa.String(36)),
        sa.Column('plan', JSONB(), nullable=False),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('operation_key', name='uq_intercompany_pairing_operation_key'),
        sa.CheckConstraint('admin_identity_id > 0', name='ck_intercompany_pairing_admin_positive'),
        sa.CheckConstraint('local_instance_id <> peer_instance_id', name='ck_intercompany_pairing_distinct'))
    # Explicit repair reviews must be able to find conflicting destinations
    # without reading the full outbox payload register into application RAM.
    op.create_index('ix_intercompany_outbox_destination_instance', 'intercompany_outbox',
                    [sa.text("(payload->>'destination_instance')")])
    op.create_index('ix_intercompany_pending_access', 'intercompany_outbox', ['attempts', 'id'],
                    postgresql_where=sa.text("acknowledged_at IS NULL AND payload->>'protocol'='access-v1'"))


def schema_problems(connection, workspace):
    inspector = sa.inspect(connection)
    name = 'intercompany_pairing_operations'
    if not inspector.has_table(name, schema='public'):
        return [name + ' is missing']
    columns = {c['name']: c for c in inspector.get_columns(name, schema='public')}
    required = {'id','operation_key','plan_sha256','admin_identity_id','actor_id','local_instance_id',
                'peer_instance_id','previous_instance_id','plan','applied_at'}
    problems = [name + '.' + key + ' is missing' for key in sorted(required-columns.keys())]
    for key in ('id','admin_identity_id','actor_id'):
        if key in columns and not isinstance(columns[key]['type'], sa.BigInteger):
            problems.append(name + '.' + key + ' must be BIGINT')
    if inspector.get_pk_constraint(name, schema='public').get('constrained_columns') != ['id']:
        problems.append(name + ' permanent BIGINT primary key is missing')
    if 'id' in columns and not columns['id'].get('identity'):
        problems.append(name + ' BIGINT identity generator is missing')
    unique = {tuple(c.get('column_names') or ()) for c in inspector.get_unique_constraints(name, schema='public')}
    if ('operation_key',) not in unique:
        problems.append(name + ' operation identity uniqueness is missing')
    if not any(c.get('constrained_columns') == ['actor_id'] and c.get('referred_table') == 'users'
               and c.get('referred_columns') == ['id'] for c in inspector.get_foreign_keys(name, schema='public')):
        problems.append(name + ' actor foreign key is missing')
    checks = {c['name'] for c in inspector.get_check_constraints(name, schema='public')}
    for key in ('ck_intercompany_pairing_admin_positive','ck_intercompany_pairing_distinct'):
        if key not in checks:
            problems.append(key + ' is missing')
    indexes = {i['name'] for i in inspector.get_indexes('intercompany_outbox', schema='public')}
    for key in ('ix_intercompany_outbox_destination_instance','ix_intercompany_pending_access'):
        if key not in indexes:
            problems.append(key + ' is missing')
    for row in connection.execute(sa.text('''SELECT c.relname, i.indisvalid, i.indisready,
        pg_get_indexdef(i.indexrelid) AS definition FROM pg_index i
        JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname IN
        ('ix_intercompany_outbox_destination_instance','ix_intercompany_pending_access')''')).mappings():
        if not row['indisvalid'] or not row['indisready']:
            problems.append(row['relname'] + ' is not valid and ready')
        expected = ('destination_instance', 'intercompany_outbox') if row['relname'].endswith('destination_instance') else ('attempts, id', 'acknowledged_at IS NULL', 'access-v1')
        if not all(value in row['definition'] for value in expected):
            problems.append(row['relname'] + ' has an incompatible definition')
    return problems


def downgrade():
    raise RuntimeError('Pairing review identities and audit history are retained. Use a reviewed forward correction.')
