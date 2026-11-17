"""Healthcare Procurement PO comments and Sales PO Auto Allocation exclusions."""
from alembic import op
import sqlalchemy as sa

revision = '20261115_0186_po_comments'
down_revision = '20261111_0159_auto_allocation'
branch_labels = None
depends_on = None


def upgrade():
    owner = op.get_bind().execute(sa.text('SELECT workspace FROM apex_database_identity WHERE id=1')).scalar_one_or_none()
    if owner != 'healthcare':
        raise RuntimeError('0186 Procurement comments and Auto Allocation exclusions belong only to Healthcare.')
    op.create_table('procurement_po_comments',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('purchase_order_id',sa.BigInteger(),sa.ForeignKey('purchase_orders.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('purchase_order_line_id',sa.BigInteger()),
        sa.Column('comment_text',sa.Text(),nullable=False),
        sa.Column('created_by_user_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('updated_by_user_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='SET NULL')),
        sa.Column('updated_at',sa.DateTime(timezone=True)),
        sa.Column('is_deleted',sa.Boolean(),server_default=sa.text('false'),nullable=False),
        sa.Column('deleted_by_user_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='SET NULL')),
        sa.Column('deleted_at',sa.DateTime(timezone=True)),
        sa.Column('delete_reason',sa.Text()),
        sa.ForeignKeyConstraint(['purchase_order_line_id','purchase_order_id'],
                                ['purchase_order_lines.id','purchase_order_lines.purchase_order_id'],
                                name='fk_po_comment_canonical_line',ondelete='RESTRICT'),
        sa.CheckConstraint('length(btrim(comment_text)) > 0',name='ck_proc_po_comment_nonempty'),
        sa.CheckConstraint('length(comment_text) <= 4000',name='ck_proc_po_comment_limit'))
    op.create_index('ix_proc_po_comments_po_line_created','procurement_po_comments',
                    ['purchase_order_id','purchase_order_line_id','created_at','id'])
    op.create_table('auto_allocation_excluded_pos',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('operations_order_id',sa.BigInteger(),sa.ForeignKey('operations_orders.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('is_active',sa.Boolean(),server_default=sa.text('true'),nullable=False),
        sa.Column('reason',sa.Text()),
        sa.Column('created_by',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('removed_by',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='SET NULL')),
        sa.Column('removed_at',sa.DateTime(timezone=True)))
    op.create_index('uq_auto_allocation_excluded_active_po','auto_allocation_excluded_pos',
                    ['operations_order_id'],unique=True,postgresql_where=sa.text('is_active = true'))
    op.create_index('ix_auto_allocation_excluded_history','auto_allocation_excluded_pos',
                    ['operations_order_id','created_at','id'])


def downgrade():
    raise RuntimeError('Forward-only: never remove comment/exclusion history automatically.')
