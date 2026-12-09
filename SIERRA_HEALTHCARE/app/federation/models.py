"""Transport replay protection and central login credentials; no business copies."""
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class LifeFactoryAccessPolicy(db.Model):
    __tablename__='life_factory_access_policies'
    user_id=db.Column(db.BigInteger,db.ForeignKey('users.id',ondelete='RESTRICT'),primary_key=True)
    restricted=db.Column(db.Boolean,nullable=False)

class FederationNonce(db.Model):
    __tablename__='federation_nonces'
    nonce=db.Column(db.String(64),primary_key=True)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow,index=True)

class FederationAuthCode(db.Model):
    __tablename__='federation_auth_codes'
    code_hash=db.Column(db.String(64),primary_key=True)
    user_id=db.Column(db.BigInteger,db.ForeignKey('users.id'),nullable=False,index=True)
    challenge=db.Column(db.String(64),nullable=False)
    expires_at=db.Column(db.DateTime(timezone=True),nullable=False)
    consumed_at=db.Column(db.DateTime(timezone=True))

class FederationLoginSession(db.Model):
    __tablename__='federation_login_sessions'
    token_hash=db.Column(db.String(64),primary_key=True)
    user_id=db.Column(db.BigInteger,db.ForeignKey('users.id'),nullable=False,index=True)
    auth_version=db.Column(db.BigInteger,nullable=False)
    expires_at=db.Column(db.DateTime(timezone=True),nullable=False)
    revoked_at=db.Column(db.DateTime(timezone=True))

# Register workspace-local access definitions/grants with the existing metadata.
from SIERRA_HEALTHCARE.app.core import access_models as access_models  # noqa: F401
