"""Explicit Procurement PO numbering and canonical creation retry identity.

The existing PO ReferenceCounter and unique reference constraint are retained.
No historic numbers, identities, sequence values or numbering modes are changed.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261118_0190_po_numbering"
down_revision = "20261118_0189_celiac_boxes"
branch_labels = None
depends_on = None


def upgrade():
    # This guard is also included in the offline SQL preview.
    op.execute("""
    DO $$ BEGIN
      IF (SELECT workspace FROM apex_database_identity WHERE id=1) IS DISTINCT FROM 'healthcare' THEN
        RAISE EXCEPTION '0190 Procurement PO numbering migration is Healthcare-only';
      END IF;
    END $$;
    """)
    op.add_column("purchase_orders", sa.Column("po_numbering_mode", sa.String(16), nullable=True))
    op.add_column("purchase_orders", sa.Column("creation_request_key", sa.String(80), nullable=True))
    op.add_column("purchase_orders", sa.Column("creation_payload_sha256", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_purchase_orders_creation_request_key", "purchase_orders", ["creation_request_key"])
    op.create_check_constraint("ck_purchase_orders_numbering_mode", "purchase_orders",
        "po_numbering_mode IS NULL OR po_numbering_mode IN ('MANUAL','AUTOMATIC')")
    op.create_check_constraint("ck_purchase_orders_creation_identity", "purchase_orders",
        "(creation_request_key IS NULL AND creation_payload_sha256 IS NULL) OR "
        "(creation_request_key IS NOT NULL AND creation_payload_sha256 IS NOT NULL)")


def downgrade():
    raise RuntimeError("Forward-only migration; PO numbering and creation retry history must be preserved.")
