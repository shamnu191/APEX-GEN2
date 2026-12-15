"""0322 compact dispatch confirmation and exact prepared-stock reuse."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0037_dispatch_confirmation'
down_revision = 'life_0036_factory_controls'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.add_column('life_receipt_acknowledgements', sa.Column('source_receipt_reference', sa.String(32)))
    op.drop_constraint('ck_notifications_source_type', 'notifications', type_='check')
    op.create_check_constraint('ck_notifications_source_type', 'notifications',
        "source_type IN ('FACTORY_QUANTITY_PROPOSAL','FACTORY_DISPATCH_REQUEST','TASK','DELIVERY_REQUEST',"
        "'SHIPMENT','PURCHASE_ORDER','OPERATIONS','SYSTEM','INVENTORY','BOOKING','TRANSFER',"
        "'WAREHOUSE_RECEIPT','SALES_ORDER_REQUEST')")
    op.create_table('flow_dispatch_confirmation',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('request_key', sa.String(80), nullable=False),
        sa.Column('payload_sha256', sa.String(64), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('request_key', name='uq_flow_dispatch_confirmation_key'),
        sa.CheckConstraint('length(request_key) BETWEEN 16 AND 80', name='ck_flow_dispatch_confirmation_key'))
    op.create_index('ix_flow_dispatch_confirmation_actor_id', 'flow_dispatch_confirmation', ['actor_id'])
    op.add_column('flow_load', sa.Column('confirmation_id', sa.BigInteger(),
        sa.ForeignKey('flow_dispatch_confirmation.id', name='fk_flow_load_confirmation_0322')))
    op.create_index('ix_flow_load_confirmation_id', 'flow_load', ['confirmation_id'])
    op.create_table('flow_prepared_pick_transfer',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('source_pick_id', sa.BigInteger(), sa.ForeignKey('flow_load_pick.id'), nullable=False),
        sa.Column('target_pick_id', sa.BigInteger(), sa.ForeignKey('flow_load_pick.id'), nullable=False),
        sa.Column('ready_release_id', sa.BigInteger(), sa.ForeignKey('ready_to_ship_releases.id'), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('source_pick_id', 'target_pick_id', name='uq_flow_prepared_pick_transfer'),
        sa.CheckConstraint('qty>0 AND source_pick_id<>target_pick_id', name='ck_flow_prepared_pick_transfer'))
    for name in ('source_pick_id','target_pick_id','ready_release_id'):
        op.create_index('ix_flow_prepared_pick_transfer_'+name, 'flow_prepared_pick_transfer', [name])
    op.create_table('flow_prepared_position_release',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('transfer_id', sa.BigInteger(), sa.ForeignKey('flow_prepared_pick_transfer.id'), nullable=False),
        sa.Column('source_position_id', sa.BigInteger(), sa.ForeignKey('flow_load_pick_position.id'), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('transfer_id', 'source_position_id', name='uq_flow_prepared_position_release'),
        sa.CheckConstraint('qty>0', name='ck_flow_prepared_position_release'))
    for name in ('transfer_id','source_position_id'):
        op.create_index('ix_flow_prepared_position_release_'+name, 'flow_prepared_position_release', [name])
    # New attribution has no effect on old rows. Exact original quantities and
    # source positions remain intact until an authorized dispatch selects them.
    for table in ('flow_dispatch_confirmation','flow_prepared_pick_transfer','flow_prepared_position_release'):
        op.execute(f"INSERT INTO browser_cache_sources(source_table,identity_column) VALUES ('{table}','id') ON CONFLICT DO NOTHING")
        for operation,reference in [('INSERT','REFERENCING NEW TABLE AS apex_new_rows'),('UPDATE','REFERENCING OLD TABLE AS apex_old_rows NEW TABLE AS apex_new_rows'),('DELETE','REFERENCING OLD TABLE AS apex_old_rows'),('TRUNCATE','')]:
            op.execute(f"CREATE OR REPLACE TRIGGER apex_bc_{operation.lower()}_0304 AFTER {operation} ON {table} {reference} FOR EACH STATEMENT EXECUTE FUNCTION apex_business_cache_changed_0304('id')")


def downgrade():
    raise RuntimeError('Retain dispatch confirmations and prepared stock provenance; use a reviewed forward migration.')
