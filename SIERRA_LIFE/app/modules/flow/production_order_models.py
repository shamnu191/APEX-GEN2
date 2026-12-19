"""Schedule commitments and exact material bookings in the existing Life ledger."""
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey, Identity, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from ...extensions import db
from ...core.timezone import utcnow

class ProductionOrder(db.Model):
    __tablename__='flow_production_order'
    id=Column(BigInteger,Identity(),primary_key=True)
    work_id=Column(BigInteger,ForeignKey('flow_work.id'),nullable=False,index=True)
    schedule_id=Column(BigInteger,ForeignKey('flow_schedule.id'),nullable=False,index=True)
    bom_id=Column(BigInteger,ForeignKey('flow_bom.id'),nullable=False)
    line_id=Column(BigInteger,ForeignKey('flow_line.id'),nullable=False,index=True)
    qty=Column(BigInteger,nullable=False)
    produced_qty=Column(BigInteger,nullable=False,default=0)
    loss_qty=Column(BigInteger,nullable=False,default=0)
    status=Column(String(12),nullable=False,default='PENDING',index=True)
    request_key=Column(String(128),nullable=False,unique=True)
    digest=Column(String(64),nullable=False)
    revision=Column(Integer,nullable=False,default=1)
    created_by=Column(BigInteger,ForeignKey('users.id'),nullable=False)
    started_by=Column(BigInteger,ForeignKey('users.id'))
    created_at=Column(DateTime(timezone=True),nullable=False,default=utcnow)
    started_at=Column(DateTime(timezone=True))
    completed_at=Column(DateTime(timezone=True))
    slot_id=Column(BigInteger,ForeignKey('flow_slot.id'),unique=True)
    parked_at=Column(DateTime(timezone=True))
    clock_stop=Column(DateTime(timezone=True))
    idle_ms=Column(BigInteger)
    draft_text=Column(Text)
    run_batch_id=Column(BigInteger,ForeignKey('flow_batch.id'),unique=True)
    remarks=Column(Text)
    work=relationship('Work')
    schedule=relationship('Schedule')
    bom=relationship('Bom')
    line=relationship('ProductionLine')
    bookings=relationship('ProductionBooking',order_by='ProductionBooking.id')
    __table_args__=(CheckConstraint("qty>0 AND produced_qty>=0 AND loss_qty>=0 AND produced_qty+loss_qty<=qty"),CheckConstraint("status IN ('PENDING','RUNNING','COMPLETED','CANCELLED')"),)
    @property
    def remaining(self):return self.qty-self.produced_qty-self.loss_qty

class ProductionBooking(db.Model):
    __tablename__='flow_production_booking'
    id=Column(BigInteger,Identity(),primary_key=True)
    order_id=Column(BigInteger,ForeignKey('flow_production_order.id'),nullable=False,index=True)
    material_id=Column(BigInteger,ForeignKey('items.id'),nullable=False)
    lot_id=Column(BigInteger,ForeignKey('flow_raw_lot.id'),nullable=False,index=True)
    qty=Column(Numeric(29,9),nullable=False)
    lot=relationship('RawLot')
    material=relationship('Item')
    __table_args__=(UniqueConstraint('order_id','lot_id'),CheckConstraint('qty>0'),)

class ProductionCompletion(db.Model):
    __tablename__='flow_production_completion'
    id=Column(BigInteger,Identity(),primary_key=True)
    order_id=Column(BigInteger,ForeignKey('flow_production_order.id'),nullable=False,index=True)
    request_key=Column(String(128),nullable=False,unique=True)
    digest=Column(String(64),nullable=False)
    actor_id=Column(BigInteger,ForeignKey('users.id'),nullable=False)
    created_at=Column(DateTime(timezone=True),nullable=False,default=utcnow)
    qty=Column(BigInteger,nullable=False)
    loss_qty=Column(BigInteger,nullable=False)
    remarks=Column(Text)
    __table_args__=(CheckConstraint('qty>=0 AND loss_qty>=0 AND qty+loss_qty>0'),)

class ProductionConsumption(db.Model):
    __tablename__='flow_production_consumption'
    id=Column(BigInteger,Identity(),primary_key=True)
    completion_id=Column(BigInteger,ForeignKey('flow_production_completion.id'),nullable=False,index=True)
    usage_id=Column(BigInteger,ForeignKey('flow_material_usage.id'),nullable=False,index=True)
    unit_id=Column(BigInteger,ForeignKey('item_measurement_units.id'),nullable=False)
    conversion_id=Column(BigInteger,ForeignKey('flow_conversion.id'))
    entered_consumed=Column(Numeric(29,9),nullable=False)
    entered_returned=Column(Numeric(29,9),nullable=False)
    entered_loss=Column(Numeric(29,9),nullable=False)
    consumed=Column(Numeric(29,9),nullable=False)
    returned=Column(Numeric(29,9),nullable=False)
    loss=Column(Numeric(29,9),nullable=False)
    __table_args__=(UniqueConstraint('completion_id','usage_id'),CheckConstraint('consumed>=0 AND returned>=0 AND loss>=0'),)

class CompletionMaterial(db.Model):
    """Immutable operator totals; source deductions remain ProductionConsumption."""
    __tablename__ = 'flow_completion_material'
    id = Column(BigInteger, Identity(), primary_key=True)
    completion_id = Column(BigInteger, ForeignKey('flow_production_completion.id'), nullable=False, index=True)
    material_id = Column(BigInteger, ForeignKey('items.id'), nullable=False)
    unit_id = Column(BigInteger, ForeignKey('item_measurement_units.id'), nullable=False)
    conversion_id = Column(BigInteger, ForeignKey('flow_conversion.id'))
    booked_qty = Column(Numeric(29,9), nullable=False)
    entered_consumed = Column(Numeric(29,9), nullable=False)
    entered_returned = Column(Numeric(29,9), nullable=False)
    entered_loss = Column(Numeric(29,9), nullable=False)
    consumed = Column(Numeric(29,9), nullable=False)
    returned = Column(Numeric(29,9), nullable=False)
    loss = Column(Numeric(29,9), nullable=False)
    extra_issued = Column(Numeric(29,9), nullable=False)
    selection_method = Column(String(8), nullable=False)
    __table_args__ = (UniqueConstraint('completion_id', 'material_id', name='uq_flow_completion_material'),
        CheckConstraint('booked_qty>=0 AND entered_consumed>=0 AND entered_returned>=0 AND entered_loss>=0 AND '
                        'consumed>=0 AND returned>=0 AND loss>=0 AND extra_issued>=0'),
        CheckConstraint("selection_method IN ('FEFO','MANUAL')"))
