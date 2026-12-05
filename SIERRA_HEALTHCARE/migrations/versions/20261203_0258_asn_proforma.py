"""Add the parent ASN Proforma reference without changing historical records."""
from alembic import op
import sqlalchemy as sa

revision = '20261203_0258_asn_proforma'
down_revision = '20261203_0256_celiac_categories'
branch_labels = None
depends_on = None


def upgrade():
    # New-entry requirements belong to the authorized service boundary.
    # Historical ASNs retain NULL until their actual reference is supplied.
    op.add_column('asn_booking_headers', sa.Column('proforma_number', sa.String(200), nullable=True))


def downgrade():
    raise RuntimeError('ASN Proforma references are retained business data. Use a reviewed forward migration instead of dropping them.')
