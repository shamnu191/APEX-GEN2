"""Invoice-level independent reference decisions; existing evidence is retained.

No dates are invented. Existing Marketplace approvals without downstream GR
remain independent decisions; approvals supported solely by a linked GR remain
derivable. Ordinary invoice approvals are derived at read time from their real
references and payments, so no invoice-wide data rewrite is necessary.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261208_0284_reference_status'
down_revision = '20261207_0281_stock_indexes'
branch_labels = None
depends_on = None

COLUMNS = ('asn_status', 'proforma_status', 'rgr_status', 'nupco_gr_status',
           'nupco_invoice_status', 'marketplace_manual_status')


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for name in COLUMNS:
        op.add_column('invoice_workflows', sa.Column(name, sa.String(16), nullable=False, server_default='SUBMITTED'))
        op.create_check_constraint('ck_invoice_workflow_' + name, 'invoice_workflows',
            name + " IN ('SUBMITTED','APPROVED','REJECTED')")
    op.add_column('invoice_marketplace_submissions', sa.Column('manual_status', sa.String(16), nullable=False, server_default='SUBMITTED'))
    op.drop_constraint('ck_invoice_marketplace_status', 'invoice_marketplace_submissions', type_='check')
    op.create_check_constraint('ck_invoice_marketplace_status', 'invoice_marketplace_submissions',
        "status IN ('SUBMITTED','APPROVED','REJECTED')")
    op.create_check_constraint('ck_invoice_marketplace_manual_status', 'invoice_marketplace_submissions',
        "manual_status IN ('SUBMITTED','APPROVED','REJECTED')")
    op.execute("""UPDATE invoice_marketplace_submissions AS submission
        SET manual_status = 'APPROVED'
        WHERE submission.status = 'APPROVED' AND NOT EXISTS (
            SELECT 1 FROM invoice_marketplace_links AS link
            JOIN invoice_workflows AS workflow ON workflow.invoice_id = link.invoice_id
            WHERE link.submission_id = submission.id
              AND NULLIF(btrim(workflow.nupco_gr_number), '') IS NOT NULL)
        """)


def downgrade():
    raise RuntimeError('Reference decisions and approval provenance must be retained; use a reviewed forward correction.')
