from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, Numeric, SmallInteger, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

MONEY_ZERO = Decimal("0.000")


class SalesArea(db.Model):
    """Canonical identity for the existing Sales Order area values.

    Populated and synchronized by PostgreSQL from OperationsOrderLine.area.
    Area access is derived from the existing authorized Sales Order lines;
    this is not an independent list of manually assigned permissions.
    """
    __tablename__ = "sales_areas"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    __table_args__ = (
        CheckConstraint("name = btrim(name) AND length(name) > 0", name="ck_sales_areas_name"),
        Index("uq_sales_areas_name_ci", func.lower(name), unique=True),
    )


class OperationsOrder(db.Model):
    __tablename__ = "operations_orders"
    __table_args__ = (
        UniqueConstraint("operations_ref", name="uq_operations_orders_ref"),
        UniqueConstraint("external_po_number", name="uq_operations_orders_external_po"),
        CheckConstraint("closed_version > 0", name="ck_operations_order_closed_version"),
        CheckConstraint("po_status IN ('Active','Inactive')", name="ck_operations_order_po_status"),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="ck_operations_order_currency"),
        Index("ix_operations_orders_po_status", "po_status", "id"),
        Index("ix_operations_orders_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    operations_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    external_po_number: Mapped[str] = mapped_column(String(120), nullable=False)
    is_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    po_status: Mapped[str] = mapped_column(String(8), nullable=False, default="Active", server_default="Active")
    closed_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    po_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    # Explicit PO source for future invoice snapshots. Legacy currency is unknown
    # until authorized Staff records it; never infer from an invoice or default.
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    # Workflow intent applies only to Marketplace product lines. Commercial
    # classification remains the existing line-level PO Type master identity.
    marketplace_asn_po: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    lines: Mapped[list["OperationsOrderLine"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OperationsOrderLine.id"
    )


class OperationsOrderLine(db.Model):
    __tablename__ = "operations_order_lines"
    __table_args__ = (
        UniqueConstraint("operations_order_id", "line_number", name="uq_operations_order_lines_order_line"),
        UniqueConstraint("id", "operations_order_id", name="uq_operations_lines_id_order"),
        CheckConstraint("price_wo_vat IS NULL OR price_wo_vat BETWEEN -999999999999999.999 AND 999999999999999.999", name="ck_operations_lines_price_wo_finite"),
        CheckConstraint("price_w_vat IS NULL OR price_w_vat BETWEEN -999999999999999.999 AND 999999999999999.999", name="ck_operations_lines_price_w_finite"),
        CheckConstraint("quantity IS NULL OR quantity >= 0", name="ck_operations_lines_quantity_nonnegative"),
        CheckConstraint("on_hold IS NULL OR on_hold >= 0", name="ck_operations_lines_on_hold_nonnegative"),
        CheckConstraint("booked IS NULL OR booked >= 0", name="ck_operations_lines_booked_nonnegative"),
        CheckConstraint("delivered IS NULL OR delivered >= 0", name="ck_operations_lines_delivered_nonnegative"),
        CheckConstraint("opening_delivered_qty >= 0 AND (quantity IS NULL OR opening_delivered_qty <= quantity)",
                        name="ck_operations_lines_opening_delivered"),
        CheckConstraint("opening_invoiced_overlap_qty >= 0 AND opening_invoiced_overlap_qty <= opening_delivered_qty", name="ck_ops_opening_invoice_overlap"),
        CheckConstraint("line_type IN ('NORMAL','PENALTY')", name="ck_operations_lines_line_type"),
        CheckConstraint("(line_type = 'NORMAL' AND adjustment_value IS NULL AND adjustment_description IS NULL) OR "
                        "(line_type = 'PENALTY' AND quantity IS NOT NULL AND quantity = 0 "
                        "AND on_hold IS NOT NULL AND on_hold = 0 AND booked IS NOT NULL AND booked = 0 "
                        "AND delivered IS NOT NULL AND delivered = 0 AND remaining IS NOT NULL AND remaining = 0 "
                        "AND vat_rate IS NOT NULL AND vat_rate = 0 AND price_wo_vat IS NOT NULL AND price_wo_vat = 0 "
                        "AND price_w_vat IS NOT NULL AND price_w_vat = 0 AND adjustment_value IS NOT NULL AND adjustment_value < 0 "
                        "AND adjustment_description IS NOT NULL AND length(btrim(adjustment_description)) > 0)",
                        name="ck_operations_lines_penalty"),
        CheckConstraint("vat_rate IS NULL OR vat_rate IN (0, 15)", name="ck_operations_lines_vat_rate"),
        Index("ix_operations_lines_order", "operations_order_id"),
        Index("ix_operations_lines_item_id", "item_id"),
        Index("ix_operations_lines_active", "is_active", "id"),
        Index("ix_operations_lines_item_code", "item_code"),
        Index("ix_operations_lines_item_type", "item_type"),
        Index("ix_operations_lines_area", "area"),
        Index("ix_operations_lines_area_type_order", "area_id", "po_type_id", "is_active", "operations_order_id", "id"),
        Index("ix_operations_lines_type", "type"),
        Index("ix_operations_lines_po_type", "po_type_id", "id"),
        Index("ix_operations_lines_facility_type", "facility_type_id", "id"),
        Index("ix_operations_lines_hospital", "hospital"),
        Index("ix_operations_lines_delivery_location", "delivery_location"),
        Index("ix_operations_lines_schedule_date", "schedule_date"),
        Index("ix_operations_lines_hospital_internal_po", "hospital_internal_po"),
        Index("ix_operations_lines_supervisor", "supervisor"),
        Index("ix_operations_lines_med_rep", "med_rep"),
        Index("ix_operations_lines_supervisor_user", "supervisor_user_id", "id"),
        Index("ix_operations_lines_salesman_user", "salesman_user_id", "id"),
        Index("ix_operations_lines_update_date", "update_date"),
        Index("ix_operations_lines_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(start=1), primary_key=True)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_orders.id", ondelete="CASCADE"), nullable=False)
    line_number: Mapped[str] = mapped_column(String(80), nullable=False)
    item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=True)
    item_code: Mapped[str | None] = mapped_column(String(160), nullable=True)
    product_description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    item_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    area: Mapped[str | None] = mapped_column(String(180), nullable=True)
    area_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sales_areas.id", ondelete="RESTRICT"), nullable=True)
    sales_area: Mapped["SalesArea"] = relationship("SalesArea")
    # Historical booking compatibility value: never automatically remap on master rename.
    type: Mapped[str | None] = mapped_column(String(180), nullable=True)
    po_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("po_types.id", name="fk_operations_lines_po_type", ondelete="RESTRICT"), nullable=True)
    po_type = relationship("POType")
    delivery_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    facility_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    facility_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("facility_types.id", name="fk_operations_lines_facility_type", ondelete="RESTRICT"), nullable=True)
    facility_type = relationship("FacilityType")
    hospital: Mapped[str | None] = mapped_column(String(300), nullable=True)
    delivery_location: Mapped[str | None] = mapped_column(String(300), nullable=True)
    schedule_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    price_wo_vat: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    price_w_vat: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    vat_rate: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    quantity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    on_hold: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    booked: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    delivered: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Initial delivered quantity entered from a historical Sales PO workbook.
    # Not an Invoice and not a new stock transfer; never reset by booking updates.
    opening_delivered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    # Signed historical correction of the canonical balance, never an Ordered amendment.
    # Active bookings/response holds continue to be deducted from this balance.
    opening_invoiced_overlap_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    historical_remaining_adjustment: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    remaining: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    line_type: Mapped[str] = mapped_column(String(16), nullable=False, default="NORMAL", server_default="NORMAL")
    adjustment_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    adjustment_description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Read-only query expressions used by Operations Sales Orders. They are
    # hydrated from canonical ACTIVE Invoice, Booking and On-Hold aggregates and
    # require no schema column/migration. Persisted workflow counters continue to
    # support legacy transaction mechanics but are not the tracking source.
    stock_availability_qty: Mapped[int | None] = query_expression()
    tracking_invoiced_qty: Mapped[int | None] = query_expression()
    tracking_historical_invoiced_qty: Mapped[int | None] = query_expression()
    tracking_doe_qty: Mapped[int | None] = query_expression()
    tracking_booked_qty: Mapped[int | None] = query_expression()
    tracking_on_hold_qty: Mapped[int | None] = query_expression()
    tracking_remaining_qty: Mapped[int | None] = query_expression()
    tracking_total_price_remaining: Mapped[Decimal | None] = query_expression()
    moh_code: Mapped[str | None] = mapped_column(String(160), nullable=True)
    hospital_code: Mapped[str | None] = mapped_column(String(160), nullable=True)
    hospital_internal_po: Mapped[str | None] = mapped_column(String(180), nullable=True)
    tender: Mapped[str | None] = mapped_column(String(180), nullable=True)
    update_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    supervisor: Mapped[str | None] = mapped_column(String(200), nullable=True)
    med_rep: Mapped[str | None] = mapped_column(String(200), nullable=True)
    supervisor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    salesman_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    # Cancellation changes eligibility only; historical quantities and removed state stay intact.
    is_cancelled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    removed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    removal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    order: Mapped[OperationsOrder] = relationship(back_populates="lines")
    item = relationship("Item")
    supervisor_user = relationship("User", foreign_keys=[supervisor_user_id])
    salesman_user = relationship("User", foreign_keys=[salesman_user_id])
    bookings: Mapped[list["OperationsBooking"]] = relationship(
        "OperationsBooking", back_populates="operations_entry", order_by="OperationsBooking.id", passive_deletes=True
    )

    @staticmethod
    def _total(price: Decimal | None, qty: int | None) -> Decimal:
        if price is None or qty is None:
            return MONEY_ZERO
        return (Decimal(price) * Decimal(qty)).quantize(Decimal("0.001"))

    @property
    def total_price(self) -> Decimal:
        if self.line_type == "PENALTY":
            return Decimal(self.adjustment_value or 0).quantize(Decimal("0.001"))
        return self._total(self.price_w_vat, self.quantity)

    @property
    def total_price_on_hold(self) -> Decimal:
        return self._total(self.price_w_vat, self.on_hold)

    @property
    def total_price_booked(self) -> Decimal:
        return self._total(self.price_w_vat, self.booked)

    @property
    def total_price_delivered(self) -> Decimal:
        return self._total(self.price_w_vat, self.delivered)

    @property
    def total_price_remaining(self) -> Decimal:
        # Query consumers hydrate the shared invoice/opening/commitment aggregate.
        # Never hide negative historical balances, and never perform a per-row query.
        remaining = self.tracking_remaining_qty
        if remaining is None:
            from SIERRA_HEALTHCARE.app.modules.operations.columns import line_value
            remaining = line_value(self, "remaining")
        return self._total(self.price_w_vat, int(remaining))



class OperationsSalesTransfer(db.Model):
    """Immutable history for an Operations line Sales assignment transfer."""
    __tablename__ = "operations_sales_transfers"
    __table_args__ = (
        Index("ix_ops_sales_transfers_entry_created", "operations_entry_id", "created_at", "id"),
        Index("ix_ops_sales_transfers_to_salesman", "to_salesman_user_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    operations_entry_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=False
    )
    from_salesman_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    to_salesman_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    requested_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    operations_entry: Mapped[OperationsOrderLine] = relationship("OperationsOrderLine")
    from_salesman = relationship("User", foreign_keys=[from_salesman_user_id])
    to_salesman = relationship("User", foreign_keys=[to_salesman_user_id])
    requester = relationship("User", foreign_keys=[requested_by_user_id])


class OperationsBookingHeader(db.Model):
    """Human-facing Booking group for one multi-line Book Quantity submission.

    Existing OperationsBooking rows remain the exact line transactions used by
    Batch Allocation / Transfer Out.  The header supplies one shared BK reference
    without weakening line-level BIGINT lineage.
    """
    __tablename__ = "operations_booking_headers"
    __table_args__ = (
        UniqueConstraint("booking_ref", name="uq_operations_booking_headers_ref"),
        UniqueConstraint("source_delivery_request_id", name="uq_operations_booking_headers_source_delivery_request"),
        Index("ix_operations_booking_headers_order_created", "operations_order_id", "created_at", "id"),
        Index("ix_operations_booking_headers_source_delivery_request", "source_delivery_request_id", "id"),
        Index("ix_operations_booking_headers_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    booking_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=False)
    source_delivery_request_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("delivery_requests.id", ondelete="RESTRICT"), nullable=True
    )
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    order: Mapped[OperationsOrder] = relationship("OperationsOrder")
    source_delivery_request = relationship("DeliveryRequest", back_populates="booking_header")
    creator = relationship("User", foreign_keys=[created_by])
    lines: Mapped[list["OperationsBooking"]] = relationship(
        "OperationsBooking", back_populates="booking_header", order_by="OperationsBooking.id", passive_deletes=True
    )


class OperationsBooking(db.Model):
    """Reserved Operations quantity with immutable transaction history.

    The booking references one exact Operations entry and Item Master row. Stock
    movement is deliberately delegated to the existing Transfer Out engine.
    """
    __tablename__ = "operations_bookings"
    __table_args__ = (
        UniqueConstraint("transfer_out_id", name="uq_operations_bookings_transfer_out"),
        UniqueConstraint("source_delivery_request_line_id", "source_workflow_cycle", name="uq_operations_bookings_source_delivery_cycle"),
        CheckConstraint("source_workflow_cycle >= 1", name="ck_operations_bookings_source_cycle"),
        CheckConstraint("booked_qty > 0", name="ck_operations_bookings_qty_positive"),
        CheckConstraint("delivered_coverage_qty >= 0 AND delivered_coverage_qty <= booked_qty", name="ck_operations_bookings_delivery_progress"),
        CheckConstraint("(fulfillment_owner_booking_id IS NULL AND actual_fulfillment_qty > 0) OR (fulfillment_owner_booking_id IS NOT NULL AND actual_fulfillment_qty = 0 AND fulfillment_mode = 'REPLACEMENT' AND transfer_out_id IS NULL)", name="ck_operations_bookings_actual_fulfillment_qty_positive"),
        CheckConstraint("fulfillment_owner_booking_id IS NULL OR fulfillment_owner_booking_id <> id", name="ck_operations_booking_owner_not_self"),
        CheckConstraint("status IN ('AWAITING_DELIVERY','DELIVERED','RETURNED','CANCELLED')", name="ck_operations_bookings_status"),
        CheckConstraint("fulfillment_mode IN ('NORMAL','REPLACEMENT')", name="ck_operations_bookings_fulfillment_mode"),
        CheckConstraint(
            "(fulfillment_mode = 'NORMAL' AND replacement_item_id IS NULL) OR "
            "(fulfillment_mode = 'REPLACEMENT')",
            name="ck_operations_bookings_replacement_identity",
        ),
        Index("ix_operations_bookings_header", "booking_header_id"),
        Index("ix_operations_bookings_header_date", "booking_header_id", "delivery_date"),
        Index("ix_operations_bookings_ref", "booking_ref"),
        Index("ix_operations_bookings_entry_status", "operations_entry_id", "status"),
        Index("ix_operations_bookings_item", "item_id"),
        Index("ix_operations_bookings_replacement_item", "replacement_item_id"),
        Index("ix_operations_bookings_source_delivery_request_line", "source_delivery_request_line_id", "id"),
        Index("ix_operations_bookings_status_created", "status", "created_at", "id"),
        Index("ix_operations_bookings_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # Cached copy of the header's human Booking Ref for compatibility with the
    # existing line-specific workflow/UI.  Uniqueness is authoritative on the
    # Booking Header; many line rows may intentionally share this value.
    booking_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    booking_header_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_booking_headers.id", ondelete="RESTRICT"), nullable=False)
    operations_entry_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=False)
    source_delivery_request_line_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("delivery_request_lines.id", ondelete="RESTRICT"), nullable=True
    )
    source_workflow_cycle: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    fulfillment_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="NORMAL", server_default="NORMAL")
    replacement_item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=True)
    booked_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    delivered_coverage_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    actual_fulfillment_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    replacement_group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("delivery_replacement_groups.id", ondelete="RESTRICT"), nullable=True, index=True)
    replacement_group = relationship("DeliveryReplacementGroup", foreign_keys=[replacement_group_id])
    fulfillment_owner_booking_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_bookings.id", ondelete="RESTRICT"), nullable=True, index=True)
    fulfillment_owner_booking = relationship("OperationsBooking", remote_side="OperationsBooking.id", foreign_keys=[fulfillment_owner_booking_id], back_populates="fulfillment_members")
    fulfillment_members = relationship("OperationsBooking", foreign_keys=[fulfillment_owner_booking_id], back_populates="fulfillment_owner_booking", order_by="OperationsBooking.id")
    delivery_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="AWAITING_DELIVERY", server_default="AWAITING_DELIVERY")
    transfer_out_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    cancelled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    cancelled_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    delivered_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    booking_header: Mapped[OperationsBookingHeader] = relationship("OperationsBookingHeader", back_populates="lines")
    operations_entry: Mapped[OperationsOrderLine] = relationship("OperationsOrderLine", back_populates="bookings")
    source_delivery_request_line = relationship("DeliveryRequestLine")
    item = relationship("Item", foreign_keys=[item_id])
    replacement_item = relationship("Item", foreign_keys=[replacement_item_id])
    transfer_out = relationship("TransferOut")
    creator = relationship("User", foreign_keys=[created_by])
    canceller = relationship("User", foreign_keys=[cancelled_by])
    deliverer = relationship("User", foreign_keys=[delivered_by])
    batch_allocations: Mapped[list["OperationsBatchAllocation"]] = relationship(
        "OperationsBatchAllocation", back_populates="booking", passive_deletes=True, order_by="OperationsBatchAllocation.id"
    )

    @property
    def active_batch_allocations(self):
        return [row for row in self.batch_allocations if row.status == "ACTIVE"]

    @property
    def active_batch_allocation(self):
        """Backward-compatible first active allocation for legacy single-item callers."""
        return self.active_batch_allocations[0] if self.active_batch_allocations else None

    @property
    def latest_batch_allocation(self):
        return self.batch_allocations[-1] if self.batch_allocations else None

    @property
    def physical_fulfillment_groups(self):
        """Canonical physical Item groups represented by existing batch allocations."""
        rows = self.active_batch_allocations or list(self.batch_allocations)
        return rows

    @property
    def is_multi_item_fulfillment(self) -> bool:
        return len({int(row.item_id) for row in self.physical_fulfillment_groups}) > 1

    @property
    def physical_delivery_qty(self) -> int:
        """Physical actual-item quantity to allocate/transfer.

        booked_qty remains the original Operations/PO business quantity. For
        replacement fulfillment these quantities may intentionally differ.
        """
        return int(self.actual_fulfillment_qty if self.actual_fulfillment_qty is not None else self.booked_qty or 0)

    @property
    def actual_delivery_item_id(self) -> int:
        """Backward-compatible single Item identity.

        Multi-item fulfillment is represented by ``physical_fulfillment_groups``;
        callers that need all physical Items must use that property.
        """
        groups = self.physical_fulfillment_groups
        item_ids = {int(row.item_id) for row in groups}
        if len(item_ids) == 1:
            return next(iter(item_ids))
        if self.fulfillment_mode == "REPLACEMENT" and self.replacement_item_id:
            return int(self.replacement_item_id)
        return int(self.item_id)

    @property
    def effective_status(self) -> str:
        """Any confirmed physical return closes the exact original booking."""
        if self.status == "RETURNED":
            return "RETURNED"
        if self.status != "DELIVERED":
            return self.status
        from .stock_lifecycle import lifecycle
        return "RETURNED" if lifecycle.booking_returned(self) else "DELIVERED"

    @property
    def effective_status_label(self) -> str:
        return {
            "AWAITING_DELIVERY": "Pending",
            "DELIVERED": "Delivered",
            "PARTIALLY_RETURNED": "Partially Returned",
            "RETURNED": "Returned",
            "CANCELLED": "Cancelled",
        }.get(self.effective_status, self.effective_status.replace("_", " ").title())

    @property
    def status_label(self) -> str:
        # Existing callers now receive the effective display state while the
        # persisted status column remains untouched.
        return self.effective_status_label


class OperationsBatchAllocation(db.Model):
    """Pre-delivery hold against exact centralized Inventory sources.

    ACTIVE rows reduce transferable Available stock but never change physical
    Inventory balances. CONSUMED/RELEASED rows remain permanent history.
    """
    __tablename__ = "operations_batch_allocations"
    __table_args__ = (
        UniqueConstraint("allocation_ref", name="uq_operations_batch_allocations_ref"),
        UniqueConstraint("replaces_allocation_id", name="uq_operations_batch_replacement"),
        CheckConstraint("replaces_allocation_id IS NULL OR replaces_allocation_id <> id", name="ck_operations_batch_replacement_not_self"),
        CheckConstraint("allocated_qty > 0", name="ck_operations_batch_allocations_qty_positive"),
        CheckConstraint("status IN ('ACTIVE','RELEASED','CONSUMED')", name="ck_operations_batch_allocations_status"),
        Index("ix_operations_batch_allocations_booking_status", "operations_booking_id", "status"),
        Index("ix_operations_batch_allocations_entry", "operations_entry_id"),
        Index("ix_operations_batch_allocations_item", "item_id"),
        Index("ix_operations_batch_allocations_status_created", "status", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    allocation_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    replaces_allocation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_batch_allocations.id", ondelete="RESTRICT"), nullable=True)
    operations_booking_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_bookings.id", ondelete="RESTRICT"), nullable=False)
    operations_entry_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    allocated_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE", server_default="ACTIVE")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    released_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    released_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    release_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    consumed_transfer_out_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=True)

    booking: Mapped[OperationsBooking] = relationship("OperationsBooking", back_populates="batch_allocations")
    operations_entry: Mapped[OperationsOrderLine] = relationship("OperationsOrderLine")
    item = relationship("Item")
    creator = relationship("User", foreign_keys=[created_by])
    releaser = relationship("User", foreign_keys=[released_by])
    consumed_transfer_out = relationship("TransferOut", foreign_keys=[consumed_transfer_out_id])
    lines: Mapped[list["OperationsBatchAllocationLine"]] = relationship(
        "OperationsBatchAllocationLine", back_populates="allocation", cascade="all, delete-orphan", order_by="OperationsBatchAllocationLine.id"
    )


class OperationsBatchAllocationLine(db.Model):
    __tablename__ = "operations_batch_allocation_lines"
    __table_args__ = (
        UniqueConstraint("allocation_id", "inventory_allocation_id", name="uq_operations_batch_allocation_line_source"),
        CheckConstraint("allocated_qty >= 0", name="ck_operations_batch_allocation_lines_qty_positive"),
        CheckConstraint("issued_qty >= 0 AND issued_qty <= allocated_qty", name="ck_operations_batch_allocation_lines_issued"),
        Index("ix_operations_batch_allocation_lines_allocation", "allocation_id"),
        Index("ix_operations_batch_allocation_lines_inventory_receipt", "inventory_receipt_id"),
        Index("ix_operations_batch_allocation_lines_inventory_allocation", "inventory_allocation_id"),
        Index("ix_operations_batch_allocation_lines_location", "location_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    allocation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_batch_allocations.id", ondelete="CASCADE"), nullable=False)
    inventory_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    inventory_allocation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    allocated_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issued_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    allocation: Mapped[OperationsBatchAllocation] = relationship("OperationsBatchAllocation", back_populates="lines")
    inventory_receipt = relationship("InventoryReceipt")
    inventory_allocation = relationship("InventoryReceiptLocation")
    location = relationship("Location")

class BookingQuantityReview(db.Model):
    """Non-binding amendment until the original requester accepts it."""
    __tablename__ = 'booking_quantity_reviews'
    __table_args__ = (
        UniqueConstraint('pending_booking_id',name='uq_booking_qty_pending'),
        Index('ix_booking_qty_request','request_id','status'),
    )
    pending_booking_id = db.Column(BigInteger, ForeignKey('operations_bookings.id'))
    id = db.Column(BigInteger, Identity(), primary_key=True)
    booking_id = db.Column(BigInteger, ForeignKey('operations_bookings.id'), nullable=False)
    request_id = db.Column(BigInteger, ForeignKey('delivery_requests.id'), nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id'), nullable=False)
    decided_by = db.Column(BigInteger, ForeignKey('users.id'))
    before_qty = db.Column(BigInteger, nullable=False)
    after_qty = db.Column(BigInteger, nullable=False)
    payload = db.Column(db.JSON, nullable=False)
    status = db.Column(String(12), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    decided_at = db.Column(DateTime(timezone=True))

