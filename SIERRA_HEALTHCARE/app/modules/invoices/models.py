from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy import case, func
from sqlalchemy.dialects.postgresql import JSONB

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

if TYPE_CHECKING:
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine


INVOICE_STATUS_ACTIVE = "ACTIVE"
INVOICE_STATUS_CANCELLED = "CANCELLED"


class Invoice(db.Model):
    """One external/business invoice header.

    ``invoice_number_norm`` reserves the business number while the invoice is
    not deleted. Historical deleted records retain their original number and
    permanent ID; a reused number always belongs to a separate new invoice.
    """

    __tablename__ = "invoices"
    __table_args__ = (
        Index("uq_invoices_number_norm", "invoice_number_norm", unique=True,
            postgresql_where=text('is_deleted IS FALSE')),
        UniqueConstraint("deletion_reference", name="uq_invoices_deletion_reference"),
        CheckConstraint("(is_deleted IS FALSE AND deleted_at IS NULL AND deleted_by_user_id IS NULL "
            "AND deleted_by_name IS NULL AND deletion_reason IS NULL AND deletion_reference IS NULL "
            "AND deletion_request_key IS NULL) OR (is_deleted IS TRUE AND status = 'CANCELLED' "
            "AND deleted_at IS NOT NULL AND deleted_by_name IS NOT NULL AND length(btrim(deleted_by_name)) > 0 "
            "AND deletion_reason IS NOT NULL AND length(btrim(deletion_reason)) > 0 "
            "AND deletion_reference IS NOT NULL AND deletion_request_key IS NOT NULL)",
            name="ck_invoices_deletion_audit"),
        CheckConstraint("invoice_number_norm = upper(btrim(invoice_number))", name="ck_invoices_number_norm"),
        CheckConstraint("e_inv_number IS NULL OR e_inv_number ~ '^[0-9]{1,21}$'", name="ck_invoices_e_inv_number"),
        CheckConstraint("status IN ('ACTIVE','CANCELLED')", name="ck_invoices_status"),
        Index("ix_invoices_created_id", "created_at", "id"),
        Index("ix_invoices_status_created", "status", "created_at", "id"),
        Index("ix_invoices_paid_created", "paid", "created_at", "id"),
        Index("ix_invoices_receipt_created", "receipt", "created_at", "id"),
        Index("ix_invoices_payment_date", "payment_date", "id"),
        Index("ix_invoices_invoice_date", "invoice_date", "id"),
        Index("ix_invoices_register_date_created_id",
            text('invoice_date DESC NULLS LAST'),text('created_at DESC'),text('id DESC')),
        Index("ix_invoices_gr_status", "gr_status", "id"),
        Index("ix_invoices_cancelled_at", "cancelled_at", "id"),
        Index("ix_invoices_cancelled_actor", "cancelled_by_user_id", "cancelled_at", "id"),
        Index("ix_invoices_customer_name", "customer_name", "id"),
        Index("ix_invoices_city", "city", "id"),
        Index("ix_invoices_customer_reference", "customer_reference", "id"),
        CheckConstraint("gr_status IN ('NO','POD','GR','REVIEW')", name="ck_invoices_gr_status"),
        CheckConstraint("workflow_version > 0", name="ck_invoices_workflow_version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    invoice_number: Mapped[str] = mapped_column(String(160), nullable=False)
    invoice_number_norm: Mapped[str] = mapped_column(String(160), nullable=False)
    # External electronic reference only; no fiscal/QR validity is inferred.
    e_inv_number: Mapped[str | None] = mapped_column(String(21), nullable=True)
    receipt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    asn_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    gr_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    sus_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    payment_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=INVOICE_STATUS_ACTIVE, server_default=INVOICE_STATUS_ACTIVE)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    deleted_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    deleted_by_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    deletion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    deletion_reference: Mapped[str | None] = mapped_column(String(40), nullable=True)
    deletion_request_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    invoice_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    # Actual document details; a Direct Customers invoice needs no fabricated PO
    # or Customer Master identity. Existing documents retain their stored values.
    customer_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    city: Mapped[str | None] = mapped_column(String(180), nullable=True)
    customer_reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    gr_status: Mapped[str] = mapped_column(String(12), nullable=False, default="NO", server_default="NO")
    gr_received_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    workflow_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    external_reconciliation_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    cancelled_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    created_by: Mapped["User | None"] = relationship("User", foreign_keys=[created_by_user_id])
    updated_by: Mapped["User | None"] = relationship("User", foreign_keys=[updated_by_user_id])
    cancelled_by: Mapped["User | None"] = relationship("User", foreign_keys=[cancelled_by_user_id])
    deleted_by: Mapped["User | None"] = relationship("User", foreign_keys=[deleted_by_user_id])
    lines: Mapped[list["InvoiceLine"]] = relationship(
        "InvoiceLine", back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLine.id"
    )

    @property
    def total_value(self) -> Decimal:
        return sum((line.effective_value for line in self.lines), Decimal("0.000"))

    @property
    def total_qty(self) -> int:
        return sum(line.effective_qty for line in self.lines)


class InvoiceLine(db.Model):
    """Invoice quantity against one exact canonical Operations business line.

    OperationsOrderLine is authoritative because the current ERP stores the real
    PO Line number, effective operational quantity, invoice price source, Tender,
    Hospital/Store, and Sales assignment there.  Optional Procurement FKs are
    retained for genuine future/existing lineage only; they are never inferred by
    text matching.
    """

    __tablename__ = "invoice_lines"
    __table_args__ = (
        CheckConstraint("invoice_qty > 0", name="ck_invoice_lines_qty_positive"),
        CheckConstraint("unit_price >= 0", name="ck_invoice_lines_unit_price_nonnegative"),
        CheckConstraint("line_value >= 0", name="ck_invoice_lines_value_nonnegative"),
        UniqueConstraint("line_ref", name="uq_invoice_lines_ref"),
        CheckConstraint("cancelled_qty >= 0 AND cancelled_qty <= invoice_qty + amendment_qty_delta", name="ck_invoice_lines_cancelled_qty"),
        CheckConstraint("vat_rate IS NULL OR vat_rate BETWEEN 0 AND 100", name="ck_invoice_lines_vat_snapshot"),
        CheckConstraint("delivery_classification IN ('NEW','HISTORICAL','REVIEW')", name="ck_invoice_line_delivery_classification"),
        CheckConstraint("(operations_order_id IS NULL) = (operations_order_line_id IS NULL)", name="ck_invoice_line_po_pair"),
        CheckConstraint("workflow_family_snapshot IN ('asn','rgr','marketplace','hospital','direct','review')", name="ck_invoice_line_routing_family"),
        Index("ix_invoice_lines_invoice", "invoice_id", "id"),
        Index("ix_invoice_lines_created_amendment", "created_amendment_id", "id"),
        Index("ix_invoice_lines_replaces", "replaces_invoice_line_id", "id"),
        Index("ix_invoice_line_delivery_classification", "invoice_id", "delivery_classification"),
        Index("ix_invoice_lines_operations_order", "operations_order_id", "id"),
        Index("ix_invoice_lines_operations_line", "operations_order_line_id", "id"),
        Index("ix_invoice_lines_type_snapshot", "po_type_id_snapshot", "invoice_id"),
        Index("ix_invoice_lines_item", "item_id", "id"),
        Index("ix_invoice_lines_sales_rep", "sales_rep_user_id", "id"),
        Index("ix_invoice_lines_procurement_po", "purchase_order_id", "id"),
        Index("ix_invoice_lines_procurement_line", "purchase_order_line_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    created_amendment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice_history.id", ondelete="RESTRICT"), nullable=True)
    replaces_invoice_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice_lines.id", ondelete="RESTRICT"), nullable=True)
    operations_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=True)
    operations_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=True)
    # Issued commercial identity and processing route are independent snapshots.
    # A later PO edit may adopt a new route only through the confirmed impact
    # service; processed invoices never follow a mutable source implicitly.
    po_type_id_snapshot: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("po_types.id", name="fk_invoice_lines_po_type_snapshot", ondelete="RESTRICT"), nullable=True)
    po_type_name_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    operation_type_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)
    workflow_family_snapshot: Mapped[str] = mapped_column(String(16), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    # These nullable relationships are populated only when a real canonical
    # Procurement relationship exists. Never derive them from PO text.
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True)
    line_ref: Mapped[str] = mapped_column(String(40), nullable=False)
    invoice_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # The original issued quantity and financial snapshot remain immutable.
    # Confirmed, audited amendments adjust only this cumulative quantity delta.
    amendment_qty_delta: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    cancelled_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    # Persist the existing import decision; invoice dates never grant an
    # exemption. Older records without authoritative evidence require review.
    delivery_classification: Mapped[str] = mapped_column(String(16), nullable=False,
        default="REVIEW", server_default="REVIEW")
    net_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 9), nullable=True)
    vat_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    financial_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    line_value: Mapped[Decimal] = mapped_column(Numeric(22, 3), nullable=False)
    tender_snapshot: Mapped[str | None] = mapped_column(String(180), nullable=True)
    hospital_store_snapshot: Mapped[str | None] = mapped_column(String(300), nullable=True)
    sales_rep_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sales_rep_name_snapshot: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    invoice: Mapped[Invoice] = relationship("Invoice", back_populates="lines")
    operations_order: Mapped["OperationsOrder | None"] = relationship("OperationsOrder")
    operations_line: Mapped["OperationsOrderLine | None"] = relationship("OperationsOrderLine")
    item: Mapped["Item"] = relationship("Item")
    purchase_order: Mapped["PurchaseOrder | None"] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    purchase_order_line: Mapped["PurchaseOrderLine | None"] = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    sales_rep: Mapped["User | None"] = relationship("User", foreign_keys=[sales_rep_user_id])


    @hybrid_property
    def effective_qty(self) -> int:
        return max(0, int(self.invoice_qty or 0) + int(self.amendment_qty_delta or 0) - int(self.cancelled_qty or 0))

    @effective_qty.expression
    def effective_qty(cls):
        return func.greatest(0, cls.invoice_qty + cls.amendment_qty_delta - cls.cancelled_qty)

    @hybrid_property
    def effective_value(self) -> Decimal:
        # Stored issued price/value are immutable. Known snapshots use Decimal VAT;
        # unknown historical tax keeps its issued inclusive value pending review.
        from decimal import ROUND_HALF_UP
        qty = self.effective_qty
        if not self.financial_review_required:
            net = (Decimal(qty) * Decimal(self.net_unit_price)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            vat = (net * Decimal(self.vat_rate) / Decimal(100)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            return net + vat
        return (Decimal(qty) * Decimal(self.unit_price or 0)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)

    @effective_value.expression
    def effective_value(cls):
        net = func.round(cls.effective_qty * cls.net_unit_price, 3)
        return case((~cls.financial_review_required, net + func.round(net * cls.vat_rate / 100, 3)),
                    else_=func.round(cls.effective_qty * cls.unit_price, 3))

    @hybrid_property
    def financial_review_required(self) -> bool:
        from decimal import ROUND_HALF_UP
        if self.financial_review or self.net_unit_price is None or self.vat_rate is None:
            return True
        net=(Decimal(self.invoice_qty)*Decimal(self.net_unit_price)).quantize(Decimal('0.001'),rounding=ROUND_HALF_UP)
        total=net+(net*Decimal(self.vat_rate)/100).quantize(Decimal('0.001'),rounding=ROUND_HALF_UP)
        return total != Decimal(self.line_value)

    @financial_review_required.expression
    def financial_review_required(cls):
        net=func.round(cls.invoice_qty*cls.net_unit_price,3)
        return (cls.financial_review | cls.net_unit_price.is_(None) | cls.vat_rate.is_(None)
            | (net+func.round(net*cls.vat_rate/100,3) != cls.line_value))


class InvoiceLineWorkflow(db.Model):
    """Document progress belonging to one permanent financial invoice line.

    Archived line-specific evidence from build 0276. Invoice/InvoiceWorkflow
    are the authoritative editable tracking records from build 0277 onward.
    Retained for audit and permanent historical relationships.
    """
    __tablename__ = 'invoice_line_workflows'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    line_workflow_ref = db.Column(String(40), nullable=False, unique=True)
    invoice_line_id = db.Column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False, unique=True)
    gr_status = db.Column(String(12), nullable=False, default='NO', server_default='NO')
    gr_received_at = db.Column(DateTime(timezone=True))
    asn_number = db.Column(String(160))
    asn_booking_id = db.Column(BigInteger, ForeignKey('asn_booking_headers.id', ondelete='RESTRICT'))
    asn_delivery_date = db.Column(Date)
    asn_added_at = db.Column(DateTime(timezone=True))
    gr_number = db.Column(String(160))
    gr_added_at = db.Column(DateTime(timezone=True))
    proforma_number = db.Column(String(160))
    proforma_added_at = db.Column(DateTime(timezone=True))
    rgr_number = db.Column(String(160))
    rgr_added_at = db.Column(DateTime(timezone=True))
    marketplace_reference = db.Column(String(160))
    marketplace_submission_id = db.Column(BigInteger, ForeignKey('invoice_marketplace_submissions.id', ondelete='RESTRICT'))
    marketplace_added_at = db.Column(DateTime(timezone=True))
    marketplace_approved_at = db.Column(DateTime(timezone=True))
    nupco_gr_number = db.Column(String(160))
    nupco_gr_added_at = db.Column(DateTime(timezone=True))
    nupco_invoice_number = db.Column(String(160))
    final_submission_id = db.Column(BigInteger, ForeignKey('invoice_final_submissions.id', ondelete='RESTRICT'))
    nupco_invoice_added_at = db.Column(DateTime(timezone=True))
    hospital_portal_status = db.Column(String(16), nullable=False, default='PENDING', server_default='PENDING')
    hospital_portal_reference = db.Column(String(160))
    hospital_portal_added_at = db.Column(DateTime(timezone=True))
    hospital_approval_status = db.Column(String(16), nullable=False, default='PENDING', server_default='PENDING')
    hospital_approval_reference = db.Column(String(160))
    hospital_approval_added_at = db.Column(DateTime(timezone=True))
    payment_status = db.Column(String(16), nullable=False, default='PENDING', server_default='PENDING')
    payment_date = db.Column(Date)
    payment_reference = db.Column(String(160))
    payment_added_at = db.Column(DateTime(timezone=True))
    provenance = db.Column(JSONB, nullable=False, default=dict, server_default='{}')
    created_by_user_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    updated_by_user_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        CheckConstraint("gr_status IN ('NO','POD','GR','REVIEW')", name='ck_invoice_line_workflow_gr'),
        CheckConstraint("payment_status IN ('PENDING','PARTIAL','PAID')", name='ck_invoice_line_workflow_payment'),
        CheckConstraint("hospital_portal_status IN ('PENDING','UPLOADED')", name='ck_invoice_line_workflow_portal'),
        CheckConstraint("hospital_approval_status IN ('PENDING','APPROVED','REJECTED')", name='ck_invoice_line_workflow_approval'),
        Index('ix_invoice_line_workflow_payment', 'payment_status', 'invoice_line_id'),
        Index('ix_invoice_line_workflow_gr', 'gr_status', 'invoice_line_id'),
        Index('ix_invoice_line_workflow_payment_date', 'payment_date', 'invoice_line_id'),
        Index('ix_invoice_line_workflow_asn', 'asn_number'),
        Index('ix_invoice_line_workflow_proforma', 'proforma_number'),
        Index('ix_invoice_line_workflow_rgr', 'rgr_number'),
        Index('ix_invoice_line_workflow_nupco_gr', 'nupco_gr_number'),
        Index('ix_invoice_line_workflow_nupco_invoice', 'nupco_invoice_number'),
        Index('ix_invoice_line_workflow_marketplace', 'marketplace_submission_id', 'invoice_line_id'),
        Index('ix_invoice_line_workflow_final', 'final_submission_id', 'invoice_line_id'),
    )


class InvoiceWorkflow(db.Model):
    __tablename__ = "invoice_workflows"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    workflow_ref = db.Column(String(40), nullable=False, unique=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False, unique=True)
    resolved_operation_type = db.Column(String(32))
    classification_reason = db.Column(Text)
    classified_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    classified_at = db.Column(DateTime(timezone=True))
    asn_booking_id = db.Column(BigInteger, ForeignKey("asn_booking_headers.id", ondelete="RESTRICT"))
    asn_sources = db.Column(JSONB)
    asn_delivery_date = db.Column(Date)
    asn_added_at = db.Column(DateTime(timezone=True))
    gr_added_at = db.Column(DateTime(timezone=True))
    proforma_number = db.Column(Text)
    proforma_added_at = db.Column(DateTime(timezone=True))
    rgr_number = db.Column(Text)
    rgr_added_at = db.Column(DateTime(timezone=True))
    marketplace_reference = db.Column(Text)
    marketplace_added_at = db.Column(DateTime(timezone=True))
    nupco_gr_number = db.Column(Text)
    nupco_gr_added_at = db.Column(DateTime(timezone=True))
    nupco_invoice_number = db.Column(Text)
    nupco_invoice_added_at = db.Column(DateTime(timezone=True))
    asn_status = db.Column(String(16), nullable=True)
    proforma_status = db.Column(String(16), nullable=True)
    rgr_status = db.Column(String(16), nullable=True)
    nupco_gr_status = db.Column(String(16), nullable=True)
    nupco_invoice_status = db.Column(String(16), nullable=True)
    marketplace_manual_status = db.Column(String(16), nullable=True)
    hospital_portal_status = db.Column(String(16), nullable=False, default="PENDING", server_default="PENDING")
    hospital_portal_reference = db.Column(Text)
    hospital_portal_added_at = db.Column(DateTime(timezone=True))
    hospital_approval_status = db.Column(String(16), nullable=False, default="PENDING", server_default="PENDING")
    hospital_approval_reference = db.Column(Text)
    hospital_approval_added_at = db.Column(DateTime(timezone=True))
    payment_status = db.Column(String(16), nullable=False, default="PENDING", server_default="PENDING")
    payment_reference = db.Column(Text)
    payment_added_at = db.Column(DateTime(timezone=True))
    pending_since = db.Column(DateTime(timezone=True))
    last_status = db.Column(String(64))
    created_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        CheckConstraint("asn_status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_workflow_asn_status"),
        CheckConstraint("proforma_status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_workflow_proforma_status"),
        CheckConstraint("rgr_status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_workflow_rgr_status"),
        CheckConstraint("nupco_gr_status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_workflow_nupco_gr_status"),
        CheckConstraint("nupco_invoice_status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_workflow_nupco_invoice_status"),
        CheckConstraint("marketplace_manual_status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_workflow_marketplace_manual_status"),
        CheckConstraint("hospital_portal_status IN ('PENDING','UPLOADED')", name="ck_invoice_workflow_portal"),
        CheckConstraint("hospital_approval_status IN ('PENDING','APPROVED','REJECTED')", name="ck_invoice_workflow_approval"),
        CheckConstraint("payment_status IN ('PENDING','PARTIAL','PAID')", name="ck_invoice_workflow_payment"),
        Index("ix_invoice_workflow_rgr", "rgr_number", postgresql_using="hash"),
        Index("ix_invoice_workflow_nupco_invoice", "nupco_invoice_number", postgresql_using="hash"),
        Index("ix_invoice_workflow_proforma", "proforma_number", postgresql_using="hash"),
        Index("ix_invoice_workflow_nupco_gr", "nupco_gr_number", postgresql_using="hash"),
        Index("ix_invoice_workflow_pending", "pending_since", "invoice_id"),
    )


class InvoiceHistory(db.Model):
    __tablename__ = "invoice_history"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    history_ref = db.Column(String(40), nullable=False, unique=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    action = db.Column(String(64), nullable=False)
    previous_values = db.Column(JSONB, nullable=False, default=dict)
    new_values = db.Column(JSONB, nullable=False, default=dict)
    reason = db.Column(Text)
    actor_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    actor_name = db.Column(String(200), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (Index("ix_invoice_history_invoice_date", "invoice_id", "created_at", "id"),)


class InvoiceRemark(db.Model):
    __tablename__ = "invoice_remarks"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    remark_ref = db.Column(String(40), nullable=False, unique=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    text = db.Column(Text, nullable=False)
    actor_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    actor_name = db.Column(String(200))
    legacy = db.Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = db.Column(DateTime(timezone=True), nullable=True, default=utcnow)
    removed_at = db.Column(DateTime(timezone=True))
    removed_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    removed_by_name = db.Column(String(200))
    removal_history_id = db.Column(BigInteger, ForeignKey("invoice_history.id", ondelete="RESTRICT"))
    edited_at = db.Column(DateTime(timezone=True))
    edited_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    edited_by_name = db.Column(String(200))
    edit_version = db.Column(BigInteger, nullable=False, default=1, server_default="1")
    source_kind = db.Column(String(16), nullable=False, default="MANUAL", server_default="MANUAL")
    import_batch_id = db.Column(BigInteger, ForeignKey("audit_events.id", ondelete="RESTRICT"))
    __table_args__ = (
        CheckConstraint("edit_version > 0", name="ck_invoice_remark_edit_version"),
        CheckConstraint("source_kind IN ('MANUAL','EXCEL','LEGACY')", name="ck_invoice_remark_source"),
        CheckConstraint("length(btrim(text)) > 0", name="ck_invoice_remark_text"),
        CheckConstraint("(removed_at IS NULL AND removed_by_user_id IS NULL AND removed_by_name IS NULL AND removal_history_id IS NULL) OR "
            "(removed_at IS NOT NULL AND removed_by_name IS NOT NULL AND length(btrim(removed_by_name)) > 0 AND removal_history_id IS NOT NULL)", name="ck_invoice_remark_removal_audit"),
        UniqueConstraint("removal_history_id", name="uq_invoice_remark_removal_history"),
        Index("ix_invoice_remark_invoice_date", "invoice_id", "created_at", "id"),
        Index("ix_invoice_remark_active_date", "invoice_id", "created_at", "id", postgresql_where=removed_at.is_(None)),
    )


class InvoiceRemarkTextKey(db.Model):
    """Retain every accepted normalized text identity, including removed text."""
    __tablename__ = "invoice_remark_text_keys"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    remark_id = db.Column(BigInteger, ForeignKey("invoice_remarks.id", ondelete="RESTRICT"), nullable=False)
    text_hash = db.Column(String(64), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    __table_args__ = (
        UniqueConstraint("invoice_id", "text_hash", name="uq_invoice_remark_text_key"),
        Index("ix_invoice_remark_key_remark", "remark_id"),
    )


class InvoicePayment(db.Model):
    __tablename__ = "invoice_payments"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    payment_ref = db.Column(String(40), nullable=False, unique=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    invoice_line_id = db.Column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=True, index=True)
    status = db.Column(String(16), nullable=False)
    external_reference = db.Column(String(160))
    amount = db.Column(Numeric(22, 3))
    payment_date = db.Column(Date)
    previous_status = db.Column(String(16))
    reason = db.Column(Text)
    actor_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    actor_name = db.Column(String(200))
    legacy = db.Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = db.Column(DateTime(timezone=True), nullable=True, default=utcnow)
    __table_args__ = (Index("ix_invoice_payment_invoice_date", "invoice_id", "created_at", "id"),)


class InvoiceCancellation(db.Model):
    __tablename__ = "invoice_cancellations"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    cancellation_ref = db.Column(String(40), nullable=False, unique=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    mode = db.Column(String(8), nullable=False)
    reason = db.Column(Text, nullable=False)
    idempotency_key = db.Column(String(100), nullable=False)
    amount = db.Column(Numeric(22, 3), nullable=False)
    remaining_value = db.Column(Numeric(22, 3), nullable=False)
    external_reconciliation_required = db.Column(Boolean, nullable=False, default=False, server_default="false")
    reconciliation_reason = db.Column(Text)
    actor_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    actor_name = db.Column(String(200))
    legacy = db.Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = db.Column(DateTime(timezone=True), nullable=True, default=utcnow)
    __table_args__ = (UniqueConstraint("invoice_id", "idempotency_key", name="uq_invoice_cancellation_idempotency"),
        CheckConstraint("mode IN ('FULL','PARTIAL')", name="ck_invoice_cancellation_mode"),
        CheckConstraint("length(btrim(reason)) > 0", name="ck_invoice_cancellation_reason"),
        Index("ix_invoice_cancellation_invoice_date", "invoice_id", "created_at", "id"))


class InvoiceCancellationLine(db.Model):
    __tablename__ = "invoice_cancellation_lines"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    cancellation_line_ref = db.Column(String(40), nullable=False, unique=True)
    cancellation_id = db.Column(BigInteger, ForeignKey("invoice_cancellations.id", ondelete="RESTRICT"), nullable=False)
    invoice_line_id = db.Column(BigInteger, ForeignKey("invoice_lines.id", ondelete="RESTRICT"), nullable=False)
    cancelled_qty = db.Column(BigInteger, nullable=False)
    remaining_qty = db.Column(BigInteger, nullable=False)
    amount = db.Column(Numeric(22, 3), nullable=False)
    original_unit_price = db.Column(Numeric(18, 3), nullable=False)
    original_net_unit_price = db.Column(Numeric(24, 9))
    vat_rate = db.Column(Numeric(6, 3))
    __table_args__ = (UniqueConstraint("cancellation_id", "invoice_line_id", name="uq_invoice_cancel_line"),
        CheckConstraint("cancelled_qty > 0 AND remaining_qty >= 0", name="ck_invoice_cancel_line_qty"), Index("ix_invoice_cancel_line_invoice_line", "invoice_line_id", "id"))


class MarketplaceSubmission(db.Model):
    __tablename__ = "invoice_marketplace_submissions"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    submission_ref = db.Column(String(40), nullable=False, unique=True)
    operations_order_id = db.Column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=False)
    slot = db.Column(BigInteger, nullable=False)
    external_reference = db.Column(String(160), nullable=False)
    status = db.Column(String(16), nullable=True)
    manual_status = db.Column(String(16), nullable=True)
    submitted_at = db.Column(DateTime(timezone=True), nullable=True, default=utcnow)
    approved_at = db.Column(DateTime(timezone=True))
    created_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("operations_order_id", "slot", name="uq_invoice_marketplace_po_slot"),
        CheckConstraint("slot BETWEEN 1 AND 4", name="ck_invoice_marketplace_slot"),
        CheckConstraint("status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_marketplace_status"),
        CheckConstraint("manual_status IN ('SUBMITTED','APPROVED','REJECTED')", name="ck_invoice_marketplace_manual_status"),
        CheckConstraint("NULLIF(btrim(external_reference), '') IS NOT NULL OR "
            "(status IS NULL AND manual_status IS NULL AND submitted_at IS NULL AND approved_at IS NULL)",
            name="ck_invoice_marketplace_reference_state"),
        Index("ix_invoice_marketplace_reference", "external_reference"))


class InvoiceMarketplaceLink(db.Model):
    __tablename__ = "invoice_marketplace_links"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    link_ref = db.Column(String(40), nullable=False, unique=True)
    submission_id = db.Column(BigInteger, ForeignKey("invoice_marketplace_submissions.id", ondelete="RESTRICT"), nullable=False, index=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False, unique=True)
    created_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)


class InvoiceMarketplaceLine(db.Model):
    __tablename__ = "invoice_marketplace_lines"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    link_line_ref = db.Column(String(40), nullable=False, unique=True)
    link_id = db.Column(BigInteger, ForeignKey("invoice_marketplace_links.id", ondelete="RESTRICT"), nullable=False, index=True)
    invoice_line_id = db.Column(BigInteger, ForeignKey("invoice_lines.id", ondelete="RESTRICT"), nullable=False, unique=True)
    submitted_qty = db.Column(BigInteger, nullable=False)


class InvoiceFinalSubmission(db.Model):
    __tablename__ = "invoice_final_submissions"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    submission_ref = db.Column(String(40), nullable=False, unique=True)
    operations_order_id = db.Column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=False, index=True)
    external_reference = db.Column(String(160), nullable=False)
    external_reference_norm = db.Column(String(160), nullable=False, unique=True)
    created_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)


class InvoiceFinalSubmissionLink(db.Model):
    __tablename__ = "invoice_final_submission_links"
    id = db.Column(BigInteger, Identity(), primary_key=True)
    link_ref = db.Column(String(40), nullable=False, unique=True)
    final_submission_id = db.Column(BigInteger, ForeignKey("invoice_final_submissions.id", ondelete="RESTRICT"), nullable=False, index=True)
    invoice_id = db.Column(BigInteger, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False, unique=True)
    created_by_user_id = db.Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)


# Register once with SQLAlchemy's session, covering manual, bulk, booking and
# delivery creation without a separate routing implementation for each screen.
from sqlalchemy import event as _routing_event
from sqlalchemy.orm import Session as _RoutingSession

def _initialize_invoice_routing(session, flush_context, instances):
    from .line_workflows import initialize_new_line_snapshots
    initialize_new_line_snapshots(session, flush_context, instances)

_routing_event.listen(_RoutingSession, 'before_flush', _initialize_invoice_routing)
