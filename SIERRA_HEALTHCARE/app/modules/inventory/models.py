from __future__ import annotations

from sqlalchemy.ext.hybrid import hybrid_property
from SIERRA_HEALTHCARE.app.core.reference_presentation import reference_text, inventory_expression, holding_reference, holding_expression
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED

if TYPE_CHECKING:
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location


INBOUND_SOURCE_PURCHASE = "PURCHASE"
INBOUND_SOURCE_DIRECT = "DIRECT"
INBOUND_AWAITING_ALLOCATION = "AWAITING_ALLOCATION"
INBOUND_PARTIALLY_ALLOCATED = "PARTIALLY_ALLOCATED"
INBOUND_ALLOCATED = "ALLOCATED"

STOCK_ISSUE_CLEAR = "CLEAR"
STOCK_ISSUE_ACTIVE = "ACTIVE"
STOCK_ISSUE_RESOLVED = "RESOLVED"


class InboundReceipt(db.Model):
    __tablename__ = "inbound_receipts"
    __table_args__ = (
        UniqueConstraint("receipt_ref", name="uq_inbound_receipts_ref"),
        CheckConstraint("source_type IN ('PURCHASE','DIRECT')", name="ck_inbound_receipts_source_type"),
        CheckConstraint("status IN ('AWAITING_ALLOCATION','PARTIALLY_ALLOCATED','ALLOCATED')", name="ck_inbound_receipts_status"),
        CheckConstraint("incoming_handover_id IS NULL OR (source_type = 'PURCHASE' AND purchase_order_id IS NULL AND shipment_id IS NULL AND dispatch_id IS NULL)", name="ck_inbound_receipts_incoming_source"),
        Index("ix_inbound_receipts_source_created", "source_type", "created_at"),
        Index("ix_inbound_receipts_status_created", "status", "created_at"),
        Index("ix_inbound_receipts_shipment", "shipment_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    receipt_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="SET NULL"), nullable=True)
    dispatch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="SET NULL"), nullable=True)
    incoming_handover_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("incoming_shipment_handovers.id", ondelete="RESTRICT"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default=INBOUND_AWAITING_ALLOCATION, server_default=INBOUND_AWAITING_ALLOCATION)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    lines: Mapped[list["InboundReceiptLine"]] = relationship("InboundReceiptLine", back_populates="receipt", cascade="all, delete-orphan", order_by="InboundReceiptLine.id")
    creator: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])
    incoming_handover = relationship("IncomingShipment", foreign_keys=[incoming_handover_id])


class InboundReceiptLine(db.Model):
    __tablename__ = "inbound_receipt_lines"
    stock_uom: Mapped[str | None] = mapped_column(String, nullable=True)
    __table_args__ = (
        CheckConstraint("received_qty > 0", name="ck_inbound_receipt_lines_received_positive"),
        CheckConstraint("good_qty >= 0", name="ck_inbound_receipt_lines_good_nonnegative"),
        CheckConstraint("damage_qty >= 0", name="ck_inbound_receipt_lines_damage_nonnegative"),
        CheckConstraint("missing_qty >= 0", name="ck_inbound_receipt_lines_missing_nonnegative"),
        CheckConstraint("received_qty = good_qty + damage_qty + missing_qty", name="ck_inbound_receipt_lines_accounting"),
        Index("ix_inbound_receipt_lines_receipt", "inbound_receipt_id"),
        Index("ix_inbound_receipt_lines_item", "item_id"),
        Index("ix_inbound_receipt_lines_shipment_line", "shipment_line_id"),
        Index("ix_inbound_receipt_lines_warehouse_receipt", "warehouse_receipt_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    inbound_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inbound_receipts.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    shipment_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipment_lines.id", ondelete="SET NULL"), nullable=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True, index=True)
    warehouse_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouse_receipts.id", ondelete="SET NULL"), nullable=True)
    received_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    good_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    damage_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    missing_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    damage_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    inventory_reset_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_reset_runs.id", ondelete="RESTRICT"), nullable=True, index=True)
    admin_removal_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("admin_inventory_removal_runs.id", ondelete="RESTRICT"), nullable=True, index=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    receipt: Mapped[InboundReceipt] = relationship("InboundReceipt", back_populates="lines")
    item: Mapped["Item"] = relationship("Item")
    shipment_line: Mapped[object | None] = relationship("ShipmentLine", foreign_keys=[shipment_line_id])
    warehouse_receipt: Mapped[object | None] = relationship("WarehouseReceipt", foreign_keys=[warehouse_receipt_id])
    shortage_report: Mapped[object | None] = relationship("WarehouseShortageReport", back_populates="inbound_receipt_line", uselist=False, foreign_keys="WarehouseShortageReport.inbound_receipt_line_id")
    batches: Mapped[list["InboundReceiptBatch"]] = relationship("InboundReceiptBatch", back_populates="line", cascade="all, delete-orphan", order_by="InboundReceiptBatch.id")


class InboundReceiptBatch(db.Model):
    __tablename__ = "inbound_receipt_batches"
    __table_args__ = (
        UniqueConstraint("warehouse_receipt_id", name="uq_inbound_receipt_batches_warehouse_receipt"),
        UniqueConstraint("inventory_receipt_id", name="uq_inbound_receipt_batches_inventory_receipt"),
        CheckConstraint("quantity > 0", name="ck_inbound_receipt_batches_qty_positive"),
        CheckConstraint("exp_date > mfg_date", name="ck_inbound_receipt_batches_dates"),
        Index("ix_inbound_receipt_batches_line", "inbound_receipt_line_id"),
        Index("ix_inbound_receipt_batches_inventory", "inventory_receipt_id"),
        Index("ix_inbound_receipt_batches_warehouse", "warehouse_receipt_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    inbound_receipt_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inbound_receipt_lines.id", ondelete="CASCADE"), nullable=False)
    batch: Mapped[str] = mapped_column(String(128), nullable=False)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mfg_date: Mapped[object] = mapped_column(Date, nullable=False)
    exp_date: Mapped[object] = mapped_column(Date, nullable=False)
    warehouse_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouse_receipts.id", ondelete="SET NULL"), nullable=True)
    inventory_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    line: Mapped[InboundReceiptLine] = relationship("InboundReceiptLine", back_populates="batches")
    inventory_receipt: Mapped["InventoryReceipt | None"] = relationship("InventoryReceipt", foreign_keys=[inventory_receipt_id])

    @property
    def needs_allocation(self) -> bool:
        return self.inventory_receipt_id is None and self.line.inventory_reset_run_id is None and self.line.admin_removal_run_id is None


class InventoryReceipt(db.Model):
    @hybrid_property
    def display_reference(self):
        return reference_text(self.inventory_ref, record_type='inventory')

    @display_reference.expression
    def display_reference(cls):
        return inventory_expression(cls.inventory_ref)

    __tablename__ = "inventory_receipts"
    stock_uom: Mapped[str | None] = mapped_column(String, nullable=True)
    __table_args__ = (
        UniqueConstraint("inventory_ref", name="uq_inventory_receipts_ref"),
        CheckConstraint("received_qty > 0", name="ck_inventory_receipts_qty_positive"),
        CheckConstraint("exp_date > mfg_date", name="ck_inventory_receipts_dates"),
        CheckConstraint("sfda_status IN ('CLEARED','PENDING')", name="ck_inventory_receipts_sfda_status"),
        CheckConstraint("stock_issue_status IN ('CLEAR','ACTIVE','RESOLVED')", name="ck_inventory_receipts_stock_issue_status"),
        Index("ix_inventory_receipts_created_id", "created_at", "id"),
        Index("ix_inventory_receipts_item_id", "item_id"),
        Index("ix_inventory_receipts_batch_identity", "item_id", "batch", "mfg_date", "exp_date", "id"),
        Index("ix_inventory_receipts_batch", "batch"),
        Index("ix_inventory_receipts_item_created", "item_id", "created_at"),
        Index("ix_inventory_receipts_sfda_status", "sfda_status"),
        Index("ix_inventory_receipts_stock_issue_status", "stock_issue_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    inventory_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    flavour_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("item_flavours.id"), nullable=True)
    flavour = relationship("ItemFlavour", foreign_keys=[flavour_id], lazy="selectin")

    @property
    def stock_name(self):
        return f"{self.item.item_name} — {self.flavour.name}" if self.flavour_id else self.item.item_name

    @property
    def stock_code(self):
        return self.flavour.code if self.flavour_id else self.item.item_code

    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    batch: Mapped[str] = mapped_column(String(128), nullable=False)
    received_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    inventory_reset_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_reset_runs.id", ondelete="RESTRICT"), nullable=True, index=True)
    mfg_date: Mapped[object] = mapped_column(Date, nullable=False)
    exp_date: Mapped[object] = mapped_column(Date, nullable=False)
    sfda_status: Mapped[str] = mapped_column(String(16), nullable=False, default=SFDA_CLEARED)
    stock_issue_status: Mapped[str] = mapped_column(String(16), nullable=False, default=STOCK_ISSUE_CLEAR, server_default=STOCK_ISSUE_CLEAR)
    stock_issue_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True, index=True)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="SET NULL"), nullable=True, index=True)
    dispatch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="SET NULL"), nullable=True, index=True)
    warehouse_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouse_receipts.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    item: Mapped["Item"] = relationship("Item")
    creator: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])
    purchase_order: Mapped[object | None] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    shipment: Mapped[object | None] = relationship("Shipment", foreign_keys=[shipment_id])
    warehouse_receipt: Mapped[object | None] = relationship("WarehouseReceipt", foreign_keys=[warehouse_receipt_id])
    dispatch: Mapped[object | None] = relationship("PurchaseOrderDispatch", foreign_keys=[dispatch_id])
    allocations: Mapped[list["InventoryReceiptLocation"]] = relationship(
        "InventoryReceiptLocation",
        back_populates="receipt",
        cascade="all, delete-orphan",
        order_by="InventoryReceiptLocation.id",
    )
    stock_removal: Mapped["InventoryStockRemoval | None"] = relationship(
        "InventoryStockRemoval",
        back_populates="receipt",
        uselist=False,
        passive_deletes=True,
    )
    stock_activities: Mapped[list["StockActivity"]] = relationship(
        "StockActivity",
        back_populates="receipt",
        passive_deletes=True,
        order_by="StockActivity.created_at.desc()",
    )
    transfer_out_lines: Mapped[list["TransferOutLine"]] = relationship(
        "TransferOutLine",
        back_populates="inventory_receipt",
        passive_deletes=True,
        order_by="TransferOutLine.id",
    )
    transfer_return_lines: Mapped[list["TransferOutReturnLine"]] = relationship(
        "TransferOutReturnLine",
        back_populates="inventory_receipt",
        passive_deletes=True,
        order_by="TransferOutReturnLine.id",
    )

    @property
    def stock_removed(self) -> bool:
        return self.stock_removal is not None or self.inventory_reset_run_id is not None

    @property
    def available_qty(self) -> int:
        if self.stock_removed or self.sfda_status != SFDA_CLEARED or self.stock_issue_status == STOCK_ISSUE_ACTIVE:
            return 0
        from sqlalchemy import select
        from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_receipt_balance_subquery
        balances = inventory_receipt_balance_subquery("receipt_property_available")
        return int(db.session.scalar(select(balances.c.available_qty).where(balances.c.receipt_id == self.id)) or 0)

    @property
    def transferred_out_qty(self) -> int:
        return sum(int(line.quantity) for line in self.transfer_out_lines)

    @property
    def returned_qty(self) -> int:
        return sum(int(line.return_qty) for line in self.transfer_return_lines if line.return_transaction.status == "Confirmed")


class InventoryReceiptLocation(db.Model):
    __tablename__ = "inventory_receipt_locations"
    __table_args__ = (
        UniqueConstraint("receipt_id", "location_id", name="uq_inventory_receipt_location_once"),
        CheckConstraint("quantity >= 0", name="ck_inventory_receipt_locations_qty_nonnegative"),
        Index("ix_inventory_receipt_locations_receipt_id", "receipt_id"),
        Index("ix_inventory_receipt_locations_location_id", "location_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    receipt_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("inventory_receipts.id", ondelete="CASCADE"),
        nullable=False,
    )
    location_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("locations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    receipt: Mapped[InventoryReceipt] = relationship("InventoryReceipt", back_populates="allocations")
    location: Mapped["Location"] = relationship("Location")
    transfer_out_lines: Mapped[list["TransferOutLine"]] = relationship(
        "TransferOutLine",
        back_populates="stock_source",
        passive_deletes=True,
        order_by="TransferOutLine.id",
    )
    transfer_return_locations: Mapped[list["TransferOutReturnLocation"]] = relationship(
        "TransferOutReturnLocation",
        back_populates="stock_source",
        passive_deletes=True,
        order_by="TransferOutReturnLocation.id",
    )

    @property
    def transferred_out_qty(self) -> int:
        return sum(int(line.quantity) for line in self.transfer_out_lines)

    @property
    def returned_qty(self) -> int:
        return sum(int(row.quantity) for row in self.transfer_return_locations if row.return_line.return_transaction.status == "Confirmed")

    @property
    def available_qty(self) -> int:
        if self.receipt.stock_removed:
            return 0
        from sqlalchemy import select
        from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
        balances = inventory_location_balance_subquery("legacy_single_position_available")
        return int(db.session.scalar(select(balances.c.available_qty).where(balances.c.allocation_id == self.id)) or 0)


class InventoryStockRemoval(db.Model):
    __tablename__ = "inventory_stock_removals"
    __table_args__ = (
        UniqueConstraint("removal_ref", name="uq_inventory_stock_removals_ref"),
        UniqueConstraint("inventory_receipt_id", name="uq_inventory_stock_removals_receipt"),
        CheckConstraint("quantity_removed > 0", name="ck_inventory_stock_removals_qty_positive"),
        CheckConstraint("btrim(reason) <> ''", name="ck_inventory_stock_removals_reason_not_blank"),
        Index("ix_inventory_stock_removals_removed_at_id", "removed_at", "id"),
        Index("ix_inventory_stock_removals_removed_by", "removed_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    removal_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    inventory_receipt_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("inventory_receipts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity_removed: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    removed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    removed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    receipt: Mapped[InventoryReceipt] = relationship("InventoryReceipt", back_populates="stock_removal")
    actor: Mapped["User | None"] = relationship("User", foreign_keys=[removed_by])


class StockActivity(db.Model):
    __tablename__ = "stock_activities"
    stock_uom: Mapped[str | None] = mapped_column(String, nullable=True)
    __table_args__ = (
        CheckConstraint("(activity_type <> 'EXPIRED_CLEARANCE' AND clearance_action_id IS NULL AND clearance_inventory_allocation_id IS NULL) OR (activity_type = 'EXPIRED_CLEARANCE' AND clearance_action_id IS NOT NULL AND clearance_inventory_allocation_id IS NOT NULL AND quantity_out IS NOT NULL AND old_quantity IS NOT NULL AND new_quantity IS NOT NULL AND quantity_out > 0 AND quantity_in IS NULL AND internal_quantity IS NULL AND old_quantity - new_quantity = quantity_out AND new_quantity >= 0)", name="ck_expired_clearance_movement"),
        UniqueConstraint('clearance_action_id','clearance_inventory_allocation_id',name='uq_expired_clearance_source'),
        Index('ix_expired_clearance_source','clearance_inventory_allocation_id'),
        UniqueConstraint("activity_ref", name="uq_stock_activities_ref"),
        CheckConstraint("btrim(reason) <> ''", name="ck_stock_activities_reason_not_blank"),
        # Already enforced by applied revision 20260921_0071. Keep ORM metadata
        # in sync so model-based tests/autogeneration cannot miss these guards.
        CheckConstraint("quantity_in IS NULL OR quantity_in > 0", name="ck_stock_activities_qty_in_positive"),
        CheckConstraint("quantity_out IS NULL OR quantity_out > 0", name="ck_stock_activities_qty_out_positive"),
        CheckConstraint("NOT (quantity_in IS NOT NULL AND quantity_out IS NOT NULL)", name="ck_stock_activities_one_direction"),
        CheckConstraint("(((activity_type NOT IN ('ADMIN_INVENTORY_RESET','ADMIN_ITEM_REMOVAL') AND inventory_receipt_id IS NOT NULL AND reset_run_id IS NULL AND reset_inventory_allocation_id IS NULL AND reset_inbound_line_id IS NULL) OR (activity_type = 'ADMIN_INVENTORY_RESET' AND reset_run_id IS NOT NULL AND quantity_out IS NOT NULL AND quantity_out > 0 AND quantity_in IS NULL AND internal_quantity IS NULL AND old_quantity IS NOT NULL AND new_quantity IS NOT NULL AND old_quantity = quantity_out AND new_quantity = 0 AND ((inventory_receipt_id IS NOT NULL AND reset_inventory_allocation_id IS NOT NULL AND reset_inbound_line_id IS NULL) OR (inventory_receipt_id IS NULL AND reset_inventory_allocation_id IS NULL AND reset_inbound_line_id IS NOT NULL)))) AND admin_removal_run_id IS NULL AND removed_inventory_allocation_id IS NULL AND removed_inbound_line_id IS NULL) OR (activity_type = 'ADMIN_ITEM_REMOVAL' AND admin_removal_run_id IS NOT NULL AND reset_run_id IS NULL AND reset_inventory_allocation_id IS NULL AND reset_inbound_line_id IS NULL AND quantity_out IS NOT NULL AND quantity_out > 0 AND quantity_in IS NULL AND internal_quantity IS NULL AND old_quantity IS NOT NULL AND new_quantity IS NOT NULL AND old_quantity = quantity_out AND new_quantity = 0 AND ((inventory_receipt_id IS NOT NULL AND removed_inventory_allocation_id IS NOT NULL AND removed_inbound_line_id IS NULL) OR (inventory_receipt_id IS NULL AND removed_inventory_allocation_id IS NULL AND removed_inbound_line_id IS NOT NULL)))", name="ck_stock_activities_reset_shape"),
        UniqueConstraint("admin_removal_run_id", "removed_inventory_allocation_id", name="uq_stock_item_remove_allocation"),
        UniqueConstraint("admin_removal_run_id", "removed_inbound_line_id", name="uq_stock_item_remove_pending"),
        UniqueConstraint("reset_run_id", "reset_inventory_allocation_id", name="uq_stock_reset_allocation"),
        UniqueConstraint("reset_run_id", "reset_inbound_line_id", name="uq_stock_reset_pending_line"),
        Index("ix_stock_reset_allocation", "reset_inventory_allocation_id"),
        CheckConstraint("(internal_quantity IS NULL AND from_inventory_allocation_id IS NULL AND to_inventory_allocation_id IS NULL) OR (internal_quantity IS NOT NULL AND internal_quantity > 0 AND from_inventory_allocation_id IS NOT NULL AND to_inventory_allocation_id IS NOT NULL AND from_inventory_allocation_id <> to_inventory_allocation_id AND from_location_id IS NOT NULL AND to_location_id IS NOT NULL AND quantity_in IS NULL AND quantity_out IS NULL)", name="ck_stock_internal_movement_shape"),
        Index("ix_stock_internal_from", "from_inventory_allocation_id"),
        Index("ix_stock_internal_to", "to_inventory_allocation_id"),
        Index("ix_stock_internal_from_quantity", "from_inventory_allocation_id", postgresql_include=["internal_quantity"], postgresql_where=text("internal_quantity IS NOT NULL")),
        Index("ix_stock_internal_to_quantity", "to_inventory_allocation_id", postgresql_include=["internal_quantity"], postgresql_where=text("internal_quantity IS NOT NULL")),
        Index("ix_stock_activities_created_id", "created_at", "id"),
        Index("ix_stock_activities_receipt_id", "inventory_receipt_id"),
        Index("ix_stock_activities_type_created", "activity_type", "created_at"),
        Index("ix_stock_activities_performed_by", "performed_by"),
        Index("ix_stock_activities_item", "item_id"),
        Index("ix_stock_activities_source_reference", "source_reference"),
        Index("ix_stock_activities_from_location", "from_location_id"),
        Index("ix_stock_activities_to_location", "to_location_id"),
        Index("ix_stock_activities_transfer_out", "transfer_out_id"),
        Index("ix_stock_activities_transfer_return", "transfer_return_id"),
    )

    clearance_action_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('healthcare_workflow_actions.id', ondelete='RESTRICT'), nullable=True)
    clearance_inventory_allocation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('inventory_receipt_locations.id', ondelete='RESTRICT'), nullable=True)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    activity_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    inventory_receipt_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("inventory_receipts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reset_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_reset_runs.id", ondelete="RESTRICT"), nullable=True)
    admin_removal_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("admin_inventory_removal_runs.id", ondelete="RESTRICT"), nullable=True)
    removed_inventory_allocation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=True)
    removed_inbound_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inbound_receipt_lines.id", ondelete="RESTRICT"), nullable=True)
    reset_inventory_allocation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=True)
    reset_inbound_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inbound_receipt_lines.id", ondelete="RESTRICT"), nullable=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    activity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    old_quantity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    new_quantity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    performed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="SET NULL"), nullable=True, index=True)
    dispatch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="SET NULL"), nullable=True, index=True)
    warehouse_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouse_receipts.id", ondelete="SET NULL"), nullable=True, index=True)
    from_location_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="SET NULL"), nullable=True)
    to_location_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="SET NULL"), nullable=True)
    from_inventory_allocation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=True)
    to_inventory_allocation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=True)
    internal_quantity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    quantity_in: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    quantity_out: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    transfer_out_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="SET NULL"), nullable=True)
    transfer_return_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("transfer_out_returns.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    activity_metadata: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)

    # Read-only canonical current-state expressions hydrated by Movement History.
    # They are query expressions only and require no schema/migration.
    current_on_hand_qty: Mapped[int | None] = query_expression()
    current_transferred_out_qty: Mapped[int | None] = query_expression()
    current_returned_qty: Mapped[int | None] = query_expression()
    current_stock_removed: Mapped[bool | None] = query_expression()
    current_transfer_qty: Mapped[int | None] = query_expression()
    current_transfer_returned_qty: Mapped[int | None] = query_expression()

    receipt: Mapped[InventoryReceipt | None] = relationship("InventoryReceipt", back_populates="stock_activities")
    item: Mapped["Item"] = relationship("Item", foreign_keys=[item_id])
    actor: Mapped["User | None"] = relationship("User", foreign_keys=[performed_by])
    purchase_order: Mapped[object | None] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    shipment: Mapped[object | None] = relationship("Shipment", foreign_keys=[shipment_id])
    dispatch: Mapped[object | None] = relationship("PurchaseOrderDispatch", foreign_keys=[dispatch_id])
    warehouse_receipt: Mapped[object | None] = relationship("WarehouseReceipt", foreign_keys=[warehouse_receipt_id])
    from_location: Mapped[object | None] = relationship("Location", foreign_keys=[from_location_id])
    to_location: Mapped[object | None] = relationship("Location", foreign_keys=[to_location_id])
    transfer_out: Mapped[object | None] = relationship("TransferOut", foreign_keys=[transfer_out_id])
    transfer_return: Mapped[object | None] = relationship("TransferOutReturn", foreign_keys=[transfer_return_id])
