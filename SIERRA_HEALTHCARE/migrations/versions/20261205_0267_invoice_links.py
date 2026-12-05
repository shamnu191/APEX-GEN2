"""Retain audited invoice/delivery connection corrections without stock rewrites.

Existing issued documents, source associations and physical movement rows are
preserved. A null revocation identity means the preexisting link remains active.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261205_0267_invoice_links'
down_revision = '20261205_0266_direct_customers'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.create_table('customer_delivery_connection_corrections',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('correction_ref',sa.String(40),nullable=False,unique=True),
        sa.Column('scope_kind',sa.String(16),nullable=False),
        sa.Column('invoice_id',sa.BigInteger(),sa.ForeignKey('invoices.id',ondelete='RESTRICT')),
        sa.Column('transfer_out_id',sa.BigInteger(),sa.ForeignKey('transfer_outs.id',ondelete='RESTRICT')),
        sa.Column('delivery_note_id',sa.BigInteger(),sa.ForeignKey('delivery_notes.id',ondelete='RESTRICT')),
        sa.Column('reason',sa.Text(),nullable=False),
        sa.Column('actor_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='SET NULL')),
        sa.Column('actor_name',sa.String(200),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('previous_values',postgresql.JSONB(),nullable=False),
        sa.Column('new_values',postgresql.JSONB(),nullable=False),
        sa.CheckConstraint("scope_kind IN ('INVOICE','TRANSFER_OUT','DELIVERY_NOTE')",name='ck_delivery_correction_scope'),
        sa.CheckConstraint("(scope_kind = 'INVOICE' AND invoice_id IS NOT NULL AND transfer_out_id IS NULL AND delivery_note_id IS NULL) OR (scope_kind = 'TRANSFER_OUT' AND transfer_out_id IS NOT NULL AND invoice_id IS NULL AND delivery_note_id IS NULL) OR (scope_kind = 'DELIVERY_NOTE' AND delivery_note_id IS NOT NULL AND invoice_id IS NULL AND transfer_out_id IS NULL)",name='ck_delivery_correction_identity'))
    for name,columns in (
        ('ix_delivery_correction_invoice',['invoice_id','id']),
        ('ix_delivery_correction_transfer',['transfer_out_id','id']),
        ('ix_delivery_correction_note',['delivery_note_id','id']),
        ('ix_delivery_correction_actor',['actor_id','id'])):
        op.create_index(name,'customer_delivery_connection_corrections',columns)
    for table,columns in (
        ('customer_delivery_coverages',('revoked_correction_id',)),
        ('customer_delivery_reconciliations',('created_correction_id','revoked_correction_id'))):
        for column in columns:
            op.add_column(table,sa.Column(column,sa.BigInteger(),nullable=True))
            op.create_foreign_key('fk_'+table+'_'+column,table,'customer_delivery_connection_corrections',[column],['id'],ondelete='RESTRICT')
            op.create_index('ix_'+table+'_'+column,table,[column])
    op.add_column('invoice_lines',sa.Column('created_amendment_id',sa.BigInteger(),nullable=True))
    op.add_column('invoice_lines',sa.Column('replaces_invoice_line_id',sa.BigInteger(),nullable=True))
    op.create_foreign_key('fk_invoice_lines_created_amendment','invoice_lines','invoice_history',['created_amendment_id'],['id'],ondelete='RESTRICT')
    op.create_foreign_key('fk_invoice_lines_replaces','invoice_lines','invoice_lines',['replaces_invoice_line_id'],['id'],ondelete='RESTRICT')
    op.create_index('ix_invoice_lines_created_amendment','invoice_lines',['created_amendment_id','id'])
    op.create_index('ix_invoice_lines_replaces','invoice_lines',['replaces_invoice_line_id','id'])
    # Earlier builds recorded exact added line IDs in immutable amendment audit.
    # Backfill only this new provenance column, only one unambiguous amendment
    # belonging to the same invoice. No issued financial column is rewritten.
    op.execute("""
        WITH proven AS (
          SELECT line.id AS line_id, min(history.id) AS history_id
          FROM invoice_history AS history
          CROSS JOIN LATERAL jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(history.new_values->'added_invoice_line_ids')='array'
              THEN history.new_values->'added_invoice_line_ids' ELSE '[]'::jsonb END
          ) AS added(line_id)
          JOIN invoice_lines AS line ON line.id::text=added.line_id AND line.invoice_id=history.invoice_id
          WHERE history.action IN ('INVOICE_ITEMS_AMENDED','INVOICE_AMENDED')
          GROUP BY line.id HAVING count(DISTINCT history.id)=1
        )
        UPDATE invoice_lines AS line SET created_amendment_id=proven.history_id
        FROM proven WHERE line.id=proven.line_id AND line.created_amendment_id IS NULL
    """)
    op.create_index('ix_invoices_cancelled_at','invoices',['cancelled_at','id'])
    op.create_index('ix_invoices_cancelled_actor','invoices',['cancelled_by_user_id','cancelled_at','id'])


def downgrade():
    raise RuntimeError('Invoice amendments and delivery connection corrections are retained business history. Use a reviewed forward migration.')
