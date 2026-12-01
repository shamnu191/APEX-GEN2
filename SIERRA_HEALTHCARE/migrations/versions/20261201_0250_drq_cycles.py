"""Retain the exact original response/allocation IDs for every request cycle."""
from alembic import op
import sqlalchemy as sa

revision = '20261201_0250_drq_cycles'
down_revision = '20261201_0249_drq_reopen'
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if ('apex_database_identity' not in tables
            or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare'
            or 'alembic_version_life' in tables):
        return ['Request response cycles belong only to the identified Healthcare database.']
    if not {'delivery_requests', 'delivery_request_offers', 'delivery_request_reopenings'} <= tables:
        return ['The preceding controlled reopening migration is required.']
    constraints = {row['name'] for row in inspector.get_unique_constraints('delivery_request_offers', schema='public')}
    wanted = 'uq_delivery_request_offers_request_cycle' if applied else 'uq_delivery_request_offers_request'
    return [] if wanted in constraints else ['The response identity constraint does not match this migration state.']


def upgrade():
    connection = op.get_bind()
    if errors := precheck(connection):
        raise RuntimeError('0249 response cycle precheck: ' + ' '.join(errors))
    op.drop_constraint('uq_delivery_request_offers_request', 'delivery_request_offers', type_='unique')
    op.create_unique_constraint('uq_delivery_request_offers_request_cycle', 'delivery_request_offers', ['delivery_request_id', 'workflow_cycle'])
    if errors := precheck(connection, applied=True):
        raise RuntimeError('0249 response cycle verification: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only response history migration; preserve every offer, line and allocation ID.')
