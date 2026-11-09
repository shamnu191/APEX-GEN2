"""Personal table appearance in the central PostgreSQL database.

Additive only. Existing global defaults, operational records, permissions and
historical migrations are not rewritten. Browser lookup caching adds no second
database and no operational mirror tables.
"""
from alembic import op
import sqlalchemy as sa
import re

revision = '20261103_0125_personal'
down_revision = '20261102_0122_requester'
branch_labels = None
depends_on = None

ADDITIONS = {}
APPROVED_CHANGED_COLUMNS = {}
EXISTING_UNIQUE = {}
EXISTING_CHECKS = {}
PREVIOUS_CHECKS = {}
REPLACED_CHECKS = {}

NEW_TABLE_CONTRACT = {
    'user_table_layouts': {
        'columns': {'id': ('BIGINT', False), 'user_id': ('BIGINT', False),
                    'table_key': ('VARCHAR(190)', False), 'version': ('INTEGER', False),
                    'borders': ('VARCHAR(12)', True), 'density': ('VARCHAR(7)', True), 'wrap_text': ('BOOLEAN', True),
                    'created_at': ('TIMESTAMP WITH TIME ZONE', False), 'updated_at': ('TIMESTAMP WITH TIME ZONE', False)},
        'foreign_keys': [(('user_id',), 'users', ('id',), 'CASCADE')],
        'unique': {'uq_user_table_layouts_user_key': ('user_id', 'table_key')},
        'checks': {'ck_user_table_layouts_version': 'version >= 1',
                   'ck_user_table_layouts_borders': "borders IS NULL OR borders IN ('none','horizontal','grid')",
                   'ck_user_table_layouts_density': "density IS NULL OR density IN ('compact','normal')"},
        'indexes': {'ix_user_table_layouts_table_key': (('table_key',), False, None)},
    },
    'user_table_layout_columns': {
        'columns': {'id': ('BIGINT', False), 'user_table_layout_id': ('BIGINT', False), 'column_key': ('VARCHAR(120)', False),
                    'width': ('INTEGER', True), 'body_alignment': ('VARCHAR(6)', True), 'header_alignment': ('VARCHAR(6)', True),
                    'visible': ('BOOLEAN', True), 'position': ('INTEGER', True), 'updated_at': ('TIMESTAMP WITH TIME ZONE', False)},
        'foreign_keys': [(('user_table_layout_id',), 'user_table_layouts', ('id',), 'CASCADE')],
        'unique': {'uq_user_table_layout_columns_key': ('user_table_layout_id', 'column_key')},
        'checks': {'ck_user_table_layout_columns_width': 'width IS NULL OR (width >= 48 AND width <= 900)',
                   'ck_user_table_layout_columns_position': 'position IS NULL OR (position >= 0 AND position <= 199)',
                   'ck_user_table_layout_columns_body': "body_alignment IS NULL OR body_alignment IN ('left','center','right')",
                   'ck_user_table_layout_columns_header': "header_alignment IS NULL OR header_alignment IN ('left','center','right')"},
        'indexes': {},
    },
}
NEW_TABLES = frozenset(NEW_TABLE_CONTRACT)


def _normalized_check(expression):
    # PostgreSQL quotes the reserved column name "position" when deparsing the
    # constraint. Quotes do not alter these fixed, lower-case schema identifiers.
    value = str(expression).lower().replace('"', '')
    value = re.sub(r'::(?:character varying|text|bigint|integer|boolean)(?:\[\])?', '', value)
    value = re.sub(r'=\s*any\s*\(\s*array\s*\[([^]]+)\]\s*\)', r' in (\1)', value)
    return re.sub(r'[\s()]', '', value)


def precheck(connection, *, applied=False, verify_empty=False):
    if connection.dialect.name != 'postgresql':
        return ['125 requires the centralized PostgreSQL database.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if 'users' not in tables:
        return ['125 canonical Users table is missing.']
    user_columns = {column['name']: column for column in inspector.get_columns('users', schema='public')}
    if not isinstance(user_columns.get('id', {}).get('type'), sa.BigInteger):
        return ['125 requires canonical BIGINT User identities.']
    problems = []
    for table, spec in NEW_TABLE_CONTRACT.items():
        if not applied:
            if table in tables:
                problems.append('Future125 table exists under an earlier revision: ' + table)
            continue
        if table not in tables:
            problems.append('125 personal preference table missing: ' + table)
            continue
        columns = {column['name']: column for column in inspector.get_columns(table, schema='public')}
        for name, (kind, nullable) in spec['columns'].items():
            column = columns.get(name)
            kind_matches = bool(column is not None and (isinstance(column['type'], sa.DateTime) and column['type'].timezone
                if kind == 'TIMESTAMP WITH TIME ZONE' else column is not None and str(column['type']).upper() == kind))
            if column is None or not kind_matches or bool(column['nullable']) != nullable:
                problems.append('125 field missing/wrong: ' + table + '.' + name)
        if inspector.get_pk_constraint(table, schema='public').get('constrained_columns') != ['id'] or not columns.get('id', {}).get('identity'):
            problems.append('125 BIGINT identity primary key missing: ' + table)
        foreign_keys = inspector.get_foreign_keys(table, schema='public')
        for fields, target, target_fields, ondelete in spec['foreign_keys']:
            if not any(tuple(value['constrained_columns']) == fields and value['referred_table'] == target
                       and tuple(value['referred_columns']) == target_fields
                       and value.get('options', {}).get('ondelete') == ondelete for value in foreign_keys):
                problems.append('125 canonical relationship missing/wrong: ' + table)
        unique = {value['name']: tuple(value['column_names']) for value in inspector.get_unique_constraints(table, schema='public')}
        for name, fields in spec['unique'].items():
            if unique.get(name) != fields:
                problems.append('125 unique preference identity missing/wrong: ' + table + '.' + name)
        checks = {value['name']: value['sqltext'] for value in inspector.get_check_constraints(table, schema='public')}
        for name, expression in spec['checks'].items():
            if _normalized_check(checks.get(name, '')) != _normalized_check(expression):
                problems.append('125 check missing/wrong: ' + table + '.' + name)
        indexes = {value['name']: value for value in inspector.get_indexes(table, schema='public')}
        for name, (fields, unique_index, _predicate) in spec['indexes'].items():
            actual = indexes.get(name)
            if actual is None or tuple(actual['column_names']) != fields or bool(actual['unique']) != unique_index:
                problems.append('125 index missing/wrong: ' + table + '.' + name)
        if verify_empty and connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM ' + table + ')')).scalar_one():
            problems.append('125 migration must not invent personal preferences: ' + table)
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    problems = precheck(connection)
    if problems:
        raise RuntimeError('125 migration blocked: ' + ' '.join(problems))
    op.create_table('user_table_layouts',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('table_key', sa.String(190), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('borders', sa.String(12), nullable=True),
        sa.Column('density', sa.String(7), nullable=True),
        sa.Column('wrap_text', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('user_id', 'table_key', name='uq_user_table_layouts_user_key'),
        sa.CheckConstraint('version >= 1', name='ck_user_table_layouts_version'),
        sa.CheckConstraint("borders IS NULL OR borders IN ('none','horizontal','grid')", name='ck_user_table_layouts_borders'),
        sa.CheckConstraint("density IS NULL OR density IN ('compact','normal')", name='ck_user_table_layouts_density'))
    op.create_index('ix_user_table_layouts_table_key', 'user_table_layouts', ['table_key'])
    op.create_table('user_table_layout_columns',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('user_table_layout_id', sa.BigInteger(), sa.ForeignKey('user_table_layouts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('column_key', sa.String(120), nullable=False),
        sa.Column('width', sa.Integer(), nullable=True),
        sa.Column('body_alignment', sa.String(6), nullable=True),
        sa.Column('header_alignment', sa.String(6), nullable=True),
        sa.Column('visible', sa.Boolean(), nullable=True),
        sa.Column('position', sa.Integer(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('user_table_layout_id', 'column_key', name='uq_user_table_layout_columns_key'),
        sa.CheckConstraint('width IS NULL OR (width >= 48 AND width <= 900)', name='ck_user_table_layout_columns_width'),
        sa.CheckConstraint('position IS NULL OR (position >= 0 AND position <= 199)', name='ck_user_table_layout_columns_position'),
        sa.CheckConstraint("body_alignment IS NULL OR body_alignment IN ('left','center','right')", name='ck_user_table_layout_columns_body'),
        sa.CheckConstraint("header_alignment IS NULL OR header_alignment IN ('left','center','right')", name='ck_user_table_layout_columns_header'))
    problems = precheck(connection, applied=True, verify_empty=True)
    if problems:
        raise RuntimeError('125 migration verification failed: ' + ' '.join(problems))


def downgrade():
    raise RuntimeError('Personal table preferences are preserved. Destructive downgrade is not supported.')
