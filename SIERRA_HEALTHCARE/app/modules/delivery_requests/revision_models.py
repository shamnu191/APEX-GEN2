"""Append-only, relational Warehouse proposal history and substitution mapping."""
from sqlalchemy import BigInteger, Identity, ForeignKey, Integer, String, Text, DateTime, CheckConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow

class DeliveryOfferRevision(db.Model):
    suggestions = db.relationship("DeliveryOfferSuggestion", back_populates="revision", cascade="save-update, merge", order_by="DeliveryOfferSuggestion.id")
    __tablename__ = 'delivery_offer_revisions'
    __table_args__ = (UniqueConstraint('offer_id','version',name='uq_delivery_revision_version'),)
    id = db.Column(BigInteger, Identity(), primary_key=True)
    offer_id = db.Column(BigInteger, ForeignKey('delivery_request_offers.id',ondelete='RESTRICT'),nullable=False,index=True)
    version = db.Column(Integer,nullable=False)
    event = db.Column(String(32),nullable=False)
    status = db.Column(String(32),nullable=False)
    actor_id = db.Column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),nullable=False,index=True)
    remarks = db.Column(Text)
    warehouse_remarks = db.Column(Text)
    delivery_timing_snapshot = db.Column(JSONB, nullable=True)
    created_at = db.Column(DateTime(timezone=True),nullable=False,default=utcnow)
    actor = db.relationship('User')
    offer = db.relationship('DeliveryRequestOffer')
    lines = db.relationship('DeliveryOfferRevisionLine',back_populates='revision',lazy='selectin',order_by='DeliveryOfferRevisionLine.id')

class DeliveryOfferRevisionLine(db.Model):
    __tablename__ = 'delivery_offer_revision_lines'
    __table_args__ = (UniqueConstraint('revision_id','request_line_id',name='uq_delivery_revision_line'),
        CheckConstraint("preparation_method IS NULL OR preparation_method IN ('ORIGINAL','REPLACEMENT')",name='ck_dr_revision_lines_preparation_method'))
    id = db.Column(BigInteger,Identity(),primary_key=True)
    revision_id = db.Column(BigInteger,ForeignKey('delivery_offer_revisions.id',ondelete='RESTRICT'),nullable=False,index=True)
    request_line_id = db.Column(BigInteger,ForeignKey('delivery_request_lines.id',ondelete='RESTRICT'),nullable=False,index=True)
    preparation_method = db.Column(String(16),nullable=True)
    disposition = db.Column(String(24),nullable=False)
    original_qty = db.Column(BigInteger,nullable=False)
    physical_qty = db.Column(BigInteger,nullable=False)
    replacement_group_id = db.Column(BigInteger,ForeignKey('delivery_replacement_groups.id',ondelete='RESTRICT'),index=True)
    fulfillment_owner_request_line_id = db.Column(BigInteger,ForeignKey('delivery_request_lines.id',ondelete='RESTRICT'),index=True)
    unable_remark = db.Column(Text)
    revision = db.relationship('DeliveryOfferRevision',back_populates='lines')
    request_line = db.relationship('DeliveryRequestLine',foreign_keys=[request_line_id])
    allocations = db.relationship('DeliveryOfferRevisionAllocation',lazy='selectin',order_by='DeliveryOfferRevisionAllocation.id')

class DeliveryOfferRevisionAllocation(db.Model):
    __tablename__ = 'delivery_offer_revision_allocations'
    __table_args__ = (CheckConstraint('quantity > 0',name='ck_delivery_revision_allocation_qty'),)
    id = db.Column(BigInteger,Identity(),primary_key=True)
    revision_line_id = db.Column(BigInteger,ForeignKey('delivery_offer_revision_lines.id',ondelete='RESTRICT'),nullable=False,index=True)
    item_id = db.Column(BigInteger,ForeignKey('items.id',ondelete='RESTRICT'),nullable=False,index=True)
    inventory_receipt_id = db.Column(BigInteger,ForeignKey('inventory_receipts.id',ondelete='RESTRICT'),nullable=False,index=True)
    inventory_allocation_id = db.Column(BigInteger,ForeignKey('inventory_receipt_locations.id',ondelete='RESTRICT'),nullable=False,index=True)
    location_id = db.Column(BigInteger,ForeignKey('locations.id',ondelete='RESTRICT'),nullable=False,index=True)
    quantity = db.Column(BigInteger,nullable=False)
    item = db.relationship('Item')
    location = db.relationship('Location')
    receipt = db.relationship('InventoryReceipt')

class DeliveryReplacementGroup(db.Model):
    __tablename__ = 'delivery_replacement_groups'
    __table_args__ = (UniqueConstraint('offer_id','version','position',name='uq_delivery_replacement_group_position'),
        CheckConstraint("mapping_mode IN ('EXPLICIT','COLLECTIVE') AND (mapping_mode = 'EXPLICIT' OR allocation_owner_request_line_id IS NOT NULL)",name='ck_delivery_group_mapping_mode'))
    id = db.Column(BigInteger,Identity(),primary_key=True)
    offer_id = db.Column(BigInteger,ForeignKey('delivery_request_offers.id',ondelete='RESTRICT'),nullable=False,index=True)
    version = db.Column(Integer,nullable=False)
    position = db.Column(Integer,nullable=False)
    operations_order_id = db.Column(BigInteger,ForeignKey('operations_orders.id',ondelete='RESTRICT'),nullable=False,index=True)
    confirmed_by_user_id = db.Column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),nullable=False,index=True)
    equivalence_remarks = db.Column(Text,nullable=False)
    mapping_mode = db.Column(String(16),nullable=False,default='EXPLICIT',server_default='EXPLICIT')
    allocation_owner_request_line_id = db.Column(BigInteger,ForeignKey('delivery_request_lines.id',ondelete='RESTRICT'),index=True)
    created_at = db.Column(DateTime(timezone=True),nullable=False,default=utcnow)
    originals = db.relationship('DeliveryReplacementOriginal',lazy='selectin',order_by='DeliveryReplacementOriginal.id')
    items = db.relationship('DeliveryReplacementItem',lazy='selectin',order_by='DeliveryReplacementItem.id')

class DeliveryReplacementOriginal(db.Model):
    __tablename__ = 'delivery_replacement_originals'
    __table_args__ = (UniqueConstraint('group_id','request_line_id',name='uq_delivery_group_original'),CheckConstraint('qty_to_satisfy > 0',name='ck_delivery_group_original_qty'))
    id = db.Column(BigInteger,Identity(),primary_key=True)
    group_id = db.Column(BigInteger,ForeignKey('delivery_replacement_groups.id',ondelete='RESTRICT'),nullable=False,index=True)
    request_line_id = db.Column(BigInteger,ForeignKey('delivery_request_lines.id',ondelete='RESTRICT'),nullable=False,index=True)
    qty_to_satisfy = db.Column(BigInteger,nullable=False)
    request_line = db.relationship('DeliveryRequestLine')

class DeliveryReplacementItem(db.Model):
    __tablename__ = 'delivery_replacement_items'
    __table_args__ = (UniqueConstraint('group_id','item_id',name='uq_delivery_group_item'),CheckConstraint('quantity > 0',name='ck_delivery_group_item_qty'))
    id = db.Column(BigInteger,Identity(),primary_key=True)
    group_id = db.Column(BigInteger,ForeignKey('delivery_replacement_groups.id',ondelete='RESTRICT'),nullable=False,index=True)
    item_id = db.Column(BigInteger,ForeignKey('items.id',ondelete='RESTRICT'),nullable=False,index=True)
    quantity = db.Column(BigInteger,nullable=False)
    item = db.relationship('Item')
    mappings = db.relationship('DeliveryReplacementMapping',lazy='selectin',order_by='DeliveryReplacementMapping.id')

class DeliveryReplacementMapping(db.Model):
    __tablename__ = 'delivery_replacement_mappings'
    __table_args__ = (UniqueConstraint('original_id','replacement_id',name='uq_delivery_group_mapping'),CheckConstraint('physical_qty > 0 AND satisfied_qty > 0',name='ck_delivery_group_mapping_qty'))
    id = db.Column(BigInteger,Identity(),primary_key=True)
    original_id = db.Column(BigInteger,ForeignKey('delivery_replacement_originals.id',ondelete='RESTRICT'),nullable=False,index=True)
    replacement_id = db.Column(BigInteger,ForeignKey('delivery_replacement_items.id',ondelete='RESTRICT'),nullable=False,index=True)
    physical_qty = db.Column(BigInteger,nullable=False)
    satisfied_qty = db.Column(BigInteger,nullable=False)
    original = db.relationship('DeliveryReplacementOriginal')
