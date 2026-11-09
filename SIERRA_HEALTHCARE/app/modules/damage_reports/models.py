from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

if TYPE_CHECKING:
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceiptLine
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch
    from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, WarehouseReceipt


class WarehouseDamageReport(db.Model):
    __tablename__ = "warehouse_damage_reports"
    __table_args__ = (
        UniqueConstraint("damage_ref", name="uq_warehouse_damage_reports_ref"),
        UniqueConstraint("warehouse_receipt_id", name="uq_warehouse_damage_reports_receipt"),
        UniqueConstraint("inbound_receipt_line_id", name="uq_warehouse_damage_reports_inbound_line"),
        CheckConstraint("damage_qty > 0", name="ck_warehouse_damage_reports_qty_positive"),
        CheckConstraint("warehouse_receipt_id IS NOT NULL OR inbound_receipt_line_id IS NOT NULL", name="ck_warehouse_damage_reports_source_link"),
        CheckConstraint("btrim(remarks) <> ''", name="ck_warehouse_damage_reports_remarks_not_blank"),
        Index("ix_warehouse_damage_reports_po_created", "purchase_order_id", "created_at"),
        Index("ix_warehouse_damage_reports_dispatch_id", "dispatch_id"),
        Index("ix_warehouse_damage_reports_shipment_id", "shipment_id"),
        Index("ix_warehouse_damage_reports_receipt_id", "warehouse_receipt_id"),
        Index("ix_warehouse_damage_reports_item_id", "item_id"),
        Index("ix_warehouse_damage_reports_inbound_line", "inbound_receipt_line_id"),
        Index("ix_warehouse_damage_reports_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    damage_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=True)
    dispatch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="RESTRICT"), nullable=True)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=True)
    warehouse_receipt_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouse_receipts.id", ondelete="RESTRICT"), nullable=True)
    inbound_receipt_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inbound_receipt_lines.id", ondelete="SET NULL"), nullable=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    damage_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    reported_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reported_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    purchase_order: Mapped["PurchaseOrder"] = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    dispatch: Mapped["PurchaseOrderDispatch"] = relationship("PurchaseOrderDispatch", foreign_keys=[dispatch_id])
    shipment: Mapped["Shipment"] = relationship("Shipment", foreign_keys=[shipment_id])
    warehouse_receipt: Mapped["WarehouseReceipt | None"] = relationship("WarehouseReceipt", back_populates="damage_report", foreign_keys=[warehouse_receipt_id])
    inbound_receipt_line: Mapped["InboundReceiptLine | None"] = relationship("InboundReceiptLine", foreign_keys=[inbound_receipt_line_id])
    item: Mapped["Item"] = relationship("Item", foreign_keys=[item_id])
    reporter: Mapped["User | None"] = relationship("User", foreign_keys=[reported_by])
