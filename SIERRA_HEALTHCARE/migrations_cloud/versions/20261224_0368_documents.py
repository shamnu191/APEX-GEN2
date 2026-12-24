"""Independent OneDrive metadata. No secrets, binary content or remote operations."""
from alembic import op
import sqlalchemy as sa

revision = '20261224_0368_documents'
down_revision = '20261223_0367_gl_delete'
branch_labels = depends_on = None


def upgrade():
    op.create_table('apex_doc_state',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('workspace', sa.Text(), nullable=False),
        sa.Column('revision', sa.BigInteger(), nullable=False),
        sa.Column('manifest', sa.Text(), nullable=False),
        sa.Column('verified', sa.Text(), nullable=True),
        sa.Column('workspace_root', sa.Text(), nullable=True),
        sa.Column('tested_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('tested_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('workspace'))
    op.create_table('apex_doc_modules',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('code', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('base_id', sa.Text(), nullable=True),
        sa.Column('base_path', sa.Text(), nullable=True),
        sa.Column('drive', sa.Text(), nullable=True),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.Column('registered', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('code'))
    op.create_table('apex_doc_fields',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('module_id', sa.BigInteger(), sa.ForeignKey('apex_doc_modules.id'), nullable=False),
        sa.Column('code', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('generic', sa.Boolean(), nullable=False),
        sa.Column('registered', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('module_id', 'code'))
    op.create_table('apex_doc_types',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('field_id', sa.BigInteger(), sa.ForeignKey('apex_doc_fields.id'), nullable=False),
        sa.Column('code', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('custom', sa.Boolean(), nullable=False),
        sa.Column('registered', sa.Boolean(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('sort_key', sa.BigInteger(), nullable=False),
        sa.Column('folder', sa.Text(), nullable=True),
        sa.Column('path', sa.Text(), nullable=True),
        sa.Column('drive', sa.Text(), nullable=True),
        sa.Column('policy', sa.JSON(), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.Column('required_since', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('field_id', 'code'))
    op.create_table('apex_doc_owners',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('module_id', sa.BigInteger(), sa.ForeignKey('apex_doc_modules.id'), nullable=False),
        sa.Column('record_id', sa.BigInteger(), nullable=False),
        sa.Column('reference', sa.Text(), nullable=False),
        sa.UniqueConstraint('module_id', 'record_id'))
    op.create_table('apex_doc_files',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('owner_id', sa.BigInteger(), sa.ForeignKey('apex_doc_owners.id'), nullable=False),
        sa.Column('type_id', sa.BigInteger(), sa.ForeignKey('apex_doc_types.id'), nullable=False),
        sa.Column('live', sa.BigInteger(), nullable=True),
        sa.Column('state', sa.Text(), nullable=False),
        sa.Column('request_id', sa.Text(), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('started', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified', sa.DateTime(timezone=True), nullable=False),
        sa.Column('provider', sa.Text(), nullable=False),
        sa.Column('drive', sa.Text(), nullable=False),
        sa.Column('folder', sa.Text(), nullable=False),
        sa.Column('item', sa.Text(), nullable=True),
        sa.Column('etag', sa.Text(), nullable=True),
        sa.Column('original', sa.Text(), nullable=False),
        sa.Column('stored', sa.Text(), nullable=False),
        sa.Column('media', sa.Text(), nullable=False),
        sa.Column('bytes', sa.BigInteger(), nullable=False),
        sa.Column('digest', sa.Text(), nullable=False),
        sa.Column('reference', sa.Text(), nullable=False),
        sa.Column('label', sa.Text(), nullable=False),
        sa.Column('lease', sa.Text(), nullable=True),
        sa.Column('expires', sa.DateTime(timezone=True), nullable=True),
        sa.Column('detail', sa.Text(), nullable=True),
        sa.Column('invoices_id', sa.BigInteger(), sa.ForeignKey('invoices.id'), nullable=True),
        sa.Column('operations_orders_id', sa.BigInteger(), sa.ForeignKey('operations_orders.id'), nullable=True),
        sa.Column('purchase_orders_id', sa.BigInteger(), sa.ForeignKey('purchase_orders.id'), nullable=True),
        sa.Column('asn_booking_headers_id', sa.BigInteger(), sa.ForeignKey('asn_booking_headers.id'), nullable=True),
        sa.Column('healthcare_guarantee_letters_id', sa.BigInteger(), sa.ForeignKey('healthcare_guarantee_letters.id'), nullable=True),
        sa.Column('delivery_requests_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id'), nullable=True),
        sa.Column('shipments_id', sa.BigInteger(), sa.ForeignKey('shipments.id'), nullable=True),
        sa.UniqueConstraint('request_id'),
        sa.UniqueConstraint('owner_id', 'type_id', 'live'),
        sa.UniqueConstraint('drive', 'item'))
    op.create_index('ix_apex_doc_files_0', 'apex_doc_files', ['type_id', 'live'])
    op.create_index('ix_apex_doc_files_1', 'apex_doc_files', ['owner_id', 'live'])
    op.create_index('ix_apex_doc_files_2', 'apex_doc_files', ['state', 'modified'])
    op.create_index('ix_apex_doc_files_3', 'apex_doc_files', ['invoices_id'])
    op.create_index('ix_apex_doc_files_4', 'apex_doc_files', ['operations_orders_id'])
    op.create_index('ix_apex_doc_files_5', 'apex_doc_files', ['purchase_orders_id'])
    op.create_index('ix_apex_doc_files_6', 'apex_doc_files', ['asn_booking_headers_id'])
    op.create_index('ix_apex_doc_files_7', 'apex_doc_files', ['healthcare_guarantee_letters_id'])
    op.create_index('ix_apex_doc_files_8', 'apex_doc_files', ['delivery_requests_id'])
    op.create_index('ix_apex_doc_files_9', 'apex_doc_files', ['shipments_id'])
    op.create_table('apex_doc_events',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('happened', sa.DateTime(timezone=True), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('operation', sa.Text(), nullable=False),
        sa.Column('entity', sa.Text(), nullable=False),
        sa.Column('entity_id', sa.BigInteger(), nullable=True),
        sa.Column('file_id', sa.BigInteger(), sa.ForeignKey('apex_doc_files.id'), nullable=True),
        sa.Column('prior', sa.JSON(), nullable=True),
        sa.Column('result', sa.JSON(), nullable=True))
    op.create_index('ix_apex_doc_events_0', 'apex_doc_events', ['entity', 'entity_id', 'happened'])
    op.create_index('ix_apex_doc_events_1', 'apex_doc_events', ['file_id', 'happened'])

def downgrade():
    raise RuntimeError('Keep document history on application rollback.')
