"""Durable Order Tracking import jobs and explicit historical/penalty exceptions.

Preserves all existing business rows and references. Replaces only the checks
whose business rules were explicitly changed. No replay/backfill of imports,
no schema stamp, no data reset, and no automatic historical reconciliation.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261029_0100_import'
down_revision = '20261026_0099'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Expanding these checks does not alter a single historical quantity.
    op.drop_constraint('ck_ops_opening_po_qty', 'operations_historical_openings', type_='check')
    op.create_check_constraint('ck_ops_opening_po_qty', 'operations_historical_openings',
        'original_po_qty >= 0 AND original_po_qty <= 2147483647')
    op.drop_constraint('ck_ops_opening_remaining', 'operations_historical_openings', type_='check')
    op.create_check_constraint('ck_ops_opening_remaining', 'operations_historical_openings',
        'imported_remaining_qty >= -2147483647 AND imported_remaining_qty <= original_po_qty')
    op.drop_constraint('ck_operations_lines_remaining_nonnegative', 'operations_order_lines', type_='check')
    op.add_column('operations_order_lines', sa.Column('line_type', sa.String(16), nullable=False, server_default='NORMAL'))
    op.add_column('operations_order_lines', sa.Column('adjustment_value', sa.Numeric(18,3), nullable=True))
    op.add_column('operations_order_lines', sa.Column('adjustment_description', sa.String(500), nullable=True))
    op.create_check_constraint('ck_operations_lines_line_type', 'operations_order_lines', "line_type IN ('NORMAL','PENALTY')")
    op.create_check_constraint('ck_operations_lines_penalty', 'operations_order_lines',
        "(line_type = 'NORMAL' AND adjustment_value IS NULL AND adjustment_description IS NULL) OR "
        "(line_type = 'PENALTY' AND quantity IS NOT NULL AND quantity = 0 "
        "AND on_hold IS NOT NULL AND on_hold = 0 AND booked IS NOT NULL AND booked = 0 "
        "AND delivered IS NOT NULL AND delivered = 0 AND remaining IS NOT NULL AND remaining = 0 "
        "AND vat_rate IS NOT NULL AND vat_rate = 0 AND price_wo_vat IS NOT NULL AND price_wo_vat = 0 "
        "AND price_w_vat IS NOT NULL AND price_w_vat = 0 AND adjustment_value IS NOT NULL AND adjustment_value < 0 "
        "AND adjustment_description IS NOT NULL AND length(btrim(adjustment_description)) > 0)")
    table = 'operations_opening_import_batches'
    columns = [
        sa.Column('request_key', sa.String(64)),
        sa.Column('source_kind', sa.String(16), nullable=False, server_default='XLSX'),
        sa.Column('input_bytes', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('job_operation', sa.String(16)),
        sa.Column('job_actor_id', sa.BigInteger()),
        *[sa.Column(k, sa.DateTime(timezone=True)) for k in ('queued_at','started_at','completed_at','updated_at','lease_until')],
        sa.Column('lease_token', sa.String(64)),
        sa.Column('attempt', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('processed_rows', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('total_rows', sa.Integer()),
        sa.Column('error_code', sa.String(48)),
        sa.Column('error_summary', sa.Text()),
        sa.Column('timings', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    ]
    for col in columns:
        op.add_column(table, col)
    op.create_foreign_key('fk_ops_import_job_actor', table, 'users', ['job_actor_id'], ['id'], ondelete='RESTRICT')
    op.create_unique_constraint('uq_ops_import_request_key', table, ['created_by','request_key'])
    op.create_check_constraint('ck_ops_import_operation', table, "job_operation IS NULL OR job_operation IN ('VALIDATE','REVALIDATE','COMMIT')")
    op.drop_constraint('ck_ops_opening_import_state', table, type_='check')
    op.create_check_constraint('ck_ops_opening_import_state', table,
        "state IN ('DRAFT','QUEUED','VALIDATING','REVALIDATING','VALID','INVALID','COMMIT_QUEUED','COMMITTING','COMMITTED','FAILED')")
    op.create_index('ix_ops_import_queue', table, ['state','lease_until','id'])
    op.create_table('operations_import_file_chunks',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('batch_id', sa.BigInteger(), sa.ForeignKey(table+'.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('ordinal', sa.Integer(), nullable=False),
        sa.Column('content', sa.LargeBinary(), nullable=False),
        sa.UniqueConstraint('batch_id','ordinal',name='uq_ops_import_file_chunk'),
        sa.CheckConstraint('ordinal >= 0 AND octet_length(content) BETWEEN 1 AND 262144',name='ck_ops_import_file_chunk_size'))
    op.create_table('operations_import_workers',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('instance', sa.String(64), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('current_batch_id', sa.BigInteger(), sa.ForeignKey(table+'.id', ondelete='SET NULL')),
        sa.Column('lease_token', sa.String(64)), sa.Column('phase', sa.String(48)),
        sa.Column('processed_rows', sa.Integer(), nullable=False), sa.Column('total_rows', sa.Integer()),
        sa.Column('code_revision', sa.String(32), nullable=False),
        sa.UniqueConstraint('instance', name='uq_ops_import_worker_instance'))
    op.create_index('ix_ops_import_worker_seen', 'operations_import_workers', ['last_seen_at'])


def downgrade():
    raise RuntimeError('0099 retains durable import and signed business history. Destructive downgrade is refused; use a verified matching database/code restore or an audited forward correction.')
