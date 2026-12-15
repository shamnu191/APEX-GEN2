"""0323 immutable request provenance and bounded authenticated reconciliation.

Existing identities, request quantities, inventory and dispatch ledgers are not
rewritten. The existing signed worker processes the indexed recovery queue.
"""
from alembic import op
import sqlalchemy as sa

revision = 'life_0038_dispatch_repair'
down_revision = 'life_0037_dispatch_confirmation'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    for name in ('source_po_id','source_line_id','source_item_id','source_actor_id','source_version'):
        op.add_column('flow_delivery_request', sa.Column(name, sa.BigInteger()))
    for name,size in (('source_event_id',36),('source_reference',64),('source_po_reference',160),('source_line_number',32)):
        op.add_column('flow_delivery_request', sa.Column(name, sa.String(size)))
    op.add_column('flow_delivery_request', sa.Column('source_requested_at',sa.DateTime(timezone=True)))
    op.add_column('flow_delivery_request', sa.Column('recovery_checked',sa.Boolean(),nullable=False,server_default=sa.false()))
    op.add_column('flow_delivery_request', sa.Column('recovery_note',sa.String(300)))
    op.create_index('ix_flow_delivery_request_recovery','flow_delivery_request',['id'],
        postgresql_where=sa.text('NOT recovery_checked'))
    op.create_check_constraint('ck_flow_delivery_request_source_ids','flow_delivery_request',
        ' AND '.join(f'({name} IS NULL OR {name}>0)' for name in
            ('source_po_id','source_line_id','source_item_id','source_actor_id','source_version')))


def downgrade():
    raise RuntimeError('Preserve authenticated delivery request history; use a reviewed forward migration.')
