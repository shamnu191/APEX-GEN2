"""Allow authorized additional DN replacement stock with zero new invoice claim.

Application validation requires an existing exact replacement arrangement,
confirmed unused physical quantities, already-covered invoice lines and reason.
The additive constraint relaxation does not alter any historical record.
"""
from alembic import op

revision = '20261205_0264_recon_cont'
down_revision = '20261205_0264_delivery'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.drop_constraint('ck_customer_reconciliation_coverage_qty','customer_delivery_reconciliation_coverages',type_='check')
    op.create_check_constraint('ck_customer_reconciliation_coverage_qty','customer_delivery_reconciliation_coverages','covered_qty >= 0')


def downgrade():
    raise RuntimeError('Authorized physical continuation links are retained business history. Use a reviewed forward migration.')
