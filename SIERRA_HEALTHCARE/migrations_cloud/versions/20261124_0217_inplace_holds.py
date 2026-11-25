"""Healthcare in-place Operations Holdings; historical movements stay intact."""
from alembic import op
import sqlalchemy as sa
revision='20261124_0217_inplace_holds'
down_revision='20261123_0216_expired_asn'
branch_labels=None
depends_on=None

def precheck(connection,*,applied=False):
    inspector=sa.inspect(connection);tables=set(inspector.get_table_names(schema='public'))
    if not {'apex_database_identity','warehouse_stock_holdings','warehouse_holding_actions','operations_stock_holding_origins','asn_booking_headers','healthcare_workflow_actions'}.issubset(tables):
        return ['The complete Healthcare 0216 schema is required.']
    if 'alembic_version_life' in tables or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1'))!='healthcare':
        return ['0217 must target the identified Healthcare database; Life is unchanged.']
    columns={c['name']:c for c in inspector.get_columns('warehouse_stock_holdings',schema='public')}
    if ('reservation_mode' in columns)!=applied:return ['Unexpected 0217 schema state; review migration history.']
    if applied:
        if columns['reservation_mode']['nullable']:return ['Holding reservation mode must be mandatory.']
        checks={c['name']:c['sqltext'] for c in inspector.get_check_constraints('warehouse_stock_holdings',schema='public')}
        if 'IN_PLACE' not in checks.get('ck_whh_reservation_mode',''):return ['Holding mode constraint is missing.']
        actions={c['name']:c['sqltext'] for c in inspector.get_check_constraints('warehouse_holding_actions',schema='public')}
        if 'RECONCILE' not in actions.get('ck_whha_kind',''):return ['Reviewed reconciliation action constraint is missing.']
    return []

def upgrade():
    connection=op.get_bind()
    if errors:=precheck(connection):raise RuntimeError('0217 precheck failed: '+' '.join(errors))
    # Metadata only: do not infer that old Operations stock physically returned.
    op.add_column('warehouse_stock_holdings',sa.Column('reservation_mode',sa.String(16),nullable=False,server_default='PHYSICAL'),schema='public')
    op.create_check_constraint('ck_whh_reservation_mode','warehouse_stock_holdings',"reservation_mode IN ('PHYSICAL','IN_PLACE')",schema='public')
    op.drop_constraint('ck_whha_kind','warehouse_holding_actions',type_='check',schema='public')
    op.create_check_constraint('ck_whha_kind','warehouse_holding_actions',"kind IN ('CREATE','RELEASE','CANCEL','TRANSFER','RECONCILE')",schema='public')
    if errors:=precheck(connection,applied=True):raise RuntimeError('0217 verification failed: '+' '.join(errors))

def downgrade():
    raise RuntimeError('0217 is forward-only. Preserve reservation ownership and physical reconciliation history.')
