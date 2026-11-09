"""Request-driven Order Tracking import; retire the previous executor protocol.

Revision ID: 20261026_0101
Revises: 20261026_0100

Only temporary import protocol state is retired. Business records, committed
receipts, opening balances, invoice matches and audit evidence are retained.
The table-lock/trigger barrier prevents an older process from committing a
legacy import after this migration. If a live transaction holds the table,
the bounded lock timeout fails the upgrade instead of deleting active work.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261029_0102_request'
down_revision = '20261029_0101_attempt'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE operations_opening_import_batches IN ACCESS EXCLUSIVE MODE")
    for col in (
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cleaned_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('validation_cursor', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('source_digest', sa.String(64), nullable=True),
        sa.Column('validated_digest', sa.String(64), nullable=True),
    ):
        op.add_column('operations_opening_import_batches', col)
    op.add_column('operations_opening_import_rows', sa.Column('input_snapshot', postgresql.JSONB(), nullable=True))
    op.create_check_constraint('ck_ops_request_cursor', 'operations_opening_import_batches', 'validation_cursor >= 0')
    op.create_check_constraint('ck_ops_request_no_executor', 'operations_opening_import_batches',
        "source_kind <> 'REQUEST_XLSX' OR (NOT single_attempt AND job_operation IS NULL AND lease_token IS NULL AND lease_until IS NULL)")
    op.create_index('ix_ops_request_owner', 'operations_opening_import_batches', ['created_by', 'id'],
        postgresql_where=sa.text("source_kind = 'REQUEST_XLSX'"))
    op.create_index('ix_ops_request_expiry', 'operations_opening_import_batches', ['expires_at', 'id'],
        postgresql_where=sa.text('cleaned_at IS NULL AND expires_at IS NOT NULL'))
    # Two narrow price checks are replaced to honor the explicit signed-price
    # business rule. Quantity, VAT, penalty and unrelated stock checks remain.
    for key, old, new in (
        ('price_wo_vat', 'ck_operations_lines_price_wo_nonnegative', 'ck_operations_lines_price_wo_finite'),
        ('price_w_vat', 'ck_operations_lines_price_w_nonnegative', 'ck_operations_lines_price_w_finite'),
    ):
        op.drop_constraint(old, 'operations_order_lines', type_='check')
        op.create_check_constraint(new, 'operations_order_lines',
            f'{key} IS NULL OR {key} BETWEEN -999999999999999.999 AND 999999999999999.999')
    op.execute("""
    CREATE FUNCTION ops_import_protocol_guard_0101() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'UPDATE' AND NEW.source_kind IS DISTINCT FROM OLD.source_kind THEN
        RAISE EXCEPTION 'Import source protocol is immutable' USING ERRCODE = '23514';
      END IF;
      IF NEW.source_kind = 'XLSX' THEN
        IF NEW.state IN ('QUEUED','VALIDATING','REVALIDATING','COMMIT_QUEUED','COMMITTING') THEN
          RAISE EXCEPTION 'Legacy import execution is retired; use the current upload screen'
            USING ERRCODE = '23514';
        END IF;
        IF NEW.state = 'COMMITTED' THEN
          IF TG_OP = 'INSERT' THEN
            RAISE EXCEPTION 'Legacy import execution is retired' USING ERRCODE = '23514';
          ELSIF OLD.state IS DISTINCT FROM 'COMMITTED' THEN
            RAISE EXCEPTION 'Legacy import execution is retired' USING ERRCODE = '23514';
          END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$
    """)
    op.execute("""CREATE TRIGGER trg_ops_import_protocol_0101
        BEFORE INSERT OR UPDATE ON operations_opening_import_batches
        FOR EACH ROW EXECUTE FUNCTION ops_import_protocol_guard_0101()""")
    # ACCESS EXCLUSIVE was acquired above: no earlier writer holds this table.
    # A later old-code writer is fenced by the trigger and rolls back atomically.
    op.execute("""UPDATE operations_opening_import_batches
        SET state='FAILED', job_operation=NULL, lease_token=NULL, lease_until=NULL,
            error_code='LEGACY_PROTOCOL_RETIRED',
            error_summary='The old upload protocol was retired without executing queued work. Start a fresh upload.',
            version=version+1, dismissed_at=now(), updated_at=now(), completed_at=now(),
            expires_at=now() + interval '1 day'
        WHERE source_kind='XLSX' AND state IN
            ('DRAFT','QUEUED','VALIDATING','REVALIDATING','VALID','COMMIT_QUEUED','COMMITTING')""")
    # Existing terminal attempts never block admission. Source bytes may be
    # cleaned later; all required opening/import evidence remains referenced.
    op.execute("""UPDATE operations_opening_import_batches
        SET expires_at=now() + interval '7 days'
        WHERE source_kind='XLSX' AND expires_at IS NULL
          AND state IN ('INVALID','FAILED','COMMITTED')""")


def downgrade():
    raise RuntimeError('Do not re-enable the retired import protocol or discard signed financial data. Use a verified matching code/database restore or reviewed forward repair.')
