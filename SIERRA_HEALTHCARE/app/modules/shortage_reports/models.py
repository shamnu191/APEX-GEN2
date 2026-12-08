from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

if TYPE_CHECKING:
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InboundReceiptLine
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderLine
    from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentLine, WarehouseReceipt


SHORTAGE_SOURCE_PURCHASE = "PURCHASE"
SHORTAGE_SOURCE_DIRECT = "DIRECT"


class WarehouseShortageReport(db.Model):
    """Auditable physical-receiving shortage event.

    Shortage is intentionally separate from Procurement supplier Shortfall.  A
    record is created only when Warehouse/Direct physical receiving explicitly
    accounts a positive Missing Quantity.  It never represents usable stock.
    """

    __tablename__ = "warehouse_shortage_reports"
    __table_args__ = (
        UniqueConstraint("shortage_ref", name="uq_warehouse_shortage_reports_ref"),
        UniqueConstraint("warehouse_receipt_id", name="uq_warehouse_shortage_reports_receipt"),
        UniqueConstraint("inbound_receipt_line_id", name="uq_warehouse_shortage_reports_inbound_line"),
        CheckConstraint("source_type IN ('PURCHASE','DIRECT')", name="ck_warehouse_shortage_reports_source_type"),
        CheckConstraint("expected_qty > 0", name="ck_warehouse_shortage_reports_expected_positive"),
        CheckConstraint("good_qty >= 0", name="ck_warehouse_shortage_reports_good_nonnegative"),
        CheckConstraint("damage_qty >= 0", name="ck_warehouse_shortage_reports_damage_nonnegative"),
        CheckConstraint("missing_qty > 0", name="ck_warehouse_shortage_reports_missing_positive"),
        CheckConstraint("good_qty + damage_qty + missing_qty <= expected_qty", name="ck_warehouse_shortage_reports_accounting"),
        CheckConstraint(
            "(source_type = 'PURCHASE' AND warehouse_receipt_id IS NOT NULL AND ((incoming_batch_id IS NULL AND shipment_id IS NOT NULL AND shipment_line_id IS NOT NULL AND dispatch_id IS NOT NULL AND purchase_order_id IS NOT NULL AND purchase_order_line_id IS NOT NULL) OR (incoming_batch_id IS NOT NULL AND shipment_id IS NULL AND shipment_line_id IS NULL AND dispatch_id IS NULL AND purchase_order_id IS NULL AND purchase_order_line_id IS NULL))) "
            "OR (source_type = 'DIRECT' AND warehouse_receipt_id IS NULL AND shipment_id IS NULL AND shipment_line_id IS NULL AND dispatch_id IS NULL AND purchase_order_id IS NULL AND purchase_order_line_id IS NULL)",
            name="ck_warehouse_shortage_reports_source_roots",
        ),
        Index("ix_warehouse_shortage_reports_source_created", "source_type", "created_at", "id"),
        Index("ix_warehouse_shortage_reports_po_created", "purchase_order_id", "created_at"),
        Index("ix_warehouse_shortage_reports_shipment_line", "shipment_line_id"),
        Index("ix_warehouse_shortage_reports_inbound_line", "inbound_receipt_line_id"),
        Index("ix_warehouse_shortage_reports_item_created", "item_id", "created_at"),
        Index("ix_warehouse_shortage_reports_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shortage_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)

    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    purchase_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=True)
    dispatch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="RESTRICT"), nullable=True)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=True)
    shipment_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipment_lines.id", ondelete="RESTRICT"), nullable=True)
    warehouse_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouse_receipts.id", ondelete="RESTRICT"), nullable=True)
    incoming_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("incoming_shipment_batches.id", ondelete="RESTRICT"), nullable=True, index=True)

    inbound_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inbound_receipts.id", ondelete="RESTRICT"), nullable=False)
    inbound_receipt_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inbound_receipt_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)

    expected_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    good_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    damage_qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    missing_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)

    recorded_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    purchase_order: Mapped["PurchaseOrder | None"] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    purchase_order_line: Mapped["PurchaseOrderLine | None"] = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    dispatch: Mapped["PurchaseOrderDispatch | None"] = relationship("PurchaseOrderDispatch", foreign_keys=[dispatch_id])
    shipment: Mapped["Shipment | None"] = relationship("Shipment", foreign_keys=[shipment_id])
    shipment_line: Mapped["ShipmentLine | None"] = relationship("ShipmentLine", foreign_keys=[shipment_line_id])
    warehouse_receipt: Mapped["WarehouseReceipt | None"] = relationship("WarehouseReceipt", foreign_keys=[warehouse_receipt_id], back_populates="shortage_report")
    inbound_receipt: Mapped["InboundReceipt"] = relationship("InboundReceipt", foreign_keys=[inbound_receipt_id])
    inbound_receipt_line: Mapped["InboundReceiptLine"] = relationship("InboundReceiptLine", foreign_keys=[inbound_receipt_line_id], back_populates="shortage_report")
    item: Mapped["Item"] = relationship("Item", foreign_keys=[item_id])
    recorder: Mapped["User | None"] = relationship("User", foreign_keys=[recorded_by])
