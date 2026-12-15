from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

if TYPE_CHECKING:
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.items.models import Item


PO_EMAIL_NOT_SENT = "NOT_SENT"
PO_EMAIL_SENT = "SENT"
PO_EMAIL_FAILED = "FAILED"

EMAIL_DELIVERY_SIMULATED = "SIMULATED"
EMAIL_DELIVERY_SMTP = "SMTP"
EMAIL_DELIVERY_USER_OAUTH = "USER_OAUTH"
EMAIL_DELIVERY_ERP = "ERP_SERVICE"

PO_STATUS_DRAFT = "DRAFT"
PO_STATUS_EMAIL_FAILED = "EMAIL_FAILED"
PO_STATUS_OPEN = "OPEN"  # operational initial state after any positive Supplier confirmation
PO_STATUS_WAITING_SUPPLIER_REVIEW = "WAITING_SUPPLIER_REVIEW"
PO_STATUS_SUPPLIER_CONFIRMED = "SUPPLIER_CONFIRMED"
PO_STATUS_SUPPLIER_PARTIALLY_CONFIRMED = "SUPPLIER_PARTIALLY_CONFIRMED"
PO_STATUS_SUPPLIER_NOT_CONFIRMED = "SUPPLIER_NOT_CONFIRMED"
PO_STATUS_SUPPLIER_SHORTFALL = "SUPPLIER_SHORTFALL"
PO_STATUS_CANCELLATION_REQUESTED = "CANCELLATION_REQUESTED"
PO_STATUS_PARTIALLY_CANCELLED = "PARTIALLY_CANCELLED"
PO_STATUS_PARTIAL_CANCELLED = PO_STATUS_PARTIALLY_CANCELLED  # backward-compatible test/import alias
PO_STATUS_CANCELLED = "CANCELLED"
PO_STATUS_PARTIAL_DISPATCH = "PARTIALLY_DISPATCHED"
PO_STATUS_FULL_DISPATCH = "FULLY_DISPATCHED"
PO_STATUS_IN_TRANSIT = "IN_TRANSIT"
PO_STATUS_PARTIAL_ARRIVED = "PARTIALLY_ARRIVED"
PO_STATUS_ARRIVED = "ARRIVED_AT_PORT"
PO_STATUS_CLEARED_PORT = "CLEARED_FROM_PORT"
PO_STATUS_ARRIVED_WAREHOUSE = "ARRIVED_AT_WAREHOUSE"
PO_STATUS_RECEIVED_WAREHOUSE = "RECEIVED_IN_WAREHOUSE"
PO_STATUS_LABELS = {
    PO_STATUS_DRAFT: "Draft",
    PO_STATUS_EMAIL_FAILED: "Email Failed",
    PO_STATUS_OPEN: "Order Placed",
    PO_STATUS_WAITING_SUPPLIER_REVIEW: "Waiting for Supplier Review",
    PO_STATUS_SUPPLIER_CONFIRMED: "Confirmed",
    PO_STATUS_SUPPLIER_PARTIALLY_CONFIRMED: "Partially Confirmed",
    PO_STATUS_SUPPLIER_NOT_CONFIRMED: "Supplier Not Confirmed",
    PO_STATUS_SUPPLIER_SHORTFALL: "Shortfall",
    PO_STATUS_CANCELLATION_REQUESTED: "Cancellation Requested",
    PO_STATUS_PARTIALLY_CANCELLED: "Partially Cancelled",
    PO_STATUS_CANCELLED: "Cancelled",
    PO_STATUS_PARTIAL_DISPATCH: "Partially Dispatched",
    PO_STATUS_FULL_DISPATCH: "Fully Dispatched",
    PO_STATUS_IN_TRANSIT: "In Transit",
    PO_STATUS_PARTIAL_ARRIVED: "Partially Arrived",
    PO_STATUS_ARRIVED: "Arrived at Port",
    PO_STATUS_CLEARED_PORT: "Cleared from Port",
    PO_STATUS_ARRIVED_WAREHOUSE: "Arrived in Warehouse",
    PO_STATUS_RECEIVED_WAREHOUSE: "Received in Warehouse",
}



def canonical_po_status_label(status: str) -> str:
    """Single display label for the PO's current operational state.

    Supplier confirmation remains distinct from fulfillment. Positive Supplier
    states display Confirmed or Partially Confirmed until a higher-priority
    cancellation or Dispatch/Shipment state applies. Historical OPEN retains
    its existing Order Placed label; historical records are not rewritten.
    """
    code = str(status or "").strip().upper()
    if code == PO_STATUS_OPEN:
        return "Order Placed"
    if code == PO_STATUS_FULL_DISPATCH:
        return "Dispatched"
    return PO_STATUS_LABELS.get(code, code.replace("_", " ").title())

TRANSPORT_AIR = "AIR"
TRANSPORT_SEA = "SEA"
TRANSPORT_LOCAL = "LOCAL"
TRANSPORT_LABELS = {TRANSPORT_AIR: "Air", TRANSPORT_SEA: "Sea", TRANSPORT_LOCAL: "Local Factory"}

CANCEL_TYPE_FULL = "FULL"
CANCEL_TYPE_PARTIAL = "PARTIAL"
CANCEL_REQUEST_PENDING = "PENDING"
CANCEL_REQUEST_APPROVED = "APPROVED"
CANCEL_REQUEST_PARTIAL = "PARTIALLY_APPROVED"
CANCEL_REQUEST_REJECTED = "CANNOT_CANCEL"

CANCEL_ACTION_APPROVE_FULL = "APPROVE_FULL"
CANCEL_ACTION_APPROVE_PARTIAL = "APPROVE_PARTIAL"
CANCEL_ACTION_CANNOT = "CANNOT_CANCEL"
CANCEL_ACTION_DIRECT_FULL = "DIRECT_FULL"
CANCEL_ACTION_DIRECT_PARTIAL = "DIRECT_PARTIAL"

APPROVED_CANCELLATION_ACTIONS = {
    CANCEL_ACTION_APPROVE_FULL,
    CANCEL_ACTION_APPROVE_PARTIAL,
    CANCEL_ACTION_DIRECT_FULL,
    CANCEL_ACTION_DIRECT_PARTIAL,
}

# Derived cancellation-view states. These are not stored as duplicate PO/requester
# fields; every screen derives them from the centralized request/action history.
CANCEL_STATE_NONE = "NONE"
CANCEL_STATE_REQUESTED = "REQUESTED"
CANCEL_STATE_PARTIAL = "PARTIALLY_CANCELLED"
CANCEL_STATE_CANCELLED = "CANCELLED"
CANCEL_STATE_CANNOT = "CANNOT_CANCEL"
CANCEL_STATE_LABELS = {
    CANCEL_STATE_NONE: "No Cancellation",
    CANCEL_STATE_REQUESTED: "Cancellation Requested",
    CANCEL_STATE_PARTIAL: "Partially Cancelled",
    CANCEL_STATE_CANCELLED: "Cancelled",
    CANCEL_STATE_CANNOT: "Cannot Cancel",
}


class PurchaseOrder(db.Model):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        UniqueConstraint("po_ref", name="uq_purchase_orders_ref"),
        UniqueConstraint("creation_request_key", name="uq_purchase_orders_creation_request_key"),
        CheckConstraint("po_numbering_mode IS NULL OR po_numbering_mode IN ('MANUAL','AUTOMATIC')", name="ck_purchase_orders_numbering_mode"),
        CheckConstraint("(creation_request_key IS NULL AND creation_payload_sha256 IS NULL) OR (creation_request_key IS NOT NULL AND creation_payload_sha256 IS NOT NULL)", name="ck_purchase_orders_creation_identity"),
        CheckConstraint(
            "status IN ('DRAFT','EMAIL_FAILED','OPEN','WAITING_SUPPLIER_REVIEW','SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED','SUPPLIER_SHORTFALL','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')",
            name="ck_purchase_orders_status",
        ),
        CheckConstraint("email_status IN ('NOT_SENT','SENT','FAILED')", name="ck_purchase_orders_email_status"),
        CheckConstraint("document_version >= 1 AND issued_version >= 0 AND issued_version <= document_version AND line_sequence >= 0", name="ck_purchase_orders_document_version"),
        Index("ix_purchase_orders_requester_created", "requester_id", "created_at"),
        Index("ix_purchase_orders_status_created", "status", "created_at"),
        Index("ix_purchase_orders_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    po_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    # Historical rows remain NULL: their assignment method is not inferred.
    po_numbering_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    creation_request_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    creation_payload_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requester_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    supplier_name_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier_email_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True)
    # New Order Request creates this canonical PO directly; no duplicate request
    # table or Shipment-ETD fallback. Historical rows remain NULL.
    planned_etd: Mapped[object | None] = mapped_column(Date, nullable=True)
    # Current requester-owned notes; Factory response remarks remain separate.
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    issued_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    placed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Atomic UPDATE ... RETURNING on the canonical parent allocates each line.
    line_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default=PO_STATUS_DRAFT, server_default=PO_STATUS_DRAFT)
    email_status: Mapped[str] = mapped_column(String(20), nullable=False, default=PO_EMAIL_NOT_SENT, server_default=PO_EMAIL_NOT_SENT)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    requester: Mapped["User | None"] = relationship("User", foreign_keys=[requester_id])
    supplier = relationship("Supplier", back_populates="purchase_orders")
    creator: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(
        "PurchaseOrderLine", back_populates="purchase_order", cascade="all, delete-orphan", order_by="PurchaseOrderLine.id"
    )
    dispatches: Mapped[list["PurchaseOrderDispatch"]] = relationship(
        "PurchaseOrderDispatch", back_populates="purchase_order", order_by="PurchaseOrderDispatch.created_at"
    )
    email_attempts: Mapped[list["PurchaseOrderEmailAttempt"]] = relationship(
        "PurchaseOrderEmailAttempt", back_populates="purchase_order", order_by="PurchaseOrderEmailAttempt.created_at"
    )
    supplier_response: Mapped["SupplierResponse | None"] = relationship(
        "SupplierResponse", back_populates="purchase_order", uselist=False, cascade="all, delete-orphan"
    )
    cancellation_requests: Mapped[list["PurchaseOrderCancellationRequest"]] = relationship(
        "PurchaseOrderCancellationRequest", back_populates="purchase_order", order_by="PurchaseOrderCancellationRequest.created_at"
    )
    cancellation_actions: Mapped[list["PurchaseOrderCancellationAction"]] = relationship(
        "PurchaseOrderCancellationAction", back_populates="purchase_order", order_by="PurchaseOrderCancellationAction.created_at"
    )

    @property
    def order_planned_etd(self):
        from SIERRA_HEALTHCARE.app.modules.procurement.planned_etd import resolve_order_planned_etd
        return resolve_order_planned_etd(self)[0]

    @property
    def order_planned_etd_source(self) -> str:
        from SIERRA_HEALTHCARE.app.modules.procurement.planned_etd import (
            ORDER_ETD_SOURCE_LABELS, resolve_order_planned_etd,
        )
        return ORDER_ETD_SOURCE_LABELS[resolve_order_planned_etd(self)[1]]

    @property
    def status_label(self) -> str:
        return canonical_po_status_label(self.status)

    @property
    def email_status_label(self) -> str:
        return {
            PO_EMAIL_NOT_SENT: "Not Sent",
            PO_EMAIL_SENT: "Sent",
            PO_EMAIL_FAILED: "Failed",
        }.get(self.email_status, self.email_status.title())

    @property
    def primary_line(self):
        return self.lines[0] if self.lines else None


def _allocate_po_line_number(context):
    """Reserve a scoped line number on the caller's existing SQL connection.

    PostgreSQL serializes this parent UPDATE, including concurrent amendments.
    The counter rolls back with the line insertion; identities are never reused
    after a committed amendment. No per-module engine or reference scan exists.
    """
    parent_id = context.get_current_parameters().get("purchase_order_id")
    table = PurchaseOrder.__table__
    value = context.connection.execute(
        table.update().where(table.c.id == parent_id)
        .values(line_sequence=table.c.line_sequence + 10)
        .returning(table.c.line_sequence)
    ).scalar_one()
    return str(value).zfill(5)


class FactoryIssuedUnit(db.Model):
    """First issued unit, preserved by the Healthcare UOM amendment trigger."""
    __tablename__ = "factory_issued_units"
    __table_args__ = (
        UniqueConstraint("po_id", "item_id", name="uq_factory_issued_units"),
        CheckConstraint("unit IN ('H87','XCT','XPK','XBX')"),
        Index("ix_factory_issued_units_item", "item_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    po_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    unit: Mapped[str] = mapped_column(String(3), nullable=False)
    captured_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PurchaseOrderLine(db.Model):
    __tablename__ = "purchase_order_lines"
    stock_uom: Mapped[str | None] = mapped_column(String, nullable=True)
    __table_args__ = (
        CheckConstraint("ordered_qty > 0", name="ck_purchase_order_lines_qty_positive"),
        UniqueConstraint("purchase_order_id", "line_number", name="uq_purchase_order_lines_po_number"),
        UniqueConstraint("id", "purchase_order_id", name="uq_purchase_order_lines_id_po"),
        CheckConstraint("added_version >= 1 AND procurement_route IN ('INTERNATIONAL','LOCAL_FACTORY')", name="ck_purchase_order_lines_route_version"),
        Index("ix_purchase_order_lines_route_issued", "procurement_route", "purchase_order_id", "added_version"),
        Index("ix_purchase_order_lines_po_id", "purchase_order_id"),
        Index("ix_purchase_order_lines_item_id", "item_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    ordered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_number: Mapped[str] = mapped_column(String(32), nullable=False, default=_allocate_po_line_number)
    added_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    procurement_route: Mapped[str] = mapped_column(String(20), nullable=False, default="INTERNATIONAL", server_default="INTERNATIONAL")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", back_populates="lines")
    item: Mapped["Item"] = relationship("Item")
    dispatch_lines: Mapped[list["PurchaseOrderDispatchLine"]] = relationship(
        "PurchaseOrderDispatchLine", back_populates="purchase_order_line", order_by="PurchaseOrderDispatchLine.id"
    )


    @property
    def factory_order_unit(self):
        """Single-line snapshots. Bulk screens join FactoryIssuedUnit once."""
        from sqlalchemy import select
        unit = db.session.scalar(select(FactoryIssuedUnit.unit).where(
            FactoryIssuedUnit.po_id == self.purchase_order_id, FactoryIssuedUnit.item_id == self.item_id))
        return unit or self.item.factory_order_uom


class PurchaseOrderDispatch(db.Model):
    __tablename__ = "purchase_order_dispatches"
    __table_args__ = (
        UniqueConstraint("dispatch_ref", name="uq_purchase_order_dispatches_ref"),
        CheckConstraint("dispatched_qty > 0", name="ck_purchase_order_dispatches_qty_positive"),
        CheckConstraint("transport_mode IN ('AIR','SEA','LOCAL')", name="ck_purchase_order_dispatches_mode"),
        CheckConstraint("(transport_mode = 'LOCAL' AND expected_arrival_date IS NULL) OR (expected_arrival_date IS NOT NULL AND expected_arrival_date >= dispatch_date)", name="ck_purchase_order_dispatches_dates"),
        Index("ix_purchase_order_dispatches_po_id", "purchase_order_id"),
        Index("ix_purchase_order_dispatches_line_id", "purchase_order_line_id"),
        Index("ix_purchase_order_dispatches_dispatch_date", "dispatch_date"),
        Index("ix_purchase_order_dispatches_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    dispatch_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True)
    dispatched_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    transport_mode: Mapped[str] = mapped_column(String(10), nullable=False)
    dispatch_date: Mapped[object] = mapped_column(Date, nullable=False)
    expected_arrival_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    voided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    voided_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", back_populates="dispatches")
    line: Mapped[PurchaseOrderLine] = relationship("PurchaseOrderLine")
    creator: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])
    voided_actor: Mapped["User | None"] = relationship("User", foreign_keys=[voided_by])
    shipment: Mapped[object | None] = relationship("Shipment", back_populates="dispatch", uselist=False)
    lines: Mapped[list["PurchaseOrderDispatchLine"]] = relationship(
        "PurchaseOrderDispatchLine", back_populates="dispatch", cascade="all, delete-orphan", order_by="PurchaseOrderDispatchLine.id"
    )

    @property
    def transport_label(self) -> str:
        return TRANSPORT_LABELS.get(self.transport_mode, self.transport_mode.title())


class PurchaseOrderDispatchLine(db.Model):
    __tablename__ = "purchase_order_dispatch_lines"
    stock_uom: Mapped[str | None] = mapped_column(String, nullable=True)
    __table_args__ = (
        UniqueConstraint("dispatch_id", "purchase_order_line_id", name="uq_po_dispatch_lines_dispatch_po_line"),
        CheckConstraint("dispatched_qty > 0", name="ck_po_dispatch_lines_qty_positive"),
        Index("ix_po_dispatch_lines_dispatch_id", "dispatch_id"),
        Index("ix_po_dispatch_lines_po_line_id", "purchase_order_line_id"),
        Index("ix_po_dispatch_lines_item_id", "item_id"),
        Index("ix_po_dispatch_lines_po_id", "purchase_order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    dispatch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="CASCADE"), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    dispatched_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    dispatch: Mapped[PurchaseOrderDispatch] = relationship("PurchaseOrderDispatch", back_populates="lines")
    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    purchase_order_line: Mapped[PurchaseOrderLine] = relationship("PurchaseOrderLine", back_populates="dispatch_lines")
    item: Mapped["Item"] = relationship("Item")
    shipment_line: Mapped[object | None] = relationship("ShipmentLine", back_populates="dispatch_line", uselist=False)


class PurchaseOrderEmailAttempt(db.Model):
    __tablename__ = "purchase_order_email_attempts"
    __table_args__ = (
        UniqueConstraint("email_ref", name="uq_purchase_order_email_attempts_ref"),
        UniqueConstraint("purchase_order_id", "request_key", name="uq_po_email_attempt_request"),
        CheckConstraint("status IN ('PENDING','SENT','FAILED','PREPARED','EXTERNAL_SENT')", name="ck_purchase_order_email_attempts_status"),
        CheckConstraint("delivery_mode IN ('SIMULATED','SMTP','USER_OAUTH','ERP_SERVICE','EXTERNAL')", name="ck_purchase_order_email_attempts_delivery_mode"),
        Index("ix_purchase_order_email_attempts_po_created", "purchase_order_id", "created_at"),
        Index("ix_purchase_order_email_attempts_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    erp_email_message_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("erp_email_messages.id", ondelete="RESTRICT"), nullable=True, unique=True, index=True)
    email_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    recipient_email: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    delivery_mode: Mapped[str] = mapped_column(String(20), nullable=False, default=EMAIL_DELIVERY_SIMULATED, server_default=EMAIL_DELIVERY_SIMULATED)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_state_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    body_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    cc_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_version: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    prepared_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pdf_content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    pdf_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempted_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", back_populates="email_attempts")
    actor: Mapped["User | None"] = relationship("User", foreign_keys=[attempted_by])


SUPPLIER_REVIEW_CONFIRMED = "CONFIRMED"
SUPPLIER_REVIEW_PARTIAL = "PARTIALLY_CONFIRMED"
SUPPLIER_REVIEW_NOT_CONFIRMED = "NOT_CONFIRMED"
SUPPLIER_REVIEW_SHORTFALL = "SHORTFALL"
SUPPLIER_REVIEW_LABELS = {
    SUPPLIER_REVIEW_CONFIRMED: "Confirmed",
    SUPPLIER_REVIEW_PARTIAL: "Partially Confirmed",
    SUPPLIER_REVIEW_NOT_CONFIRMED: "Not Confirmed",
    SUPPLIER_REVIEW_SHORTFALL: "Shortfall",
}


class SupplierResponse(db.Model):
    __tablename__ = "supplier_responses"
    __table_args__ = (
        UniqueConstraint("response_ref", name="uq_supplier_responses_ref"),
        UniqueConstraint("purchase_order_id", name="uq_supplier_responses_purchase_order_id"),
        CheckConstraint("ordered_qty > 0", name="ck_supplier_responses_ordered_qty_positive"),
        CheckConstraint("approved_qty >= 0", name="ck_supplier_responses_approved_qty_nonnegative"),
        CheckConstraint("status IN ('CONFIRMED','PARTIALLY_CONFIRMED','NOT_CONFIRMED','SHORTFALL')", name="ck_supplier_responses_status"),
        CheckConstraint("btrim(supplier_reference) <> ''", name="ck_supplier_responses_reference_not_blank"),
        Index("ix_supplier_responses_po_id", "purchase_order_id"),
        Index("ix_supplier_responses_created_at", "recorded_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    response_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    ordered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approved_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    supplier_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    etd: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    recorded_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", back_populates="supplier_response")
    lines: Mapped[list["SupplierResponseLine"]] = relationship(
        "SupplierResponseLine", back_populates="supplier_response", cascade="all, delete-orphan", order_by="SupplierResponseLine.purchase_order_line_id"
    )
    recorder: Mapped["User | None"] = relationship("User", foreign_keys=[recorded_by])
    updater: Mapped["User | None"] = relationship("User", foreign_keys=[updated_by])

    @property
    def status_label(self) -> str:
        return SUPPLIER_REVIEW_LABELS.get(self.status, self.status.replace("_", " ").title())


class SupplierResponseLine(db.Model):
    __tablename__ = "supplier_response_lines"
    __table_args__ = (
        UniqueConstraint("supplier_response_id", "purchase_order_line_id", name="uq_supplier_response_lines_response_po_line"),
        CheckConstraint("ordered_qty > 0", name="ck_supplier_response_lines_ordered_positive"),
        CheckConstraint("approved_qty >= 0", name="ck_supplier_response_lines_approved_nonnegative"),
        Index("ix_supplier_response_lines_response_id", "supplier_response_id"),
        Index("ix_supplier_response_lines_po_line_id", "purchase_order_line_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    supplier_response_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("supplier_responses.id", ondelete="CASCADE"), nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    ordered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approved_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # An explicit zero is an answer. Old 0106 blank placeholders are not.
    response_recorded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    eta: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    supplier_response: Mapped[SupplierResponse] = relationship("SupplierResponse", back_populates="lines")
    purchase_order_line: Mapped[PurchaseOrderLine] = relationship("PurchaseOrderLine")

    @property
    def shortfall_qty(self) -> int:
        return max(0, int(self.ordered_qty) - int(self.approved_qty)) if self.response_recorded else 0

    @property
    def excess_confirmed_qty(self) -> int:
        return max(0, int(self.approved_qty) - int(self.ordered_qty))


SHORTFALL_OPEN = "OPEN"
SHORTFALL_REORDERED = "REORDERED"
SHORTFALL_CLOSED = "CLOSED"
SHORTFALL_LABELS = {
    SHORTFALL_OPEN: "Open",
    SHORTFALL_REORDERED: "Reordered",
    SHORTFALL_CLOSED: "Closed",
}


class PurchaseOrderShortfall(db.Model):
    __tablename__ = "purchase_order_shortfalls"
    __table_args__ = (
        UniqueConstraint("shortfall_ref", name="uq_po_shortfalls_ref"),
        UniqueConstraint("supplier_response_line_id", name="uq_po_shortfalls_response_line"),
        CheckConstraint("ordered_qty > 0", name="ck_po_shortfalls_ordered_positive"),
        CheckConstraint("confirmed_qty >= 0", name="ck_po_shortfalls_confirmed_nonnegative"),
        CheckConstraint("shortfall_qty >= 0", name="ck_po_shortfalls_qty_nonnegative"),
        CheckConstraint("status IN ('OPEN','REORDERED','CLOSED')", name="ck_po_shortfalls_status"),
        Index("ix_po_shortfalls_status_created", "status", "created_at"),
        Index("ix_po_shortfalls_supplier_status", "supplier_name_snapshot", "status"),
        Index("ix_po_shortfalls_po_line", "purchase_order_id", "purchase_order_line_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shortfall_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    supplier_response_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("supplier_response_lines.id", ondelete="SET NULL"), nullable=True)
    supplier_name_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier_email_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    ordered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    confirmed_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    shortfall_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=SHORTFALL_OPEN, server_default=SHORTFALL_OPEN)
    reordered_po_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    purchase_order_line: Mapped[PurchaseOrderLine] = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    supplier_response_line: Mapped[SupplierResponseLine | None] = relationship("SupplierResponseLine", foreign_keys=[supplier_response_line_id])
    item: Mapped["Item"] = relationship("Item", foreign_keys=[item_id])
    reordered_po: Mapped[PurchaseOrder | None] = relationship("PurchaseOrder", foreign_keys=[reordered_po_id])

    @property
    def status_label(self) -> str:
        return SHORTFALL_LABELS.get(self.status, self.status.replace("_", " ").title())



class PurchaseOrderCancellationRequest(db.Model):
    __tablename__ = "purchase_order_cancellation_requests"
    __table_args__ = (
        UniqueConstraint("request_ref", name="uq_po_cancellation_requests_ref"),
        UniqueConstraint("purchase_order_id", "request_key", name="uq_po_cancellation_requests_po_key"),
        CheckConstraint("(request_key IS NULL AND payload_sha256 IS NULL) OR (request_key IS NOT NULL AND payload_sha256 IS NOT NULL)", name="ck_po_cancellation_requests_retry_pair"),
        CheckConstraint("cancellation_type IN ('FULL','PARTIAL')", name="ck_po_cancellation_requests_type"),
        CheckConstraint("status IN ('PENDING','APPROVED','PARTIALLY_APPROVED','CANNOT_CANCEL')", name="ck_po_cancellation_requests_status"),
        CheckConstraint("requested_qty > 0", name="ck_po_cancellation_requests_qty_positive"),
        CheckConstraint("btrim(remarks) <> ''", name="ck_po_cancellation_requests_remarks_not_blank"),
        Index("ix_po_cancellation_requests_po_created", "purchase_order_id", "created_at"),
        Index("ix_po_cancellation_requests_line_created", "purchase_order_line_id", "created_at"),
        Index("ix_po_cancellation_requests_status_created", "status", "created_at"),
        Index("ix_po_cancellation_requests_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    request_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    payload_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    cancellation_type: Mapped[str] = mapped_column(String(20), nullable=False)
    requested_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default=CANCEL_REQUEST_PENDING, server_default=CANCEL_REQUEST_PENDING)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", back_populates="cancellation_requests")
    line: Mapped[PurchaseOrderLine | None] = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    requester: Mapped["User | None"] = relationship("User", foreign_keys=[requested_by])
    actions: Mapped[list["PurchaseOrderCancellationAction"]] = relationship(
        "PurchaseOrderCancellationAction", back_populates="request", order_by="PurchaseOrderCancellationAction.created_at"
    )
    request_lines: Mapped[list["PurchaseOrderCancellationRequestLine"]] = relationship(
        "PurchaseOrderCancellationRequestLine", back_populates="request", cascade="all, delete-orphan",
        order_by="PurchaseOrderCancellationRequestLine.id"
    )

    @property
    def status_label(self) -> str:
        return {
            CANCEL_REQUEST_PENDING: "Pending Review",
            CANCEL_REQUEST_APPROVED: "Approved",
            CANCEL_REQUEST_PARTIAL: "Partially Approved",
            CANCEL_REQUEST_REJECTED: "Cannot Cancel",
        }.get(self.status, self.status.replace("_", " ").title())


class PurchaseOrderCancellationRequestLine(db.Model):
    """Normalized Product line inside one requester PCR conversation.

    Legacy PCR rows remain supported through PurchaseOrderCancellationRequest.purchase_order_line_id.
    New multi-product cancellation requests use this child table so one PCR header can contain
    several Products without comma-separated IDs or duplicate request conversations.
    """
    __tablename__ = "purchase_order_cancellation_request_lines"
    __table_args__ = (
        UniqueConstraint("cancellation_request_id", "purchase_order_line_id", name="uq_po_cancel_request_line"),
        CheckConstraint("requested_qty > 0", name="ck_po_cancel_request_lines_qty_positive"),
        CheckConstraint("btrim(remarks) <> ''", name="ck_po_cancel_request_lines_remarks_not_blank"),
        Index("ix_po_cancel_request_lines_request", "cancellation_request_id"),
        Index("ix_po_cancel_request_lines_po_line", "purchase_order_line_id"),
        Index("ix_po_cancel_request_lines_item", "item_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    cancellation_request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("purchase_order_cancellation_requests.id", ondelete="CASCADE"), nullable=False
    )
    purchase_order_line_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False
    )
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    requested_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    request: Mapped[PurchaseOrderCancellationRequest] = relationship(
        "PurchaseOrderCancellationRequest", back_populates="request_lines"
    )
    line: Mapped[PurchaseOrderLine] = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    item: Mapped["Item"] = relationship("Item", foreign_keys=[item_id])


class PurchaseOrderCancellationAction(db.Model):
    __tablename__ = "purchase_order_cancellation_actions"
    __table_args__ = (
        UniqueConstraint("action_ref", name="uq_po_cancellation_actions_ref"),
        CheckConstraint(
            "action_type IN ('APPROVE_FULL','APPROVE_PARTIAL','CANNOT_CANCEL','DIRECT_FULL','DIRECT_PARTIAL')",
            name="ck_po_cancellation_actions_type",
        ),
        CheckConstraint("approved_cancel_qty >= 0", name="ck_po_cancellation_actions_qty_nonnegative"),
        CheckConstraint("btrim(remarks) <> ''", name="ck_po_cancellation_actions_remarks_not_blank"),
        Index("ix_po_cancellation_actions_po_created", "purchase_order_id", "created_at"),
        Index("ix_po_cancellation_actions_line_created", "purchase_order_line_id", "created_at"),
        Index("ix_po_cancellation_actions_request_created", "cancellation_request_id", "created_at"),
        Index("ix_po_cancellation_actions_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    action_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    cancellation_request_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("purchase_order_cancellation_requests.id", ondelete="RESTRICT"), nullable=True
    )
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True)
    action_type: Mapped[str] = mapped_column(String(30), nullable=False)
    approved_cancel_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    performed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    request: Mapped["PurchaseOrderCancellationRequest | None"] = relationship("PurchaseOrderCancellationRequest", back_populates="actions")
    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", back_populates="cancellation_actions")
    line: Mapped[PurchaseOrderLine | None] = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    actor: Mapped["User | None"] = relationship("User", foreign_keys=[performed_by])

    @property
    def action_label(self) -> str:
        return {
            CANCEL_ACTION_APPROVE_FULL: "Full Cancellation Approved",
            CANCEL_ACTION_APPROVE_PARTIAL: "Partial Cancellation Approved",
            CANCEL_ACTION_CANNOT: "Cannot Cancel",
            CANCEL_ACTION_DIRECT_FULL: "Procurement Full Cancellation",
            CANCEL_ACTION_DIRECT_PARTIAL: "Procurement Partial Cancellation",
        }.get(self.action_type, self.action_type.replace("_", " ").title())


class PurchaseOrderReadyEvent(db.Model):
    """Immutable per-line ready quantity event; baseline excludes pre-feature dispatches.

    Only the first event for a PO line records its existing active-dispatch
    baseline. Subsequent dispatch consumption is current dispatched minus that
    baseline; older Shipment/Receipt rows are never rewritten.
    """
    __tablename__ = "purchase_order_ready_events"
    __table_args__ = (
        CheckConstraint("ready_qty_delta != 0", name="ck_po_ready_delta_nonzero"),
        CheckConstraint("legacy_dispatched_baseline >= 0", name="ck_po_ready_baseline_nonnegative"),
        Index("ix_po_ready_line_created", "purchase_order_line_id", "created_at", "id"),
        UniqueConstraint("request_key", name="uq_po_ready_request_key"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    ready_qty_delta: Mapped[int] = mapped_column(BigInteger, nullable=False)
    request_key: Mapped[str] = mapped_column(String(64), nullable=False)
    legacy_dispatched_baseline: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    purchase_order_line: Mapped[PurchaseOrderLine] = relationship("PurchaseOrderLine")
