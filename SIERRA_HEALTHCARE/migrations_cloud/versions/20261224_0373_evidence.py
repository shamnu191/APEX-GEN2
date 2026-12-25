"""Healthcare physical evidence and optional Item Master attributes."""
from alembic import op
import sqlalchemy as sa

revision = '20261224_0373_evidence'
down_revision = '20261224_0368_documents'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table('physical_evidence',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('operation_key', sa.Text(), nullable=False),
        sa.Column('fingerprint', sa.Text(), nullable=False),
        sa.Column('reference', sa.Text(), nullable=False),
        sa.Column('damage', sa.Boolean(), nullable=False),
        sa.Column('shipment_id', sa.BigInteger(), sa.ForeignKey('shipments.id'), nullable=True),
        sa.Column('incoming_id', sa.BigInteger(), sa.ForeignKey('incoming_shipment_handovers.id'), nullable=True),
        sa.Column('local_id', sa.BigInteger(), sa.ForeignKey('purchase_orders.id'), nullable=True),
        sa.Column('issue_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=True),
        sa.Column('inbound_id', sa.BigInteger(), sa.ForeignKey('inbound_receipts.id'), nullable=True),
        sa.Column('damage_sample_id', sa.BigInteger(), sa.ForeignKey('damage_sample_requests.id'), nullable=True),
        sa.Column('posted_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('created_by','operation_key','fingerprint'),
        sa.UniqueConstraint('inbound_id'),
        sa.UniqueConstraint('damage_sample_id'))
    op.create_index('ix_physical_evidence_posted', 'physical_evidence', ['posted_at','id'])
    op.execute("""ALTER TABLE physical_evidence ADD CONSTRAINT ck_physical_evidence_scope CHECK (
        num_nonnulls(shipment_id,incoming_id,local_id,issue_id)=1 AND
        (issue_id IS NULL OR damage) AND
        ((posted_at IS NULL AND inbound_id IS NULL AND damage_sample_id IS NULL) OR
         (posted_at IS NOT NULL AND ((issue_id IS NULL AND inbound_id IS NOT NULL AND damage_sample_id IS NULL)
          OR (issue_id IS NOT NULL AND damage_sample_id IS NOT NULL AND inbound_id IS NULL)))))""")
    op.add_column('apex_doc_files', sa.Column('physical_evidence_id', sa.BigInteger(), nullable=True))
    op.add_column('apex_doc_files', sa.Column('items_id', sa.BigInteger(), nullable=True))
    op.execute("""ALTER TABLE apex_doc_files
        ADD CONSTRAINT fk_doc_physical FOREIGN KEY (physical_evidence_id) REFERENCES physical_evidence(id) NOT VALID,
        ADD CONSTRAINT fk_doc_product FOREIGN KEY (items_id) REFERENCES items(id) NOT VALID""")
    op.execute("ALTER TABLE apex_doc_files VALIDATE CONSTRAINT fk_doc_physical, VALIDATE CONSTRAINT fk_doc_product")
    op.add_column('items', sa.Column('nupco_shared_code', sa.String(64), nullable=True))
    op.add_column('items', sa.Column('pack_size', sa.String(100), nullable=True))
    op.add_column('items', sa.Column('product_net_weight', sa.Numeric(24,9), nullable=True))
    op.add_column('items', sa.Column('barcode', sa.String(128), nullable=True))
    op.add_column('items', sa.Column('sfda', sa.String(160), nullable=True))
    op.add_column('items', sa.Column('shelf_life_days', sa.Integer(), nullable=True))
    op.execute('ALTER TABLE items ALTER COLUMN nupco_code DROP NOT NULL')


def downgrade():
    raise RuntimeError('Retain product identities and posted evidence on code rollback.')
