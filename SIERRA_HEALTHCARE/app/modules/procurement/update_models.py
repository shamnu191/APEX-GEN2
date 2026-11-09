"""Requester draft/submission history; the existing PO remains authoritative."""
from sqlalchemy import BigInteger, Identity, ForeignKey, String, DateTime, CheckConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class PurchaseOrderUpdate(db.Model):
    __tablename__ = 'purchase_order_updates'
    __table_args__ = (UniqueConstraint('purchase_order_id','request_key',name='uq_po_update_key'),
        CheckConstraint("status IN ('DRAFT','APPLIED','PENDING_REVIEW')",name='ck_po_update_status'))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('purchase_orders.id',ondelete='RESTRICT'),nullable=False,index=True)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id',ondelete='RESTRICT'),nullable=False,index=True)
    request_key: Mapped[str] = mapped_column(String(80),nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64),nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB,nullable=False)
    status: Mapped[str] = mapped_column(String(20),nullable=False)
    cancellation_request_id: Mapped[int | None] = mapped_column(BigInteger,ForeignKey('purchase_order_cancellation_requests.id',ondelete='RESTRICT'),index=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True),nullable=False,default=utcnow)
