"""Healthcare Sales PO/line exclusions; never stock reservations."""
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey,
                        ForeignKeyConstraint, Identity, Index, String, Text, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class AutoAllocationExcludedPO(db.Model):
    __tablename__ = 'auto_allocation_excluded_pos'
    __table_args__ = (
        ForeignKeyConstraint(['operations_order_line_id', 'operations_order_id'],
            ['operations_order_lines.id', 'operations_order_lines.operations_order_id'],
            name='fk_aa_exclusion_canonical_line', ondelete='RESTRICT'),
        CheckConstraint("(scope = 'PO' AND operations_order_line_id IS NULL) OR "
                        "(scope = 'LINE' AND operations_order_line_id IS NOT NULL)",
                        name='ck_aa_exclusion_scope'),
        Index('uq_auto_allocation_excluded_active_po', 'operations_order_id', unique=True,
              postgresql_where=text('is_active = true AND operations_order_line_id IS NULL')),
        Index('uq_auto_allocation_excluded_active_line', 'operations_order_line_id', unique=True,
              postgresql_where=text('is_active = true AND operations_order_line_id IS NOT NULL')),
        Index('ix_auto_allocation_excluded_history', 'operations_order_id', 'created_at', 'id'),
        Index('ix_aa_exclusion_active_lookup', 'operations_order_id', 'operations_order_line_id', 'is_active'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False)
    operations_order_line_id: Mapped[int | None] = mapped_column(BigInteger)
    scope: Mapped[str] = mapped_column(String(8), nullable=False, default='PO', server_default='PO')
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default='true', nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    removed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    removed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    order = relationship('OperationsOrder', foreign_keys=[operations_order_id])
    line = relationship('OperationsOrderLine', foreign_keys=[operations_order_line_id, operations_order_id], overlaps='order')
    creator = relationship('User', foreign_keys=[created_by])
    remover = relationship('User', foreign_keys=[removed_by])
