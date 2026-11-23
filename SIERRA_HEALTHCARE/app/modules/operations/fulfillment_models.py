"""Append-only Sales PO external fulfilment and descriptive penalty history.

DOE is not an invoice or an inventory movement. Its effective contribution is
the sum of entries which have no reversal. Corrections append new evidence.
"""
from __future__ import annotations

from decimal import Decimal
from sqlalchemy import (BigInteger, CheckConstraint, Date, DateTime, ForeignKey,
                        ForeignKeyConstraint, Identity, Index, Numeric, String,
                        Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class SalesDOEEntry(db.Model):
    __tablename__ = "sales_doe_entries"
    __table_args__ = (
        ForeignKeyConstraint(["operations_order_line_id", "operations_order_id"],
            ["operations_order_lines.id", "operations_order_lines.operations_order_id"],
            name="fk_sales_doe_line_order", ondelete="RESTRICT"),
        UniqueConstraint("created_by", "submission_token", name="uq_sales_doe_actor_token"),
        UniqueConstraint("doe_reference", name="uq_sales_doe_reference"),
        CheckConstraint("quantity > 0", name="ck_sales_doe_positive_quantity"),
        CheckConstraint("unit_price_difference BETWEEN -999999999999999.999 AND 999999999999999.999", name="ck_sales_doe_finite_rate"),
        CheckConstraint("doe_value = quantity * unit_price_difference", name="ck_sales_doe_exact_value"),
        Index("ix_sales_doe_line_created", "operations_order_line_id", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    doe_reference: Mapped[str] = mapped_column(String(48), nullable=False)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=False)
    operations_order_line_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unit_price_difference: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    doe_value: Mapped[Decimal] = mapped_column(Numeric(38, 3), nullable=False)
    effective_date: Mapped[object] = mapped_column(Date, nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    submission_token: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SalesDOEReversal(db.Model):
    __tablename__ = "sales_doe_reversals"
    __table_args__ = (
        UniqueConstraint("doe_entry_id", name="uq_sales_doe_reversal_entry"),
        UniqueConstraint("created_by", "submission_token", name="uq_sales_doe_reversal_actor_token"),
        CheckConstraint("length(btrim(reason)) > 0", name="ck_sales_doe_reversal_reason"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    doe_entry_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sales_doe_entries.id", ondelete="RESTRICT"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    submission_token: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SalesPOPenalty(db.Model):
    __tablename__ = "sales_po_penalties"
    __table_args__ = (
        ForeignKeyConstraint(["operations_order_line_id", "operations_order_id"],
            ["operations_order_lines.id", "operations_order_lines.operations_order_id"],
            name="fk_sales_penalty_line_order", ondelete="RESTRICT"),
        UniqueConstraint("created_by", "submission_token", name="uq_sales_penalty_actor_token"),
        UniqueConstraint("penalty_reference", name="uq_sales_penalty_reference"),
        CheckConstraint("length(btrim(description)) > 0", name="ck_sales_penalty_description"),
        Index("ix_sales_penalty_order_line", "operations_order_id", "operations_order_line_id", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    penalty_reference: Mapped[str] = mapped_column(String(48), nullable=False)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=False)
    operations_order_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    penalty_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    submission_token: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SalesPOPenaltyCorrection(db.Model):
    __tablename__ = "sales_po_penalty_corrections"
    __table_args__ = (
        UniqueConstraint("penalty_id", "version", name="uq_sales_penalty_correction_version"),
        UniqueConstraint("created_by", "submission_token", name="uq_sales_penalty_correction_actor_token"),
        CheckConstraint("version > 1", name="ck_sales_penalty_correction_version"),
        CheckConstraint("length(btrim(description)) > 0 AND length(btrim(reason)) > 0", name="ck_sales_penalty_correction_text"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    penalty_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sales_po_penalties.id", ondelete="RESTRICT"), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    penalty_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    submission_token: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
