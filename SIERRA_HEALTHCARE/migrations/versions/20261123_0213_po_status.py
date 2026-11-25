"""Healthcare Sales PO header-level Active/Inactive eligibility.

Forward-only, metadata only. No existing PO quantities, booking, invoice,
receipt, delivery, or workflow lifecycle records are rewritten.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261123_0213_po_status"
down_revision = "20261122_0209_facility_name"
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = {"operations_orders", "operations_order_lines", "apex_database_identity"}
    if not required.issubset(tables):
        return ["Missing Healthcare schema prerequisites: " + ", ".join(sorted(required-tables))]
    identity = connection.execute(sa.text("SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1")).one_or_none()
    if identity is None or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["PO Status migration must target the identified Sierra Healthcare database."]
    if "alembic_version_life" in tables:
        return ["Sierra Life schema marker detected; abort Healthcare migration."]
    cols = {col['name']:col for col in inspector.get_columns('operations_orders', schema='public')}
    field = cols.get('po_status')
    if not applied and field:
        return ["operations_orders.po_status already exists before migration; inspect the applied revisions."]
    if applied:
        if field is None:
            return ["operations_orders.po_status missing after migration."]
        if field['nullable'] or str(field['type'].compile(dialect=connection.dialect)).upper() != 'VARCHAR(8)':
            return ["operations_orders.po_status must be non-null VARCHAR(8)."]
        checks={c['name'] for c in inspector.get_check_constraints('operations_orders',schema='public')}
        indexes={x['name'] for x in inspector.get_indexes('operations_orders',schema='public')}
        if 'ck_operations_order_po_status' not in checks or 'ix_operations_orders_po_status' not in indexes:
            return ["Sales PO Status constraint or index is missing."]
    return []


def upgrade():
    bind=op.get_bind()
    if errors := precheck(bind):
        raise RuntimeError("0213 Healthcare PO Status precheck failed: " + " ".join(errors))
    op.add_column('operations_orders', sa.Column('po_status', sa.String(8), nullable=False, server_default='Active'), schema='public')
    op.create_check_constraint('ck_operations_order_po_status','operations_orders',"po_status IN ('Active','Inactive')",schema='public')
    op.create_index('ix_operations_orders_po_status','operations_orders',['po_status','id'],schema='public')
    if errors := precheck(bind, applied=True):
        raise RuntimeError("0213 Healthcare PO Status verification failed: " + " ".join(errors))


def downgrade():
    raise RuntimeError("0213 is forward-only. PO status business decisions and audit history must be preserved.")
