"""Record actual Ready Dates without inventing dates for historical staging.

Revision ID: 20261103_0127_ready_items
Revises: 20261103_0126_ready

The existing append-only staging ledger and every old column remain unchanged.
New entries require a date; pre-127 entries retain NULL as not recorded. Full
PostgreSQL backups restore their data before post-data triggers are installed.
"""
from alembic import op
import sqlalchemy as sa
import re

revision = '20261103_0127_ready_items'
down_revision = '20261103_0126_ready'
branch_labels = None
depends_on = None

ADDITIONS = {'ready_to_ship_lines': {'ready_date': ('DATE', True, None)}}
NEW_TABLES = frozenset()
APPROVED_CHANGED_COLUMNS = {}
DATE_INDEX = 'ix_ready_lines_po_date'
DATE_CHECK = 'ck_ready_lines_date_business_range'
DATE_CHECK_EXPRESSION = "ready_date IS NULL OR (ready_date >= DATE '0001-01-01' AND ready_date <= DATE '9999-12-31')"
DATE_FUNCTION_NAME = 'ready_date_required_0127'
DATE_TRIGGER = 'trg_ready_lines_date_required_0127'
DATE_FUNCTION = """
BEGIN
 IF NEW.ready_date IS NULL THEN
  RAISE EXCEPTION 'Ready Date is required for new staging; historical staging dates must not be invented' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END
"""


def _normalized_check(value):
    result = str(value).lower().replace('"', '')
    result = re.sub(r'::date\b', '', result)
    result = re.sub(r"\bdate\s+(?=')", '', result)
    return re.sub(r'[\s()]', '', result)


def precheck(connection, *, applied=False, verify_legacy_null=False):
    if connection.dialect.name != 'postgresql': return ['127 requires centralized PostgreSQL.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if 'ready_to_ship_lines' not in tables: return ['127 canonical Ready staging table is missing.']
    columns = {c['name']: c for c in inspector.get_columns('ready_to_ship_lines', schema='public')}
    problems = []
    for name in ('id', 'ready_id', 'purchase_order_line_id', 'item_id', 'staged_qty'):
        if not isinstance(columns.get(name, {}).get('type'), sa.BigInteger):
            problems.append('127 canonical BIGINT field missing/wrong: ready_to_ship_lines.' + name)
    if inspector.get_pk_constraint('ready_to_ship_lines', schema='public').get('constrained_columns') != ['id']:
        problems.append('127 canonical Ready primary key is missing/wrong.')
    day = columns.get('ready_date')
    if not applied:
        if day is not None: problems.append('Future127 Ready Date exists under an earlier revision.')
    elif (day is None or not isinstance(day['type'], sa.Date) or isinstance(day['type'], sa.DateTime)
          or not day.get('nullable', False) or day.get('default') is not None or day.get('computed') is not None):
        problems.append('127 Ready Date must be independent nullable DATE without a default.')
    indexes = {i['name']: i for i in inspector.get_indexes('ready_to_ship_lines', schema='public')}
    index = indexes.get(DATE_INDEX)
    checks = {c['name']: c['sqltext'] for c in inspector.get_check_constraints('ready_to_ship_lines', schema='public')}
    function = connection.execute(sa.text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name"), {'name': DATE_FUNCTION_NAME}).scalar_one_or_none()
    trigger = connection.execute(sa.text("""SELECT p.proname,t.tgtype,t.tgenabled FROM pg_trigger t
        JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid WHERE n.nspname='public' AND c.relname='ready_to_ship_lines'
        AND t.tgname=:name AND NOT t.tgisinternal"""), {'name': DATE_TRIGGER}).one_or_none()
    if applied:
        if (index is None or index.get('column_names') != ['purchase_order_line_id', 'ready_date', 'id']
            or index.get('unique') or index.get('dialect_options', {}).get('postgresql_where')):
            problems.append('127 Ready Date index is missing/wrong.')
        expression = checks.get(DATE_CHECK, '')
        if _normalized_check(expression) != _normalized_check(DATE_CHECK_EXPRESSION):
            problems.append('127 Ready Date business range check is missing/wrong.')
        if function is None or function.strip() != DATE_FUNCTION.strip():
            problems.append('127 required Ready Date function is missing/wrong.')
        if trigger is None or tuple(trigger) != (DATE_FUNCTION_NAME, 7, 'O'):
            problems.append('127 required Ready Date insert trigger is missing/wrong.')
        if verify_legacy_null and not problems and connection.execute(sa.text(
            'SELECT EXISTS(SELECT 1 FROM ready_to_ship_lines WHERE ready_date IS NOT NULL)')).scalar_one():
            problems.append('127 migration must retain NULL for every historical Ready Date.')
    elif index is not None or DATE_CHECK in checks or function is not None or trigger is not None:
        problems.append('Future127 Ready Date schema artifacts exist under an earlier revision.')
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    problems = precheck(connection)
    if problems: raise RuntimeError('127 migration blocked: ' + ' '.join(problems))
    op.add_column('ready_to_ship_lines', sa.Column('ready_date', sa.Date(), nullable=True))
    op.create_check_constraint(DATE_CHECK, 'ready_to_ship_lines', DATE_CHECK_EXPRESSION)
    op.create_index(DATE_INDEX, 'ready_to_ship_lines', ['purchase_order_line_id', 'ready_date', 'id'])
    connection.execute(sa.text('CREATE FUNCTION ' + DATE_FUNCTION_NAME + '() RETURNS trigger LANGUAGE plpgsql AS $ready$' + DATE_FUNCTION + '$ready$'))
    connection.execute(sa.text('CREATE TRIGGER ' + DATE_TRIGGER + ' BEFORE INSERT ON ready_to_ship_lines FOR EACH ROW EXECUTE FUNCTION ' + DATE_FUNCTION_NAME + '()'))
    problems = precheck(connection, applied=True, verify_legacy_null=True)
    if problems: raise RuntimeError('127 migration verification failed: ' + ' '.join(problems))


def downgrade():
    raise RuntimeError('Ready Dates and immutable staging history are retained; destructive downgrade is not supported.')
