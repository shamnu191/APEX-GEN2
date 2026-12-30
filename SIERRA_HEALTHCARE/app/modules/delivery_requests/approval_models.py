"""First-stage approval of the canonical request, independent of stock responses."""
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

APPROVAL_LABELS = {'PENDING': 'Pending Delivery Request Approval', 'APPROVED': 'Approved for Warehouse',
                   'REJECTED': 'Rejected', 'RETURNED': 'Returned for Edit'}
ACTION_LABELS = {'SUBMITTED': 'Submitted for Approval', 'APPROVED': 'Approved', 'REJECTED': 'Rejected',
                 'RETURNED': 'Sent Back for Edit', 'EDITED': 'Request Edited', 'RESUBMITTED': 'Resubmitted for Approval',
                 'REOPENED': 'Reopened for Approval'}


class DeliveryRequestApproval(db.Model):
    __tablename__ = 'delivery_request_approvals'
    __table_args__ = (
        UniqueConstraint('delivery_request_id', name='uq_delivery_request_approvals_request'),
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','RETURNED')", name='ck_drq_approval_status'),
        CheckConstraint('version >= 1', name='ck_drq_approval_version'),
        CheckConstraint("length(request_fingerprint) = 64", name='ck_drq_approval_fingerprint'),
        CheckConstraint("(status = 'PENDING' AND reviewed_by_user_id IS NULL AND reviewed_at IS NULL) OR "
                        "(status <> 'PENDING' AND reviewed_by_user_id IS NOT NULL AND reviewed_at IS NOT NULL)",
                        name='ck_drq_approval_decision'),
        CheckConstraint("status NOT IN ('REJECTED','RETURNED') OR (remarks IS NOT NULL AND length(btrim(remarks)) > 0)",
                        name='ck_drq_approval_reason'),
        Index('ix_drq_approval_status_submitted', 'status', 'submitted_at', 'id'),
        Index('ix_drq_approval_submitter', 'submitted_by_user_id', 'id'),
        Index('ix_drq_approval_reviewer', 'reviewed_by_user_id', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    delivery_request_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('delivery_requests.id', ondelete='RESTRICT'), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    submitted_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    reviewed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    remarks: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    delivery_request = relationship('DeliveryRequest', back_populates='approval')
    submitted_by = relationship('User', foreign_keys=[submitted_by_user_id])
    reviewed_by = relationship('User', foreign_keys=[reviewed_by_user_id])
    events = relationship('DeliveryRequestApprovalEvent', back_populates='approval', order_by='DeliveryRequestApprovalEvent.version',
                          cascade='save-update, merge', passive_deletes=True)

    @property
    def status_label(self):
        if self.status == 'APPROVED':
            task = self.delivery_request.asn_task
            if task and task.source == 'REQUEST':
                return 'Approved for ASN Booking'
        return APPROVAL_LABELS.get(self.status, self.status)


class DeliveryRequestApprovalEvent(db.Model):
    """Relational action history linked to the existing central before/after audit."""
    __tablename__ = 'delivery_request_approval_events'
    __table_args__ = (
        UniqueConstraint('approval_id', 'version', name='uq_drq_approval_event_version'),
        UniqueConstraint('audit_event_id', name='uq_drq_approval_event_audit'),
        CheckConstraint('version >= 1', name='ck_drq_approval_event_version'),
        CheckConstraint("action IN ('SUBMITTED','APPROVED','REJECTED','RETURNED','EDITED','RESUBMITTED','REOPENED')", name='ck_drq_approval_event_action'),
        CheckConstraint("from_status IS NULL OR from_status IN ('PENDING','APPROVED','REJECTED','RETURNED')", name='ck_drq_approval_event_from'),
        CheckConstraint("to_status IN ('PENDING','APPROVED','REJECTED','RETURNED')", name='ck_drq_approval_event_to'),
        Index('ix_drq_approval_event_actor', 'actor_id', 'created_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    approval_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('delivery_request_approvals.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    audit_event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    approval = relationship('DeliveryRequestApproval', back_populates='events')
    actor = relationship('User')
    audit_event = relationship('AuditEvent')

    @property
    def action_label(self):
        return ACTION_LABELS.get(self.action, self.action)
