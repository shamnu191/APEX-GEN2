"""Remember optional ASN batch instructions without modifying stock or old rows."""
from alembic import op
import sqlalchemy as sa

revision = '20261219_0348_delivery'
down_revision = '20261219_0347_gl_archive'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('asn_booking_headers', sa.Column('batch_instructions', sa.Text(), nullable=True))


def downgrade():
    raise RuntimeError('Roll back the web release and retain the compatible expansion.')
