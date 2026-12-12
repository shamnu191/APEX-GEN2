"""Local identity repair audit and account-incarnation fences; no data rewrite."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
revision = 'life_0021_identity_repair'
down_revision = 'life_0020_pairing_repair'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('life_identities', sa.Column('central_created_at', sa.String(40), nullable=True))
    op.create_table('life_identity_repair_operations',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('operation_key', sa.String(36), nullable=False, unique=True),
        sa.Column('plan_sha256', sa.String(64), nullable=False),
        sa.Column('admin_identity_id', sa.BigInteger(), nullable=False),
        sa.Column('plan', JSONB(), nullable=False),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('admin_identity_id > 0', name='ck_life_repair_admin_positive'))
    op.create_table('life_identity_repair_fences',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('healthcare_identity_id', sa.BigInteger(), nullable=False, unique=True),
        sa.Column('operation_id', sa.BigInteger(), sa.ForeignKey('life_identity_repair_operations.id', ondelete='RESTRICT'), nullable=False),
        sa.CheckConstraint('healthcare_identity_id > 0', name='ck_life_repair_identity_positive'))


def downgrade():
    raise RuntimeError('Identity repair history is permanent; use reviewed forward correction.')


def precheck(connection, applied=False):
    if not applied:
        return []
    inspector = sa.inspect(connection)
    problems = []
    for name, expected in (('life_identities', {'central_created_at'}),
            ('life_identity_repair_operations', {'id','operation_key','plan_sha256','admin_identity_id','plan','applied_at'}),
            ('life_identity_repair_fences', {'id','healthcare_identity_id','operation_id'})):
        if not inspector.has_table(name):
            problems.append(name + ' missing')
            continue
        columns = {c['name']: c for c in inspector.get_columns(name)}
        problems.extend(name + '.' + column + ' missing' for column in sorted(expected - columns.keys()))
        if name != 'life_identities' and ('id' not in columns or not isinstance(columns['id']['type'], sa.BigInteger)
                or inspector.get_pk_constraint(name).get('constrained_columns') != ['id']):
            problems.append(name + ' must have a BIGINT primary key')
    for name, key in (('life_identity_repair_operations','operation_key'), ('life_identity_repair_fences','healthcare_identity_id')):
        if inspector.has_table(name):
            unique={tuple(c.get('column_names') or ()) for c in inspector.get_unique_constraints(name)}
            if (key,) not in unique:
                problems.append(name + '.' + key + ' unique constraint missing')
    if inspector.has_table('life_identity_repair_fences'):
        if not any(f.get('constrained_columns')==['operation_id'] and f.get('referred_table')=='life_identity_repair_operations'
            and f.get('referred_columns')==['id'] for f in inspector.get_foreign_keys('life_identity_repair_fences')):
            problems.append('Life identity repair fence operation foreign key missing')
    return problems
