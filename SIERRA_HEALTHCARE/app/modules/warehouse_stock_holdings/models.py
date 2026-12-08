from sqlalchemy.ext.hybrid import hybrid_property
from SIERRA_HEALTHCARE.app.core.reference_presentation import reference_text, inventory_expression, holding_reference, holding_expression
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

ACTIVE_STATUSES = ("ACTIVE", "PARTIALLY TRANSFERRED")


class WarehouseStockHolding(db.Model):
    @hybrid_property
    def display_reference(self):
        return holding_reference(self)

    @display_reference.expression
    def display_reference(cls):
        return holding_expression(cls)

    __tablename__ = "warehouse_stock_holdings"
    __table_args__ = (
        CheckConstraint("btrim(held_for) <> '' AND btrim(remarks) <> ''", name="ck_whh_required_text"),
        CheckConstraint("status IN ('ACTIVE','PARTIALLY TRANSFERRED','TRANSFERRED OUT','CANCELLED')", name="ck_whh_status"),
        CheckConstraint("reservation_mode IN ('PHYSICAL','IN_PLACE','BOOKED')", name="ck_whh_reservation_mode"),
        CheckConstraint("purpose IN ('GENERAL','CELIAC')", name="ck_whh_purpose"),
        CheckConstraint("purpose <> 'CELIAC' OR reservation_mode = 'IN_PLACE'", name="ck_whh_celiac_in_place"),
        CheckConstraint("status <> 'CANCELLED' OR (cancel_reason IS NOT NULL AND btrim(cancel_reason) <> '')", name="ck_whh_cancel_reason"),
        Index("ix_whh_warehouse_status_date", "warehouse_id", "status", "created_at", "id"),
        Index("ix_whh_created", "created_at", "id"),
        Index("ix_whh_celiac_pool", "warehouse_id", "status", "id",
              postgresql_where=text("purpose = 'CELIAC' AND reservation_mode = 'IN_PLACE'")),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    holding_ref = mapped_column(String(32), unique=True, nullable=False)
    warehouse_id = mapped_column(BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False)
    hospital_id = mapped_column(BigInteger, ForeignKey("hospitals.id", ondelete="RESTRICT"))
    held_for = mapped_column(String(255), nullable=False)
    remarks = mapped_column(Text, nullable=False)
    status = mapped_column(String(24), nullable=False, default="ACTIVE", server_default="ACTIVE")
    # Persist the business workflow, never infer movement from the viewing role.
    # Historical records remain PHYSICAL until a reviewed reconciliation.
    reservation_mode = mapped_column(String(16), nullable=False, default="PHYSICAL", server_default="PHYSICAL")
    purpose = mapped_column(String(16), nullable=False, default="GENERAL", server_default="GENERAL")
    created_by = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    cancelled_by = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    cancelled_at = mapped_column(DateTime(timezone=True))
    cancel_reason = mapped_column(Text)
    warehouse = relationship("Warehouse")
    hospital = relationship("Hospital")
    creator = relationship("User", foreign_keys=[created_by])
    lines = relationship("WarehouseStockHoldingLine", back_populates="holding", order_by="WarehouseStockHoldingLine.id")


class WarehouseStockHoldingLine(db.Model):
    """Immutable original commitment identity and cumulative transfer quantity."""
    __tablename__ = "warehouse_stock_holding_lines"
    __table_args__ = (
        CheckConstraint("held_qty > 0 AND transferred_qty >= 0 AND transferred_qty <= held_qty", name="ck_whhl_quantities"),
        CheckConstraint("operations_booking_id IS NULL OR delivery_request_offer_line_id IS NULL", name="ck_whhl_booking_owner"),
        Index("uq_whhl_legacy_position", "holding_id", "original_allocation_id", unique=True,
              postgresql_where=text("operations_booking_id IS NULL AND delivery_request_offer_line_id IS NULL")),
        Index("uq_whhl_booking_position", "holding_id", "original_allocation_id", "operations_booking_id", unique=True,
              postgresql_where=text("operations_booking_id IS NOT NULL")),
        Index("uq_whhl_offer_position", "holding_id", "original_allocation_id", "delivery_request_offer_line_id", unique=True,
              postgresql_where=text("delivery_request_offer_line_id IS NOT NULL")),
        Index("ix_whhl_booking", "operations_booking_id", "id"),
        Index("ix_whhl_offer_line", "delivery_request_offer_line_id", "id"),
        Index("ix_whhl_holding", "holding_id"),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    holding_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holdings.id", ondelete="RESTRICT"), nullable=False)
    item_id = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    original_allocation_id = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    original_location_id = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    operations_booking_id = mapped_column(BigInteger, ForeignKey("operations_bookings.id", ondelete="RESTRICT"))
    delivery_request_offer_line_id = mapped_column(BigInteger, ForeignKey("delivery_request_offer_lines.id", ondelete="RESTRICT"))
    held_qty = mapped_column(BigInteger, nullable=False)
    transferred_qty = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    holding = relationship("WarehouseStockHolding", back_populates="lines")
    item = relationship("Item")
    receipt = relationship("InventoryReceipt")
    original_location = relationship("Location")
    positions = relationship("WarehouseStockHoldingPosition", back_populates="line", order_by="WarehouseStockHoldingPosition.id")


class WarehouseBookingStagingOrigin(db.Model):
    """The original booking owns staging stock; this is not a reservation ledger."""
    __tablename__ = "warehouse_booking_staging_origins"
    __table_args__ = (
        CheckConstraint("(source_kind = 'BOOKING' AND booking_header_id IS NOT NULL AND delivery_request_id IS NULL) OR "
                        "(source_kind = 'REQUEST' AND delivery_request_id IS NOT NULL AND booking_header_id IS NULL)",
                        name="ck_wbso_source"),
        Index("ix_wbso_booking", "booking_header_id", "holding_id"),
        Index("ix_wbso_request", "delivery_request_id", "holding_id"),
    )
    holding_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holdings.id", ondelete="RESTRICT"), primary_key=True)
    source_kind = mapped_column(String(12), nullable=False)
    booking_header_id = mapped_column(BigInteger, ForeignKey("operations_booking_headers.id", ondelete="RESTRICT"))
    delivery_request_id = mapped_column(BigInteger, ForeignKey("delivery_requests.id", ondelete="RESTRICT"))


class WarehouseStockHoldingPosition(db.Model):
    """Exact Holding ownership and immutable source-return lineage."""
    __tablename__ = "warehouse_stock_holding_positions"
    __table_args__ = (
        CheckConstraint("allocated_qty >= 0", name="ck_whhp_qty"),
        Index("uq_whhp_legacy_line_position", "holding_line_id", "inventory_allocation_id", unique=True,
              postgresql_where=text("physical_moved_at IS NULL")),
        Index("uq_whhp_physical_line_source", "holding_line_id", "inventory_allocation_id", "return_location_id", unique=True,
              postgresql_where=text("physical_moved_at IS NOT NULL")),
        Index("ix_whhp_physical_pending", "holding_line_id", "id",
              postgresql_where=text("physical_moved_at IS NULL AND allocated_qty > 0")),
        Index("ix_whhp_allocation", "inventory_allocation_id", "holding_line_id"),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    holding_line_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holding_lines.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    inventory_allocation_id = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    location_id = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    allocated_qty = mapped_column(BigInteger, nullable=False)
    physical_moved_at = mapped_column(DateTime(timezone=True))
    movement_activity_id = mapped_column(BigInteger, ForeignKey("stock_activities.id", ondelete="RESTRICT"))
    # A position can have relocated before reconciliation; retain its exact return source.
    return_location_id = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"))
    line = relationship("WarehouseStockHoldingLine", back_populates="positions")
    location = relationship("Location", foreign_keys=[location_id])


class WarehouseStockHoldingTransfer(db.Model):
    """Exact business line → physical Transfer Out line lineage, including splits."""
    __tablename__ = "warehouse_stock_holding_transfers"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_whht_qty"),
        UniqueConstraint("holding_line_id", "transfer_out_line_id", name="uq_whht_line_transfer"),
        Index("ix_whht_transfer", "transfer_out_id"),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    holding_line_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holding_lines.id", ondelete="RESTRICT"), nullable=False)
    transfer_out_id = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=False)
    transfer_out_line_id = mapped_column(BigInteger, ForeignKey("transfer_out_lines.id", ondelete="RESTRICT"), nullable=False)
    inventory_allocation_id = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    quantity = mapped_column(BigInteger, nullable=False)
    created_at = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class WarehouseHoldingAction(db.Model):
    """Durable request identity; all writes share the main ERP transaction."""
    __tablename__ = "warehouse_holding_actions"
    __table_args__ = (
        UniqueConstraint("actor_id", "idempotency_key", name="uq_whha_actor_request"),
        CheckConstraint("kind IN ('CREATE','RELEASE','CANCEL','TRANSFER','RECONCILE')", name="ck_whha_kind"),
        CheckConstraint("btrim(reason) <> ''", name="ck_whha_reason"),
        Index("ix_whha_holding_date", "holding_id", "created_at", "id"),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    holding_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holdings.id", ondelete="RESTRICT"), nullable=False)
    actor_id = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    kind = mapped_column(String(12), nullable=False)
    idempotency_key = mapped_column(String(36), nullable=False)
    request_hash = mapped_column(String(64), nullable=False)
    reason = mapped_column(Text, nullable=False)
    transfer_out_id = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"))
    created_at = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    actor = relationship("User", foreign_keys=[actor_id])
    lines = relationship("WarehouseHoldingActionLine", order_by="WarehouseHoldingActionLine.id")


class WarehouseHoldingActionLine(db.Model):
    """Ownership consumption audit with canonical physical movement linkage."""
    __tablename__ = "warehouse_holding_action_lines"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND held_before_qty >= quantity AND held_after_qty = held_before_qty - quantity", name="ck_whhal_balance"),
        UniqueConstraint("action_id", "holding_position_id", name="uq_whhal_action_position"),
        Index("ix_whhal_line_action", "holding_line_id", "action_id"),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    action_id = mapped_column(BigInteger, ForeignKey("warehouse_holding_actions.id", ondelete="RESTRICT"), nullable=False)
    holding_line_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holding_lines.id", ondelete="RESTRICT"), nullable=False)
    holding_position_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holding_positions.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    inventory_allocation_id = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    location_id = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    quantity = mapped_column(BigInteger, nullable=False)
    held_before_qty = mapped_column(BigInteger, nullable=False)
    held_after_qty = mapped_column(BigInteger, nullable=False)
    movement_activity_id = mapped_column(BigInteger, ForeignKey("stock_activities.id", ondelete="RESTRICT"))
    destination_allocation_id = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"))
    destination_location_id = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"))
