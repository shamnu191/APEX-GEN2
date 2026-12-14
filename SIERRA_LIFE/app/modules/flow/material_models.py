"""Manufacturing extensions of the local inventory and procurement records.

RawLot has no quantity column. InventoryReceiptLocation remains the physical
position. Requirement and Reservation are planning commitments, never stock.
"""
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey,
                        Identity, Index, Numeric, String, Text, UniqueConstraint)
from sqlalchemy.orm import relationship
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.core.timezone import utcnow

def key():
    return db.Column(BigInteger, Identity(), primary_key=True)

def link(table, *, nullable=False, unique=False):
    return db.Column(BigInteger, ForeignKey(table+'.id', ondelete='RESTRICT'), nullable=nullable, unique=unique, index=not unique)

def amount():
    return db.Column(Numeric(29,9), default=0, nullable=False)

class RawLot(db.Model):
    __tablename__='flow_raw_lot'
    id=key()
    allocation_id=link('inventory_receipt_locations',unique=True)
    supplier_id=link('suppliers',nullable=True)
    customer_id=link('life_customers',nullable=True)
    owner=db.Column(String(20),nullable=False)
    received_on=db.Column(Date,nullable=False)
    status=db.Column(String(16),nullable=False,index=True,default='INVENTORY')
    # Verification identifies the one canonical Inventory position. It is not
    # a Quality inspection/release and never changes physical stock.
    inventory_verified_at=db.Column(DateTime(timezone=True))
    inventory_review_reason=db.Column(Text)
    notes=db.Column(Text)
    allocation=relationship('InventoryReceiptLocation')
    supplier=relationship('Supplier')
    customer=relationship('LifeCustomer')
    __table_args__=(
        Index('ix_flow_raw_lot_inventory_review','id',postgresql_where=db.text('inventory_verified_at IS NULL OR inventory_review_reason IS NOT NULL')),
        CheckConstraint("status IN ('INVENTORY','INSPECTION','QUARANTINE','HOLD','RELEASED','REJECTED')",name='ck_flow_lot_quality'),
        CheckConstraint("owner IN ('FACTORY','EXTERNAL','CUSTOMER') AND ((owner='CUSTOMER')=(customer_id IS NOT NULL))",name='ck_flow_lot_owner'),
    )

class Requirement(db.Model):
    __tablename__='flow_requirement'
    id=key()
    work_id=link('flow_work')
    material_id=link('items')
    bom_id=link('flow_bom')
    supplier_id=link('suppliers',nullable=True)
    customer_id=link('life_customers',nullable=True)
    required=amount()
    allocated=amount()
    shortage=amount()
    incoming=amount()
    purchase=amount()
    due_date=db.Column(Date)
    arrival=db.Column(Date)
    state=db.Column(String(24),nullable=False,index=True)
    preferred_lot_id=link('flow_raw_lot',nullable=True)
    promised_qty=amount()
    promised_date=db.Column(Date)
    notes=db.Column(Text)
    owner_id=link('users',nullable=True)
    updated_at=db.Column(DateTime(timezone=True),default=utcnow,onupdate=utcnow,nullable=False)
    work=relationship('Work')
    material=relationship('Item')
    supplier=relationship('Supplier')
    customer=relationship('LifeCustomer')
    __table_args__=(
        UniqueConstraint('work_id','bom_id','material_id',name='uq_flow_need_bom'),
        CheckConstraint('required>=0 and allocated>=0 and shortage>=0 and required=allocated+shortage and incoming>=0 and purchase>=0 and incoming+purchase<=shortage and promised_qty>=0',name='ck_flow_need_amounts'),
        Index('ix_flow_requirement_active','material_id','required'),
    )

class Reservation(db.Model):
    __tablename__='flow_reservation'
    id=key()
    requirement_id=link('flow_requirement')
    lot_id=link('flow_raw_lot')
    qty=amount()
    provisional=db.Column(Boolean,nullable=False)
    updated_at=db.Column(DateTime(timezone=True),default=utcnow,onupdate=utcnow,nullable=False)
    __table_args__=(
        UniqueConstraint('requirement_id','lot_id',name='uq_flow_need_lot'),
        CheckConstraint('qty>=0',name='ck_flow_reservation_amount'),
    )

class RawRequest(db.Model):
    """A generated line's provenance, not a second purchase order."""
    __tablename__='flow_raw_request'
    id=key()
    po_line_id=link('purchase_order_lines',unique=True)
    retired=db.Column(Boolean,nullable=False,default=False)
    surplus=amount()
    line=relationship('PurchaseOrderLine')

class Coverage(db.Model):
    """Maps incoming/draft supply to individual shortage records."""
    __tablename__='flow_supply_coverage'
    id=key()
    requirement_id=link('flow_requirement')
    po_line_id=link('purchase_order_lines')
    qty=amount()
    pending=db.Column(Boolean,nullable=False)
    requirement=relationship('Requirement')
    line=relationship('PurchaseOrderLine')
    __table_args__=(
        UniqueConstraint('requirement_id','po_line_id',name='uq_flow_need_supply'),
        CheckConstraint('qty>=0',name='ck_flow_cover_amount'),
    )

class MaterialUsage(db.Model):
    __tablename__='flow_material_usage'
    id=key()
    batch_id=link('flow_batch')
    work_id=link('flow_work')
    lot_id=link('flow_raw_lot')
    material_id=link('items')
    expected=amount()
    issued=amount()
    consumed=amount()
    returned=amount()
    loss=amount()
    settled=db.Column(Boolean,default=False,nullable=False)
    material=relationship('Item')
    lot=relationship('RawLot')
    work=relationship('Work')
    __table_args__=(
        UniqueConstraint('batch_id','work_id','lot_id',name='uq_flow_batch_work_lot'),
        CheckConstraint('issued>0 and expected>=0 and consumed>=0 and returned>=0 and loss>=0 and (not settled or consumed+returned+loss=issued)',name='ck_flow_issue_amounts'),
    )

class LotAction(db.Model):
    """Unique receipt or stock-adjustment key, held in the lot transaction."""
    __tablename__='flow_lot_action'
    id=key()
    actor_id=link('users')
    lot_id=link('flow_raw_lot')
    key_digest=db.Column(String(64),nullable=False,unique=True)
    created_at=db.Column(DateTime(timezone=True),default=utcnow,nullable=False)
