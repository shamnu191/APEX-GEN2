"""Standalone Life production. These side tables keep work and schedule FKs mandatory on sales runs."""
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey, Identity, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from ...extensions import db
from ...core.timezone import utcnow

class DirectOrder(db.Model):
    __tablename__='flow_direct_order'
    id=Column(BigInteger,Identity(),primary_key=True)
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
    parked_at=Column(DateTime(timezone=True))
    clock_stop=Column(DateTime(timezone=True))
    idle_ms=Column(BigInteger)
    draft_text=Column(Text)
    run_batch_id=Column(BigInteger,ForeignKey('flow_batch.id'),unique=True)
    remarks=Column(Text)
    bom=relationship('Bom')
    line=relationship('ProductionLine')
    bookings=relationship('DirectBooking',order_by='DirectBooking.id')
    item_id=Column(BigInteger,ForeignKey('items.id'),nullable=False)
    pieces_per_unit=Column(BigInteger,nullable=False)
    pack_rate_id=Column(BigInteger,ForeignKey('flow_conversion.id'))
    item=relationship('Item')
    work_id = slot_id = work = schedule = None

    @property
    def key(self):
        return 'D' + str(self.id)

    @property
    def reference(self):
        return 'PRD-' + self.key
    @property
    def remaining(self):return self.qty-self.produced_qty-self.loss_qty

class DirectBooking(db.Model):
    __tablename__='flow_direct_booking'
    id=Column(BigInteger,Identity(),primary_key=True)
    order_id=Column(BigInteger,ForeignKey('flow_direct_order.id'),nullable=False,index=True)
    material_id=Column(BigInteger,ForeignKey('items.id'),nullable=False)
    lot_id=Column(BigInteger,ForeignKey('flow_raw_lot.id'),nullable=False,index=True)
    qty=Column(Numeric(29,9),nullable=False)
    lot=relationship('RawLot')
    material=relationship('Item')
    __table_args__=(UniqueConstraint('order_id','lot_id'),)

class DirectCompletion(db.Model):
    __tablename__='flow_direct_completion'
    id=Column(BigInteger,Identity(),primary_key=True)
    order_id=Column(BigInteger,ForeignKey('flow_direct_order.id'),nullable=False,index=True)
    request_key=Column(String(128),nullable=False,unique=True)
    digest=Column(String(64),nullable=False)
    actor_id=Column(BigInteger,ForeignKey('users.id'),nullable=False)
    created_at=Column(DateTime(timezone=True),nullable=False,default=utcnow)
    qty=Column(BigInteger,nullable=False)
    loss_qty=Column(BigInteger,nullable=False)
    remarks=Column(Text)

class DirectUsage(db.Model):
    __tablename__ = 'flow_direct_usage'
    id = Column(BigInteger, Identity(), primary_key=True)
    batch_id = Column(BigInteger, ForeignKey('flow_batch.id'), nullable=False, index=True)
    lot_id = Column(BigInteger, ForeignKey('flow_raw_lot.id'), nullable=False)
    material_id = Column(BigInteger, ForeignKey('items.id'), nullable=False)
    expected = Column(Numeric(29,9), nullable=False)
    issued = Column(Numeric(29,9), nullable=False)
    consumed = Column(Numeric(29,9), default=0, nullable=False)
    returned = Column(Numeric(29,9), default=0, nullable=False)
    loss = Column(Numeric(29,9), default=0, nullable=False)
    settled = Column(Boolean, default=False, nullable=False)
    material = relationship('Item')
    lot = relationship('RawLot')
    work_id = work = None
    __table_args__ = (UniqueConstraint('batch_id','lot_id'),)


class DirectConsumption(db.Model):
    __tablename__='flow_direct_consumption'
    id=Column(BigInteger,Identity(),primary_key=True)
    completion_id=Column(BigInteger,ForeignKey('flow_direct_completion.id'),nullable=False,index=True)
    usage_id=Column(BigInteger,ForeignKey('flow_direct_usage.id'),nullable=False,index=True)
    unit_id=Column(BigInteger,ForeignKey('item_measurement_units.id'),nullable=False)
    conversion_id=Column(BigInteger,ForeignKey('flow_conversion.id'))
    entered_consumed=Column(Numeric(29,9),nullable=False)
    entered_returned=Column(Numeric(29,9),nullable=False)
    entered_loss=Column(Numeric(29,9),nullable=False)
    consumed=Column(Numeric(29,9),nullable=False)
    returned=Column(Numeric(29,9),nullable=False)
    loss=Column(Numeric(29,9),nullable=False)
    __table_args__=(UniqueConstraint('completion_id','usage_id'),)

class DirectCompletionMaterial(db.Model):
    """Immutable operator totals; source deductions remain ProductionConsumption."""
    __tablename__ = 'flow_direct_completion_material'
    id = Column(BigInteger, Identity(), primary_key=True)
    completion_id = Column(BigInteger, ForeignKey('flow_direct_completion.id'), nullable=False, index=True)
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
    __table_args__ = (UniqueConstraint('completion_id', 'material_id', name='uq_flow_direct_completion_material'),
        )


class DirectOutput(db.Model):
    __tablename__ = 'flow_direct_output'
    id = Column(BigInteger, Identity(), primary_key=True)
    batch_id = Column(BigInteger, ForeignKey('flow_batch.id'), unique=True, nullable=False)
    order_id = Column(BigInteger, ForeignKey('flow_direct_order.id'), nullable=False, index=True)
    completion_id = Column(BigInteger, ForeignKey('flow_direct_completion.id'), nullable=False, index=True)
    order = relationship('DirectOrder')
    batch = relationship('Batch', back_populates='direct_output')
