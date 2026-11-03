"""Add validated display formatting to existing personal preference records.

No business table, value, permission or calculation is changed. Existing shared
preferences are retained and copied to a server-owned Life identity once, so
future saves in either workspace are independent without losing old choices.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import re

revision = '20261103_0131_designer'
down_revision = '20261103_0129_batches'
branch_labels = None
depends_on = None

ADDITIONS = {
    'user_table_layouts': {'formatting': ('JSONB', True, None)},
    'user_table_layout_columns': {'formatting': ('JSONB', True, None)},
}
NEW_TABLES = frozenset()
APPROVED_CHANGED_COLUMNS = {}
SHARED_KEYS = (
    'tasks.list', 'notifications.list',
    'auth.notification_preferences.notificationpreferenceform',
    'admin.users.openadduser',
)
LIFE_PREFIX = 'life:'
EXISTING_CHECKS = {
    'user_table_layouts': {'ck_user_table_layouts_formatting': "formatting IS NULL OR jsonb_typeof(formatting) = 'object'"},
    'user_table_layout_columns': {'ck_user_table_layout_columns_formatting': "formatting IS NULL OR jsonb_typeof(formatting) = 'object'"},
}


def _statement(source):
    return sa.text(source).bindparams(sa.bindparam('keys', expanding=True))


def _parameters():
    return {'keys': SHARED_KEYS, 'prefix': LIFE_PREFIX}


def _normalized_check(expression):
    value = re.sub(r'::(?:character varying|text|jsonb)', '', str(expression).lower())
    return re.sub(r'[\s()"]', '', value)


def shared_copy_problems(connection):
    """Exact one-time copy proof, called only before user designs can diverge."""
    problems = []
    params = _parameters()
    mismatch = connection.execute(_statement("""
        SELECT EXISTS (
          SELECT 1 FROM public.user_table_layouts source
          LEFT JOIN public.user_table_layouts copied
            ON copied.user_id = source.user_id AND copied.table_key = :prefix || source.table_key
          WHERE source.table_key IN :keys AND
            (copied.id IS NULL OR
             ROW(copied.version,copied.borders,copied.density,copied.wrap_text,copied.formatting,copied.created_at,copied.updated_at)
             IS DISTINCT FROM
             ROW(source.version,source.borders,source.density,source.wrap_text,source.formatting,source.created_at,source.updated_at))
        )
    """), params).scalar_one()
    if mismatch:
        problems.append('131 existing shared table preferences were not copied exactly to Life.')
    extra = connection.execute(_statement("""
        SELECT EXISTS (
          SELECT 1 FROM public.user_table_layouts copied
          WHERE copied.table_key IN (SELECT :prefix || key FROM unnest(CAST(:keys_array AS text[])) key)
            AND NOT EXISTS (SELECT 1 FROM public.user_table_layouts source
              WHERE source.user_id=copied.user_id AND copied.table_key=:prefix || source.table_key
                AND source.table_key IN :keys)
        )
    """), {**params, 'keys_array': list(SHARED_KEYS)}).scalar_one()
    if extra:
        problems.append('131 contains an unexpected Life preference copy.')
    child_mismatch = connection.execute(_statement("""
        WITH originals AS (
          SELECT copied.id AS layout_id, child.column_key, child.width, child.body_alignment,
                 child.header_alignment, child.visible, child.position, child.formatting, child.updated_at
          FROM public.user_table_layouts source
          JOIN public.user_table_layouts copied
            ON copied.user_id=source.user_id AND copied.table_key=:prefix || source.table_key
          JOIN public.user_table_layout_columns child ON child.user_table_layout_id=source.id
          WHERE source.table_key IN :keys
        ), copies AS (
          SELECT copied.id AS layout_id, child.column_key, child.width, child.body_alignment,
                 child.header_alignment, child.visible, child.position, child.formatting, child.updated_at
          FROM public.user_table_layouts source
          JOIN public.user_table_layouts copied
            ON copied.user_id=source.user_id AND copied.table_key=:prefix || source.table_key
          JOIN public.user_table_layout_columns child ON child.user_table_layout_id=copied.id
          WHERE source.table_key IN :keys
        )
        SELECT EXISTS ((SELECT * FROM originals EXCEPT ALL SELECT * FROM copies)
          UNION ALL (SELECT * FROM copies EXCEPT ALL SELECT * FROM originals))
    """), params).scalar_one()
    if child_mismatch:
        problems.append('131 existing shared column preferences were not copied exactly to Life.')
    return problems


def precheck(connection, *, applied=False, verify_backfill=False):
    if connection.dialect.name != 'postgresql':
        return ['131 requires the centralized PostgreSQL database.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    required = {'users', *ADDITIONS}
    if not required.issubset(tables):
        return ['131 requires the existing canonical Users and personal preference tables.']
    problems = []
    for table in required:
        columns = {column['name']: column for column in inspector.get_columns(table, schema='public')}
        if not isinstance(columns.get('id', {}).get('type'), sa.BigInteger):
            problems.append('131 requires canonical BIGINT identity: ' + table)
    for table in ADDITIONS:
        columns = {column['name']: column for column in inspector.get_columns(table, schema='public')}
        column = columns.get('formatting')
        checks = {value['name']: value['sqltext'] for value in inspector.get_check_constraints(table, schema='public')}
        if not applied:
            if column is not None or set(EXISTING_CHECKS[table]).intersection(checks):
                problems.append('Future131 formatting exists under an earlier revision: ' + table)
        else:
            if column is None or str(column['type']).upper() != 'JSONB' or not column['nullable']:
                problems.append('131 nullable JSONB formatting missing/wrong: ' + table)
            for name, expression in EXISTING_CHECKS[table].items():
                if _normalized_check(checks.get(name, '')) != _normalized_check(expression):
                    problems.append('131 formatting object constraint missing/wrong: ' + table)
    if not applied:
        future = connection.execute(sa.text(
            'SELECT EXISTS(SELECT 1 FROM public.user_table_layouts WHERE table_key IN :keys)'
        ).bindparams(sa.bindparam('keys', expanding=True)),
            {'keys': tuple(LIFE_PREFIX + key for key in SHARED_KEYS)}).scalar_one()
        if future:
            problems.append('Future131 scoped Life preferences exist under an earlier revision.')
    if applied and verify_backfill and not problems:
        problems.extend(shared_copy_problems(connection))
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    connection.execute(sa.text('LOCK TABLE public.user_table_layouts, public.user_table_layout_columns IN ACCESS EXCLUSIVE MODE'))
    problems = precheck(connection)
    if problems:
        raise RuntimeError('131 migration blocked: ' + ' '.join(problems))
    for table in ADDITIONS:
        op.add_column(table, sa.Column('formatting', postgresql.JSONB(none_as_null=True), nullable=True))
        for name, expression in EXISTING_CHECKS[table].items():
            op.create_check_constraint(name, table, expression)
    connection.execute(_statement("""
        INSERT INTO public.user_table_layouts
          (user_id,table_key,version,borders,density,wrap_text,formatting,created_at,updated_at)
        SELECT user_id,:prefix || table_key,version,borders,density,wrap_text,formatting,created_at,updated_at
        FROM public.user_table_layouts WHERE table_key IN :keys
        ON CONFLICT (user_id,table_key) DO NOTHING
    """), _parameters())
    connection.execute(_statement("""
        INSERT INTO public.user_table_layout_columns
          (user_table_layout_id,column_key,width,body_alignment,header_alignment,visible,position,formatting,updated_at)
        SELECT copied.id,child.column_key,child.width,child.body_alignment,child.header_alignment,
               child.visible,child.position,child.formatting,child.updated_at
        FROM public.user_table_layouts source
        JOIN public.user_table_layouts copied
          ON copied.user_id=source.user_id AND copied.table_key=:prefix || source.table_key
        JOIN public.user_table_layout_columns child ON child.user_table_layout_id=source.id
        WHERE source.table_key IN :keys
        ON CONFLICT (user_table_layout_id,column_key) DO NOTHING
    """), _parameters())
    problems = precheck(connection, applied=True, verify_backfill=True)
    if problems:
        raise RuntimeError('131 migration verification failed: ' + ' '.join(problems))


def downgrade():
    raise RuntimeError('Personal Table Designer settings are preserved; destructive downgrade is not supported.')
