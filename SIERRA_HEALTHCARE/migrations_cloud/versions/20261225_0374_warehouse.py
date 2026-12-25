"""Import replay protection and user-local Warehouse read state."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_0374_warehouse'
down_revision = '20261224_0373_evidence'
branch_labels = depends_on = None


def upgrade():
    op.create_table('hc_expired_imports',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('token_hash', sa.String(64), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('posted_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('token_hash', name='uq_expired_import_token'))
    op.create_table('hc_warehouse_reads',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id'), nullable=False),
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('opened_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('request_id', 'user_id', name='uq_warehouse_read'))
    op.create_index('ix_hc_reads_user', 'hc_warehouse_reads', ['user_id', 'request_id'])
    # One immutable boundary for this installation, even if a deployment retries.
    # The old app also writes the approval history used to establish first arrival.
    op.create_table('hc_warehouse_read_epoch',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False))
    op.execute("INSERT INTO hc_warehouse_read_epoch (started_at) VALUES (clock_timestamp())")


def downgrade():
    raise RuntimeError("Keep read history and import identities intact during code rollback.")
