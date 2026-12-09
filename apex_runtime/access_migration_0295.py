"""Frozen build-0295 permission migration, owned by each workspace history.

This helper and its frozen catalog are immutable migration inputs. Existing
activity rows remain unchanged. No business row, password, role or quantity is
rewritten, and no remote database connection is made.
"""
from pathlib import Path
import json

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, insert


def upgrade(op, workspace):
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table('access_submodule_definitions',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('key', sa.String(160), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('key', name='uq_access_submodule_definitions_key'))
    op.create_table('user_submodule_grants',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('submodule_id', sa.BigInteger(), sa.ForeignKey('access_submodule_definitions.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('mode', sa.String(12), nullable=False, server_default='NONE'),
        sa.Column('legacy_capabilities', JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('updated_by', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('user_id', 'submodule_id', name='uq_user_submodule_grants_user_definition'),
        sa.CheckConstraint("mode IN ('NONE','VIEW','EDIT','LEGACY')", name='ck_user_submodule_grants_mode'))
    op.create_index('ix_user_submodule_grants_user', 'user_submodule_grants', ['user_id'])
    op.create_table('user_workspace_access_states',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('workspace', sa.String(16), nullable=False),
        sa.Column('revision', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('applied_revision', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(16), nullable=False, server_default='READY'),
        sa.Column('remote_snapshot', JSONB()),
        sa.Column('pending_outbox_id', sa.BigInteger(), sa.ForeignKey('intercompany_outbox.id', ondelete='RESTRICT')),
        sa.Column('last_error', sa.Text()),
        sa.Column('updated_by', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('user_id', 'workspace', name='uq_user_workspace_access_user_workspace'),
        sa.CheckConstraint("workspace IN ('healthcare','life')", name='ck_user_workspace_access_workspace'),
        sa.CheckConstraint('revision >= 0 AND applied_revision >= 0 AND applied_revision <= revision', name='ck_user_workspace_access_revision'),
        sa.CheckConstraint("status IN ('READY','PENDING','FAILED','UNVERIFIED')", name='ck_user_workspace_access_status'))
    if workspace == 'healthcare':
        op.create_table('user_access_operations',
            sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
            sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('target_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('operation_key', sa.String(36), nullable=False),
            sa.Column('payload_sha256', sa.String(64), nullable=False),
            sa.Column('result', JSONB(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('actor_id', 'operation_key', name='uq_user_access_operation_actor_key'))
    catalog = json.loads((Path(__file__).with_name('catalog_data') / 'access_0295.json').read_text(encoding='utf-8'))[workspace]
    bind = op.get_bind()
    definitions = sa.table('access_submodule_definitions', sa.column('id', sa.BigInteger()), sa.column('key', sa.String()))
    bind.execute(insert(definitions).values([{'key': row['key']} for row in catalog]).on_conflict_do_nothing(index_elements=['key']))
    identifiers = dict(bind.execute(sa.select(definitions.c.key, definitions.c.id)).all())
    grants = sa.table('user_submodule_grants', sa.column('user_id', sa.BigInteger()), sa.column('submodule_id', sa.BigInteger()),
        sa.column('mode', sa.String()), sa.column('legacy_capabilities', JSONB()))
    state = sa.table('user_workspace_access_states', sa.column('user_id', sa.BigInteger()), sa.column('workspace', sa.String()))
    last_user_id = 0
    while True:
        users = list(bind.execute(sa.text('''SELECT u.id, u.is_admin, u.staff_access, u.is_factory_account,
            p.enabled AS sales_enabled, p.active AS sales_active
            FROM users u LEFT JOIN sales_profiles p ON p.user_id=u.id
            WHERE u.id > :last_user_id ORDER BY u.id LIMIT 200'''), {'last_user_id': last_user_id}).mappings())
        if not users:
            break
        ids = [int(user['id']) for user in users]
        raw = {user_id: {} for user_id in ids}
        permission_query = sa.text('''SELECT user_id, permission_key, can_view, can_edit FROM user_module_permissions
            WHERE user_id IN :ids AND (can_view OR can_edit)''').bindparams(sa.bindparam('ids', expanding=True))
        for row in bind.execute(permission_query, {'ids': ids}).mappings():
            raw[int(row['user_id'])][row['permission_key']] = {'view': bool(row['can_view'] or row['can_edit']), 'edit': bool(row['can_edit'])}
        values = []
        for user in users:
            permitted = bool(user['is_factory_account']) if workspace == 'life' else bool(
                user['is_admin'] or user['staff_access'] or (user['sales_enabled'] and user['sales_active']))
            # Blocked/deactivated status is deliberately independent; restoring
            # an account later restores only these same established rights.
            for definition in catalog:
                keys = set(definition['legacy_view_keys']) | set(definition['legacy_edit_keys'])
                capabilities = {key: value for key, value in raw[int(user['id'])].items() if key in keys} if permitted else {}
                values.append({'user_id': int(user['id']), 'submodule_id': identifiers[definition['key']],
                    'mode': 'LEGACY', 'legacy_capabilities': capabilities})
        bind.execute(sa.insert(grants), values)
        bind.execute(sa.insert(state), [{'user_id': identity, 'workspace': workspace} for identity in ids])
        last_user_id = ids[-1]


def downgrade():
    raise RuntimeError('Permission identities and migration snapshots are retained; use an authorized forward correction.')
