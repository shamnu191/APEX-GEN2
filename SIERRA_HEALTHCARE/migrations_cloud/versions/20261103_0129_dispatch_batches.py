"""Preserve dispatch batches and their exact original Ready staging lineage.

Revision ID: 20261103_0129_batches
Revises: 20261103_0128_workspaces

International batches stay in shipment_line_batches. LOCAL Dispatch has its own
normalized child lot rows, without creating an artificial international Shipment.
Historical data are not backfilled with invented batches or Ready allocations.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261103_0129_batches'
down_revision = '20261103_0128_workspaces'
branch_labels = None
depends_on = None

ADDITIONS = {'shipment_line_batches': {'ready_dispatch_allocation_id': ('BIGINT', True, None)}}
NEW_TABLES = frozenset({'factory_dispatch_line_batches'})
APPROVED_CHANGED_COLUMNS = {}
LINEAGE_FUNCTION_NAME = 'dispatch_batch_lineage_0129'
TOTAL_FUNCTION_NAME = 'dispatch_batch_totals_0129'
LINEAGE_FUNCTION = """
DECLARE actual_line bigint; allocation_line bigint; movement_mode text; active_movement boolean;
BEGIN
 IF TG_OP IN ('UPDATE','DELETE') THEN
  IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
   actual_line := OLD.dispatch_line_id;
  ELSE
   SELECT dispatch_line_id INTO actual_line FROM shipment_lines WHERE id=OLD.shipment_line_id;
  END IF;
  SELECT d.is_active INTO active_movement FROM purchase_order_dispatch_lines l
   JOIN purchase_order_dispatches d ON d.id=l.dispatch_id WHERE l.id=actual_line;
  IF active_movement IS FALSE THEN
   RAISE EXCEPTION 'Cancelled Dispatch Batch history is immutable' USING ERRCODE='23514';
  END IF;
  IF TG_OP = 'DELETE' THEN
   IF OLD.ready_dispatch_allocation_id IS NOT NULL THEN
    RAISE EXCEPTION 'Reviewed Ready Batch history cannot be deleted' USING ERRCODE='23514';
   END IF;
   RETURN OLD;
  END IF;
  IF NEW.ready_dispatch_allocation_id IS DISTINCT FROM OLD.ready_dispatch_allocation_id THEN
   RAISE EXCEPTION 'Batch Ready source identity cannot be reassigned' USING ERRCODE='23514';
  END IF;
  IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
   IF NEW.dispatch_line_id IS DISTINCT FROM OLD.dispatch_line_id THEN
    RAISE EXCEPTION 'Batch Dispatch Line identity cannot be reassigned' USING ERRCODE='23514';
   END IF;
  ELSE
   IF NEW.shipment_line_id IS DISTINCT FROM OLD.shipment_line_id THEN
    RAISE EXCEPTION 'Batch Shipment Line identity cannot be reassigned' USING ERRCODE='23514';
   END IF;
  END IF;
 END IF;
 IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
  actual_line := NEW.dispatch_line_id;
  SELECT d.transport_mode INTO movement_mode FROM purchase_order_dispatch_lines l
   JOIN purchase_order_dispatches d ON d.id=l.dispatch_id WHERE l.id=actual_line;
  IF movement_mode IS DISTINCT FROM 'LOCAL' THEN
   RAISE EXCEPTION 'Local Batch requires a LOCAL canonical Dispatch Line' USING ERRCODE='23514';
  END IF;
 ELSE
  SELECT dispatch_line_id INTO actual_line FROM shipment_lines WHERE id=NEW.shipment_line_id;
 END IF;
 IF NEW.ready_dispatch_allocation_id IS NOT NULL THEN
  SELECT dispatch_line_id INTO allocation_line FROM ready_dispatch_allocations
   WHERE id=NEW.ready_dispatch_allocation_id;
  IF allocation_line IS NULL OR actual_line IS DISTINCT FROM allocation_line THEN
   RAISE EXCEPTION 'Batch and Ready allocation must identify the same Dispatch Line' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NEW;
END
"""
TOTAL_FUNCTION = """
DECLARE source_id bigint; line_id bigint; expected numeric; actual numeric;
BEGIN
 IF TG_OP = 'DELETE' THEN
  source_id := OLD.ready_dispatch_allocation_id;
 ELSE
  source_id := NEW.ready_dispatch_allocation_id;
 END IF;
 IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
  IF TG_OP = 'DELETE' THEN line_id := OLD.dispatch_line_id;
  ELSE line_id := NEW.dispatch_line_id; END IF;
  SELECT dispatched_qty INTO expected FROM purchase_order_dispatch_lines WHERE id=line_id FOR UPDATE;
  SELECT COALESCE(SUM(qty),0) INTO actual FROM factory_dispatch_line_batches WHERE dispatch_line_id=line_id;
  IF expected IS NOT NULL AND expected IS DISTINCT FROM actual THEN
   RAISE EXCEPTION 'Local Batch total must equal canonical Dispatch Line Qty' USING ERRCODE='23514';
  END IF;
 END IF;
 IF source_id IS NOT NULL THEN
  SELECT quantity INTO expected FROM ready_dispatch_allocations WHERE id=source_id FOR UPDATE;
  IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
   SELECT COALESCE(SUM(qty),0) INTO actual FROM factory_dispatch_line_batches WHERE ready_dispatch_allocation_id=source_id;
  ELSE
   SELECT COALESCE(SUM(qty),0) INTO actual FROM shipment_line_batches WHERE ready_dispatch_allocation_id=source_id;
  END IF;
  IF expected IS NOT NULL AND expected IS DISTINCT FROM actual THEN
   RAISE EXCEPTION 'Batch total must equal its exact Ready allocation Qty' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NULL;
END
"""
TRIGGERS = {
    'trg_factory_dispatch_batch_lineage_0129': ('factory_dispatch_line_batches', LINEAGE_FUNCTION_NAME, 31, False),
    'trg_shipment_batch_lineage_0129': ('shipment_line_batches', LINEAGE_FUNCTION_NAME, 31, False),
    'trg_factory_dispatch_batch_total_0129': ('factory_dispatch_line_batches', TOTAL_FUNCTION_NAME, 29, True),
    'trg_shipment_batch_total_0129': ('shipment_line_batches', TOTAL_FUNCTION_NAME, 29, True),
}


def precheck(connection, *, applied=False, verify_legacy_null=False):
    if connection.dialect.name != 'postgresql':
        return ['129 requires centralized PostgreSQL.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    required = {'purchase_order_dispatches', 'purchase_order_dispatch_lines',
        'shipment_lines', 'shipment_line_batches', 'ready_dispatch_allocations'}
    if not required <= tables:
        return ['129 canonical Dispatch/Shipment/Ready tables are missing.']
    problems = []
    for table in sorted(required):
        cols = {c['name']: c for c in inspector.get_columns(table, schema='public')}
        if not isinstance(cols.get('id', {}).get('type'), sa.BigInteger):
            problems.append('129 canonical BIGINT primary key is missing/wrong: ' + table)
    shipment_cols = {c['name']: c for c in inspector.get_columns('shipment_line_batches', schema='public')}
    addition = shipment_cols.get('ready_dispatch_allocation_id')
    if not applied:
        if NEW_TABLES & tables or addition is not None:
            problems.append('Future129 Dispatch Batch schema exists under an earlier revision.')
    else:
        if (addition is None or not isinstance(addition['type'], sa.BigInteger)
                or not addition.get('nullable', False) or addition.get('default') is not None):
            problems.append('129 Shipment Batch Ready allocation must be nullable BIGINT without a default.')
        if not NEW_TABLES <= tables:
            problems.append('129 normalized local Dispatch Batch table is missing.')
        else:
            cols = {c['name']: c for c in inspector.get_columns('factory_dispatch_line_batches', schema='public')}
            expected = {'id', 'dispatch_line_id', 'ready_dispatch_allocation_id', 'batch_number',
                'mfg_date', 'exp_date', 'qty', 'created_at', 'updated_at'}
            if set(cols) != expected:
                problems.append('129 local Dispatch Batch column contract is invalid.')
            for field in ('id', 'dispatch_line_id', 'ready_dispatch_allocation_id', 'qty'):
                if not isinstance(cols.get(field, {}).get('type'), sa.BigInteger):
                    problems.append('129 local Dispatch Batch BIGINT field is missing/wrong: ' + field)
            for field in ('mfg_date', 'exp_date'):
                if not isinstance(cols.get(field, {}).get('type'), sa.Date) or isinstance(cols.get(field, {}).get('type'), sa.DateTime):
                    problems.append('129 Batch business DATE field is missing/wrong: ' + field)
            for field in ('created_at', 'updated_at'):
                value = cols.get(field, {}).get('type')
                if not isinstance(value, sa.DateTime) or not value.timezone:
                    problems.append('129 Batch timezone timestamp is missing/wrong: ' + field)
            for field, col in cols.items():
                if col.get('nullable', False) != (field == 'ready_dispatch_allocation_id'):
                    problems.append('129 Batch nullability is wrong: ' + field)
            if inspector.get_pk_constraint('factory_dispatch_line_batches', schema='public').get('constrained_columns') != ['id']:
                problems.append('129 local Batch primary key is invalid.')
            checks = {row['name'] for row in inspector.get_check_constraints('factory_dispatch_line_batches', schema='public')}
            if checks != {'ck_factory_dispatch_batches_qty_positive', 'ck_factory_dispatch_batches_dates', 'ck_factory_dispatch_batches_number'}:
                problems.append('129 local Batch quantity/date checks are missing.')
        for table, column, target in (
                ('shipment_line_batches', 'ready_dispatch_allocation_id', 'ready_dispatch_allocations'),
                ('factory_dispatch_line_batches', 'ready_dispatch_allocation_id', 'ready_dispatch_allocations'),
                ('factory_dispatch_line_batches', 'dispatch_line_id', 'purchase_order_dispatch_lines')):
            if table not in tables: continue
            links = inspector.get_foreign_keys(table, schema='public')
            found = any(row.get('constrained_columns') == [column] and row.get('referred_table') == target
                and row.get('referred_columns') == ['id'] and str(row.get('options', {}).get('ondelete', '')).upper() == 'RESTRICT'
                for row in links)
            if not found: problems.append('129 canonical Batch foreign key is missing/wrong: ' + table + '.' + column)
        for table, name, columns in (
                ('shipment_line_batches', 'ix_shipment_line_batches_ready', ['ready_dispatch_allocation_id', 'id']),
                ('factory_dispatch_line_batches', 'ix_factory_dispatch_batches_line', ['dispatch_line_id', 'id']),
                ('factory_dispatch_line_batches', 'ix_factory_dispatch_batches_ready', ['ready_dispatch_allocation_id', 'id'])):
            if table not in tables: continue
            index = next((row for row in inspector.get_indexes(table, schema='public') if row['name'] == name), None)
            if index is None or index.get('column_names') != columns or index.get('unique'):
                problems.append('129 indexed Batch relationship is missing/wrong: ' + name)
    for name, body in ((LINEAGE_FUNCTION_NAME, LINEAGE_FUNCTION), (TOTAL_FUNCTION_NAME, TOTAL_FUNCTION)):
        existing = connection.execute(sa.text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='public' AND p.proname=:name"), {'name': name}).scalar_one_or_none()
        if applied and (existing is None or existing.strip() != body.strip()):
            problems.append('129 Batch integrity function is missing/wrong: ' + name)
        elif not applied and existing is not None:
            problems.append('Future129 Batch integrity function exists: ' + name)
    for name, (table, function, kind, deferred) in TRIGGERS.items():
        row = connection.execute(sa.text("""SELECT c.relname,p.proname,t.tgtype,t.tgenabled,t.tgdeferrable,t.tginitdeferred
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            JOIN pg_proc p ON p.oid=t.tgfoid WHERE n.nspname='public' AND t.tgname=:name AND NOT t.tgisinternal"""),
            {'name': name}).one_or_none()
        if applied and (row is None or tuple(row) != (table, function, kind, 'O', deferred, deferred)):
            problems.append('129 Batch integrity trigger is missing/wrong: ' + name)
        elif not applied and row is not None:
            problems.append('Future129 Batch integrity trigger exists: ' + name)
    if applied and verify_legacy_null and not problems:
        if connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM shipment_line_batches WHERE ready_dispatch_allocation_id IS NOT NULL)')).scalar_one():
            problems.append('129 must not invent historical Ready Batch allocations.')
        if connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM factory_dispatch_line_batches)')).scalar_one():
            problems.append('129 must not invent historical Factory Batch Details.')
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    problems = precheck(connection)
    if problems: raise RuntimeError('129 migration blocked: ' + ' '.join(problems))
    op.add_column('shipment_line_batches', sa.Column('ready_dispatch_allocation_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_shipment_batch_ready_allocation', 'shipment_line_batches', 'ready_dispatch_allocations',
        ['ready_dispatch_allocation_id'], ['id'], ondelete='RESTRICT')
    op.create_index('ix_shipment_line_batches_ready', 'shipment_line_batches', ['ready_dispatch_allocation_id', 'id'])
    op.create_table('factory_dispatch_line_batches',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('dispatch_line_id', sa.BigInteger(), sa.ForeignKey('purchase_order_dispatch_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('ready_dispatch_allocation_id', sa.BigInteger(), sa.ForeignKey('ready_dispatch_allocations.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('batch_number', sa.String(128), nullable=False),
        sa.Column('mfg_date', sa.Date(), nullable=False), sa.Column('exp_date', sa.Date(), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('qty > 0', name='ck_factory_dispatch_batches_qty_positive'),
        sa.CheckConstraint('exp_date > mfg_date', name='ck_factory_dispatch_batches_dates'),
        sa.CheckConstraint('length(btrim(batch_number)) > 0', name='ck_factory_dispatch_batches_number'))
    op.create_index('ix_factory_dispatch_batches_line', 'factory_dispatch_line_batches', ['dispatch_line_id', 'id'])
    op.create_index('ix_factory_dispatch_batches_ready', 'factory_dispatch_line_batches', ['ready_dispatch_allocation_id', 'id'])
    for name, body in ((LINEAGE_FUNCTION_NAME, LINEAGE_FUNCTION), (TOTAL_FUNCTION_NAME, TOTAL_FUNCTION)):
        connection.execute(sa.text('CREATE FUNCTION ' + name + '() RETURNS trigger LANGUAGE plpgsql AS $batch$' + body + '$batch$'))
    for name, (table, function, _kind, deferred) in TRIGGERS.items():
        ddl = ('CREATE CONSTRAINT TRIGGER ' + name + ' AFTER INSERT OR UPDATE OR DELETE ON ' + table
            + ' DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ' + function + '()') if deferred else (
            'CREATE TRIGGER ' + name + ' BEFORE INSERT OR UPDATE OR DELETE ON ' + table
            + ' FOR EACH ROW EXECUTE FUNCTION ' + function + '()')
        connection.execute(sa.text(ddl))
    problems = precheck(connection, applied=True, verify_legacy_null=True)
    if problems: raise RuntimeError('129 migration verification failed: ' + ' '.join(problems))


def downgrade():
    raise RuntimeError('Canonical Dispatch Batch history is retained; destructive downgrade is not supported.')
