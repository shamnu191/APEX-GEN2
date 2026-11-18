"""Requester review of Factory quantity deviations on canonical PO identities.

These are proposals and decisions, not a second supplier-confirmation ledger.
Only approval writes the existing SupplierResponse/Line tables. Original
submission values remain in the normalized history after later corrections.
"""
from __future__ import annotations

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey,
    ForeignKeyConstraint, Identity, Index, String, Text, UniqueConstraint, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class FactoryQuantityProposal(db.Model):
    __tablename__ = "factory_quantity_proposals"
    __table_args__ = (
        ForeignKeyConstraint(["factory_order_request_id", "purchase_order_id"],
            ["factory_order_requests.id", "factory_order_requests.purchase_order_id"],
            name="fk_factory_quantity_proposal_request_po", ondelete="RESTRICT"),
        UniqueConstraint("purchase_order_id", "request_key", name="uq_factory_quantity_proposal_po_key"),
        UniqueConstraint("id", "purchase_order_id", name="uq_factory_quantity_proposal_id_po"),
        CheckConstraint("document_version >= 1", name="ck_factory_quantity_proposal_version"),
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','CHANGES_REQUESTED','SUPERSEDED')", name="ck_factory_quantity_proposal_status"),
        Index("ix_factory_quantity_proposal_po_status", "purchase_order_id", "status", "id"),
        Index("ix_factory_quantity_proposal_request", "factory_order_request_id"),
        Index("ix_factory_quantity_proposal_actor", "submitted_by"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    factory_order_request_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    document_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING", server_default="PENDING")
    submitted_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    lines: Mapped[list["FactoryQuantityProposalLine"]] = relationship("FactoryQuantityProposalLine", back_populates="proposal", order_by="FactoryQuantityProposalLine.purchase_order_line_id", cascade="save-update, merge")
    actor = relationship("User", foreign_keys=[submitted_by])


class FactoryQuantityProposalLine(db.Model):
    __tablename__ = "factory_quantity_proposal_lines"
    __table_args__ = (
        ForeignKeyConstraint(["proposal_id", "purchase_order_id"],
            ["factory_quantity_proposals.id", "factory_quantity_proposals.purchase_order_id"],
            name="fk_factory_quantity_line_proposal_po", ondelete="RESTRICT"),
        ForeignKeyConstraint(["purchase_order_line_id", "purchase_order_id"],
            ["purchase_order_lines.id", "purchase_order_lines.purchase_order_id"],
            name="fk_factory_quantity_line_canonical_po", ondelete="RESTRICT"),
        UniqueConstraint("proposal_id", "purchase_order_line_id", name="uq_factory_quantity_proposal_line"),
        CheckConstraint("active_ordered_qty > 0 AND proposed_qty >= 0 AND previous_confirmed_qty >= 0", name="ck_factory_quantity_proposal_line_qty"),
        CheckConstraint("proposed_qty <> active_ordered_qty OR (proposal_change_type IS NOT NULL AND proposal_change_type IN ('DATE','CONDITIONS'))", name="ck_factory_quantity_proposal_line_deviation"),
        CheckConstraint("proposal_change_type IS NULL OR proposal_change_type IN ('QUANTITY','DATE','CONDITIONS')", name="ck_factory_proposal_change_type"),
        CheckConstraint("proposed_qty = 0 OR proposed_eta IS NOT NULL", name="ck_factory_quantity_proposal_line_eta"),
        Index("ix_factory_quantity_proposal_line_proposal", "proposal_id"),
        Index("ix_factory_quantity_proposal_line_po_line", "purchase_order_line_id", "id"),
        Index("uq_factory_quantity_proposal_current_line", "purchase_order_line_id", unique=True, postgresql_where=text("is_current")),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proposal_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    active_ordered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    proposed_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # NULL preserves unclassified historical quantity proposals verbatim.
    proposal_change_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    proposed_eta: Mapped[object | None] = mapped_column(Date, nullable=True)
    proposed_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_confirmed_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_response_recorded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    previous_response_updated_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    proposal: Mapped[FactoryQuantityProposal] = relationship("FactoryQuantityProposal", back_populates="lines")
    purchase_order_line = relationship("PurchaseOrderLine", overlaps="lines,proposal")


class FactoryQuantityDecision(db.Model):
    __tablename__ = "factory_quantity_decisions"
    __table_args__ = (
        UniqueConstraint("proposal_id", name="uq_factory_quantity_decision_proposal"),
        CheckConstraint("decision IN ('APPROVE','REJECT','REQUEST_CHANGES')", name="ck_factory_quantity_decision_kind"),
        CheckConstraint("decision = 'APPROVE' OR LENGTH(BTRIM(COALESCE(remarks,''))) > 0", name="ck_factory_quantity_decision_reason"),
        CheckConstraint("(decision = 'APPROVE' AND confirmation_event_id IS NOT NULL) OR (decision <> 'APPROVE' AND confirmation_event_id IS NULL)", name="ck_factory_quantity_decision_event"),
        Index("ix_factory_quantity_decision_actor", "actor_id"),
        Index("ix_factory_quantity_decision_event", "confirmation_event_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proposal_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("factory_quantity_proposals.id", ondelete="RESTRICT"), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    decision: Mapped[str] = mapped_column(String(24), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmation_event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("supplier_confirmation_events.id", ondelete="RESTRICT"), nullable=True)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    proposal = relationship("FactoryQuantityProposal", foreign_keys=[proposal_id])
    actor = relationship("User", foreign_keys=[actor_id])
