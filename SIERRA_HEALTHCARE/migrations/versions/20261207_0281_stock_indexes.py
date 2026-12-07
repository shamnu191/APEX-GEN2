"""Cover only internal inventory movements in the canonical stock ledger.

The measured stock aggregate accesses each direction by its allocation ID and
internal quantity. These partial covering indexes avoid scanning unrelated
receipt/delivery activities. No business row, key or constraint changes.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261207_0281_stock_indexes'
down_revision = '20261207_0280_invoice_paging'
branch_labels = None
depends_on = None

INDEXES = (
    ('ix_stock_internal_from_quantity', 'from_inventory_allocation_id'),
    ('ix_stock_internal_to_quantity', 'to_inventory_allocation_id'),
)


def _indexes(connection):
    return list(connection.execute(sa.text("""
        SELECT index_relation.relname AS name, index_data.indisvalid AS valid,
               index_data.indisready AS ready, index_data.indisunique AS unique,
               access_method.amname AS method,
               pg_get_expr(index_data.indpred, index_data.indrelid) AS predicate,
               index_data.indexprs IS NULL AS plain_columns,
               index_data.indnkeyatts AS key_count,
               index_data.indoption::smallint[] AS options,
               ARRAY(SELECT attribute.attname::text
                     FROM unnest(index_data.indkey) WITH ORDINALITY AS key(attnum, position)
                     JOIN pg_attribute AS attribute
                       ON attribute.attrelid = index_data.indrelid AND attribute.attnum = key.attnum
                     ORDER BY key.position) AS columns
        FROM pg_index AS index_data
        JOIN pg_class AS index_relation ON index_relation.oid = index_data.indexrelid
        JOIN pg_am AS access_method ON access_method.oid = index_relation.relam
        WHERE index_data.indrelid = 'stock_activities'::regclass
        """)).mappings())


def _same_definition(row, column):
    predicate = ''.join(str(row['predicate'] or '').lower().split()).replace('(', '').replace(')', '')
    return (row['method'] == 'btree' and not row['unique'] and row['plain_columns']
        and int(row['key_count']) == 1 and list(row['columns']) == [column, 'internal_quantity']
        and list(row['options']) == [0] and predicate == 'internal_quantityisnotnull')


def _create(connection, *, concurrent):
    for name, column in INDEXES:
        indexes = _indexes(connection)
        named = next((row for row in indexes if row['name'] == name), None)
        if named is not None and not _same_definition(named, column):
            raise RuntimeError('Internal stock index name has an unexpected definition; review it before continuing.')
        if any(_same_definition(row, column) and row['valid'] and row['ready'] for row in indexes):
            continue
        clause = ' CONCURRENTLY' if concurrent else ''
        if named is not None:
            # Recover only this exact interrupted index build; preserve all
            # unrelated indexes and the session advisory migration lock.
            connection.execute(sa.text('DROP INDEX' + clause + ' ' + name))
        connection.execute(sa.text('CREATE INDEX' + clause + ' ' + name + ' ON stock_activities ('
            + column + ') INCLUDE (internal_quantity) WHERE internal_quantity IS NOT NULL'))
        if not any(row['name'] == name and _same_definition(row, column) and row['valid'] and row['ready']
                   for row in _indexes(connection)):
            raise RuntimeError('Internal stock index did not become ready and valid.')


def upgrade():
    context = op.get_context()
    if context.as_sql:
        with context.autocommit_block():
            for name, column in INDEXES:
                op.execute('CREATE INDEX CONCURRENTLY IF NOT EXISTS ' + name + ' ON stock_activities ('
                    + column + ') INCLUDE (internal_quantity) WHERE internal_quantity IS NOT NULL')
        return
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
        # The backup/rehearsal updater owns an external transaction. Preserve
        # its atomicity and bounded lock wait instead of committing it here.
        op.execute("SET LOCAL lock_timeout = '5s'")
        _create(op.get_bind(), concurrent=False)


def downgrade():
    raise RuntimeError('The additive internal-stock indexes are retained. Use the previous compatible application without dropping them.')
