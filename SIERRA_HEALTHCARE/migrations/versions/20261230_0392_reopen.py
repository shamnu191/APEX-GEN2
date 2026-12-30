"""Allow historic requester ASN cycles to reopen directly with a coordinator."""
from alembic import op

revision = '20261230_0392_reopen'
down_revision = '20261230_0391_asn'
branch_labels = None
depends_on = None


def upgrade():
    # Widen only the audit destination. All old writes remain valid. The old
    # validated constraint implies this one for every pre-existing row.
    op.execute("LOCK TABLE public.delivery_request_reopenings IN ACCESS EXCLUSIVE MODE NOWAIT")
    op.execute("""
        ALTER TABLE public.delivery_request_reopenings
        DROP CONSTRAINT ck_drq_reopening_new_status,
        ADD CONSTRAINT ck_drq_reopening_new_status
        CHECK (new_status IN ('PENDING_DELIVERY_APPROVAL','PENDING_ASN_BOOKING'))
    """)


def downgrade():
    raise RuntimeError("Retain reopening history. Roll back application code on the compatible schema.")

