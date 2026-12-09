"""Workspace-local submodule grants and central access synchronization state.

IDs and foreign keys are local BIGINTs. Remote identities only occur in signed
snapshots; no foreign key or transaction crosses the workspace databases.
"""
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class AccessSubmoduleDefinition(db.Model):
    __tablename__ = 'access_submodule_definitions'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    key = db.Column(String(160), nullable=False, unique=True)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserSubmoduleGrant(db.Model):
    __tablename__ = 'user_submodule_grants'
    __table_args__ = (
        UniqueConstraint('user_id', 'submodule_id', name='uq_user_submodule_grants_user_definition'),
        CheckConstraint("mode IN ('NONE','VIEW','EDIT','LEGACY')", name='ck_user_submodule_grants_mode'),
        Index('ix_user_submodule_grants_user', 'user_id'),
    )
    id = db.Column(BigInteger, Identity(), primary_key=True)
    user_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    submodule_id = db.Column(BigInteger, ForeignKey('access_submodule_definitions.id', ondelete='RESTRICT'), nullable=False)
    mode = db.Column(String(12), nullable=False, default='NONE')
    legacy_capabilities = db.Column(JSONB, nullable=False, default=dict)
    updated_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    definition = db.relationship(AccessSubmoduleDefinition, lazy='joined')


class UserWorkspaceAccessState(db.Model):
    __tablename__ = 'user_workspace_access_states'
    __table_args__ = (
        UniqueConstraint('user_id', 'workspace', name='uq_user_workspace_access_user_workspace'),
        CheckConstraint("workspace IN ('healthcare','life')", name='ck_user_workspace_access_workspace'),
        CheckConstraint('revision >= 0 AND applied_revision >= 0 AND applied_revision <= revision', name='ck_user_workspace_access_revision'),
        CheckConstraint("status IN ('READY','PENDING','FAILED','UNVERIFIED')", name='ck_user_workspace_access_status'),
    )
    id = db.Column(BigInteger, Identity(), primary_key=True)
    user_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    workspace = db.Column(String(16), nullable=False)
    revision = db.Column(BigInteger, nullable=False, default=0)
    applied_revision = db.Column(BigInteger, nullable=False, default=0)
    status = db.Column(String(16), nullable=False, default='READY')
    remote_snapshot = db.Column(JSONB)
    pending_outbox_id = db.Column(BigInteger, ForeignKey('intercompany_outbox.id', ondelete='RESTRICT'))
    last_error = db.Column(Text)
    updated_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class UserAccessOperation(db.Model):
    __tablename__ = 'user_access_operations'
    __table_args__ = (UniqueConstraint('actor_id', 'operation_key', name='uq_user_access_operation_actor_key'),)
    id = db.Column(BigInteger, Identity(), primary_key=True)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    target_user_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    operation_key = db.Column(String(36), nullable=False)
    payload_sha256 = db.Column(String(64), nullable=False)
    result = db.Column(JSONB, nullable=False, default=dict)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
