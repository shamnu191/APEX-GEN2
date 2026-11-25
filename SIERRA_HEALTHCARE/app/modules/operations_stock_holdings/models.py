"""Origin and immutable requested targets; never a second stock balance ledger."""
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import mapped_column
from SIERRA_HEALTHCARE.app.extensions import db


class OperationsStockHoldingOrigin(db.Model):
    __tablename__ = "operations_stock_holding_origins"
    __table_args__ = (CheckConstraint("jsonb_typeof(required_items) = 'object' AND required_items <> '{}'::jsonb",
                                    name="ck_osh_required_items"),)
    holding_id = mapped_column(BigInteger, ForeignKey("warehouse_stock_holdings.id", ondelete="RESTRICT"), primary_key=True)
    # String BIGINT keys/quantities survive JSON and browser precision exactly.
    required_items = mapped_column(JSONB, nullable=False)
