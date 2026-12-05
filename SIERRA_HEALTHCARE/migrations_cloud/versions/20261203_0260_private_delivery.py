"""Retain accepted Private response stock until explicit delivery confirmation.

Existing offers keep their original semantics. Only newly submitted Private
responses opt into this flag; no historical response, stock or ID is rewritten.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261203_0260_private_delivery'
down_revision = '20261203_0259_direct_proposals'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('delivery_request_offers', sa.Column(
        'requires_delivery_confirmation', sa.Boolean(), nullable=False,
        server_default=sa.false()))


def downgrade():
    raise RuntimeError('Accepted Private stock commitments are retained business history. Use a reviewed forward migration.')
