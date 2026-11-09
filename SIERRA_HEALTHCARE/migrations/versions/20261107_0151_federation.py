"""Authenticated independent-application transport and central login. No business data move."""
from alembic import op
import sqlalchemy as sa
revision='20261107_0151_federation'
down_revision='20261107_0147_queue'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('federation_nonces',sa.Column('nonce',sa.String(64),primary_key=True),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))
    op.create_index('ix_federation_nonces_created_at','federation_nonces',['created_at'])
    op.create_table('federation_auth_codes',sa.Column('code_hash',sa.String(64),primary_key=True),sa.Column('user_id',sa.BigInteger,sa.ForeignKey('users.id'),nullable=False),sa.Column('challenge',sa.String(64),nullable=False),sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False),sa.Column('consumed_at',sa.DateTime(timezone=True)))
    op.create_index('ix_federation_auth_codes_user_id','federation_auth_codes',['user_id'])
    op.create_table('federation_login_sessions',sa.Column('token_hash',sa.String(64),primary_key=True),sa.Column('user_id',sa.BigInteger,sa.ForeignKey('users.id'),nullable=False),sa.Column('auth_version',sa.BigInteger,nullable=False),sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False),sa.Column('revoked_at',sa.DateTime(timezone=True)))
    op.create_index('ix_federation_login_sessions_user_id','federation_login_sessions',['user_id'])

def downgrade():
    raise RuntimeError("Use a reviewed rollback; do not delete active authorization or audit state automatically.")
