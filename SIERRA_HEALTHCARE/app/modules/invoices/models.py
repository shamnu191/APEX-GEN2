from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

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

    ``invoice_number_norm`` is the canonical uniqueness key.  The human-entered
    number remains separate so formatting/case is preserved for display.
    """

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("invoice_number_norm", name="uq_invoices_number_norm"),
        CheckConstraint("invoice_number_norm = upper(btrim(invoice_number))", name="ck_invoices_number_norm"),
        CheckConstraint("status IN ('ACTIVE','CANCELLED')", name="ck_invoices_status"),
        Index("ix_invoices_created_id", "created_at", "id"),
        Index("ix_invoices_status_created", "status", "created_at", "id"),
        Index("ix_invoices_paid_created", "paid", "created_at", "id"),
        Index("ix_invoices_receipt_created", "receipt", "created_at", "id"),
        Index("ix_invoices_payment_date", "payment_date", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    invoice_number: Mapped[str] = mapped_column(String(160), nullable=False)
    invoice_number_norm: Mapped[str] = mapped_column(String(160), nullable=False)
    receipt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    asn_number: Mapped[str | None] = mapped_column(String(160), nullable=True)
    gr_number: Mapped[str | None] = mapped_column(String(160), nullable=True)
    sus_number: Mapped[str | None] = mapped_column(String(160), nullable=True)
    paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    payment_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=INVOICE_STATUS_ACTIVE, server_default=INVOICE_STATUS_ACTIVE)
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
    lines: Mapped[list["InvoiceLine"]] = relationship(
        "InvoiceLine", back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLine.id"
    )

    @property
    def total_value(self) -> Decimal:
        return sum((Decimal(line.line_value or 0) for line in self.lines), Decimal("0.000"))

    @property
    def total_qty(self) -> int:
        return sum(int(line.invoice_qty or 0) for line in self.lines)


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
        Index("ix_invoice_lines_invoice", "invoice_id", "id"),
        Index("ix_invoice_lines_operations_order", "operations_order_id", "id"),
        Index("ix_invoice_lines_operations_line", "operations_order_line_id", "id"),
        Index("ix_invoice_lines_item", "item_id", "id"),
        Index("ix_invoice_lines_sales_rep", "sales_rep_user_id", "id"),
        Index("ix_invoice_lines_procurement_po", "purchase_order_id", "id"),
        Index("ix_invoice_lines_procurement_line", "purchase_order_line_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=False)
    operations_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    # These nullable relationships are populated only when a real canonical
    # Procurement relationship exists. Never derive them from PO text.
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True)
    invoice_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    line_value: Mapped[Decimal] = mapped_column(Numeric(22, 3), nullable=False)
    tender_snapshot: Mapped[str | None] = mapped_column(String(180), nullable=True)
    hospital_store_snapshot: Mapped[str | None] = mapped_column(String(300), nullable=True)
    sales_rep_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sales_rep_name_snapshot: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    invoice: Mapped[Invoice] = relationship("Invoice", back_populates="lines")
    operations_order: Mapped["OperationsOrder"] = relationship("OperationsOrder")
    operations_line: Mapped["OperationsOrderLine"] = relationship("OperationsOrderLine")
    item: Mapped["Item"] = relationship("Item")
    purchase_order: Mapped["PurchaseOrder | None"] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    purchase_order_line: Mapped["PurchaseOrderLine | None"] = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    sales_rep: Mapped["User | None"] = relationship("User", foreign_keys=[sales_rep_user_id])
