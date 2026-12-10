"""Audited remark edits and retained normalized Excel text identities."""
import hashlib
import unicodedata
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

revision = '20261210_0304_invoice_remarks'
down_revision = '20261210_0301_approval_area'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('invoice_remarks', sa.Column('edited_at', sa.DateTime(timezone=True)))
    op.add_column('invoice_remarks', sa.Column('edited_by_user_id', sa.BigInteger()))
    op.add_column('invoice_remarks', sa.Column('edited_by_name', sa.String(200)))
    op.add_column('invoice_remarks', sa.Column('edit_version', sa.BigInteger(), nullable=False, server_default='1'))
    op.add_column('invoice_remarks', sa.Column('source_kind', sa.String(16), nullable=False, server_default='MANUAL'))
    op.add_column('invoice_remarks', sa.Column('import_batch_id', sa.BigInteger()))
    op.create_foreign_key('fk_invoice_remark_editor', 'invoice_remarks', 'users', ['edited_by_user_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_invoice_remark_import', 'invoice_remarks', 'audit_events', ['import_batch_id'], ['id'], ondelete='RESTRICT')
    op.create_check_constraint('ck_invoice_remark_edit_version', 'invoice_remarks', 'edit_version > 0')
    op.create_check_constraint('ck_invoice_remark_source', 'invoice_remarks', "source_kind IN ('MANUAL','EXCEL','LEGACY')")
    op.execute("UPDATE invoice_remarks SET source_kind='LEGACY' WHERE legacy IS TRUE")
    table = op.create_table('invoice_remark_text_keys',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('invoice_id', sa.BigInteger(), sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('remark_id', sa.BigInteger(), sa.ForeignKey('invoice_remarks.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('text_hash', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('invoice_id', 'text_hash', name='uq_invoice_remark_text_key'))
    op.create_index('ix_invoice_remark_key_remark', 'invoice_remark_text_keys', ['remark_id'])
    # Existing active AND removed text must be remembered without changing it.
    # Keyset pages bound migration RAM; hashing needs no optional PG extension.
    connection = op.get_bind(); cursor = 0
    while True:
        rows = connection.execute(sa.text('SELECT id, invoice_id, text FROM invoice_remarks WHERE id > :cursor ORDER BY id LIMIT 1000'), {'cursor': cursor}).mappings().all()
        if not rows:
            break
        values = []
        for row in rows:
            normalized = ' '.join(unicodedata.normalize('NFKC', row['text'] or '').split()).casefold()
            if normalized:
                values.append({'invoice_id': row['invoice_id'], 'remark_id': row['id'],
                    'text_hash': hashlib.sha256(normalized.encode('utf-8')).hexdigest()})
        if values:
            connection.execute(insert(table).values(values).on_conflict_do_nothing(constraint='uq_invoice_remark_text_key'))
        cursor = rows[-1]['id']


def downgrade():
    raise RuntimeError('Remark edit and deduplication history must be retained. Use an authorized forward correction.')
