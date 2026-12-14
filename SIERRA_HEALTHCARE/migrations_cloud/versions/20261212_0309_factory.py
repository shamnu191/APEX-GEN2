"""Healthcare read projection of signed factory progress, no manufacturing ledger."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261212_0309_factory'
down_revision = '20261211_0305_pairing_repair'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('customer_factory_progress',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('po_id', sa.BigInteger(), sa.ForeignKey('purchase_orders.id'), nullable=False, unique=True),
        sa.Column('issued_version', sa.BigInteger(), nullable=False),
        sa.Column('snapshot', postgresql.JSONB()),
        sa.Column('queued', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('pending', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('shortage', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('complete', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('next_date', sa.Date()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index('ix_customer_factory_status','customer_factory_progress',['complete','pending','next_date','po_id'])

    op.execute("INSERT INTO browser_cache_sources(source_table,identity_column) VALUES ('customer_factory_progress','id')")
    for operation, reference in [('INSERT','REFERENCING NEW TABLE AS apex_new_rows'),
                                 ('UPDATE','REFERENCING OLD TABLE AS apex_old_rows NEW TABLE AS apex_new_rows'),
                                 ('DELETE','REFERENCING OLD TABLE AS apex_old_rows'),('TRUNCATE','')]:
        op.execute(f"CREATE TRIGGER apex_bc_{operation.lower()}_0304 AFTER {operation} ON "
                   f"customer_factory_progress {reference} FOR EACH STATEMENT "
                   "EXECUTE FUNCTION apex_business_cache_changed_0304('id')")


def downgrade():
    raise RuntimeError('Restore both paired backups to preserve signed factory decisions.')


def precheck(connection, applied=False):
    if applied and not sa.inspect(connection).has_table('customer_factory_progress'):
        return ['Missing Healthcare customer factory progress projection.']
    return []
