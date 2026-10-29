"""Normalized global table presentation preferences; no business-row changes.

Revision ID: 20261024_0096
Revises: 20261024_0095
"""
from alembic import op
import sqlalchemy as sa

revision='20261024_0096'
down_revision='20261024_0095'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('table_layouts',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('table_key',sa.String(190),nullable=False),
        sa.Column('configured_by_user_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='SET NULL'),nullable=True),
        sa.Column('version',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.UniqueConstraint('table_key',name='uq_table_layouts_key'),
        sa.CheckConstraint('version >= 1',name='ck_table_layouts_version'))
    op.create_table('table_layout_columns',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('table_layout_id',sa.BigInteger(),sa.ForeignKey('table_layouts.id',ondelete='CASCADE'),nullable=False),
        sa.Column('column_key',sa.String(120),nullable=False),
        sa.Column('width',sa.Integer(),nullable=True),
        sa.Column('body_alignment',sa.String(6),nullable=True),
        sa.Column('header_alignment',sa.String(6),nullable=True),
        sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.UniqueConstraint('table_layout_id','column_key',name='uq_table_layout_columns_key'),
        sa.CheckConstraint('width IS NULL OR (width >= 48 AND width <= 900)',name='ck_table_layout_columns_width'),
        sa.CheckConstraint("body_alignment IS NULL OR body_alignment IN ('left','center','right')",name='ck_table_layout_columns_body'),
        sa.CheckConstraint("header_alignment IS NULL OR header_alignment IN ('left','center','right')",name='ck_table_layout_columns_header'))


def downgrade():
    raise RuntimeError('Global table-layout history is preserved. Automatic destructive downgrade is not supported.')
