"""Explicit QA approval and consumption. Physical decisions remain in their original ledger."""
from sqlalchemy import (BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Identity,
                        Index, Integer, String, Text, UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from ...core.timezone import utcnow
from ...extensions import db


class QualityApproval(db.Model):
    __tablename__ = 'flow_quality_approval'
    __table_args__ = (Index('ix_flow_qa_open', 'batch_id', 'voided_at', 'id'),)
    id = Column(BigInteger, Identity(), primary_key=True)
    batch_id = Column(BigInteger, ForeignKey('flow_batch.id'), nullable=False)
    request_key = Column(String(128), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    revision = Column(Integer, nullable=False)
    approver_id = Column(BigInteger, ForeignKey('users.id'), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    remarks = Column(Text, nullable=False)
    evidence = Column(JSONB, nullable=False)
    voided_at = Column(DateTime(timezone=True))
    void_reason = Column(Text)
    approver = relationship('User')
    parts = relationship('QualityApprovalPart', order_by='QualityApprovalPart.id')


class QualityApprovalPart(db.Model):
    __tablename__ = 'flow_quality_approval_part'
    __table_args__ = (
        UniqueConstraint('approval_id', 'allocation_id', name='uq_flow_qa_allocation'),
        CheckConstraint('approved_qty > 0 AND used_qty BETWEEN 0 AND approved_qty', name='ck_flow_qa_balance'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    approval_id = Column(BigInteger, ForeignKey('flow_quality_approval.id'), nullable=False)
    allocation_id = Column(BigInteger, ForeignKey('flow_batch_allocation.id'), index=True)
    approved_qty = Column(BigInteger, nullable=False)
    used_qty = Column(BigInteger, nullable=False, default=0, server_default='0')


class QualityApprovalUse(db.Model):
    __tablename__ = 'flow_quality_approval_use'
    __table_args__ = (
        UniqueConstraint('part_id', 'decision_id', name='uq_flow_qa_consumption'),
        CheckConstraint('qty > 0', name='ck_flow_qa_consumption'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    part_id = Column(BigInteger, ForeignKey('flow_quality_approval_part.id'), nullable=False)
    decision_id = Column(BigInteger, ForeignKey('flow_quality_decision.id'), nullable=False, index=True)
    qty = Column(BigInteger, nullable=False)
