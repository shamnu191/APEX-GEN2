"""Extend the existing customer proposal ledger to date/condition changes.

Existing proposal values and NULL classification remain untouched. No order,
line, confirmation, decision or historic numbering is rewritten.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261118_0190_factory_terms"
down_revision = "20261118_0190_po_numbering"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    DO $$ BEGIN
      IF (SELECT workspace FROM apex_database_identity WHERE id=1) IS DISTINCT FROM 'healthcare' THEN
        RAISE EXCEPTION 'Factory proposal migration belongs to healthcare';
      END IF;
    END $$;
    """)
    op.add_column("factory_quantity_proposal_lines", sa.Column("proposal_change_type", sa.String(16), nullable=True))
    op.drop_constraint("ck_factory_quantity_proposal_line_deviation", "factory_quantity_proposal_lines", type_="check")
    op.create_check_constraint("ck_factory_quantity_proposal_line_deviation", "factory_quantity_proposal_lines",
        "proposed_qty <> active_ordered_qty OR (proposal_change_type IS NOT NULL AND proposal_change_type IN ('DATE','CONDITIONS'))")
    op.create_check_constraint("ck_factory_proposal_change_type", "factory_quantity_proposal_lines",
        "proposal_change_type IS NULL OR proposal_change_type IN ('QUANTITY','DATE','CONDITIONS')")


def downgrade():
    raise RuntimeError("Forward-only migration; customer proposal and approval history must be preserved.")
