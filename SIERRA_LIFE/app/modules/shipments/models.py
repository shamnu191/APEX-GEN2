from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db

if TYPE_CHECKING:
    from SIERRA_LIFE.app.core.models import User
    from SIERRA_LIFE.app.modules.items.models import Item
    from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderDispatchLine, PurchaseOrderLine
    from SIERRA_LIFE.app.modules.inventory.models import InventoryReceipt

SHIPMENT_DISPATCHED = "DISPATCHED"
SHIPMENT_IN_TRANSIT = "IN_TRANSIT"
SHIPMENT_ARRIVED = "ARRIVED_AT_PORT"
SHIPMENT_CLEARED_PORT = "CLEARED_FROM_PORT"
SHIPMENT_ARRIVED_WAREHOUSE = "ARRIVED_AT_WAREHOUSE"
SHIPMENT_RECEIVED_WAREHOUSE = "RECEIVED_IN_WAREHOUSE"
SHIPMENT_STATUS_LABELS = {
    SHIPMENT_DISPATCHED: "Dispatched",
    SHIPMENT_IN_TRANSIT: "In Transit",
    SHIPMENT_ARRIVED: "Arrived at Port",
    SHIPMENT_CLEARED_PORT: "Cleared from Port",
    SHIPMENT_ARRIVED_WAREHOUSE: "Arrived in Warehouse",
    SHIPMENT_RECEIVED_WAREHOUSE: "Received in Warehouse",
}


class Shipment(db.Model):
    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("shipment_ref", name="uq_shipments_ref"),
        UniqueConstraint("dispatch_id", name="uq_shipments_dispatch_id"),
        CheckConstraint("shipped_qty > 0", name="ck_shipments_qty_positive"),
        CheckConstraint("transport_mode IN ('AIR','SEA')", name="ck_shipments_mode"),
        CheckConstraint("status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')", name="ck_shipments_status"),
        CheckConstraint("sfda_status IS NULL OR sfda_status IN ('CLEARED','PENDING')", name="ck_shipments_sfda_status"),
        Index("ix_shipments_po_id", "purchase_order_id"),
        Index("ix_shipments_status_eta", "status", "expected_arrival_date"),
        Index("ix_shipments_created_id", "created_at", "id"),
        Index("ix_shipments_arrival_destination", "arrival_workspace", "status", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    dispatch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=True)
    shipped_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    transport_mode: Mapped[str] = mapped_column(String(10), nullable=False)
    dispatch_date: Mapped[object] = mapped_column(Date, nullable=False)
    expected_arrival_date: Mapped[object] = mapped_column(Date, nullable=False)
    # Legacy Shipments remain nullable at the database level. Application services
    # require BL No for every new Dispatch/Shipment created after migration 0040.
    bl_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    container_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default=SHIPMENT_DISPATCHED, server_default=SHIPMENT_DISPATCHED)
    actual_port_arrival_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    cleared_from_port_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    actual_warehouse_arrival_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    sfda_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Arrival ownership is local source authority. A Healthcare warehouse ID is
    # an external, workspace-qualified identity, never a cross-database FK.
    arrival_workspace: Mapped[str | None] = mapped_column(String(16), nullable=True)
    arrival_route_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    arrival_route_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipment_arrival_routes.id", ondelete="RESTRICT", use_alter=True), nullable=True)
    arrival_warehouse_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    arrival_locked_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    arrival_verification_status: Mapped[str] = mapped_column(String(40), nullable=False, default="DESTINATION_REQUIRED", server_default="DESTINATION_REQUIRED")
    arrival_verification_summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    arrival_routing_status: Mapped[str] = mapped_column(String(32), nullable=False, default="NOT_ROUTED", server_default="NOT_ROUTED")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    voided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    voided_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    purchase_order: Mapped["PurchaseOrder"] = relationship("PurchaseOrder")
    dispatch: Mapped["PurchaseOrderDispatch"] = relationship("PurchaseOrderDispatch", back_populates="shipment")
    item: Mapped["Item"] = relationship("Item")
    voided_actor: Mapped["User | None"] = relationship("User", foreign_keys=[voided_by])
    lines: Mapped[list["ShipmentLine"]] = relationship(
        "ShipmentLine", back_populates="shipment", cascade="all, delete-orphan", order_by="ShipmentLine.id"
    )
    activities: Mapped[list["ShipmentActivity"]] = relationship(
        "ShipmentActivity", back_populates="shipment", order_by="ShipmentActivity.created_at"
    )
    warehouse_receipts: Mapped[list["WarehouseReceipt"]] = relationship(
        "WarehouseReceipt", back_populates="shipment", order_by="WarehouseReceipt.created_at"
    )

    @property
    def status_label(self) -> str:
        if not self.is_active:
            return "Voided"
        return SHIPMENT_STATUS_LABELS.get(self.status, self.status.replace("_", " ").title())

    @property
    def arrival_workspace_label(self) -> str:
        return {"life": "Sierra Life Warehouse", "healthcare": "Sierra Healthcare Warehouse"}.get(self.arrival_workspace, "Destination Required")

    @property
    def item_verification_label(self) -> str:
        return {
            "DESTINATION_REQUIRED": "Destination Required", "NOT_REQUIRED": "Life Item Master",
            "ALL_ITEMS_VERIFIED": "All Items Verified", "PENDING_ITEM_MAPPING": "Pending Item Mapping",
            "VERIFICATION_PENDING": "Verification Pending", "VERIFICATION_UNAVAILABLE": "Verification Unavailable",
        }.get(self.arrival_verification_status, "Verification Pending")

    @property
    def routing_status_label(self) -> str:
        return {
            "NOT_ROUTED": "Destination Required", "PENDING": "Routing Pending", "FAILED": "Routing Failed",
            "ACTIVE": "Routing Synchronized", "ARRIVAL_LOCKED": "Arrival Confirmed",
            "SYNC_PENDING": "Receiving Synchronization Pending", "COMPLETE": "Receiving Complete",
        }.get(self.arrival_routing_status, "Routing Pending")


class ShipmentLine(db.Model):
    __tablename__ = "shipment_lines"
    __table_args__ = (
        UniqueConstraint("dispatch_line_id", name="uq_shipment_lines_dispatch_line"),
        UniqueConstraint("shipment_id", "purchase_order_line_id", name="uq_shipment_lines_shipment_po_line"),
        CheckConstraint("shipped_qty > 0", name="ck_shipment_lines_qty_positive"),
        Index("ix_shipment_lines_shipment_id", "shipment_id"),
        Index("ix_shipment_lines_po_line_id", "purchase_order_line_id"),
        Index("ix_shipment_lines_item_id", "item_id"),
        Index("ix_shipment_lines_po_id", "purchase_order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    dispatch_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatch_lines.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    shipped_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    shipment: Mapped[Shipment] = relationship("Shipment", back_populates="lines")
    purchase_order: Mapped["PurchaseOrder"] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    dispatch_line: Mapped["PurchaseOrderDispatchLine"] = relationship("PurchaseOrderDispatchLine", back_populates="shipment_line")
    purchase_order_line: Mapped["PurchaseOrderLine"] = relationship("PurchaseOrderLine")
    item: Mapped["Item"] = relationship("Item")
    warehouse_receipts: Mapped[list["WarehouseReceipt"]] = relationship(
        "WarehouseReceipt", back_populates="shipment_line", order_by="WarehouseReceipt.created_at"
    )
    batches: Mapped[list["ShipmentLineBatch"]] = relationship(
        "ShipmentLineBatch", back_populates="shipment_line", cascade="all, delete-orphan", order_by="ShipmentLineBatch.id"
    )


class ShipmentLineBatch(db.Model):
    __tablename__ = "shipment_line_batches"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_shipment_line_batches_qty_positive"),
        CheckConstraint("exp_date > mfg_date", name="ck_shipment_line_batches_dates"),
        Index("ix_shipment_line_batches_line_id", "shipment_line_id", "id"),
        Index("ix_shipment_line_batches_ready", "ready_dispatch_allocation_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipment_lines.id", ondelete="CASCADE"), nullable=False)
    # Exact source for new Ready-dispatched batches. Historical batch rows and
    # direct international Dispatch remain valid without an invented source.
    ready_dispatch_allocation_id: Mapped[int | None] = mapped_column(BigInteger,
        ForeignKey("ready_dispatch_allocations.id", ondelete="RESTRICT"), nullable=True)
    batch_number: Mapped[str] = mapped_column(String(128), nullable=False)
    mfg_date: Mapped[object] = mapped_column(Date, nullable=False)
    exp_date: Mapped[object] = mapped_column(Date, nullable=False)
    qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    shipment_line: Mapped[ShipmentLine] = relationship("ShipmentLine", back_populates="batches")
    ready_dispatch_allocation = relationship("ReadyDispatchAllocation", foreign_keys=[ready_dispatch_allocation_id])


class ShipmentActivity(db.Model):
    __tablename__ = "shipment_activities"
    __table_args__ = (
        UniqueConstraint("activity_ref", name="uq_shipment_activities_ref"),
        Index("ix_shipment_activities_shipment_created", "shipment_id", "created_at"),
        Index("ix_shipment_activities_po_created", "purchase_order_id", "created_at"),
        Index("ix_shipment_activities_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    activity_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    shipment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    activity_type: Mapped[str] = mapped_column(String(40), nullable=False)
    old_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    performed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    activity_metadata: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)

    shipment: Mapped[Shipment] = relationship("Shipment", back_populates="activities")
    purchase_order: Mapped["PurchaseOrder"] = relationship("PurchaseOrder")
    actor: Mapped["User | None"] = relationship("User", foreign_keys=[performed_by])


class WarehouseReceipt(db.Model):
    __tablename__ = "warehouse_receipts"
    __table_args__ = (
        UniqueConstraint("receipt_ref", name="uq_warehouse_receipts_ref"),
        UniqueConstraint("inventory_receipt_id", name="uq_warehouse_receipts_inventory_receipt"),
        CheckConstraint("received_qty > 0", name="ck_warehouse_receipts_qty_positive"),
        CheckConstraint("accepted_qty >= 0", name="ck_warehouse_receipts_accepted_nonnegative"),
        CheckConstraint("accepted_qty <= received_qty", name="ck_warehouse_receipts_accepted_within_accounted"),
        CheckConstraint("missing_qty >= 0", name="ck_warehouse_receipts_missing_nonnegative"),
        CheckConstraint("accepted_qty + missing_qty <= received_qty", name="ck_warehouse_receipts_good_missing_within_accounted"),
        CheckConstraint("((batch IS NULL AND mfg_date IS NULL AND exp_date IS NULL) OR (batch IS NOT NULL AND mfg_date IS NOT NULL AND exp_date IS NOT NULL AND exp_date > mfg_date))", name="ck_warehouse_receipts_lot_dates"),
        CheckConstraint("sfda_status IN ('CLEARED','PENDING')", name="ck_warehouse_receipts_sfda_status"),
        CheckConstraint("(shipment_id IS NOT NULL AND dispatch_id IS NOT NULL AND dispatch_line_id IS NULL) OR (shipment_id IS NULL AND dispatch_id IS NULL AND dispatch_line_id IS NULL AND shipment_line_id IS NULL AND shipment_line_batch_id IS NULL AND purchase_order_line_id IS NOT NULL) OR (shipment_id IS NULL AND shipment_line_id IS NULL AND shipment_line_batch_id IS NULL AND dispatch_id IS NOT NULL AND dispatch_line_id IS NOT NULL AND purchase_order_line_id IS NOT NULL)", name="ck_warehouse_receipts_canonical_source"),
        Index("ix_warehouse_receipts_shipment_created", "shipment_id", "created_at"),
        Index("ix_warehouse_receipts_shipment_line_created", "shipment_line_id", "created_at"),
        Index("ix_warehouse_receipts_shipment_line_batch", "shipment_line_batch_id", unique=True),
        Index("ix_warehouse_receipts_po_created", "purchase_order_id", "created_at"),
        Index("ix_warehouse_receipts_dispatch_id", "dispatch_id"),
        Index("ix_warehouse_receipts_dispatch_line_created", "dispatch_line_id", "created_at"),
        Index("ix_warehouse_receipts_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    receipt_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=True)
    shipment_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipment_lines.id", ondelete="RESTRICT"), nullable=True)
    shipment_line_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipment_line_batches.id", ondelete="RESTRICT"), nullable=True)
    dispatch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="RESTRICT"), nullable=True)
    dispatch_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatch_lines.id", ondelete="RESTRICT"), nullable=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True, index=True)
    inventory_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=True)
    received_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)  # accounted = good + damaged + missing
    accepted_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    missing_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    batch: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mfg_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    exp_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    sfda_status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    shipment: Mapped[Shipment] = relationship("Shipment", back_populates="warehouse_receipts")
    shipment_line: Mapped["ShipmentLine | None"] = relationship("ShipmentLine", back_populates="warehouse_receipts")
    shipment_line_batch: Mapped["ShipmentLineBatch | None"] = relationship("ShipmentLineBatch", foreign_keys=[shipment_line_batch_id])
    purchase_order: Mapped["PurchaseOrder"] = relationship("PurchaseOrder")
    dispatch: Mapped["PurchaseOrderDispatch"] = relationship("PurchaseOrderDispatch", foreign_keys=[dispatch_id])
    dispatch_line: Mapped["PurchaseOrderDispatchLine | None"] = relationship("PurchaseOrderDispatchLine", foreign_keys=[dispatch_line_id])
    inventory_receipt: Mapped["InventoryReceipt | None"] = relationship("InventoryReceipt", foreign_keys=[inventory_receipt_id], overlaps="warehouse_receipt")
    damage_report: Mapped[object | None] = relationship("WarehouseDamageReport", back_populates="warehouse_receipt", uselist=False, foreign_keys="WarehouseDamageReport.warehouse_receipt_id")
    shortage_report: Mapped[object | None] = relationship("WarehouseShortageReport", back_populates="warehouse_receipt", uselist=False, foreign_keys="WarehouseShortageReport.warehouse_receipt_id")
    actor: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])

    @property
    def damage_qty(self) -> int:
        return max(0, int(self.received_qty) - int(self.accepted_qty) - int(self.missing_qty or 0))

    @property
    def needs_allocation(self) -> bool:
        """Good physical receipt exists but has not yet entered located Inventory."""
        return int(self.accepted_qty or 0) > 0 and self.inventory_receipt_id is None

    @property
    def allocation_status(self) -> str:
        # Damage-only receipts need no storage allocation and are complete.
        return "AWAITING_ALLOCATION" if self.needs_allocation else "ALLOCATED"


class ShipmentArrivalRoute(db.Model):
    """Permanent, versioned receiving authorization for one source shipment."""
    __tablename__ = "shipment_arrival_routes"
    __table_args__ = (
        UniqueConstraint("shipment_id", "version", name="uq_shipment_arrival_route_version"),
        UniqueConstraint("authorization_key", name="uq_shipment_arrival_route_authorization"),
        CheckConstraint("destination IN ('life','healthcare')", name="ck_shipment_arrival_route_destination"),
        CheckConstraint("version > 0", name="ck_shipment_arrival_route_version"),
        Index("ix_shipment_arrival_routes_source", "shipment_id", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    destination: Mapped[str] = mapped_column(String(16), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    selected_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    remote_handover_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    authorization_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    authorization_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    authorized_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    arrived_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class ShipmentReceiptAcknowledgement(db.Model):
    """Healthcare receipt evidence for native Life purchasing, never Life stock."""
    __tablename__ = "shipment_receipt_acknowledgements"
    __table_args__ = (
        UniqueConstraint("destination_instance", "destination_receipt_id", name="uq_shipment_remote_receipt"),
        CheckConstraint("good_qty >= 0 AND damage_qty >= 0 AND missing_qty >= 0", name="ck_shipment_remote_receipt_nonnegative"),
        CheckConstraint("accounted_qty > 0 AND accounted_qty = good_qty + damage_qty + missing_qty", name="ck_shipment_remote_receipt_accounted"),
        Index("ix_shipment_remote_receipt_shipment", "shipment_id", "id"),
        Index("ix_shipment_remote_receipt_line", "shipment_line_id", "id"),
        Index("ix_shipment_remote_receipt_po_line", "purchase_order_line_id", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    route_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipment_arrival_routes.id", ondelete="RESTRICT"), nullable=False)
    shipment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False)
    shipment_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipment_lines.id", ondelete="RESTRICT"), nullable=False)
    shipment_line_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipment_line_batches.id", ondelete="RESTRICT"), nullable=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    destination_instance: Mapped[str] = mapped_column(String(36), nullable=False)
    destination_receipt_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    destination_receipt_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    destination_item_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    destination_batch_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    destination_inventory_receipt_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    batch_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mfg_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    exp_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    destination_warehouse_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    accounted_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    good_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    damage_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    missing_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    occurred_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ShipmentComment(db.Model):
    """Shipment-specific discussion, soft deleted with central audit history."""
    __tablename__ = "shipment_comments"
    __table_args__ = (
        Index("ix_shipment_comments_shipment_created", "shipment_id", "created_at", "id"),
        CheckConstraint("length(btrim(comment_text)) > 0", name="ck_shipment_comments_nonempty"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False)
    comment_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    deleted_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    deleted_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delete_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    shipment: Mapped[Shipment] = relationship("Shipment", foreign_keys=[shipment_id])
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by_user_id])


class ReceiptBatchRevision(db.Model):
    """One immutable link per correction output. Full snapshots live in the audit."""
    __tablename__ = 'receipt_batch_revisions'
    __table_args__ = (Index('ix_receipt_batch_revisions_batch', 'batch_id', 'id'),)
    id = db.Column(BigInteger, Identity(), primary_key=True)
    batch_id = db.Column(BigInteger, ForeignKey('shipment_line_batches.id'), nullable=False)
    parent_id = db.Column(BigInteger, ForeignKey('shipment_line_batches.id'), nullable=False)
    root_id = db.Column(BigInteger, ForeignKey('shipment_line_batches.id'), nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id'), nullable=False)
    corrected_at = db.Column(DateTime(timezone=True), nullable=False)
