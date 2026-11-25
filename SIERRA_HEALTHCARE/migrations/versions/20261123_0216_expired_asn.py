"""Healthcare expired clearance lineage and canonical ASN Booking metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261123_0216_expired_asn'
down_revision = '20261123_0215_ops_holding'
branch_labels = None
depends_on = None

CLEARANCE_CHECK = "(activity_type <> 'EXPIRED_CLEARANCE' AND clearance_action_id IS NULL AND clearance_inventory_allocation_id IS NULL) OR (activity_type = 'EXPIRED_CLEARANCE' AND clearance_action_id IS NOT NULL AND clearance_inventory_allocation_id IS NOT NULL AND quantity_out IS NOT NULL AND old_quantity IS NOT NULL AND new_quantity IS NOT NULL AND quantity_out > 0 AND quantity_in IS NULL AND internal_quantity IS NULL AND old_quantity - new_quantity = quantity_out AND new_quantity >= 0)"
TABLES = ('healthcare_workflow_actions', 'asn_booking_headers')


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    required = {'apex_database_identity','operations_booking_headers','stock_activities','inventory_receipt_locations','operations_stock_holding_origins'}
    if not required.issubset(tables):
        return ['Healthcare 0215 schema and canonical stock/Booking tables are required.']
    identity = connection.execute(sa.text('SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1')).one_or_none()
    if not identity or identity.workspace != 'healthcare' or identity.instance_id is None or 'alembic_version_life' in tables:
        return ['0216 must target the identified Sierra Healthcare database. Sierra Life is unchanged.']
    if connection.scalar(sa.text("SELECT to_regprocedure('public.apex_operational_reset_fence_0197()')")) is None:
        return ['The existing Healthcare operational maintenance guard is required.']
    columns = {c['name']: c for c in inspector.get_columns('stock_activities',schema='public')}
    present = set(TABLES).intersection(tables)
    fields = {'clearance_action_id','clearance_inventory_allocation_id'}.intersection(columns)
    if (not applied and (present or fields)) or (applied and (len(present)!=2 or len(fields)!=2)):
        return ['Unexpected 0216 schema state; review the applied migration history.']
    if applied:
        for table in TABLES:
            cols={c['name']:c for c in inspector.get_columns(table,schema='public')}
            if not isinstance(cols['id']['type'],sa.BigInteger):return ['0216 requires canonical BIGINT identities.']
            if inspector.get_pk_constraint(table,schema='public')['constrained_columns'] != ['id']:return ['Invalid 0216 primary key.']
            guarded=connection.scalar(sa.text("""SELECT EXISTS(SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
                WHERE t.tgrelid=to_regclass(:name) AND NOT t.tgisinternal AND t.tgname='trg_reset_fence_0197'
                AND t.tgenabled='O' AND t.tgtype=31 AND p.proname='apex_operational_reset_fence_0197')"""),{'name':'public.'+table})
            if not guarded:return ['0216 operational maintenance guard is missing or disabled.']
        fks=inspector.get_foreign_keys('asn_booking_headers',schema='public')
        if not any(f['constrained_columns']==['id'] and f['referred_table']=='operations_booking_headers' and f.get('options',{}).get('ondelete')=='RESTRICT' for f in fks):return ['ASN must reference the canonical Booking parent.']
        if any(not isinstance(columns[n]['type'],sa.BigInteger) for n in fields):return ['Clearance lineage requires BIGINT references.']
        if not any(c['name']=='ck_expired_clearance_movement' for c in inspector.get_check_constraints('stock_activities',schema='public')):return ['Clearance quantity integrity constraint is missing.']
    return []


def upgrade():
    connection=op.get_bind()
    if errors:=precheck(connection):raise RuntimeError('0216 precheck failed: '+' '.join(errors))
    op.create_table('healthcare_workflow_actions',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('actor_id',sa.BigInteger(),sa.ForeignKey('public.users.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('request_key',sa.String(64),nullable=False),sa.Column('kind',sa.String(40),nullable=False),
        sa.Column('request_hash',sa.String(64),nullable=False),sa.Column('result',postgresql.JSONB(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('actor_id','request_key',name='uq_healthcare_workflow_request'),schema='public')
    op.create_table('asn_booking_headers',
        sa.Column('id',sa.BigInteger(),sa.ForeignKey('public.operations_booking_headers.id',ondelete='RESTRICT'),primary_key=True),
        sa.Column('asn_number',sa.String(120),nullable=False),sa.Column('status',sa.String(20),nullable=False),
        sa.UniqueConstraint('asn_number',name='uq_asn_booking_number'),
        sa.CheckConstraint("status IN ('Approved','Rejected','Not Delivered','Cancelled','Delivered')",name='ck_asn_booking_status'),schema='public')
    op.add_column('stock_activities',sa.Column('clearance_action_id',sa.BigInteger(),nullable=True),schema='public')
    op.add_column('stock_activities',sa.Column('clearance_inventory_allocation_id',sa.BigInteger(),nullable=True),schema='public')
    op.create_foreign_key('fk_stock_clearance_action','stock_activities','healthcare_workflow_actions',['clearance_action_id'],['id'],source_schema='public',referent_schema='public',ondelete='RESTRICT')
    op.create_foreign_key('fk_stock_clearance_source','stock_activities','inventory_receipt_locations',['clearance_inventory_allocation_id'],['id'],source_schema='public',referent_schema='public',ondelete='RESTRICT')
    op.create_check_constraint('ck_expired_clearance_movement','stock_activities',CLEARANCE_CHECK,schema='public')
    op.create_unique_constraint('uq_expired_clearance_source','stock_activities',['clearance_action_id','clearance_inventory_allocation_id'],schema='public')
    op.create_index('ix_expired_clearance_source','stock_activities',['clearance_inventory_allocation_id'],schema='public')
    for table in TABLES:
        op.execute(f'CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197()')
    if errors:=precheck(connection,applied=True):raise RuntimeError('0216 verification failed: '+' '.join(errors))


def downgrade():
    raise RuntimeError('0216 is forward-only. Preserve ASN Booking and expired clearance history.')
