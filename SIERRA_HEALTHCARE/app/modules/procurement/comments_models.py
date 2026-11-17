"""Canonical Healthcare Procurement PO / PO-line comments, append-only history.

Comment rows belong to a supplier PurchaseOrder, never to Operations Sales POs.
The composite FK prevents moving line comments to another PO in direct SQL writes.
"""
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey,
                        ForeignKeyConstraint, Identity, Index, String, Text)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class ProcurementPOComment(db.Model):
    __tablename__ = 'procurement_po_comments'
    __table_args__ = (
        ForeignKeyConstraint(['purchase_order_line_id', 'purchase_order_id'],
                             ['purchase_order_lines.id', 'purchase_order_lines.purchase_order_id'],
                             name='fk_po_comment_canonical_line', ondelete='RESTRICT'),
        CheckConstraint('length(btrim(comment_text)) > 0', name='ck_proc_po_comment_nonempty'),
        CheckConstraint('length(comment_text) <= 4000', name='ck_proc_po_comment_limit'),
        Index('ix_proc_po_comments_po_line_created', 'purchase_order_id', 'purchase_order_line_id', 'created_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('purchase_orders.id', ondelete='RESTRICT'), nullable=False)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    comment_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    updated_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false', nullable=False)
    deleted_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    deleted_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    delete_reason: Mapped[str | None] = mapped_column(Text)
    purchase_order = relationship('PurchaseOrder', foreign_keys=[purchase_order_id])
    line = relationship('PurchaseOrderLine', foreign_keys=[purchase_order_line_id, purchase_order_id], overlaps='purchase_order')
    creator = relationship('User', foreign_keys=[created_by_user_id])
