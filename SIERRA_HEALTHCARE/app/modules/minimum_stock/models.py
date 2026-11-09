"""Planning targets and durable, user-owned import previews in the central DB."""
from sqlalchemy import BigInteger, Identity, ForeignKey, String, Text, DateTime, CheckConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class MinimumStockLevel(db.Model):
    __tablename__ = 'minimum_stock_levels'
    __table_args__ = (CheckConstraint('quantity IS NULL OR quantity >= 0', name='ck_minimum_stock_quantity'),
                      CheckConstraint('version >= 1', name='ck_minimum_stock_version'))
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), primary_key=True)
    quantity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    updated_by: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class MinimumStockImport(db.Model):
    __tablename__ = 'minimum_stock_imports'
    __table_args__ = (CheckConstraint("status IN ('PREVIEW','APPLIED')", name='ck_minimum_stock_import_status'),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='PREVIEW')
    counts: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    applied_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))


class MinimumStockImportRow(db.Model):
    __tablename__ = 'minimum_stock_import_rows'
    __table_args__ = (UniqueConstraint('import_id', 'row_number', name='uq_minimum_stock_import_row'),
        CheckConstraint("result IN ('Changed','Unchanged','Invalid','Conflict')", name='ck_minimum_stock_import_result'))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    import_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('minimum_stock_imports.id', ondelete='RESTRICT'), nullable=False, index=True)
    row_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), index=True)
    item_code: Mapped[str] = mapped_column(String(160), nullable=False)
    nupco_code: Mapped[str] = mapped_column(String(160), nullable=False)
    item_name: Mapped[str] = mapped_column(String(300), nullable=False)
    old_quantity: Mapped[int | None] = mapped_column(BigInteger)
    new_quantity: Mapped[int | None] = mapped_column(BigInteger)
    expected_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
