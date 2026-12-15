"""0323 source request snapshots and once-only signed recovery queue."""
from alembic import op
import sqlalchemy as sa

revision = '20261214_0323_dispatch'
down_revision = '20261214_0321_gl_asn'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.add_column('customer_factory_delivery_request',sa.Column('item_id',sa.BigInteger(),
        sa.ForeignKey('items.id',name='fk_customer_delivery_item_0323')))
    op.add_column('customer_factory_delivery_request',sa.Column('issued_version',sa.BigInteger()))
    for name in ('outbox_id','recovery_event_id'):
        op.add_column('customer_factory_delivery_request',sa.Column(name,sa.BigInteger(),
            sa.ForeignKey('intercompany_outbox.id',name='fk_customer_delivery_'+name+'_0323')))
        op.create_unique_constraint('uq_customer_delivery_'+name+'_0323','customer_factory_delivery_request',[name])
    op.add_column('customer_factory_delivery_request',sa.Column('recovery_checked',sa.Boolean(),nullable=False,server_default=sa.false()))
    op.add_column('customer_factory_delivery_request',sa.Column('recovery_note',sa.String(300)))
    op.create_index('ix_customer_delivery_recovery','customer_factory_delivery_request',['id'],
        postgresql_where=sa.text('NOT recovery_checked'))
    op.create_check_constraint('ck_customer_delivery_source_version','customer_factory_delivery_request',
        'issued_version IS NULL OR issued_version>0')
    # Recovery matches an original event by identity, never by item name or
    # quantity. The partial index keeps the existing worker scan incremental.
    op.execute("CREATE INDEX ix_customer_delivery_original_event_0323 ON intercompany_outbox "
        "((payload->'body'->>'request_id')) WHERE payload->>'protocol'='flow-v1' "
        "AND payload->'body'->>'kind'='delivery_request'")


def downgrade():
    raise RuntimeError('Retain delivery identities and recovery events; use a reviewed forward migration.')
