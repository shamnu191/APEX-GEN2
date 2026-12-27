"""One stable verification owner per reviewed transfer, including before issue."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_0378_checks'
down_revision = '20261226_0376_asn'
branch_labels = depends_on = None


def upgrade():
    op.create_table('transfer_verifications',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('review_key', sa.String(64), nullable=False),
        sa.Column('part', sa.Integer(), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('transfer_id', sa.BigInteger(), sa.ForeignKey('transfer_outs.id'), nullable=True),
        sa.Column('posted_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('created_by','review_key','part'),
        sa.UniqueConstraint('transfer_id'))
    op.add_column('apex_doc_files',sa.Column('transfer_verifications_id',sa.BigInteger(),nullable=True))
    op.execute("ALTER TABLE apex_doc_files ADD CONSTRAINT fk_doc_verification FOREIGN KEY (transfer_verifications_id) REFERENCES transfer_verifications(id) NOT VALID")
    op.execute("ALTER TABLE apex_doc_files VALIDATE CONSTRAINT fk_doc_verification")


def downgrade():
    raise RuntimeError('Retain signed transfer evidence during code rollback.')
