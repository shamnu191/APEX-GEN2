from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

if TYPE_CHECKING:
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location


class TransferOut(db.Model):
    __tablename__ = "transfer_outs"
    __table_args__ = (
        UniqueConstraint("transfer_ref", name="uq_transfer_outs_ref"),
        CheckConstraint("source_type IN ('Manual','Invoice','Internal Transfer','Return','Other','Customer Delivery','Delivery Note')", name="ck_transfer_outs_source_type"),
        CheckConstraint("destination_type IN ('Customer','Hospital','Branch','Other Warehouse','Other','Expired or Damaged')", name="ck_transfer_outs_destination_type"),
        CheckConstraint("status IN ('Confirmed')", name="ck_transfer_outs_status"),
        CheckConstraint("destination_type = 'Expired or Damaged' OR (destination_name IS NOT NULL AND btrim(destination_name) <> '')", name="ck_transfer_outs_destination_name_not_blank"),
        Index("ix_transfer_outs_transfer_date", "transfer_date"),
        Index("ix_transfer_outs_created_id", "created_at", "id"),
        Index("ix_transfer_outs_destination_name", "destination_name"),
        Index("ix_transfer_outs_source", "source_type", "source_record_id"),
        Index("ix_transfer_outs_replacement_created", "replacement_mode", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    transfer_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="Manual", server_default="Manual")
    # Generic nullable source key makes this engine future-compatible with an Invoice
    # or another upstream module without rebuilding the Transfer Out tables.
    source_record_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    delivery_request_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("delivery_requests.id", ondelete="RESTRICT"), nullable=True, index=True)
    replacement_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    destination_type: Mapped[str] = mapped_column(String(32), nullable=False)
    destination_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    external_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    transfer_date: Mapped[object] = mapped_column(Date, nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="Confirmed", server_default="Confirmed")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    creator: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])
    confirmer: Mapped["User | None"] = relationship("User", foreign_keys=[confirmed_by])
    lines: Mapped[list["TransferOutLine"]] = relationship(
        "TransferOutLine",
        back_populates="transfer_out",
        cascade="all, delete-orphan",
        order_by="TransferOutLine.id",
    )
    batch_lines: Mapped[list["TransferOutBatchLine"]] = relationship(
        "TransferOutBatchLine",
        back_populates="transfer_out",
        cascade="all, delete-orphan",
        order_by="TransferOutBatchLine.id",
    )
    replacement_original_lines: Mapped[list["TransferOutReplacementOriginalLine"]] = relationship(
        "TransferOutReplacementOriginalLine",
        back_populates="transfer_out",
        cascade="all, delete-orphan",
        order_by="TransferOutReplacementOriginalLine.id",
    )
    returns: Mapped[list["TransferOutReturn"]] = relationship(
        "TransferOutReturn",
        back_populates="transfer_out",
        passive_deletes=True,
        order_by="TransferOutReturn.created_at",
    )

    @property
    def is_expired_or_damaged(self) -> bool:
        return self.destination_type == "Expired or Damaged"

    @property
    def destination_label(self) -> str:
        return "Expired or Damaged" if self.is_expired_or_damaged else (self.destination_name or self.destination_type)

    @property
    def type_label(self) -> str:
        return "Replacement" if self.replacement_mode else "Normal"

    @property
    def total_quantity(self) -> int:
        return sum(int(line.quantity) for line in self.lines)

    @property
    def returned_quantity(self) -> int:
        return sum(int(row.total_quantity) for row in self.returns if row.status == "Confirmed")

    @property
    def still_out_quantity(self) -> int:
        return max(0, self.total_quantity - self.returned_quantity)

    @property
    def return_status_label(self) -> str:
        if self.total_quantity > 0 and self.returned_quantity >= self.total_quantity:
            return "Fully Returned"
        if self.returned_quantity > 0:
            return "Partially Returned"
        return "Confirmed"

    @property
    def unique_item_count(self) -> int:
        return len({int(line.item_id) for line in self.lines})

    @property
    def batch_count(self) -> int:
        # One InventoryReceipt is one allocated lot/batch source.
        return len({int(line.inventory_receipt_id) for line in self.lines})

    @property
    def location_count(self) -> int:
        return len({int(line.inventory_receipt_location_id) for line in self.lines})


class TransferOutReplacementOriginalLine(db.Model):
    """One normalized Original -> Replacement child inside a Replacement TRO.

    Multiple rows may intentionally share the same Original Item/business Quantity;
    each row is one Replacement child. ``item_id/reference_qty`` preserve the
    original business identity, while ``replacement_item_id/replacement_qty``
    and linked TransferOutLine rows preserve the actual physical fulfillment.
    Legacy pre-pair rows remain valid with nullable replacement fields.
    """
    __tablename__ = "transfer_out_replacement_original_lines"
    __table_args__ = (
        UniqueConstraint("transfer_out_id", "operations_booking_id", name="uq_tro_collective_booking_coverage"),
        CheckConstraint("reference_qty > 0", name="ck_tro_replacement_original_qty_positive"),
        Index("ix_tro_replacement_original_transfer", "transfer_out_id", "id"),
        Index("ix_tro_replacement_original_po_line", "purchase_order_line_id"),
        Index("ix_tro_replacement_original_po", "purchase_order_id"),
        Index("ix_tro_replacement_original_item", "item_id"),
        Index("ix_tro_replacement_original_replacement_item", "replacement_item_id"),
        CheckConstraint(
            "(replacement_item_id IS NULL AND replacement_qty IS NULL) OR (replacement_item_id IS NOT NULL AND replacement_qty IS NOT NULL AND replacement_qty > 0)",
            name="ck_tro_replacement_pair_fields",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    transfer_out_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    operations_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=True, index=True)
    operations_booking_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_bookings.id", ondelete="RESTRICT"), nullable=True, index=True)
    operations_order_line = relationship("OperationsOrderLine", foreign_keys=[operations_order_line_id])
    operations_booking = relationship("OperationsBooking", foreign_keys=[operations_booking_id])
    reference_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    replacement_item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=True)
    replacement_qty: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    transfer_out: Mapped[TransferOut] = relationship("TransferOut", back_populates="replacement_original_lines")
    purchase_order = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    purchase_order_line = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    item: Mapped["Item"] = relationship("Item", foreign_keys=[item_id])
    replacement_item: Mapped["Item | None"] = relationship("Item", foreign_keys=[replacement_item_id])
    physical_lines: Mapped[list["TransferOutLine"]] = relationship(
        "TransferOutLine", back_populates="replacement_pair", foreign_keys="TransferOutLine.replacement_pair_id", order_by="TransferOutLine.id"
    )

    @property
    def original_item_id(self) -> int:
        return int(self.item_id)

    @property
    def original_business_qty(self) -> int:
        return int(self.reference_qty)

    @property
    def replacement_physical_qty(self) -> int | None:
        return int(self.replacement_qty) if self.replacement_qty is not None else None


class TransferOutBatchLine(db.Model):
    """One logical Item/Batch line inside a Transfer Out.

    Exact rack deductions remain in TransferOutLine for backward-compatible
    Transfer Return, Stock Activity and balance traceability.
    """
    __tablename__ = "transfer_out_batch_lines"
    __table_args__ = (
        UniqueConstraint("transfer_out_id", "inventory_receipt_id", name="uq_transfer_out_batch_lines_transfer_inventory"),
        Index("ix_transfer_out_batch_lines_transfer_id", "transfer_out_id"),
        Index("ix_transfer_out_batch_lines_inventory_id", "inventory_receipt_id"),
        Index("ix_transfer_out_batch_lines_item_id", "item_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    transfer_out_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    batch: Mapped[str] = mapped_column(String(128), nullable=False)
    mfg_date: Mapped[object] = mapped_column(Date, nullable=False)
    exp_date: Mapped[object] = mapped_column(Date, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    transfer_out: Mapped[TransferOut] = relationship("TransferOut", back_populates="batch_lines")
    inventory_receipt: Mapped["InventoryReceipt"] = relationship("InventoryReceipt")
    item: Mapped["Item"] = relationship("Item")
    sources: Mapped[list["TransferOutLine"]] = relationship(
        "TransferOutLine",
        back_populates="batch_line",
        passive_deletes=True,
        order_by="TransferOutLine.id",
    )

    @property
    def quantity(self) -> int:
        return sum(int(source.quantity) for source in self.sources)


class TransferOutLine(db.Model):
    __tablename__ = "transfer_out_lines"
    __table_args__ = (
        UniqueConstraint("transfer_out_id", "inventory_receipt_location_id", name="uq_transfer_out_lines_source_once"),
        CheckConstraint("quantity > 0", name="ck_transfer_out_lines_qty_positive"),
        Index("ix_transfer_out_lines_transfer_out_id", "transfer_out_id"),
        Index("ix_transfer_out_lines_batch_line_id", "batch_line_id"),
        Index("ix_transfer_out_lines_inventory_id", "inventory_receipt_id"),
        Index("ix_transfer_out_lines_allocation_id", "inventory_receipt_location_id"),
        Index("ix_transfer_out_lines_item_id", "item_id"),
        Index("ix_transfer_out_lines_location_id", "location_id"),
        Index("ix_transfer_out_lines_replacement_pair_id", "replacement_pair_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    transfer_out_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=False)
    batch_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_out_batch_lines.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    replacement_pair_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("transfer_out_replacement_original_lines.id", ondelete="RESTRICT"), nullable=True)
    operations_booking_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_bookings.id", ondelete="RESTRICT"), nullable=True, index=True)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    batch: Mapped[str] = mapped_column(String(128), nullable=False)
    mfg_date: Mapped[object] = mapped_column(Date, nullable=False)
    exp_date: Mapped[object] = mapped_column(Date, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    transfer_out: Mapped[TransferOut] = relationship("TransferOut", back_populates="lines")
    batch_line: Mapped[TransferOutBatchLine] = relationship("TransferOutBatchLine", back_populates="sources")
    inventory_receipt: Mapped["InventoryReceipt"] = relationship("InventoryReceipt", back_populates="transfer_out_lines")
    stock_source: Mapped["InventoryReceiptLocation"] = relationship("InventoryReceiptLocation", back_populates="transfer_out_lines")
    item: Mapped["Item"] = relationship("Item")
    location: Mapped["Location"] = relationship("Location")
    replacement_pair: Mapped["TransferOutReplacementOriginalLine | None"] = relationship(
        "TransferOutReplacementOriginalLine", back_populates="physical_lines", foreign_keys=[replacement_pair_id]
    )
    return_lines: Mapped[list["TransferOutReturnLine"]] = relationship(
        "TransferOutReturnLine",
        back_populates="original_transfer_line",
        passive_deletes=True,
        order_by="TransferOutReturnLine.id",
    )

    @property
    def returned_quantity(self) -> int:
        return sum(int(row.return_qty) for row in self.return_lines if row.return_transaction.status == "Confirmed")

    @property
    def returnable_quantity(self) -> int:
        return max(0, int(self.quantity) - self.returned_quantity)


class TransferOutReturn(db.Model):
    __tablename__ = "transfer_out_returns"
    __table_args__ = (
        UniqueConstraint("return_ref", name="uq_transfer_out_returns_ref"),
        UniqueConstraint("created_by", "idempotency_key", name="uq_trr_actor_request"),
        CheckConstraint("status IN ('Confirmed')", name="ck_transfer_out_returns_status"),
        CheckConstraint("btrim(reason) <> ''", name="ck_transfer_out_returns_reason_not_blank"),
        Index("ix_transfer_out_returns_transfer_out_id", "transfer_out_id"),
        Index("ix_transfer_out_returns_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    return_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    transfer_out_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="Confirmed", server_default="Confirmed")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    transfer_out: Mapped[TransferOut] = relationship("TransferOut", back_populates="returns")
    creator: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])
    confirmer: Mapped["User | None"] = relationship("User", foreign_keys=[confirmed_by])
    lines: Mapped[list["TransferOutReturnLine"]] = relationship(
        "TransferOutReturnLine",
        back_populates="return_transaction",
        cascade="all, delete-orphan",
        order_by="TransferOutReturnLine.id",
    )

    @property
    def total_quantity(self) -> int:
        return sum(int(line.return_qty) for line in self.lines)

    @property
    def location_count(self) -> int:
        return len({int(row.inventory_receipt_location_id) for line in self.lines for row in line.locations})


class TransferOutReturnLine(db.Model):
    __tablename__ = "transfer_out_return_lines"
    __table_args__ = (
        UniqueConstraint("return_id", "transfer_out_line_id", name="uq_transfer_out_return_lines_source_once"),
        CheckConstraint("return_qty > 0", name="ck_transfer_out_return_lines_qty_positive"),
        Index("ix_transfer_out_return_lines_return_id", "return_id"),
        Index("ix_transfer_out_return_lines_transfer_line_id", "transfer_out_line_id"),
        Index("ix_transfer_out_return_lines_inventory_id", "inventory_receipt_id"),
        Index("ix_transfer_out_return_lines_item_id", "item_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    return_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_out_returns.id", ondelete="RESTRICT"), nullable=False)
    transfer_out_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_out_lines.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    return_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    batch: Mapped[str] = mapped_column(String(128), nullable=False)
    mfg_date: Mapped[object] = mapped_column(Date, nullable=False)
    exp_date: Mapped[object] = mapped_column(Date, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    return_transaction: Mapped[TransferOutReturn] = relationship("TransferOutReturn", back_populates="lines")
    original_transfer_line: Mapped[TransferOutLine] = relationship("TransferOutLine", back_populates="return_lines")
    inventory_receipt: Mapped["InventoryReceipt"] = relationship("InventoryReceipt", back_populates="transfer_return_lines")
    item: Mapped["Item"] = relationship("Item")
    locations: Mapped[list["TransferOutReturnLocation"]] = relationship(
        "TransferOutReturnLocation",
        back_populates="return_line",
        cascade="all, delete-orphan",
        order_by="TransferOutReturnLocation.id",
    )


class TransferOutReturnLocation(db.Model):
    __tablename__ = "transfer_out_return_locations"
    __table_args__ = (
        UniqueConstraint("return_line_id", "inventory_receipt_location_id", name="uq_transfer_out_return_locations_once"),
        CheckConstraint("quantity > 0", name="ck_transfer_out_return_locations_qty_positive"),
        Index("ix_transfer_out_return_locations_return_line_id", "return_line_id"),
        Index("ix_transfer_out_return_locations_allocation_id", "inventory_receipt_location_id"),
        Index("ix_transfer_out_return_locations_location_id", "location_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    return_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transfer_out_return_lines.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    return_line: Mapped[TransferOutReturnLine] = relationship("TransferOutReturnLine", back_populates="locations")
    stock_source: Mapped["InventoryReceiptLocation"] = relationship("InventoryReceiptLocation", back_populates="transfer_return_locations")
    location: Mapped["Location"] = relationship("Location")
