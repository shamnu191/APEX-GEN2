"""Append-only reversal lineage; live business records remain in their own tables."""
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import mapped_column
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

class AdminActionReversal(db.Model):
    __tablename__ = 'admin_action_reversals'
    __table_args__ = (
        UniqueConstraint('original_event_id', name='uq_admin_reversal_original'),
        UniqueConstraint('actor_id','request_key', name='uq_admin_reversal_request'),
        UniqueConstraint('reversal_event_id', name='uq_admin_reversal_event'),
        UniqueConstraint('compensation_event_id', name='uq_admin_reversal_compensation'),
        CheckConstraint('length(btrim(reason)) BETWEEN 1 AND 1000', name='ck_admin_reversal_reason'),
        CheckConstraint('handler_version = 1', name='ck_admin_reversal_version'),
        CheckConstraint("(handler_key='PO_TYPE_EDIT' AND po_type_id IS NOT NULL AND purchase_order_id IS NULL AND holding_id IS NULL AND retired_business_target IS NULL) OR (handler_key='ORDER_ETD_EDIT' AND po_type_id IS NULL AND holding_id IS NULL AND ((purchase_order_id IS NOT NULL AND retired_business_target IS NULL) OR (purchase_order_id IS NULL AND retired_business_target->>'target_table' = 'purchase_orders'))) OR (handler_key='UNUSED_HOLDING_CREATE' AND po_type_id IS NULL AND purchase_order_id IS NULL AND ((holding_id IS NOT NULL AND retired_business_target IS NULL) OR (holding_id IS NULL AND retired_business_target->>'target_table' = 'warehouse_stock_holdings')))", name='ck_admin_reversal_target'),
        CheckConstraint('original_event_id <> reversal_event_id AND original_event_id <> compensation_event_id AND reversal_event_id <> compensation_event_id', name='ck_admin_reversal_distinct_events'),
        Index('ix_admin_reversal_created','created_at','id'),
    )
    id = mapped_column(BigInteger, Identity(), primary_key=True)
    original_event_id = mapped_column(BigInteger, ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False)
    reversal_event_id = mapped_column(BigInteger, ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False)
    compensation_event_id = mapped_column(BigInteger, ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False)
    actor_id = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    po_type_id = mapped_column(BigInteger, ForeignKey('po_types.id', ondelete='RESTRICT'))
    purchase_order_id = mapped_column(BigInteger, ForeignKey('purchase_orders.id', ondelete='RESTRICT'))
    holding_id = mapped_column(BigInteger, ForeignKey('warehouse_stock_holdings.id', ondelete='RESTRICT'))
    # Admin audit history retains a signed-off source identity after an authorized
    # business reset removes the original transaction. Never delete this row.
    retired_business_target = mapped_column(JSONB, nullable=True)
    handler_key = mapped_column(String(40), nullable=False)
    handler_version = mapped_column(Integer, nullable=False, default=1)
    request_key = mapped_column(String(36), nullable=False)
    request_hash = mapped_column(String(64), nullable=False)
    reason = mapped_column(Text, nullable=False)
    before_values = mapped_column(JSONB, nullable=False)
    after_values = mapped_column(JSONB, nullable=False)
    created_at = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
