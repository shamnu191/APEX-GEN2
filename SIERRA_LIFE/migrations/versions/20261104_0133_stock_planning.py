"""Add minimum targets, reviewed imports and same-PO update submissions.

Existing item, stock, Sales Order and Purchase Order rows are unchanged.
"""
import re
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = '20261104_0133_stock_planning'
down_revision = '20261104_0132_drq_approval'
branch_labels = None
depends_on = None
NEW_TABLES = frozenset(('minimum_stock_levels','minimum_stock_imports','minimum_stock_import_rows','purchase_order_updates'))
NEW_TABLE_CONTRACT = {'minimum_stock_import_rows': {'checks': {'ck_minimum_stock_import_result': 'result '
                                                                            'IN '
                                                                            "('Changed','Unchanged','Invalid','Conflict')"},
                               'columns': {'expected_version': ('BIGINT',
                                                                False),
                                           'id': ('BIGINT', False),
                                           'import_id': ('BIGINT', False),
                                           'item_code': ('VARCHAR(160)', False),
                                           'item_id': ('BIGINT', True),
                                           'item_name': ('VARCHAR(300)', False),
                                           'new_quantity': ('BIGINT', True),
                                           'nupco_code': ('VARCHAR(160)',
                                                          False),
                                           'old_quantity': ('BIGINT', True),
                                           'remarks': ('TEXT', False),
                                           'result': ('VARCHAR(16)', False),
                                           'row_number': ('BIGINT', False)},
                               'foreign_keys': [(('item_id',),
                                                 ('items.id',),
                                                 'RESTRICT'),
                                                (('import_id',),
                                                 ('minimum_stock_imports.id',),
                                                 'RESTRICT')],
                               'indexes': {'ix_minimum_stock_import_rows_import_id': ('import_id',),
                                           'ix_minimum_stock_import_rows_item_id': ('item_id',)},
                               'unique': {'uq_minimum_stock_import_row': ('import_id',
                                                                          'row_number')}},
 'minimum_stock_imports': {'checks': {'ck_minimum_stock_import_status': 'status '
                                                                        'IN '
                                                                        "('PREVIEW','APPLIED')"},
                           'columns': {'actor_id': ('BIGINT', False),
                                       'applied_at': ('TIMESTAMP WITH TIME '
                                                      'ZONE',
                                                      True),
                                       'counts': ('JSONB', False),
                                       'created_at': ('TIMESTAMP WITH TIME '
                                                      'ZONE',
                                                      False),
                                       'id': ('BIGINT', False),
                                       'status': ('VARCHAR(16)', False)},
                           'foreign_keys': [(('actor_id',),
                                             ('users.id',),
                                             'RESTRICT')],
                           'indexes': {'ix_minimum_stock_imports_actor_id': ('actor_id',)},
                           'unique': {}},
 'minimum_stock_levels': {'checks': {'ck_minimum_stock_quantity': 'quantity IS '
                                                                  'NULL OR '
                                                                  'quantity >= '
                                                                  '0',
                                     'ck_minimum_stock_version': 'version >= '
                                                                 '1'},
                          'columns': {'item_id': ('BIGINT', False),
                                      'quantity': ('BIGINT', True),
                                      'updated_at': ('TIMESTAMP WITH TIME ZONE',
                                                     False),
                                      'updated_by': ('BIGINT', False),
                                      'version': ('BIGINT', False)},
                          'foreign_keys': [(('updated_by',),
                                            ('users.id',),
                                            'RESTRICT'),
                                           (('item_id',),
                                            ('items.id',),
                                            'RESTRICT')],
                          'indexes': {},
                          'unique': {}},
 'purchase_order_updates': {'checks': {'ck_po_update_status': 'status IN '
                                                              "('DRAFT','APPLIED','PENDING_REVIEW')"},
                            'columns': {'actor_id': ('BIGINT', False),
                                        'cancellation_request_id': ('BIGINT',
                                                                    True),
                                        'created_at': ('TIMESTAMP WITH TIME '
                                                       'ZONE',
                                                       False),
                                        'id': ('BIGINT', False),
                                        'payload': ('JSONB', False),
                                        'payload_sha256': ('VARCHAR(64)',
                                                           False),
                                        'purchase_order_id': ('BIGINT', False),
                                        'request_key': ('VARCHAR(80)', False),
                                        'status': ('VARCHAR(20)', False)},
                            'foreign_keys': [(('cancellation_request_id',),
                                              ('purchase_order_cancellation_requests.id',),
                                              'RESTRICT'),
                                             (('purchase_order_id',),
                                              ('purchase_orders.id',),
                                              'RESTRICT'),
                                             (('actor_id',),
                                              ('users.id',),
                                              'RESTRICT')],
                            'indexes': {'ix_purchase_order_updates_actor_id': ('actor_id',),
                                        'ix_purchase_order_updates_cancellation_request_id': ('cancellation_request_id',),
                                        'ix_purchase_order_updates_purchase_order_id': ('purchase_order_id',)},
                            'unique': {'uq_po_update_key': ('purchase_order_id',
                                                            'request_key')}}}
ADDITIONS = {}
APPROVED_CHANGED_COLUMNS = {}


def _normal(expression):
    value=str(expression).lower().replace('"','')
    value=re.sub(r'::(?:character varying|text|bigint|integer)(?:\[\])?','',value)
    value=re.sub(r'=\s*any\s*\(\s*array\s*\[([^]]+)\]\s*\)',r' in (\1)',value)
    return re.sub(r'[\s()]','',value)


def precheck(connection, *, applied=False, verify_empty=False):
    if connection.dialect.name != 'postgresql':
        return ['0133 requires centralized PostgreSQL.']
    inspector=sa.inspect(connection)
    tables=set(inspector.get_table_names(schema='public'))
    problems=[]
    for name in ('items','users','purchase_orders','purchase_order_cancellation_requests'):
        if name not in tables:
            problems.append('Missing canonical table: '+name)
            continue
        cols={row['name']:row for row in inspector.get_columns(name,schema='public')}
        if not isinstance(cols['id']['type'],sa.BigInteger):
            problems.append('Canonical BIGINT identity required: '+name)
    for name in NEW_TABLES:
        if applied != (name in tables):
            problems.append('0133 table does not match revision: '+name)
        elif applied:
            columns={row['name']:row for row in inspector.get_columns(name,schema='public')}
            identity='item_id' if name=='minimum_stock_levels' else 'id'
            if not isinstance(columns.get(identity,{}).get('type'),sa.BigInteger):
                problems.append('0133 BIGINT identity missing: '+name)
            if inspector.get_pk_constraint(name,schema='public').get('constrained_columns') != [identity]:
                problems.append('0133 primary key missing: '+name)
            spec=NEW_TABLE_CONTRACT[name]
            for field,(kind,nullable) in spec['columns'].items():
                actual=columns.get(field)
                actual_kind = str(actual['type'].compile(dialect=connection.dialect)).upper() if actual else None
                if actual is None or actual_kind!=kind or bool(actual['nullable'])!=nullable:
                    problems.append('0133 column mismatch: '+name+'.'+field)
            if identity=='id' and not columns.get('id',{}).get('identity'):
                problems.append('0133 identity generator missing: '+name)
            checks={c['name']:c['sqltext'] for c in inspector.get_check_constraints(name,schema='public')}
            for key,value in spec['checks'].items():
                if _normal(checks.get(key,''))!=_normal(value): problems.append('0133 check missing: '+key)
            unique={c['name']:tuple(c['column_names']) for c in inspector.get_unique_constraints(name,schema='public')}
            for key,value in spec['unique'].items():
                if unique.get(key)!=value: problems.append('0133 uniqueness missing: '+key)
            indexes={c['name']:tuple(c['column_names']) for c in inspector.get_indexes(name,schema='public')}
            for key,value in spec['indexes'].items():
                if indexes.get(key)!=value: problems.append('0133 index missing: '+key)
            fks=inspector.get_foreign_keys(name,schema='public')
            for local,remote,ondelete in spec['foreign_keys']:
                if not any(tuple(f['constrained_columns'])==local and tuple(f['referred_table']+'.'+c for c in f['referred_columns'])==remote and f.get('options',{}).get('ondelete')==ondelete for f in fks):
                    problems.append('0133 canonical foreign key missing: '+name+'.'+','.join(local))
            if verify_empty and connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM public.'+name+')')).scalar_one():
                problems.append('0133 must not manufacture historical records: '+name)
    return problems


def upgrade():
    connection=op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    problems=precheck(connection)
    if problems: raise RuntimeError(' '.join(problems))
    # Reviewed additive PostgreSQL DDL.
    op.create_table('minimum_stock_levels',
    sa.Column('item_id', sa.BigInteger(), nullable=False),
    sa.Column('quantity', sa.BigInteger(), nullable=True),
    sa.Column('version', sa.BigInteger(), nullable=False),
    sa.Column('updated_by', sa.BigInteger(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('quantity IS NULL OR quantity >= 0', name='ck_minimum_stock_quantity'),
    sa.CheckConstraint('version >= 1', name='ck_minimum_stock_version'),
    sa.ForeignKeyConstraint(['item_id'], ['items.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('item_id')
    )
    op.create_table('minimum_stock_imports',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('actor_id', sa.BigInteger(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('counts', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('PREVIEW','APPLIED')", name='ck_minimum_stock_import_status'),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_minimum_stock_imports_actor_id'), 'minimum_stock_imports', ['actor_id'], unique=False)
    op.create_table('minimum_stock_import_rows',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('import_id', sa.BigInteger(), nullable=False),
    sa.Column('row_number', sa.BigInteger(), nullable=False),
    sa.Column('item_id', sa.BigInteger(), nullable=True),
    sa.Column('item_code', sa.String(length=160), nullable=False),
    sa.Column('nupco_code', sa.String(length=160), nullable=False),
    sa.Column('item_name', sa.String(length=300), nullable=False),
    sa.Column('old_quantity', sa.BigInteger(), nullable=True),
    sa.Column('new_quantity', sa.BigInteger(), nullable=True),
    sa.Column('expected_version', sa.BigInteger(), nullable=False),
    sa.Column('result', sa.String(length=16), nullable=False),
    sa.Column('remarks', sa.Text(), nullable=False),
    sa.CheckConstraint("result IN ('Changed','Unchanged','Invalid','Conflict')", name='ck_minimum_stock_import_result'),
    sa.ForeignKeyConstraint(['import_id'], ['minimum_stock_imports.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['item_id'], ['items.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('import_id', 'row_number', name='uq_minimum_stock_import_row')
    )
    op.create_index(op.f('ix_minimum_stock_import_rows_import_id'), 'minimum_stock_import_rows', ['import_id'], unique=False)
    op.create_index(op.f('ix_minimum_stock_import_rows_item_id'), 'minimum_stock_import_rows', ['item_id'], unique=False)
    op.create_table('purchase_order_updates',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('purchase_order_id', sa.BigInteger(), nullable=False),
    sa.Column('actor_id', sa.BigInteger(), nullable=False),
    sa.Column('request_key', sa.String(length=80), nullable=False),
    sa.Column('payload_sha256', sa.String(length=64), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('cancellation_request_id', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('DRAFT','APPLIED','PENDING_REVIEW')", name='ck_po_update_status'),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['cancellation_request_id'], ['purchase_order_cancellation_requests.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['purchase_order_id'], ['purchase_orders.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('purchase_order_id', 'request_key', name='uq_po_update_key')
    )
    op.create_index(op.f('ix_purchase_order_updates_actor_id'), 'purchase_order_updates', ['actor_id'], unique=False)
    op.create_index(op.f('ix_purchase_order_updates_cancellation_request_id'), 'purchase_order_updates', ['cancellation_request_id'], unique=False)
    op.create_index(op.f('ix_purchase_order_updates_purchase_order_id'), 'purchase_order_updates', ['purchase_order_id'], unique=False)

    problems=precheck(connection,applied=True,verify_empty=True)
    if problems: raise RuntimeError(' '.join(problems))


def downgrade():
    raise RuntimeError('Planning targets and audit/import history are preserved; destructive downgrade is not supported.')
