"""Version outstanding Shipment batches and add explicit Sales PO currency.

Original Ready/Dispatch/Shipment and receipt identities, quantities, business
dates and all issued Invoice snapshots remain unchanged. Existing PO currency
stays unknown until an authorized user records its actual value.
"""
import importlib.util
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = '20261202_0254_ship_invoice'
down_revision = '20261201_0253_invoice_remarks'
branch_labels = None
depends_on = None

TOTAL_FUNCTION_NAME = 'shipment_manifest_totals_0254'

TOTAL_FUNCTION = "\nDECLARE line_id bigint; parent_shipment bigint; parent_po bigint; source_id bigint;\n expected numeric; actual numeric; source_expected numeric; source_actual numeric;\n line_count bigint; corrected boolean;\nBEGIN\n IF TG_OP = 'DELETE' THEN line_id := OLD.shipment_line_id; source_id := OLD.ready_dispatch_allocation_id;\n ELSE line_id := NEW.shipment_line_id; source_id := NEW.ready_dispatch_allocation_id; END IF;\n SELECT shipment_id, purchase_order_id, shipped_qty INTO parent_shipment, parent_po, expected\n  FROM shipment_lines WHERE id=line_id;\n IF NOT FOUND THEN RETURN NULL; END IF;\n SELECT count(*) INTO line_count FROM shipment_lines WHERE shipment_id=parent_shipment;\n IF line_count > 1 AND EXISTS(SELECT 1 FROM warehouse_receipts\n     WHERE shipment_id=parent_shipment AND shipment_line_id IS NULL) THEN\n  RAISE EXCEPTION 'Historical receipt requires exact Shipment Line linkage before correction' USING ERRCODE='23514';\n END IF;\n -- An active partially-received batch still contains its original quantity.\n -- Add only receipts whose batch is no longer part of the active manifest, or\n -- a legacy receipt without a batch ID. A split version thus counts remaining\n -- active quantity + actual original received quantity, never the archived lot.\n SELECT COALESCE(SUM(b.qty),0) INTO actual FROM shipment_line_batches b\n  WHERE b.shipment_line_id=line_id AND b.is_active;\n actual := actual + COALESCE((SELECT SUM(r.received_qty) FROM warehouse_receipts r\n  WHERE (r.shipment_line_id=line_id OR (line_count=1 AND r.shipment_id=parent_shipment\n         AND r.shipment_line_id IS NULL AND r.purchase_order_id=parent_po))\n    AND NOT EXISTS(SELECT 1 FROM shipment_line_batches b\n      WHERE b.id=r.shipment_line_batch_id AND b.shipment_line_id=line_id AND b.is_active)),0);\n IF actual IS DISTINCT FROM expected THEN\n  RAISE EXCEPTION 'Current Batch manifest and protected receipts must equal Shipment Line Qty' USING ERRCODE='23514';\n END IF;\n -- Initial reviewed dispatch capture retains 0129's exact Ready allocation\n -- total. Subsequent actual-lot distribution belongs to a reasoned STA event;\n -- immutable original rows + original allocation FK retain the reviewed source.\n SELECT EXISTS(SELECT 1 FROM shipment_activities a WHERE a.shipment_id=parent_shipment\n   AND a.activity_type='BATCH_DETAILS_CORRECTED'\n   AND a.metadata->>'shipment_line_id'=line_id::text) INTO corrected;\n IF source_id IS NOT NULL AND NOT corrected THEN\n  SELECT quantity INTO source_expected FROM ready_dispatch_allocations WHERE id=source_id;\n  SELECT COALESCE(SUM(qty),0) INTO source_actual FROM shipment_line_batches\n    WHERE ready_dispatch_allocation_id=source_id AND is_active;\n  IF source_expected IS DISTINCT FROM source_actual THEN\n   RAISE EXCEPTION 'Initial Batch total must equal its exact Ready allocation Qty' USING ERRCODE='23514';\n  END IF;\n END IF;\n RETURN NULL;\nEND\n"

IDENTITY_FUNCTION_NAME = 'shipment_manifest_identity_0254'

IDENTITY_FUNCTION = "\nDECLARE source_line bigint; source_ready bigint;\nBEGIN\n IF TG_OP = 'DELETE' THEN\n  RAISE EXCEPTION 'Shipment Batch history cannot be deleted; retain its permanent identity' USING ERRCODE='23514';\n END IF;\n IF TG_OP = 'UPDATE' THEN\n  IF NEW.batch_ref IS DISTINCT FROM OLD.batch_ref OR NEW.source_batch_id IS DISTINCT FROM OLD.source_batch_id THEN\n   RAISE EXCEPTION 'Shipment Batch reference and source identity are permanent' USING ERRCODE='23514';\n  END IF;\n  IF NOT OLD.is_active OR (EXISTS(SELECT 1 FROM warehouse_receipts WHERE shipment_line_batch_id=OLD.id)\n     AND (NEW.batch_number,NEW.mfg_date,NEW.exp_date,NEW.qty) IS DISTINCT FROM\n         (OLD.batch_number,OLD.mfg_date,OLD.exp_date,OLD.qty)) THEN\n   RAISE EXCEPTION 'Superseded or received Batch details are immutable' USING ERRCODE='23514';\n  END IF;\n END IF;\n IF NEW.source_batch_id IS NOT NULL THEN\n  SELECT shipment_line_id, ready_dispatch_allocation_id INTO source_line, source_ready\n   FROM shipment_line_batches WHERE id=NEW.source_batch_id;\n  IF source_line IS DISTINCT FROM NEW.shipment_line_id OR source_ready IS DISTINCT FROM NEW.ready_dispatch_allocation_id\n     OR NEW.source_batch_id=NEW.id THEN\n   RAISE EXCEPTION 'Batch correction must preserve its original Shipment Line and Ready source' USING ERRCODE='23514';\n  END IF;\n END IF;\n RETURN NEW;\nEND\n"

TRIGGERS = {
    'trg_shipment_manifest_identity_0254': (IDENTITY_FUNCTION_NAME, 31, False),
    'trg_shipment_manifest_total_0254': (TOTAL_FUNCTION_NAME, 29, True),
}
RETIRED_TRIGGER = 'trg_shipment_batch_total_0129'


def _retained_contract(connection, *, applied):
    path = Path(__file__).with_name('20261103_0129_dispatch_batches.py')
    spec = importlib.util.spec_from_file_location('_retained_batch_0129', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    problems = module.precheck(connection, applied=True)
    # Exactly one old trigger is deliberately replaced by the manifest total
    # contract below. Both original functions, all Ready lineage guards and all
    # Factory triggers are still checked byte-for-byte by the frozen contract.
    retired = '129 Batch integrity trigger is missing/wrong: ' + RETIRED_TRIGGER
    return [problem for problem in problems if not (applied and problem == retired)]


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if ('apex_database_identity' not in tables
            or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare'
            or 'alembic_version_life' in tables):
        return ['Shipment manifest corrections and Invoice PO currency belong only to Healthcare.']
    if not {'shipment_line_batches', 'shipment_lines', 'warehouse_receipts',
            'shipment_activities', 'operations_orders', 'ready_dispatch_allocations'} <= tables:
        return ['Canonical Shipment, receipt, Ready and Sales PO tables are required.']
    problems = _retained_contract(connection, applied=applied)
    batches = {column['name']: column for column in inspector.get_columns('shipment_line_batches', schema='public')}
    orders = {column['name']: column for column in inspector.get_columns('operations_orders', schema='public')}
    if not applied:
        if {'batch_ref', 'is_active', 'source_batch_id'} & batches.keys() or 'currency' in orders:
            problems.append('Future Shipment manifest or PO currency columns exist under an earlier revision.')
        return problems
    for key in ('id', 'source_batch_id'):
        if not isinstance(batches.get(key, {}).get('type'), sa.BigInteger):
            problems.append('Shipment Batch permanent identity must use BIGINT: ' + key)
    reference = batches.get('batch_ref', {})
    if (not isinstance(reference.get('type'), sa.String) or reference['type'].length != 32
            or reference.get('nullable', True)):
        problems.append('Shipment Batch reference must be a required VARCHAR(32).')
    active = batches.get('is_active', {})
    if not isinstance(active.get('type'), sa.Boolean) or active.get('nullable', True) or active.get('default') != 'true':
        problems.append('Shipment Batch active version flag is missing or invalid.')
    source = batches.get('source_batch_id', {})
    if not source.get('nullable', False) or source.get('default') is not None:
        problems.append('Shipment Batch source identity must be nullable without an invented default.')
    currency = orders.get('currency', {})
    if (not isinstance(currency.get('type'), sa.String) or currency['type'].length != 3
            or not currency.get('nullable', False) or currency.get('default') is not None):
        problems.append('Sales PO currency must be nullable VARCHAR(3) without a guessed default.')
    uniques = inspector.get_unique_constraints('shipment_line_batches', schema='public')
    if not any(row['name'] == 'uq_shipment_line_batches_ref' and row['column_names'] == ['batch_ref'] for row in uniques):
        problems.append('Shipment Batch permanent reference uniqueness is missing.')
    links = inspector.get_foreign_keys('shipment_line_batches', schema='public')
    if not any(row.get('constrained_columns') == ['source_batch_id']
               and row.get('referred_table') == 'shipment_line_batches'
               and row.get('referred_columns') == ['id']
               and row.get('options', {}).get('ondelete') == 'RESTRICT' for row in links):
        problems.append('Shipment Batch version lineage must retain its original BIGINT Batch ID.')
    indexes = {row['name']: row for row in inspector.get_indexes('shipment_line_batches', schema='public')}
    for index, columns in {
            'ix_shipment_line_batches_active': ['shipment_line_id', 'is_active', 'id'],
            'ix_shipment_line_batches_source': ['source_batch_id']}.items():
        if indexes.get(index, {}).get('column_names') != columns:
            problems.append('Shipment manifest lookup index is missing: ' + index)
    checks = {row['name'] for row in inspector.get_check_constraints('operations_orders', schema='public')}
    if 'ck_operations_order_currency' not in checks:
        problems.append('Sales PO currency format constraint is missing.')
    if connection.scalar(sa.text("SELECT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname=:name AND NOT tgisinternal)"), {'name': RETIRED_TRIGGER}):
        problems.append('The retired Shipment total trigger must be replaced by the version-aware contract.')
    for name, expected in ((TOTAL_FUNCTION_NAME, TOTAL_FUNCTION), (IDENTITY_FUNCTION_NAME, IDENTITY_FUNCTION)):
        actual = connection.execute(sa.text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='public' AND p.proname=:name"), {'name': name}).scalar_one_or_none()
        if actual is None or actual.strip() != expected.strip():
            problems.append('Shipment manifest function is missing or changed: ' + name)
    for name, (function, kind, deferred) in TRIGGERS.items():
        row = connection.execute(sa.text("SELECT c.relname,p.proname,t.tgtype,t.tgenabled,t.tgdeferrable,t.tginitdeferred "
            "FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
            "JOIN pg_proc p ON p.oid=t.tgfoid WHERE n.nspname='public' AND t.tgname=:name AND NOT t.tgisinternal"),
            {'name': name}).one_or_none()
        if row is None or tuple(row) != ('shipment_line_batches', function, kind, 'O', deferred, deferred):
            problems.append('Shipment manifest trigger is missing or changed: ' + name)
    return problems


def upgrade():
    connection = op.get_bind()
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='180s'")
    if errors := precheck(connection):
        raise RuntimeError('0254 Shipment/Invoice source precheck: ' + ' '.join(errors))
    # The old total does not understand retained versions. Its replacement is
    # installed in this same transaction. The lineage trigger is suspended only
    # during the identity-only backfill so even cancelled history receives a
    # permanent reference, then restored using its unchanged original function.
    op.execute('DROP TRIGGER trg_shipment_batch_total_0129 ON shipment_line_batches')
    op.execute('ALTER TABLE shipment_line_batches DISABLE TRIGGER trg_shipment_batch_lineage_0129')
    op.add_column('shipment_line_batches', sa.Column('batch_ref', sa.String(32), nullable=True))
    op.add_column('shipment_line_batches', sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column('shipment_line_batches', sa.Column('source_batch_id', sa.BigInteger(), nullable=True))
    # BIGINT IDs are already permanent; the reserved LEGACY namespace cannot
    # collide with the centralized dated SBT reference generator for new rows.
    op.execute("UPDATE shipment_line_batches SET batch_ref='SBT-LEGACY-' || id::text")
    op.alter_column('shipment_line_batches', 'batch_ref', nullable=False)
    op.create_unique_constraint('uq_shipment_line_batches_ref', 'shipment_line_batches', ['batch_ref'])
    op.create_foreign_key('fk_shipment_line_batches_source_batch_id', 'shipment_line_batches',
        'shipment_line_batches', ['source_batch_id'], ['id'], ondelete='RESTRICT')
    op.create_index('ix_shipment_line_batches_active', 'shipment_line_batches', ['shipment_line_id', 'is_active', 'id'])
    op.create_index('ix_shipment_line_batches_source', 'shipment_line_batches', ['source_batch_id'])
    op.execute('ALTER TABLE shipment_line_batches ENABLE TRIGGER trg_shipment_batch_lineage_0129')
    for name, body in ((TOTAL_FUNCTION_NAME, TOTAL_FUNCTION), (IDENTITY_FUNCTION_NAME, IDENTITY_FUNCTION)):
        connection.execute(sa.text('CREATE FUNCTION ' + name + '() RETURNS trigger LANGUAGE plpgsql AS $manifest$' + body + '$manifest$'))
    op.execute('CREATE TRIGGER trg_shipment_manifest_identity_0254 BEFORE INSERT OR UPDATE OR DELETE '
               'ON shipment_line_batches FOR EACH ROW EXECUTE FUNCTION shipment_manifest_identity_0254()')
    op.execute('CREATE CONSTRAINT TRIGGER trg_shipment_manifest_total_0254 AFTER INSERT OR UPDATE OR DELETE '
               'ON shipment_line_batches DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION shipment_manifest_totals_0254()')
    op.add_column('operations_orders', sa.Column('currency', sa.String(3), nullable=True))
    op.create_check_constraint('ck_operations_order_currency', 'operations_orders', "currency IS NULL OR currency ~ '^[A-Z]{3}$'")
    if errors := precheck(connection, applied=True):
        raise RuntimeError('0254 Shipment/Invoice source verification: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only Shipment lineage and financial source fields; retain every historical identity.')
