"""Ordered parent IDs for bounded Invoice register pages.

Only an additive non-unique index is introduced. The measured page access path
uses invoice date, creation time and permanent ID in this exact order. Existing
business rows, constraints and all earlier migration files remain unchanged.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261207_0280_invoice_paging'
down_revision = '20261207_0279_quick_modules'
branch_labels = None
depends_on = None

INDEX = 'ix_invoices_register_date_created_id'
COLUMNS = ['invoice_date', 'created_at', 'id']
# PostgreSQL btree flags: DESC = 1, NULLS FIRST = 2. Creation time/ID are
# non-null, while Invoice Date deliberately keeps unknown historical dates last.
OPTIONS = [1, 3, 3]
DEFINITION = '(invoice_date DESC NULLS LAST, created_at DESC, id DESC)'


def _indexes(connection):
    return list(connection.execute(sa.text("""
        SELECT index_relation.relname AS name, index_data.indisvalid AS valid,
               index_data.indisready AS ready, index_data.indisunique AS unique,
               access_method.amname AS method,
               index_data.indpred IS NULL AS unrestricted,
               index_data.indexprs IS NULL AS plain_columns,
               index_data.indnkeyatts = index_data.indnatts AS no_included_columns,
               index_data.indoption::smallint[] AS options,
               ARRAY(SELECT attribute.attname::text
                     FROM unnest(index_data.indkey) WITH ORDINALITY AS key(attnum, position)
                     JOIN pg_attribute AS attribute
                       ON attribute.attrelid = index_data.indrelid AND attribute.attnum = key.attnum
                     ORDER BY key.position) AS columns
        FROM pg_index AS index_data
        JOIN pg_class AS index_relation ON index_relation.oid = index_data.indexrelid
        JOIN pg_am AS access_method ON access_method.oid = index_relation.relam
        WHERE index_data.indrelid = 'invoices'::regclass
        """)).mappings())


def _same_definition(row):
    return (row['method'] == 'btree' and not row['unique'] and row['unrestricted']
        and row['plain_columns'] and row['no_included_columns']
        and list(row['columns']) == COLUMNS and list(row['options']) == OPTIONS)


def _create(connection, *, concurrent):
    indexes = _indexes(connection)
    named = next((row for row in indexes if row['name'] == INDEX), None)
    if named is not None and not _same_definition(named):
        raise RuntimeError('Invoice paging index name has an unexpected definition; review it before continuing.')
    if any(_same_definition(row) and row['valid'] and row['ready'] for row in indexes):
        # Reuse an equivalent existing index instead of creating a duplicate.
        return
    clause = ' CONCURRENTLY' if concurrent else ''
    if named is not None:
        # A cancelled concurrent build may leave this exact non-unique index
        # invalid. Rebuild only our matching index; never discard other indexes.
        connection.execute(sa.text('DROP INDEX' + clause + ' ' + INDEX))
    connection.execute(sa.text('CREATE INDEX' + clause + ' ' + INDEX + ' ON invoices ' + DEFINITION))
    if not any(row['name'] == INDEX and _same_definition(row) and row['valid'] and row['ready']
               for row in _indexes(connection)):
        raise RuntimeError('Invoice paging index did not become ready and valid.')


def upgrade():
    context = op.get_context()
    if context.as_sql:
        with context.autocommit_block():
            op.execute('CREATE INDEX CONCURRENTLY IF NOT EXISTS ' + INDEX + ' ON invoices ' + DEFINITION)
        return
    # Reviewed App Platform migrations hold a session advisory lock across
    # commits. Ordinary Alembic CLI runs also own their migration transaction.
    # The older backup/rehearsal updater supplies a locked external transaction;
    # preserve its atomicity and short lock wait instead of committing it here.
    attributes = context.config.attributes
    owns_transaction = attributes.get('connection') is None or bool(attributes.get('apex_reviewed_target'))
    if owns_transaction:
        with context.autocommit_block():
            connection = op.get_bind()
            previous = connection.execute(sa.text('SHOW lock_timeout')).scalar_one()
            try:
                connection.execute(sa.text("SET lock_timeout = '5s'"))
                _create(connection, concurrent=True)
            finally:
                connection.execute(sa.text("SELECT set_config('lock_timeout', :value, false)"), {'value': previous})
    else:
        op.execute("SET LOCAL lock_timeout = '5s'")
        _create(op.get_bind(), concurrent=False)


def downgrade():
    raise RuntimeError('The additive Invoice paging index is retained. Use the previous compatible application without dropping it.')
