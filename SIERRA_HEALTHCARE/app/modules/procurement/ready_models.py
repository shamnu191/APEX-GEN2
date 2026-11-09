"""Normalized staging and exact allocations to existing canonical Dispatch lines."""
from __future__ import annotations

from datetime import date

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class ReadyToShip(db.Model):
    __tablename__ = 'ready_to_ship'
    __table_args__ = (
        UniqueConstraint('ready_ref', name='uq_ready_to_ship_ref'),
        UniqueConstraint('request_key', name='uq_ready_to_ship_request'),
        UniqueConstraint('legacy_purchase_order_id', name='uq_ready_to_ship_legacy_po'),
        Index('ix_ready_to_ship_po_created', 'purchase_order_id', 'created_at', 'id'),
        Index('ix_ready_to_ship_supplier_created', 'supplier_id', 'created_at', 'id'),
        Index('ix_ready_to_ship_actor', 'created_by_user_id'),
        Index('ix_ready_to_ship_created', 'created_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ready_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('purchase_orders.id', ondelete='RESTRICT'), nullable=False)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('suppliers.id', ondelete='RESTRICT'), nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    legacy_purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('purchase_orders.id', ondelete='RESTRICT'), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    purchase_order = relationship('PurchaseOrder', foreign_keys=[purchase_order_id])
    supplier = relationship('Supplier', foreign_keys=[supplier_id])
    lines = relationship('ReadyToShipLine', back_populates='ready', order_by='ReadyToShipLine.id')


class ReadyToShipLine(db.Model):
    __tablename__ = 'ready_to_ship_lines'
    __table_args__ = (
        UniqueConstraint('ready_id', 'purchase_order_line_id', name='uq_ready_lines_parent_po_line'),
        UniqueConstraint('legacy_ready_event_id', name='uq_ready_lines_legacy_event'),
        CheckConstraint('staged_qty > 0', name='ck_ready_lines_staged_positive'),
        CheckConstraint("ready_date IS NULL OR (ready_date >= DATE '0001-01-01' AND ready_date <= DATE '9999-12-31')",
                        name='ck_ready_lines_date_business_range'),
        Index('ix_ready_lines_po_line', 'purchase_order_line_id', 'id'),
        Index('ix_ready_lines_item', 'item_id', 'id'),
        Index('ix_ready_lines_po_date', 'purchase_order_line_id', 'ready_date', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ready_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('ready_to_ship.id', ondelete='RESTRICT'), nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('purchase_order_lines.id', ondelete='RESTRICT'), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), nullable=False)
    staged_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Historical pre-127 staging has no recorded business date. New staging is
    # validated by the service and the insert trigger; never infer old dates.
    ready_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    legacy_ready_event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('purchase_order_ready_events.id', ondelete='RESTRICT'), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    ready = relationship('ReadyToShip', back_populates='lines')
    purchase_order_line = relationship('PurchaseOrderLine')
    item = relationship('Item')


class ReadyToShipRelease(db.Model):
    __tablename__ = 'ready_to_ship_releases'
    __table_args__ = (
        UniqueConstraint('request_key', 'ready_line_id', name='uq_ready_release_request_line'),
        CheckConstraint('released_qty > 0', name='ck_ready_release_positive'),
        Index('ix_ready_release_line_created', 'ready_line_id', 'created_at', 'id'),
        Index('ix_ready_release_actor', 'actor_id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ready_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('ready_to_ship_lines.id', ondelete='RESTRICT'), nullable=False)
    released_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    ready_line = relationship('ReadyToShipLine')


class ReadyDispatchBatch(db.Model):
    __tablename__ = 'ready_dispatch_batches'
    __table_args__ = (
        UniqueConstraint('batch_ref', name='uq_ready_dispatch_batch_ref'),
        UniqueConstraint('request_key', name='uq_ready_dispatch_batch_request'),
        CheckConstraint("workflow IN ('LOCAL','INTERNATIONAL')", name='ck_ready_dispatch_workflow'),
        Index('ix_ready_dispatch_batch_actor', 'actor_id', 'created_at', 'id'),
        Index('ix_ready_dispatch_batch_supplier', 'supplier_id', 'created_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('suppliers.id', ondelete='RESTRICT'), nullable=False)
    workflow: Mapped[str] = mapped_column(String(16), nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ReadyDispatchAllocation(db.Model):
    __tablename__ = 'ready_dispatch_allocations'
    __table_args__ = (
        UniqueConstraint('batch_id', 'ready_line_id', name='uq_ready_dispatch_batch_source'),
        CheckConstraint('quantity > 0', name='ck_ready_dispatch_allocation_positive'),
        Index('ix_ready_dispatch_source', 'ready_line_id', 'id'),
        Index('ix_ready_dispatch_canonical_line', 'dispatch_line_id', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('ready_dispatch_batches.id', ondelete='RESTRICT'), nullable=False)
    ready_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('ready_to_ship_lines.id', ondelete='RESTRICT'), nullable=False)
    dispatch_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('purchase_order_dispatch_lines.id', ondelete='RESTRICT'), nullable=False)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    batch = relationship('ReadyDispatchBatch')
    ready_line = relationship('ReadyToShipLine')
    dispatch_line = relationship('PurchaseOrderDispatchLine')
