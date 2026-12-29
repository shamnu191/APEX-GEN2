"""Permanent Healthcare return history and partial expiry allocations."""
import sqlalchemy as sa
from ...extensions import db
from ...core.timezone import utcnow


class HospitalReturn(db.Model):
    __tablename__ = "hospital_returns"
    id = sa.Column(sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False)
    return_ref = sa.Column(sa.String(32), nullable=False)
    action_id = sa.Column(sa.BigInteger(), sa.ForeignKey('healthcare_workflow_actions.id'), nullable=False)
    area_id = sa.Column(sa.BigInteger(), sa.ForeignKey('sales_areas.id'), nullable=False)
    hospital = sa.Column(sa.String(200), nullable=False)
    return_date = sa.Column(sa.Date(), nullable=False)
    reference = sa.Column(sa.String(120), nullable=True)
    remarks = sa.Column(sa.Text(), nullable=True)
    transfer_return_id = sa.Column(sa.BigInteger(), sa.ForeignKey('transfer_out_returns.id'), nullable=True)
    expired_return_id = sa.Column(sa.BigInteger(), sa.ForeignKey('expired_returns.id'), nullable=True)
    actor_id = sa.Column(sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False)
    created_at = sa.Column(sa.DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        sa.Index('uq_hospital_returns_return_ref', 'return_ref', unique=True),
        sa.Index('uq_hospital_returns_action_id', 'action_id', unique=True),
        sa.Index('ix_hospital_returns_area_id', 'area_id', unique=False),
        sa.Index('ix_hospital_returns_return_date', 'return_date', unique=False),
        sa.Index('uq_hospital_returns_transfer_return_id', 'transfer_return_id', unique=True),
        sa.Index('uq_hospital_returns_expired_return_id', 'expired_return_id', unique=True),
        sa.Index('ix_hospital_returns_actor_id', 'actor_id', unique=False),
        sa.Index('ix_hospital_returns_created_at', 'created_at', unique=False),
    )


class ReturnBatch(db.Model):
    __tablename__ = "hospital_return_batches"
    id = sa.Column(sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False)
    return_id = sa.Column(sa.BigInteger(), sa.ForeignKey('hospital_returns.id'), nullable=False)
    receipt_id = sa.Column(sa.BigInteger(), sa.ForeignKey('inventory_receipts.id'), nullable=False)
    item_id = sa.Column(sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False)
    item_name = sa.Column(sa.Text(), nullable=False)
    item_code = sa.Column(sa.Text(), nullable=False)
    uom = sa.Column(sa.String(80), nullable=False)
    batch = sa.Column(sa.String(128), nullable=False)
    mfg_date = sa.Column(sa.Date(), nullable=False)
    exp_date = sa.Column(sa.Date(), nullable=False)
    quantity = sa.Column(sa.BigInteger(), nullable=False)
    classification = sa.Column(sa.String(16), nullable=False)
    __table_args__ = (
        sa.Index('ix_hospital_return_batches_return_id', 'return_id', unique=False),
        sa.Index('ix_hospital_return_batches_receipt_id', 'receipt_id', unique=False),
        sa.Index('ix_hospital_return_batches_item_id', 'item_id', unique=False),
    )


class ReturnPlace(db.Model):
    __tablename__ = "hospital_return_places"
    id = sa.Column(sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False)
    batch_id = sa.Column(sa.BigInteger(), sa.ForeignKey('hospital_return_batches.id'), nullable=False)
    position_id = sa.Column(sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id'), nullable=False)
    location_id = sa.Column(sa.BigInteger(), sa.ForeignKey('locations.id'), nullable=False)
    warehouse = sa.Column(sa.String(160), nullable=False)
    location = sa.Column(sa.Text(), nullable=False)
    quantity = sa.Column(sa.BigInteger(), nullable=False)
    __table_args__ = (
        sa.Index('ix_hospital_return_places_batch_id', 'batch_id', unique=False),
        sa.Index('ix_hospital_return_places_position_id', 'position_id', unique=False),
        sa.Index('ix_hospital_return_places_location_id', 'location_id', unique=False),
    )


class ExpiryPortion(db.Model):
    __tablename__ = "inventory_expiry_portions"
    id = sa.Column(sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False)
    action_id = sa.Column(sa.BigInteger(), sa.ForeignKey('healthcare_workflow_actions.id'), nullable=False)
    receipt_id = sa.Column(sa.BigInteger(), sa.ForeignKey('inventory_receipts.id'), nullable=False)
    position_id = sa.Column(sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id'), nullable=False)
    location_id = sa.Column(sa.BigInteger(), sa.ForeignKey('locations.id'), nullable=False)
    place_id = sa.Column(sa.BigInteger(), sa.ForeignKey('hospital_return_places.id'), nullable=True)
    quantity = sa.Column(sa.BigInteger(), nullable=False)
    pending_qty = sa.Column(sa.BigInteger(), nullable=False)
    actor_id = sa.Column(sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False)
    created_at = sa.Column(sa.DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        sa.Index('ix_inventory_expiry_portions_action_id', 'action_id', unique=False),
        sa.Index('ix_inventory_expiry_portions_receipt_id', 'receipt_id', unique=False),
        sa.Index('ix_inventory_expiry_portions_position_id', 'position_id', unique=False),
        sa.Index('ix_inventory_expiry_portions_location_id', 'location_id', unique=False),
        sa.Index('uq_inventory_expiry_portions_place_id', 'place_id', unique=True),
        sa.Index('ix_inventory_expiry_portions_actor_id', 'actor_id', unique=False),
    )
