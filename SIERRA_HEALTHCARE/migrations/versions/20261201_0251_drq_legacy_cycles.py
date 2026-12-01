"""Scope retained legacy offer identity guards to the actual request cycle.

The compatibility migration deliberately kept legacy revision columns and their
constraints. Preserve those rows and values while permitting a new cycle's
independent response under its own canonical offer/allocation identities.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261201_0251_drq_legacy_cycles'
down_revision = '20261201_0250_drq_cycles'
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if ('apex_database_identity' not in tables
            or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare'
            or 'alembic_version_life' in tables):
        return ['Legacy response identity guards belong only to the identified Healthcare database.']
    if 'delivery_request_offers' not in tables:
        return ['The canonical Warehouse response table is required.']
    columns = {row['name'] for row in inspector.get_columns('delivery_request_offers', schema='public')}
    if not {'delivery_request_id', 'workflow_cycle', 'revision_number', 'is_current'} <= columns:
        return ['The retained legacy response identity and request cycle columns are required.']
    constraints = {row['name'] for row in inspector.get_unique_constraints('delivery_request_offers', schema='public')}
    indexes = {row['name'] for row in inspector.get_indexes('delivery_request_offers', schema='public')}
    expected_constraint = 'uq_delivery_offer_cycle_revision' if applied else 'uq_delivery_offer_revision'
    expected_index = 'uq_delivery_offer_current_cycle' if applied else 'uq_delivery_offer_current'
    if ('uq_delivery_request_offers_request_cycle' not in constraints
            or expected_constraint not in constraints or expected_index not in indexes):
        return ['The retained response identity guards do not match this migration state.']
    return []


def upgrade():
    connection = op.get_bind()
    op.execute("SET LOCAL lock_timeout='5s'")
    if errors := precheck(connection):
        raise RuntimeError('0249 legacy response cycle precheck: ' + ' '.join(errors))
    op.drop_constraint('uq_delivery_offer_revision', 'delivery_request_offers', type_='unique')
    op.create_unique_constraint('uq_delivery_offer_cycle_revision', 'delivery_request_offers',
        ['delivery_request_id', 'workflow_cycle', 'revision_number'])
    op.drop_index('uq_delivery_offer_current', table_name='delivery_request_offers')
    op.create_index('uq_delivery_offer_current_cycle', 'delivery_request_offers',
        ['delivery_request_id', 'workflow_cycle'], unique=True, postgresql_where=sa.text('is_current'))
    if errors := precheck(connection, applied=True):
        raise RuntimeError('0249 legacy response cycle verification: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only response cycle migration; preserve all historical responses and allocation identities.')
