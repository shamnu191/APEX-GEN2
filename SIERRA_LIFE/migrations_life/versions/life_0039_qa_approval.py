"""Explicit QA authorizations. Never treat historical test results as approvals."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = 'life_0039_qa_approval'
down_revision = 'life_0038_dispatch_repair'
branch_labels = depends_on = None


def upgrade():
    op.create_table('flow_quality_approval',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('batch_id', sa.BigInteger(), sa.ForeignKey('flow_batch.id'), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False, unique=True),
        sa.Column('payload_sha256', sa.String(64), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('approver_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('remarks', sa.Text(), nullable=False),
        sa.Column('evidence', JSONB, nullable=False),
        sa.Column('voided_at', sa.DateTime(timezone=True)),
        sa.Column('void_reason', sa.Text()))
    op.create_index('ix_flow_qa_open', 'flow_quality_approval', ['batch_id','voided_at','id'])
    op.create_table('flow_quality_approval_part',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('approval_id', sa.BigInteger(), sa.ForeignKey('flow_quality_approval.id'), nullable=False),
        sa.Column('allocation_id', sa.BigInteger(), sa.ForeignKey('flow_batch_allocation.id')),
        sa.Column('approved_qty', sa.BigInteger(), nullable=False),
        sa.Column('used_qty', sa.BigInteger(), nullable=False, server_default='0'),
        sa.UniqueConstraint('approval_id','allocation_id',name='uq_flow_qa_allocation'),
        sa.CheckConstraint('approved_qty > 0 AND used_qty BETWEEN 0 AND approved_qty',name='ck_flow_qa_balance'))
    op.create_index('ix_flow_quality_approval_part_allocation_id', 'flow_quality_approval_part', ['allocation_id'])
    op.create_table('flow_quality_approval_use',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('part_id', sa.BigInteger(), sa.ForeignKey('flow_quality_approval_part.id'), nullable=False),
        sa.Column('decision_id', sa.BigInteger(), sa.ForeignKey('flow_quality_decision.id'), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('part_id','decision_id',name='uq_flow_qa_consumption'),
        sa.CheckConstraint('qty > 0',name='ck_flow_qa_consumption'))
    op.create_index('ix_flow_quality_approval_use_decision_id', 'flow_quality_approval_use', ['decision_id'])
    for table in ('flow_quality_approval','flow_quality_approval_part','flow_quality_approval_use'):
        op.execute(f"INSERT INTO browser_cache_sources(source_table,identity_column) VALUES ('{table}','id') ON CONFLICT DO NOTHING")
        for operation, reference in [('INSERT','REFERENCING NEW TABLE AS apex_new_rows'),('UPDATE','REFERENCING OLD TABLE AS apex_old_rows NEW TABLE AS apex_new_rows'),('DELETE','REFERENCING OLD TABLE AS apex_old_rows'),('TRUNCATE','')]:
            op.execute(f"CREATE OR REPLACE TRIGGER apex_bc_{operation.lower()}_0304 AFTER {operation} ON {table} {reference} FOR EACH STATEMENT EXECUTE FUNCTION apex_business_cache_changed_0304('id')")
    # Invalidate the unused fraction on changed evidence, identity, hold or output.
    # Release, placement and dispatch counters alone leave a partial approval intact.
    op.execute("""
        CREATE FUNCTION apex_invalidate_qa_0324() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE affected bigint;
        BEGIN
            IF TG_TABLE_NAME = 'flow_batch' THEN
                affected := NEW.id;
            ELSIF TG_OP = 'DELETE' THEN
                affected := OLD.batch_id;
            ELSE
                affected := NEW.batch_id;
            END IF;
            UPDATE flow_quality_approval a
               SET voided_at = clock_timestamp(), void_reason = TG_ARGV[0]
             WHERE a.batch_id = affected AND a.voided_at IS NULL
               AND EXISTS (SELECT 1 FROM flow_quality_approval_part p
                            WHERE p.approval_id = a.id AND p.used_qty < p.approved_qty);
            RETURN NULL;
        END $$""")
    columns = 'line_id, item_id, batch_number, produced_qty, mfg_date, exp_date, status, held, quarantine_at'
    op.execute(f"""CREATE TRIGGER apex_batch_qa_0324 AFTER UPDATE OF {columns} ON flow_batch
               FOR EACH ROW EXECUTE FUNCTION apex_invalidate_qa_0324('Batch details or hold changed')""")
    op.execute("""CREATE TRIGGER apex_check_qa_0324 AFTER INSERT OR UPDATE OR DELETE ON flow_quality_check
               FOR EACH ROW EXECUTE FUNCTION apex_invalidate_qa_0324('Quality checks changed')""")
    op.execute("""CREATE TRIGGER apex_output_qa_0324 AFTER UPDATE OF produced_qty, work_id ON flow_batch_allocation
               FOR EACH ROW EXECUTE FUNCTION apex_invalidate_qa_0324('Production allocation changed')""")


def downgrade():
    raise RuntimeError('Retain quality authorization and consumption history. Use a reviewed forward migration.')
