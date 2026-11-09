"""Immutable proposed alternatives; never Inventory allocations or commitments."""
from sqlalchemy import BigInteger, Identity, ForeignKey, String, Text, DateTime, CheckConstraint, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class DeliveryOfferSuggestion(db.Model):
    __tablename__ = 'delivery_offer_suggestions'
    __table_args__ = (
        UniqueConstraint('revision_id','request_line_id','replacement_item_id', name='uq_dr_suggestion_revision_line_item'),
        CheckConstraint('suggested_qty > 0 AND uncovered_qty_snapshot > 0', name='ck_dr_suggestion_positive'),
        CheckConstraint('original_item_id <> replacement_item_id', name='ck_dr_suggestion_different_item'),
        CheckConstraint("status = 'PROPOSED'", name='ck_dr_suggestion_status'),
        Index('ix_dr_suggestion_offer_revision','offer_id','revision_id'),
    )
    id: Mapped[int] = mapped_column(BigInteger,Identity(),primary_key=True)
    offer_id: Mapped[int] = mapped_column(BigInteger,ForeignKey('delivery_request_offers.id',ondelete='RESTRICT'),nullable=False,index=True)
    revision_id: Mapped[int] = mapped_column(BigInteger,ForeignKey('delivery_offer_revisions.id',ondelete='RESTRICT'),nullable=False,index=True)
    request_line_id: Mapped[int] = mapped_column(BigInteger,ForeignKey('delivery_request_lines.id',ondelete='RESTRICT'),nullable=False,index=True)
    original_item_id: Mapped[int] = mapped_column(BigInteger,ForeignKey('items.id',ondelete='RESTRICT'),nullable=False,index=True)
    replacement_item_id: Mapped[int] = mapped_column(BigInteger,ForeignKey('items.id',ondelete='RESTRICT'),nullable=False,index=True)
    suggested_qty: Mapped[int] = mapped_column(BigInteger,nullable=False)
    uncovered_qty_snapshot: Mapped[int] = mapped_column(BigInteger,nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text,nullable=True)
    status: Mapped[str] = mapped_column(String(24),nullable=False,default='PROPOSED',server_default='PROPOSED')
    created_by_user_id: Mapped[int] = mapped_column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),nullable=False,index=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True),nullable=False,default=utcnow)
    revision = relationship('DeliveryOfferRevision',back_populates='suggestions')
    original_item = relationship('Item',foreign_keys=[original_item_id])
    replacement_item = relationship('Item',foreign_keys=[replacement_item_id])
    request_line = relationship('DeliveryRequestLine',foreign_keys=[request_line_id])
