from __future__ import annotations

from typing import TYPE_CHECKING
from apex_runtime.overlap import stage as rollout_stage
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, query_expression
from sqlalchemy.dialects.postgresql import JSONB

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

if TYPE_CHECKING:
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader, OperationsOrder, OperationsOrderLine

DELIVERY_REQUEST_REVISION = "AWAITING_WAREHOUSE_REVISION"
OFFER_STATUS_CHANGES_REQUESTED = "CHANGES_REQUESTED"

DELIVERY_REQUEST_PENDING = "PENDING"
DELIVERY_REQUEST_PENDING_APPROVAL = "PENDING_DELIVERY_APPROVAL"
DELIVERY_REQUEST_RETURNED = "RETURNED_FOR_EDIT"
DELIVERY_REQUEST_PENDING_WAREHOUSE = "PENDING_WAREHOUSE_REVIEW"
DELIVERY_REQUEST_AWAITING_RESPONSE = "AWAITING_REQUESTER_RESPONSE"
DELIVERY_REQUEST_ACCEPTED = "ACCEPTED"
DELIVERY_REQUEST_REJECTED = "REJECTED"
DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE = "REJECTED_BY_WAREHOUSE"
DELIVERY_REQUEST_EXPIRED = "EXPIRED"
DELIVERY_REQUEST_REVIEW = "REVIEW"
DELIVERY_REQUEST_NOT_DELIVERED = "NOT_DELIVERED"
DELIVERY_REQUEST_CANCELLED = "CANCELLED"
DELIVERY_REQUEST_UNABLE_TO_SUPPLY = "UNABLE_TO_SUPPLY"

REQUEST_MODE_ORIGINAL_ONLY = "ORIGINAL_ONLY"
REQUEST_MODE_REPLACEMENT_ALLOWED = "REPLACEMENT_ALLOWED"
REQUEST_MODE_LABELS = {
    REQUEST_MODE_ORIGINAL_ONLY: "Original Item Only",
    REQUEST_MODE_REPLACEMENT_ALLOWED: "Replacement Allowed",
}

REQUEST_TYPE_PO_DELIVERY = "PO_DELIVERY"
REQUEST_TYPE_PRIVATE = "PRIVATE"
REQUEST_TYPE_CELIAC = "CELIAC"
REQUEST_TYPE_LABELS = {
    REQUEST_TYPE_PO_DELIVERY: "PO Delivery",
    REQUEST_TYPE_PRIVATE: "Private / Cash",
    REQUEST_TYPE_CELIAC: "Celiac",
}

DELIVERY_REQUEST_TERMINAL_STATUSES = frozenset({
    "DELIVERED", "COMPLETED", DELIVERY_REQUEST_REJECTED, DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE,
    "CANCELLED", "RELEASED", "CLOSED", DELIVERY_REQUEST_EXPIRED, DELIVERY_REQUEST_UNABLE_TO_SUPPLY,
    DELIVERY_REQUEST_REVIEW, DELIVERY_REQUEST_NOT_DELIVERED,
})
DELIVERY_REQUEST_STATUS_LABELS = {
    'PENDING_ASN_BOOKING': 'Pending ASN Booking',
    'ASN_EDIT_REQUIRED': 'Edit Required — Direct Delivery',
    'ASN_RESPONDED': 'ASN Response',
    'ASN_DIRECT_SENT': 'Direct Delivery Requested',
    'ASN_DECLINED': 'ASN Request Rejected',
    "DELIVERED": "Delivered",
    "COMPLETED": "Delivered",
    DELIVERY_REQUEST_PENDING_APPROVAL: "Pending Delivery Request Approval",
    DELIVERY_REQUEST_RETURNED: "Returned for Edit",
    DELIVERY_REQUEST_REVISION: "Awaiting Warehouse Revision",
    DELIVERY_REQUEST_PENDING: "Pending Warehouse Review",
    DELIVERY_REQUEST_PENDING_WAREHOUSE: "Pending Warehouse Review",
    DELIVERY_REQUEST_AWAITING_RESPONSE: "Awaiting Sales Approval",
    DELIVERY_REQUEST_ACCEPTED: "Accepted",
    DELIVERY_REQUEST_REJECTED: "Rejected",
    DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE: "Rejected by Warehouse",
    DELIVERY_REQUEST_EXPIRED: "Expired",
    DELIVERY_REQUEST_REVIEW: "Review",
    DELIVERY_REQUEST_NOT_DELIVERED: "Not Delivered",
    DELIVERY_REQUEST_CANCELLED: "Cancelled",
    DELIVERY_REQUEST_UNABLE_TO_SUPPLY: "Unable to Supply",
}

# Role-aware presentation of the same canonical status, not new workflow states.
WAREHOUSE_REQUEST_STATUS_LABELS = {**DELIVERY_REQUEST_STATUS_LABELS,
    DELIVERY_REQUEST_AWAITING_RESPONSE: "Awaiting Sales Approval"}

OFFER_STATUS_AWAITING_RESPONSE = "AWAITING_RESPONSE"
OFFER_STATUS_ACCEPTED = "ACCEPTED"
OFFER_STATUS_REJECTED = "REJECTED"
OFFER_STATUS_EXPIRED = "EXPIRED"
OFFER_STATUS_CANCELLED = "CANCELLED"
OFFER_STATUS_CONVERTED = "CONVERTED_TO_BOOKING"
OFFER_STATUS_UNABLE_TO_SUPPLY = "UNABLE_TO_SUPPLY"

OFFER_LINE_STOCK_PROPOSED = "STOCK_PROPOSED"
OFFER_LINE_UNABLE_TO_SUPPLY = "UNABLE_TO_SUPPLY"
# Temporary response holds end at the requester decision. Accepted PO stock is
# represented by Booking allocations. New Private responses retain their exact
# offer allocations until explicit delivery; the opt-in flag below preserves
# all historical accepted offers without counting converted stock twice.
OFFER_ACTIVE_ALLOCATION_STATUSES = frozenset({OFFER_STATUS_AWAITING_RESPONSE})


def active_offer_stock_predicate():
    """Exact current physical holds, including unaffected stock during revision.

Administrative item removal retires only the selected physical allocations.
Other Items in that same response remain reserved until the existing Warehouse
revision/expiry/cancellation workflow releases or replaces them.
"""
    from sqlalchemy import and_, or_
    return and_(
        DeliveryRequestOfferAllocationLine.inventory_removal_run_id.is_(None),
        or_(active_offer_header_predicate(),
            and_(DeliveryRequestOffer.status == OFFER_STATUS_ACCEPTED,
                 DeliveryRequestOffer.requires_delivery_confirmation.is_(True))),
    )


def active_offer_header_predicate(*, include_expired=False):
    """A live temporary reservation, independent of maintenance latency.

    Expiry processing explicitly includes overdue rows so it can persist their
    terminal state and audit history. Read/validation callers stop counting a
    temporary reservation at its stored deadline even before that job runs.
    Accepted Private holds use their separate indefinite predicate above.
    """
    from sqlalchemy import and_, or_, func
    state = or_(DeliveryRequestOffer.status.in_(tuple(OFFER_ACTIVE_ALLOCATION_STATUSES)),
        and_(DeliveryRequestOffer.status == OFFER_STATUS_CHANGES_REQUESTED,
             DeliveryRequestOffer.inventory_removal_run_id.is_not(None)))
    if include_expired:
        return state
    return and_(state, or_(DeliveryRequestOffer.expires_at.is_(None),
                           DeliveryRequestOffer.expires_at > func.current_timestamp()))


def retained_offer_edit_id(request_row):
    """Own retained stock is reusable only inside this authorized revision.

Callers must have resolved this canonical request through their normal scope
checks. A client-supplied offer ID never chooses stock to exclude from holds.
"""
    offer = request_row.offer
    if (request_row.status == DELIVERY_REQUEST_REVISION and offer is not None
            and offer.status == OFFER_STATUS_CHANGES_REQUESTED
            and offer.inventory_removal_run_id is not None):
        return int(offer.id)
    return None


def _delivery_window_constraint(prefix):
    return (f"({prefix}_mode IS NULL AND {prefix}_from IS NULL AND {prefix}_to IS NULL) OR "
        f"({prefix}_mode IS NOT NULL AND {prefix}_mode IN ('SINGLE','RANGE') "
        f"AND {prefix}_from IS NOT NULL AND {prefix}_to IS NOT NULL AND {prefix}_from <= {prefix}_to "
        f"AND ({prefix}_mode <> 'SINGLE' OR {prefix}_from = {prefix}_to))")


class CeliacHospital(db.Model):
    __tablename__ = 'celiac_hospitals'
    __table_args__ = (
        UniqueConstraint('area_id', 'name_key', name='uq_celiac_hospitals_area_name'),
        Index('ix_celiac_hospitals_active_name', 'is_active', 'name_key', 'id'),
        Index('ix_celiac_hospitals_hospital', 'hospital_id'),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    name = mapped_column(String(300), nullable=False)
    name_key = mapped_column(String(600), nullable=False)
    area_id = mapped_column(BigInteger, ForeignKey("sales_areas.id", ondelete="RESTRICT"), nullable=False)
    hospital_id = mapped_column(BigInteger, ForeignKey('hospitals.id', ondelete='SET NULL'))
    is_active = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by_user_id = mapped_column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    updated_by_user_id = mapped_column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    created_at = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    area = relationship('SalesArea')


class CeliacRequestPOLine(db.Model):
    """Frozen authorized PO membership, including items with no demand for this box."""
    __tablename__ = 'celiac_request_po_lines'
    __table_args__ = (
        UniqueConstraint('delivery_request_id', 'operations_entry_id', name='uq_celiac_request_po_lines_entry'),
        Index('ix_celiac_request_po_lines_entry', 'operations_entry_id'),
        Index('ix_celiac_request_po_lines_item', 'delivery_request_id', 'item_id'),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    delivery_request_id = mapped_column(BigInteger, ForeignKey("delivery_requests.id", ondelete="CASCADE"), nullable=False)
    operations_entry_id = mapped_column(BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)


class WarehouseDeliveryConfirmation(db.Model):
    """A Warehouse reply, independent of inventory and billing."""
    __tablename__ = 'warehouse_delivery_confirmations'
    __table_args__ = (UniqueConstraint('request_id', 'workflow_cycle'),)
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id = mapped_column(BigInteger, ForeignKey('delivery_requests.id'), nullable=False)
    workflow_cycle = mapped_column(BigInteger, nullable=False)
    actor_id = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False)
    actor = relationship("User", lazy="joined")
    confirmed_at = mapped_column(DateTime(timezone=True), nullable=False)
    invoice_number = mapped_column(Text)
    delivery_date = mapped_column(Date)
    remarks = mapped_column(Text)


class DeliveryRequest(db.Model):
    """Normalized warehouse-delivery request.

    The header represents one requester submission. New global requests may span
    multiple Operations POs, so exact source lineage is authoritative on each
    DeliveryRequestLine.operations_entry_id. Legacy single-root columns remain
    nullable for history created by earlier workflow versions.
    """

    __tablename__ = "delivery_requests"

    @property
    def warehouse_confirmation(self):
        if self.status != 'DELIVERED':
            return None
        return db.session.scalar(db.select(WarehouseDeliveryConfirmation).filter_by(
            request_id=self.id, workflow_cycle=self.workflow_cycle))
    __table_args__ = (
        UniqueConstraint("request_ref", name="uq_delivery_requests_ref"),
        CheckConstraint("workflow_cycle >= 1", name="ck_drq_workflow_cycle"),
        Index("ix_drq_action_owner_status", "requested_by_user_id", "status", "id"),
        CheckConstraint(_delivery_window_constraint("requested_delivery"), name="ck_drq_requested_delivery_window"),
        CheckConstraint("request_type IN ('PO_DELIVERY','PRIVATE','CELIAC')", name="ck_delivery_requests_request_type"),
        CheckConstraint(
            "(request_type = 'PRIVATE' AND request_mode IS NULL) OR "
            "(request_type <> 'PRIVATE' AND request_mode IN ('ORIGINAL_ONLY','REPLACEMENT_ALLOWED'))",
            name="ck_delivery_requests_request_mode",
        ),
        CheckConstraint(
            "request_type <> 'PRIVATE' OR (source_order_id IS NULL AND operations_order_id IS NULL)",
            name="ck_delivery_requests_private_no_order_root",
        ),
        CheckConstraint("box_size IS NULL OR (request_type = 'CELIAC' AND box_size IN ('BIG_BOX','SMALL_BOX'))", name="ck_delivery_requests_box_size"),
        CheckConstraint("celiac_calculation_snapshot IS NULL OR (request_type = 'CELIAC' AND number_of_breads IS NOT NULL AND jsonb_typeof(celiac_calculation_snapshot) = 'object')", name="ck_drq_celiac_snapshot"),
        CheckConstraint(
            "(status = 'REJECTED_BY_WAREHOUSE' AND warehouse_rejected_by_user_id IS NOT NULL "
            "AND warehouse_rejected_at IS NOT NULL AND warehouse_rejection_reason IS NOT NULL "
            "AND length(btrim(warehouse_rejection_reason)) > 0) "
            "OR (status <> 'REJECTED_BY_WAREHOUSE' AND warehouse_rejected_by_user_id IS NULL "
            "AND warehouse_rejected_at IS NULL AND warehouse_rejection_reason IS NULL)",
            name="ck_delivery_requests_warehouse_rejection",
        ),
        Index("ix_delivery_requests_type_created", "request_type", "created_at", "id"),
        Index("ix_delivery_requests_source_order_created", "source_order_id", "created_at", "id"),
        Index("ix_delivery_requests_operations_order_created", "operations_order_id", "created_at", "id"),
        Index("ix_delivery_requests_requester_created", "requested_by_user_id", "created_at", "id"),
        Index("ix_delivery_requests_status_created", "status", "created_at", "id"),
        Index("ix_delivery_requests_celiac_area_created", "celiac_area_id", "created_at", "id"),
        UniqueConstraint("requested_by_user_id", "celiac_submission_key", name="uq_delivery_requests_celiac_submission"),
        CheckConstraint(
            "request_type <> 'CELIAC' OR (celiac_area_id IS NOT NULL AND hospital_name IS NOT NULL "
            "AND length(btrim(hospital_name)) > 0 AND number_of_meals IS NOT NULL AND number_of_meals >= 0 "
            "AND (number_of_breads IS NULL OR number_of_breads >= 0) "
            "AND (number_of_meals > 0 OR COALESCE(number_of_breads, 0) > 0 OR celiac_note_id IS NOT NULL) "
            "AND replacement_allowed IS NOT NULL AND celiac_submission_key IS NOT NULL "
            "AND ((replacement_allowed AND request_mode = 'REPLACEMENT_ALLOWED') "
            "OR (NOT replacement_allowed AND request_mode = 'ORIGINAL_ONLY')))",
            name="ck_delivery_requests_celiac_fields",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    source_order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True
    )
    operations_order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=True
    )
    requested_by_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DELIVERY_REQUEST_PENDING_WAREHOUSE, server_default=DELIVERY_REQUEST_PENDING_WAREHOUSE
    )
    # A reopened request keeps its identity while starting a fresh approval and
    # stock-response cycle. Old responses remain historical, never active holds.
    workflow_cycle: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    # Historical exemptions and original ASN intake are explicit exceptions.
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    request_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default=REQUEST_TYPE_PO_DELIVERY, server_default=REQUEST_TYPE_PO_DELIVERY
    )
    request_mode: Mapped[str | None] = mapped_column(
        String(32), nullable=True, default=None
    )
    celiac_area_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sales_areas.id", ondelete="RESTRICT"), nullable=True
    )
    if rollout_stage() == "bridge":
        # The compatibility process must also work on the preceding schema.
        celiac_hospital_id = celiac_internal_po = None
    else:
        celiac_hospital_id: Mapped[int | None] = mapped_column(
            BigInteger, ForeignKey("celiac_hospitals.id", ondelete="RESTRICT"), nullable=True)
        celiac_internal_po: Mapped[str | None] = mapped_column(String(180), nullable=True)
    if rollout_stage() == "bridge":
        celiac_note_id = None
    else:
        celiac_note_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("celiac_notes.id", ondelete="RESTRICT"), nullable=True)

    @property
    def delivery_source(self):
        if not self.is_celiac:
            return None
        return 'NOTE' if self.celiac_note_id or (self.celiac_calculation_snapshot or {}).get('source')=='NOTE' else 'INVOICE'

    @property
    def celiac_note_reference(self):
        return (self.celiac_calculation_snapshot or {}).get('note_reference') if self.celiac_note_id else None

    hospital_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Explicit destination delivery point. Legacy NULL is unknown; it must never
    # be replaced with an Inventory source rack, hospital or area.
    delivery_location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    number_of_meals: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # NULL is historical information that was never collected, not zero breads.
    number_of_breads: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Applied source values are embedded in the permanent request; every
    # authorized revision is retained by its existing approval/audit identities.
    # No master edit or Warehouse stock action may replace this snapshot.
    celiac_calculation_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    box_size: Mapped[str | None] = mapped_column(String(16), nullable=True)
    replacement_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    celiac_submission_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Legacy NULL timing is retained. New creation services require an explicit
    # date/window; original requester identity/time use the existing header.
    requested_delivery_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    requested_delivery_from: Mapped[object | None] = mapped_column(Date, nullable=True)
    requested_delivery_to: Mapped[object | None] = mapped_column(Date, nullable=True)
    celiac_area = relationship("SalesArea")
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    cancelled_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Direct Warehouse rejection is separate from first-stage rejection,
    # requester rejection of an offer, and the Unable to Supply response.
    warehouse_rejected_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    warehouse_rejected_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    warehouse_rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    # Legacy relationship retained for already-created Procurement-rooted rows.
    source_order: Mapped["PurchaseOrder"] = relationship("PurchaseOrder")
    operations_order: Mapped["OperationsOrder"] = relationship("OperationsOrder")
    requested_by: Mapped["User"] = relationship("User", foreign_keys=[requested_by_user_id])
    cancelled_by: Mapped["User"] = relationship("User", foreign_keys=[cancelled_by_user_id])
    warehouse_rejected_by: Mapped["User"] = relationship("User", foreign_keys=[warehouse_rejected_by_user_id])
    booking_header: Mapped["OperationsBookingHeader"] = relationship(
        "OperationsBookingHeader", back_populates="source_delivery_request", uselist=False, passive_deletes=True
    )
    lines: Mapped[list["DeliveryRequestLine"]] = relationship(
        "DeliveryRequestLine",
        back_populates="delivery_request",
        cascade="all, delete-orphan",
        order_by="DeliveryRequestLine.id",
    )
    offer: Mapped["DeliveryRequestOffer"] = relationship(
        "DeliveryRequestOffer", uselist=False, viewonly=True,
        primaryjoin="and_(DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id, DeliveryRequest.workflow_cycle == DeliveryRequestOffer.workflow_cycle)"
    )
    approval = relationship("DeliveryRequestApproval", back_populates="delivery_request", uselist=False,
                            passive_deletes=True)

    # Query-only lifecycle projection; no database column or migration.
    lifecycle_status = query_expression()
    asn_task = relationship('AsnTask', viewonly=True, uselist=False,
        primaryjoin="and_(DeliveryRequest.id == AsnTask.request_id, DeliveryRequest.workflow_cycle == AsnTask.cycle)")

    @property
    def status_label(self) -> str:
        return DELIVERY_REQUEST_STATUS_LABELS.get(self.status, str(self.status or "").replace("_", " ").title())

    @property
    def warehouse_status_label(self) -> str:
        return WAREHOUSE_REQUEST_STATUS_LABELS.get(self.status, self.status_label)

    @property
    def request_mode_label(self) -> str:
        if self.is_private and self.request_mode is None:
            if self.replacement_allowed is None:
                return "—"
            return REQUEST_MODE_LABELS[REQUEST_MODE_REPLACEMENT_ALLOWED if self.replacement_allowed else REQUEST_MODE_ORIGINAL_ONLY]
        return REQUEST_MODE_LABELS.get(self.request_mode, str(self.request_mode or "").replace("_", " ").title())

    @property
    def effective_replacement_allowed(self) -> bool:
        """Preserve legacy Private policy; new requests record an explicit choice."""
        if self.is_private:
            return self.replacement_allowed is not False
        return self.request_mode == REQUEST_MODE_REPLACEMENT_ALLOWED

    @property
    def replacement_allowed_label(self) -> str:
        if self.is_private and self.replacement_allowed is None:
            return "Not recorded (legacy)"
        return "Yes" if self.effective_replacement_allowed else "No"

    @property
    def request_type_label(self) -> str:
        if self.is_po_delivery and self.asn_task and self.asn_task.source == 'REQUEST':
            return 'ASN Request'
        return REQUEST_TYPE_LABELS.get(self.request_type, str(self.request_type or "").replace("_", " ").title())

    @property
    def is_private(self) -> bool:
        return self.request_type == REQUEST_TYPE_PRIVATE

    @property
    def is_po_delivery(self) -> bool:
        return self.request_type == REQUEST_TYPE_PO_DELIVERY

    @property
    def is_celiac(self) -> bool:
        return self.request_type == REQUEST_TYPE_CELIAC

    @property
    def box_size_label(self) -> str:
        return {"BIG_BOX": "Big Box", "SMALL_BOX": "Small Box"}.get(self.box_size, "Not recorded — requester correction required")

    @property
    def celiac_area_name(self) -> str:
        return self.celiac_area.name if self.celiac_area is not None else "—"

    @property
    def po_references(self) -> list[str]:
        values: list[str] = []
        for row in self.lines:
            line = row.operations_entry
            if line is not None and line.order is not None:
                value = str(line.order.external_po_number or "").strip()
                if value and value not in values:
                    values.append(value)
        if not values and self.operations_order is not None:
            value = str(self.operations_order.external_po_number or "").strip()
            if value:
                values.append(value)
        if not values and self.source_order is not None:
            value = str(self.source_order.po_ref or "").strip()
            if value:
                values.append(value)
        return values

    @property
    def po_count(self) -> int:
        return len(self.po_references)

    @property
    def order_reference(self) -> str:
        values = self.po_references
        if not values:
            return "—"
        if len(values) == 1:
            return values[0]
        return f"{len(values)} POs"

    @property
    def total_requested_qty(self) -> int:
        return sum(max(0, int(line.requested_qty or 0)) for line in self.lines)

    @property
    def salesman_display(self) -> str:
        if self.is_private:
            return getattr(self.requested_by, "username", None) or "—"
        values: list[str] = []
        for row in self.lines:
            line = row.operations_entry
            if line is not None and str(line.med_rep or "").strip() and str(line.med_rep).strip() not in values:
                values.append(str(line.med_rep).strip())
        return ", ".join(values) if values else "—"

    @property
    def supervisor_display(self) -> str:
        values: list[str] = []
        for row in self.lines:
            line = row.operations_entry
            if line is not None and str(line.supervisor or "").strip() and str(line.supervisor).strip() not in values:
                values.append(str(line.supervisor).strip())
        return ", ".join(values) if values else "—"


class DeliveryRequestLine(db.Model):
    """Exact requested quantity against one source business line.

    New rows use operations_entry_id. source_order_line_id remains nullable only
    to preserve any earlier Procurement-rooted history.
    """

    __tablename__ = "delivery_request_lines"
    __table_args__ = (
        UniqueConstraint("delivery_request_id", "source_order_line_id", name="uq_delivery_request_lines_request_source_line"),
        UniqueConstraint("delivery_request_id", "operations_entry_id", name="uq_delivery_request_lines_request_operations_entry"),
        CheckConstraint("requested_qty > 0", name="ck_delivery_request_lines_qty_positive"),
        CheckConstraint("celiac_item_category IS NULL OR celiac_item_category IN ('BREAD','MEALS')", name="ck_drql_celiac_category"),
        CheckConstraint("celiac_number_of_breads IS NULL OR celiac_number_of_breads >= 0", name="ck_drql_celiac_breads"),
        CheckConstraint("celiac_number_of_meals IS NULL OR celiac_number_of_meals >= 0", name="ck_drql_celiac_meals"),
        Index("ix_delivery_request_lines_request", "delivery_request_id", "id"),
        Index("ix_delivery_request_lines_source_line", "source_order_line_id", "id"),
        Index("ix_delivery_request_lines_operations_entry", "operations_entry_id", "id"),
        Index("ix_delivery_request_lines_operations_entry_status", "operations_entry_id", "status", "id"),
        Index("ix_delivery_request_lines_item", "item_id", "id"),
        Index("ix_delivery_request_lines_status", "status", "id"),
    )

    # Explicit per-line Warehouse decision; null identifies untouched history.
    warehouse_replacement_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    delivery_request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("delivery_requests.id", ondelete="CASCADE"), nullable=False
    )
    source_order_line_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True
    )
    operations_entry_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=True
    )
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    requested_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    celiac_denomination_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("celiac_item_denominations.id", ondelete="RESTRICT"), nullable=True)
    celiac_denomination: Mapped[Decimal | None] = mapped_column(Numeric(25, 6), nullable=True)
    celiac_denomination_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    celiac_uom: Mapped[str | None] = mapped_column(String(24), nullable=True)
    celiac_item_category: Mapped[str | None] = mapped_column(String(8), nullable=True)
    celiac_number_of_breads: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    celiac_number_of_meals: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DELIVERY_REQUEST_PENDING, server_default=DELIVERY_REQUEST_PENDING
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    delivery_request: Mapped[DeliveryRequest] = relationship("DeliveryRequest", back_populates="lines")
    source_order_line: Mapped["PurchaseOrderLine"] = relationship("PurchaseOrderLine")
    operations_entry: Mapped["OperationsOrderLine"] = relationship("OperationsOrderLine")
    item: Mapped["Item"] = relationship("Item")

    @property
    def status_label(self) -> str:
        return DELIVERY_REQUEST_STATUS_LABELS.get(self.status, str(self.status or "").replace("_", " ").title())

class DeliveryRequestOffer(db.Model):
    """One Warehouse stock proposal for a normalized Delivery Request.

    This is intentionally a minimal Delivery-Request-specific allocation header
    because OperationsBatchAllocation is structurally booking-only. Exact stock
    rows still participate in the single canonical Inventory availability formula.
    """

    __tablename__ = "delivery_request_offers"
    __table_args__ = (
        UniqueConstraint("offer_ref", name="uq_delivery_request_offers_ref"),
        CheckConstraint("workflow_cycle >= 1", name="ck_drq_offer_workflow_cycle"),
        UniqueConstraint("delivery_request_id", "workflow_cycle", name="uq_delivery_request_offers_request_cycle"),
        CheckConstraint(_delivery_window_constraint("requested_delivery"), name="ck_dro_requested_delivery_window"),
        CheckConstraint(_delivery_window_constraint("confirmed_delivery"), name="ck_dro_confirmed_delivery_window"),
        CheckConstraint(
            "(delivery_confirmation_choice IS NULL AND confirmed_delivery_mode IS NULL "
            "AND delivery_confirmed_by_user_id IS NULL AND delivery_confirmed_at IS NULL AND delivery_change_reason IS NULL) OR "
            "(delivery_confirmation_choice IS NOT NULL AND confirmed_delivery_mode IS NOT NULL "
            "AND delivery_confirmed_by_user_id IS NOT NULL AND delivery_confirmed_at IS NOT NULL AND "
            "((delivery_confirmation_choice = 'CHANGE' AND delivery_change_reason IS NOT NULL AND length(btrim(delivery_change_reason)) > 0) OR "
            "(delivery_confirmation_choice = 'CONFIRM' AND requested_delivery_mode IS NOT NULL "
            "AND requested_delivery_mode = confirmed_delivery_mode AND requested_delivery_from = confirmed_delivery_from "
            "AND requested_delivery_to = confirmed_delivery_to AND delivery_change_reason IS NULL)))",
            name="ck_dro_delivery_confirmation",
        ),
        CheckConstraint(
            "status IN ('AWAITING_RESPONSE','ACCEPTED','REJECTED','EXPIRED','CANCELLED','CONVERTED_TO_BOOKING','UNABLE_TO_SUPPLY','CHANGES_REQUESTED')",
            name="ck_delivery_request_offers_status",
        ),
        Index("ix_delivery_request_offers_status_expiry", "status", "expires_at", "id"),
        Index("ix_drq_offers_confirmed_end", "status", "confirmed_delivery_to", "id"),
        Index("ix_delivery_request_offers_request", "delivery_request_id", "id"),
    )

    # Only the new pool-backed workflow opts in; legacy responses keep their rules.
    shared_asn: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    celiac_holding_response: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    inventory_removal_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("admin_inventory_removal_runs.id", ondelete="RESTRICT"), nullable=True, index=True)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    offer_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    workflow_cycle: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    change_request_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivery_request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("delivery_requests.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=OFFER_STATUS_AWAITING_RESPONSE, server_default=OFFER_STATUS_AWAITING_RESPONSE
    )
    # Only new Private/Cash submissions opt in. Explicit Delivered consumes the
    # accepted sources and clears this flag in the same stock transaction.
    requires_delivery_confirmation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    response_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    responded_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    responded_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    warehouse_reply_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Snapshot the request and the explicit Warehouse proposal separately.
    requested_delivery_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    requested_delivery_from: Mapped[object | None] = mapped_column(Date, nullable=True)
    requested_delivery_to: Mapped[object | None] = mapped_column(Date, nullable=True)
    confirmed_delivery_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    confirmed_delivery_from: Mapped[object | None] = mapped_column(Date, nullable=True)
    confirmed_delivery_to: Mapped[object | None] = mapped_column(Date, nullable=True)
    delivery_confirmation_choice: Mapped[str | None] = mapped_column(String(8), nullable=True)
    delivery_change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivery_confirmed_by_user_id: Mapped[int | None] = mapped_column(BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    delivery_confirmed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    delivery_request: Mapped[DeliveryRequest] = relationship("DeliveryRequest")
    creator = relationship("User", foreign_keys=[created_by_user_id])
    responder = relationship("User", foreign_keys=[responded_by_user_id])
    lines: Mapped[list["DeliveryRequestOfferLine"]] = relationship(
        "DeliveryRequestOfferLine", back_populates="offer", cascade="all, delete-orphan", order_by="DeliveryRequestOfferLine.id"
    )

    @property
    def status_label(self) -> str:
        return {
            OFFER_STATUS_AWAITING_RESPONSE: "Awaiting Sales Approval",
            OFFER_STATUS_CHANGES_REQUESTED: "Changes Requested",
            OFFER_STATUS_ACCEPTED: "Accepted",
            OFFER_STATUS_REJECTED: "Rejected",
            OFFER_STATUS_EXPIRED: "Expired",
            OFFER_STATUS_CANCELLED: "Cancelled",
            OFFER_STATUS_CONVERTED: "Accepted",
            OFFER_STATUS_UNABLE_TO_SUPPLY: "Unable to Supply",
        }.get(self.status, str(self.status or "").replace("_", " ").title())

    @property
    def total_proposed_qty(self) -> int:
        """Original PO business quantity covered by positive stock proposals."""
        return sum(max(0, int(row.original_qty_consumed or row.proposed_qty or 0)) for row in self.lines if row.disposition == OFFER_LINE_STOCK_PROPOSED)

    @property
    def total_actual_fulfillment_qty(self) -> int:
        """Physical actual-item quantity held by the Warehouse proposal."""
        return sum(max(0, int(row.actual_fulfillment_qty or 0)) for row in self.lines if row.disposition == OFFER_LINE_STOCK_PROPOSED)

    @property
    def has_stock_proposal(self) -> bool:
        return any(row.disposition == OFFER_LINE_STOCK_PROPOSED for row in self.lines)

    @property
    def has_replacement(self) -> bool:
        """Whether any persisted physical fulfillment Item differs from the PO Item."""
        return any(row.has_actual_replacement for row in self.lines if row.disposition == OFFER_LINE_STOCK_PROPOSED)

    @property
    def is_exact_match_response(self) -> bool:
        """Deterministic persisted exact-match test for requester/history UI.

        Exact match means every request line received stock, actual Item identity
        equals the requested Item, and original/business Qty equals requested Qty.
        """
        from .delivery_timing import delivery_timing_changed
        if delivery_timing_changed(self):
            return False
        rows = list(self.lines)
        if not rows or self.delivery_request is None:
            return False
        request_lines = list(self.delivery_request.lines)
        if len(rows) != len(request_lines):
            return False
        request_by_id = {int(row.id): row for row in request_lines}
        seen: set[int] = set()
        for row in rows:
            if row.preparation_method == "REPLACEMENT":
                return False
            if row.disposition != OFFER_LINE_STOCK_PROPOSED:
                return False
            request_line_id = int(row.delivery_request_line_id)
            request_line = request_by_id.get(request_line_id)
            if request_line is None or request_line_id in seen:
                return False
            seen.add(request_line_id)
            if request_line.operations_entry_id is not None:
                source = request_line.operations_entry
                if source is None or int(source.item_id or 0) != int(request_line.item_id):
                    return False
            if row.actual_item_id is not None and int(row.actual_item_id) != int(request_line.item_id):
                return False
            if int(row.actual_fulfillment_qty or 0) != int(request_line.requested_qty or 0):
                return False
            if any(int(allocation.allocated_qty or 0) <= 0 or allocation.inventory_receipt is None
                   for allocation in row.allocation_lines):
                return False
            groups = row.fulfillment_groups
            if len(groups) != 1 or int(groups[0]["item_id"]) != int(request_line.item_id):
                return False
            if int(groups[0]["quantity"]) != int(row.original_qty_consumed or row.proposed_qty or 0):
                return False
            if int(row.original_qty_consumed or row.proposed_qty or 0) != int(request_line.requested_qty or 0):
                return False
        return seen == set(request_by_id)

    @property
    def is_auto_approved(self) -> bool:
        # Manual requester acceptance retains its original response deadline.
        # Auto exact-match conversion explicitly clears expires_at in the same
        # transaction, giving us a persisted distinction without another status.
        return (
            self.status in {OFFER_STATUS_ACCEPTED, OFFER_STATUS_CONVERTED}
            and self.expires_at is None
            and not self.shared_asn
            and self.is_exact_match_response
        )


class DeliveryRequestOfferLine(db.Model):
    __tablename__ = "delivery_request_offer_lines"
    __table_args__ = (
        UniqueConstraint("offer_id", "delivery_request_line_id", name="uq_dr_offer_lines_offer_request_line"),
        CheckConstraint("preparation_method IS NULL OR preparation_method IN ('ORIGINAL','REPLACEMENT')", name="ck_dr_offer_lines_preparation_method"),
        CheckConstraint("proposed_qty >= 0", name="ck_dr_offer_lines_qty_nonnegative"),
        CheckConstraint("original_qty_consumed >= 0", name="ck_dr_offer_lines_original_qty_nonnegative"),
        CheckConstraint("delivered_coverage_qty >= 0 AND delivered_coverage_qty <= original_qty_consumed", name="ck_dr_offer_lines_delivery_progress"),
        CheckConstraint("actual_fulfillment_qty >= 0", name="ck_dr_offer_lines_actual_qty_nonnegative"),
        CheckConstraint("proposed_qty = original_qty_consumed", name="ck_dr_offer_lines_qty_identity"),
        CheckConstraint("disposition IN ('STOCK_PROPOSED','UNABLE_TO_SUPPLY','SUGGESTED')", name="ck_dr_offer_lines_disposition"),
        CheckConstraint(
            "(disposition = 'STOCK_PROPOSED' AND original_qty_consumed > 0 AND ((fulfillment_owner_line_id IS NULL AND actual_fulfillment_qty > 0) OR (fulfillment_owner_line_id IS NOT NULL AND actual_fulfillment_qty = 0 AND actual_item_id IS NULL)) AND unable_remark IS NULL) OR "
            "(disposition = 'UNABLE_TO_SUPPLY' AND fulfillment_owner_line_id IS NULL AND actual_item_id IS NULL AND proposed_qty = 0 AND original_qty_consumed = 0 AND actual_fulfillment_qty = 0 AND unable_remark IS NOT NULL AND length(trim(unable_remark)) > 0) OR "
            "(disposition = 'SUGGESTED' AND fulfillment_owner_line_id IS NULL AND replacement_group_id IS NULL AND actual_item_id IS NULL AND proposed_qty = 0 AND original_qty_consumed = 0 AND actual_fulfillment_qty = 0 AND unable_remark IS NULL)",
            name="ck_dr_offer_lines_disposition_values",
        ),
        CheckConstraint("fulfillment_owner_line_id IS NULL OR fulfillment_owner_line_id <> id", name="ck_dr_offer_owner_not_self"),
        Index("ix_dr_offer_lines_request_line", "delivery_request_line_id", "id"),
        Index("ix_dr_offer_lines_actual_item", "actual_item_id", "id"),
        Index("ix_dr_offer_lines_disposition", "disposition", "id"),
    )

    celiac_replacement_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    offer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("delivery_request_offers.id", ondelete="CASCADE"), nullable=False
    )
    delivery_request_line_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("delivery_request_lines.id", ondelete="RESTRICT"), nullable=False
    )
    # NULL retains the interpretation of all historical Original/Alternative/Mixed responses.
    preparation_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    disposition: Mapped[str] = mapped_column(String(24), nullable=False, default=OFFER_LINE_STOCK_PROPOSED, server_default=OFFER_LINE_STOCK_PROPOSED)
    actual_item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=True)
    # proposed_qty is retained as the historical/business quantity name used by
    # existing reports. It is explicitly identical to original_qty_consumed.
    proposed_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    original_qty_consumed: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    delivered_coverage_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    actual_fulfillment_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    replacement_group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("delivery_replacement_groups.id", ondelete="RESTRICT"), nullable=True, index=True)
    replacement_group = relationship("DeliveryReplacementGroup", foreign_keys=[replacement_group_id])
    fulfillment_owner_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("delivery_request_offer_lines.id", ondelete="RESTRICT"), nullable=True, index=True)
    fulfillment_owner_line = relationship("DeliveryRequestOfferLine", remote_side="DeliveryRequestOfferLine.id", foreign_keys=[fulfillment_owner_line_id])
    unable_remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    offer: Mapped[DeliveryRequestOffer] = relationship("DeliveryRequestOffer", back_populates="lines")
    request_line: Mapped[DeliveryRequestLine] = relationship("DeliveryRequestLine")
    actual_item = relationship("Item", foreign_keys=[actual_item_id])

    @property
    def fulfillment_groups(self) -> list[dict]:
        """Keep the recorded single-product decision and all physical receipt FKs.

        A source can have a different master code. Reading an old response must
        never regroup it according to today's item names.
        """
        original = (self.actual_item_id and self.preparation_method != 'REPLACEMENT'
                    and self.request_line and self.request_line.item_id == self.actual_item_id)
        groups: dict[int, dict] = {}
        for allocation in self.allocation_lines:
            receipt = allocation.inventory_receipt
            if receipt is None:
                continue
            item_id = int(self.actual_item_id if original else receipt.item_id)
            group = groups.setdefault(item_id, {
                "item_id": item_id,
                "item": self.request_line.item if original else getattr(receipt, "item", None),
                "quantity": 0,
                "allocations": [],
            })
            group["quantity"] += int(allocation.allocated_qty or 0)
            group["allocations"].append(allocation)
        return list(groups.values())

    @property
    def actual_item_ids(self) -> tuple[int, ...]:
        return tuple(int(group["item_id"]) for group in self.fulfillment_groups)

    @property
    def has_actual_replacement(self) -> bool:
        request_line = self.request_line
        if request_line is None:
            return False
        original_item_id = int(request_line.item_id)
        return self.preparation_method == "REPLACEMENT" or any(int(group["item_id"]) != original_item_id for group in self.fulfillment_groups)

    @property
    def is_normal_original_fulfillment(self) -> bool:
        request_line = self.request_line
        groups = self.fulfillment_groups
        return bool(
            request_line is not None
            and self.preparation_method != "REPLACEMENT"
            and len(groups) == 1
            and int(groups[0]["item_id"]) == int(request_line.item_id)
        )

    @property
    def is_unable_to_supply(self) -> bool:
        return self.disposition == OFFER_LINE_UNABLE_TO_SUPPLY

    @property
    def is_stock_proposed(self) -> bool:
        return self.disposition == OFFER_LINE_STOCK_PROPOSED

    allocation_lines: Mapped[list["DeliveryRequestOfferAllocationLine"]] = relationship(
        "DeliveryRequestOfferAllocationLine", back_populates="offer_line", cascade="all, delete-orphan", order_by="DeliveryRequestOfferAllocationLine.id"
    )


class DeliveryRequestOfferAllocationLine(db.Model):
    __tablename__ = "delivery_request_offer_allocation_lines"
    __table_args__ = (
        UniqueConstraint("offer_line_id", "inventory_allocation_id", name="uq_dr_offer_alloc_line_source"),
        CheckConstraint("allocated_qty >= 0", name="ck_dr_offer_alloc_lines_qty_positive"),
        CheckConstraint("issued_qty >= 0 AND issued_qty <= allocated_qty", name="ck_dr_offer_alloc_lines_issued"),
        Index("ix_dr_offer_alloc_lines_offer_line", "offer_line_id", "id"),
        Index("ix_dr_offer_alloc_lines_inventory_allocation", "inventory_allocation_id", "id"),
        Index("ix_dr_offer_alloc_lines_inventory_receipt", "inventory_receipt_id", "id"),
        Index("ix_dr_offer_alloc_lines_location", "location_id", "id"),
    )

    inventory_removal_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("admin_inventory_removal_runs.id", ondelete="RESTRICT"), nullable=True, index=True)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    offer_line_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("delivery_request_offer_lines.id", ondelete="CASCADE"), nullable=False
    )
    inventory_receipt_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False
    )
    inventory_allocation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False
    )
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    allocated_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issued_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    offer_line: Mapped[DeliveryRequestOfferLine] = relationship("DeliveryRequestOfferLine", back_populates="allocation_lines")
    inventory_receipt = relationship("InventoryReceipt")
    inventory_allocation = relationship("InventoryReceiptLocation")
    location = relationship("Location")


def current_cycle_offer(request_row):
    """The active-cycle response; earlier cycles remain available in history."""
    row = getattr(request_row, "request", request_row)
    offer = getattr(row, "offer", None)
    if offer is None:
        return None
    return offer if int(getattr(offer, "workflow_cycle", 1) or 1) == int(getattr(row, "workflow_cycle", 1) or 1) else None


class DeliveryRequestReopening(db.Model):
    """Append-only rejection/reopening evidence on the original request ID."""
    __tablename__ = "delivery_request_reopenings"
    __table_args__ = (
        UniqueConstraint("reopen_ref", name="uq_drq_reopening_ref"),
        UniqueConstraint("delivery_request_id", "workflow_cycle", name="uq_drq_reopening_cycle"),
        UniqueConstraint("audit_event_id", name="uq_drq_reopening_audit"),
        CheckConstraint("workflow_cycle > 1", name="ck_drq_reopening_cycle"),
        CheckConstraint("previous_status IN ('REJECTED','REJECTED_BY_WAREHOUSE','REVIEW','NOT_DELIVERED')", name="ck_drq_reopening_previous_status"),
        CheckConstraint("new_status IN ('PENDING_DELIVERY_APPROVAL','PENDING_ASN_BOOKING')", name="ck_drq_reopening_new_status"),
        CheckConstraint("length(btrim(reason)) > 0", name="ck_drq_reopening_reason"),
        Index("ix_drq_reopening_request_created", "delivery_request_id", "created_at", "id"),
        Index("ix_drq_reopening_ref", "reopen_ref"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reopen_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    delivery_request_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("delivery_requests.id", ondelete="RESTRICT"), nullable=False)
    workflow_cycle: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_status: Mapped[str] = mapped_column(String(32), nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_rejection_reason: Mapped[str | None] = mapped_column(Text)
    previous_offer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("delivery_request_offers.id", ondelete="RESTRICT"))
    previous_offer_version: Mapped[int | None] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    audit_event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("audit_events.id", ondelete="RESTRICT"), nullable=False)
    previous_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    actor = relationship("User")
    request = relationship("DeliveryRequest")



class CeliacResponsePreparation(db.Model):
    """Durable response preparation; quantities remain in the canonical Holding ledger."""
    __tablename__ = "celiac_response_preparations"
    __table_args__ = (
        UniqueConstraint("delivery_request_id", "workflow_cycle", name="uq_celiac_prep_request_cycle"),
        CheckConstraint("workflow_cycle >= 1 AND version >= 1", name="ck_celiac_prep_version"),
        CheckConstraint("status IN ('PREPARING','SUBMITTED','ACCEPTED','RELEASED')", name="ck_celiac_prep_status"),
        Index("ix_celiac_prep_offer", "offer_id", "id"),
        Index("ix_celiac_prep_status_request", "status", "delivery_request_id", "workflow_cycle"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    delivery_request_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("delivery_requests.id", ondelete="RESTRICT"), nullable=False)
    workflow_cycle: Mapped[int] = mapped_column(BigInteger, nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PREPARING", server_default="PREPARING")
    offer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("delivery_request_offers.id", ondelete="RESTRICT"))
    state: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    updated_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    request = relationship("DeliveryRequest")
    offer = relationship("DeliveryRequestOffer")
    allocations: Mapped[list["CeliacResponseAllocation"]] = relationship(
        "CeliacResponseAllocation", back_populates="preparation", foreign_keys="CeliacResponseAllocation.preparation_id")


class CeliacResponseAllocation(db.Model):
    """Exact claim on an existing pool position, retained after release or staging.

    One confirmed item addition may span several positions. Its first row is the
    permanent group anchor and carries original coverage once, never per batch.
    """
    __tablename__ = "celiac_response_allocations"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND covered_qty >= 0", name="ck_celiac_claim_qty"),
        CheckConstraint("selection_method IN ('FEFO','MANUAL')", name="ck_celiac_claim_method"),
        Index("ix_celiac_claim_prep_live", "preparation_id", "released_at", "id"),
        Index("ix_celiac_claim_position_live", "holding_position_id", "released_at", "preparation_id"),
        Index("ix_celiac_claim_anchor", "group_anchor_id", "id"),
        Index("ix_celiac_claim_offer_allocation", "offer_allocation_id", "id"),
        Index("ix_celiac_claim_request_line", "request_line_id", "id"),
        Index("ix_celiac_claim_inventory", "inventory_allocation_id", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    preparation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("celiac_response_preparations.id", ondelete="RESTRICT"), nullable=False)
    group_anchor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("celiac_response_allocations.id", ondelete="RESTRICT"))
    request_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("delivery_request_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    holding_position_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouse_stock_holding_positions.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    inventory_allocation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    offer_allocation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("delivery_request_offer_allocation_lines.id", ondelete="SET NULL"))
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    covered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    selection_method: Mapped[str] = mapped_column(String(8), nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    released_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    released_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"))
    release_reason: Mapped[str | None] = mapped_column(Text)
    preparation: Mapped[CeliacResponsePreparation] = relationship("CeliacResponsePreparation", back_populates="allocations", foreign_keys=[preparation_id])
    item = relationship("Item")
    request_line = relationship("DeliveryRequestLine")

from .coordinator_models import AsnTask, AsnResult
