"""Index already-reviewed retired actors separately from login bindings."""
from alembic import op
import sqlalchemy as sa
revision='life_0022_retired_actors'
down_revision='life_0021_identity_repair'
branch_labels=None
depends_on=None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table('life_retired_actors',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('user_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='RESTRICT'),nullable=False,unique=True),
        sa.Column('former_shared_id',sa.BigInteger(),nullable=False),
        sa.Column('former_mapping_id',sa.BigInteger(),nullable=False),
        sa.Column('operation_id',sa.BigInteger(),sa.ForeignKey('life_identity_repair_operations.id',ondelete='RESTRICT'),nullable=False),
        sa.CheckConstraint('former_shared_id > 0 AND former_mapping_id > 0',name='ck_life_retired_actor_ids'))
    op.create_index('ix_life_retired_actor_shared','life_retired_actors',['former_shared_id'])
    # Backfill ONLY actors already retired by the earlier approved tool. This
    # migration cannot retire a user, delete a mapping or change any grant/FK.
    op.execute('''INSERT INTO life_retired_actors(user_id,former_shared_id,former_mapping_id,operation_id)
        SELECT u.id,(c.value->>'mapped_to')::bigint,(c.value->>'mapping_id')::bigint,o.id
        FROM life_identity_repair_operations o CROSS JOIN LATERAL jsonb_array_elements(o.plan->'changes') c(value)
        JOIN users u ON u.id=(c.value->>'life_id')::bigint
        WHERE u.username='retired-identity:'||u.id::text AND NOT u.is_active AND NOT u.is_admin
          AND u.email IS NULL AND u.access_status='BLOCKED'
          AND NOT EXISTS(SELECT 1 FROM life_identities i WHERE i.user_id=u.id)''')


def downgrade():
    raise RuntimeError('Retired actor identities are permanent historical evidence; use reviewed forward correction.')


def precheck(connection,applied=False):
    if not applied: return []
    inspector=sa.inspect(connection)
    if not inspector.has_table('life_retired_actors'): return ['life_retired_actors missing']
    name='life_retired_actors'; cols={r['name']:r['type'] for r in inspector.get_columns(name)}
    problems=[]
    for key in ('id','user_id','former_shared_id','former_mapping_id','operation_id'):
        if not isinstance(cols.get(key),sa.BigInteger): problems.append(name+'.'+key+' must be BIGINT')
    if inspector.get_pk_constraint(name).get('constrained_columns')!=['id']: problems.append(name+' primary key missing')
    if not any(r.get('column_names')==['user_id'] for r in inspector.get_unique_constraints(name)): problems.append(name+' user_id unique constraint missing')
    if not any(r.get('column_names')==['former_shared_id'] for r in inspector.get_indexes(name)): problems.append(name+' shared ID index missing')
    for field,table in (('user_id','users'),('operation_id','life_identity_repair_operations')):
        if not any(r.get('constrained_columns')==[field] and r.get('referred_table')==table and r.get('referred_columns')==['id'] for r in inspector.get_foreign_keys(name)): problems.append(name+'.'+field+' foreign key missing')
    return problems
