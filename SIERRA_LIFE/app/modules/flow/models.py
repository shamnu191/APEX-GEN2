"""Manufacturing assignments extend issued PO lines. All references here are local."""
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from ...extensions import db
from ...core.timezone import utcnow


def pk():
    return db.Column(BigInteger, Identity(), primary_key=True)


def fk(table, nullable=False):
    return db.Column(BigInteger, ForeignKey(table + '.id', ondelete='RESTRICT'), nullable=nullable, index=True)


def created():
    return db.Column(DateTime(timezone=True), nullable=False, default=utcnow)


class Child(db.Model):
    __tablename__ = 'flow_child'
    id = pk()
    po_id = fk('purchase_orders')
    line_id = fk('flow_line')
    sequence = db.Column(BigInteger, nullable=False)
    reference = db.Column(db.String(160), nullable=False, unique=True)
    created_at = created()
    __table_args__ = (UniqueConstraint('po_id','line_id'), UniqueConstraint('po_id','sequence'))


class Work(db.Model):
    """One allocation of the PO line, never another purchasing demand."""
    __tablename__ = 'flow_work'
    id = pk()
    po_id = fk('purchase_orders')
    po_line_id = db.Column(BigInteger, ForeignKey('purchase_order_lines.id'), nullable=False, unique=True)
    item_id = fk('items')
    line_id = fk('flow_line', True)
    child_id = fk('flow_child', True)
    item_root_line_id = db.Column(BigInteger, ForeignKey('purchase_order_lines.id'), nullable=False)
    item_sequence = db.Column(BigInteger, nullable=False)
    item_line_reference = db.Column(db.String(160), nullable=False)
    reference_pending = db.Column(db.Boolean, nullable=False, server_default=db.false(), default=False)
    # Applicable recipe for the uncommitted remainder. Committed production,
    # legacy slot parts and output allocations keep separate BOM snapshots.
    bom_id = fk('flow_bom', True)
    pack_rate_id = fk('flow_conversion', True)
    pieces_per_unit = db.Column(BigInteger, nullable=False, default=1, server_default='1')
    requested_qty = db.Column(BigInteger, nullable=False)
    sales_line_id = fk('operations_order_lines', True)
    ordered = db.Column(BigInteger, nullable=False)
    confirmed = db.Column(BigInteger, nullable=False, default=0)
    produced = db.Column(BigInteger, nullable=False, default=0)
    can_produce = db.Column(BigInteger, nullable=False, default=0)
    priority = db.Column(db.Integer, nullable=False, default=0)
    material_status = db.Column(db.String(40), nullable=False, default='SETUP')
    status = db.Column(db.String(24), nullable=False, default='SETUP')
    error = db.Column(db.Text)
    due_date = db.Column(db.Date)
    created_at = created()
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    po = db.relationship('PurchaseOrder')
    po_line = db.relationship('PurchaseOrderLine', foreign_keys=[po_line_id])
    line = db.relationship('ProductionLine')
    item = db.relationship('Item')
    bom = db.relationship('Bom')
    child = db.relationship('Child')
    __table_args__ = (
        Index('uq_flow_item_sequence','po_id','item_sequence',unique=True,postgresql_where=text('po_line_id=item_root_line_id')),
        Index('ix_flow_item_reference','item_line_reference'),
        Index('ix_flow_reference_pending','po_id',postgresql_where=text('reference_pending')),
        CheckConstraint('item_sequence > 0',name='ck_flow_item_sequence'),
        Index('ix_flow_work_queue', 'status', 'line_id', 'id'),
        Index('ix_flow_work_due', 'due_date', 'id'),
        Index('ix_flow_work_material', 'material_status', 'id'),
        CheckConstraint("status IN ('SETUP','PENDING','PROPOSED','CONFIRMED','CANCELLED','REJECTED')"),
        CheckConstraint('ordered>0 AND requested_qty>0 AND confirmed>=0 AND produced BETWEEN 0 AND confirmed AND can_produce>=0'),
        CheckConstraint('(line_id IS NULL)=(child_id IS NULL)'),
    )


class Change(db.Model):
    __tablename__ = 'flow_change'
    id = pk()
    work_id = fk('flow_work')
    actor_id = fk('users')
    kind = db.Column(db.String(24), nullable=False)
    status = db.Column(db.String(20), nullable=False)
    reason = db.Column(db.Text)
    proposed_qty = db.Column(BigInteger, nullable=False)
    original_qty = db.Column(BigInteger, default=0, nullable=False)
    created_at = created()
    decided_at = db.Column(DateTime(timezone=True))
    decision_reason = db.Column(db.Text)
    decided_by = db.Column(db.String(255))
    schedules = db.relationship('Schedule', order_by='Schedule.due_date')
    work = db.relationship('Work')
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED') AND proposed_qty>=0"),
        Index('uq_flow_active_change', 'work_id', unique=True, postgresql_where=text("status='PENDING'")),
    )


class Schedule(db.Model):
    __tablename__ = 'flow_schedule'
    id = pk()
    work_id = fk('flow_work')
    change_id = fk('flow_change')
    qty = db.Column(BigInteger, nullable=False)
    due_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False)
    created_at = created()
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','APPROVED','REPLACED','REJECTED') AND qty>0"),
        UniqueConstraint('change_id','due_date'),
        Index('ix_flow_schedule_work_status','work_id','status'),
    )


class TeamAccess(db.Model):
    __tablename__ = 'flow_team_access'
    id = pk()
    user_id = fk('users')
    line_id = fk('flow_line')
    active = db.Column(db.Boolean, nullable=False)
    __table_args__ = (UniqueConstraint('user_id','line_id'),
        Index('ix_flow_staff_line_active','line_id','user_id',postgresql_where=text('active')),)


class CustomerAccess(db.Model):
    __tablename__ = 'flow_customer_access'
    id = pk()
    user_id = fk('users')
    customer_id = fk('life_customers')
    active = db.Column(db.Boolean, nullable=False)
    __table_args__ = (UniqueConstraint('user_id','customer_id'),)


class Profile(db.Model):
    __tablename__ = 'flow_profile'
    id = pk()
    user_id = db.Column(BigInteger, ForeignKey('users.id'), nullable=False, unique=True)
    limit_customers = db.Column(db.Boolean, nullable=False, default=False, server_default=text('false'))
    language = db.Column(db.String(2), default='en', nullable=False)
    release = db.Column(db.Boolean, default=False, nullable=False)
    approve_bom = db.Column(db.Boolean, default=False, nullable=False)
    layout = db.Column(JSONB, nullable=False, default=dict)
    __table_args__ = (CheckConstraint("language IN ('en','ar')"),)


class Document(db.Model):
    """Private database storage, matching existing immutable Factory PDF storage."""
    __tablename__ = 'flow_document'
    id = pk()
    kind = db.Column(db.String(32), nullable=False)
    record_id = db.Column(BigInteger, nullable=False)
    actor_id = fk('users')
    filename = db.Column(db.String(200), nullable=False)
    digest = db.Column(db.String(64), nullable=False)
    media_type = db.Column(db.String(48), nullable=False)
    body = db.deferred(db.Column(db.LargeBinary, nullable=False))
    created_at = created()
    __table_args__ = (
        UniqueConstraint('kind','record_id','digest'),
        CheckConstraint("kind IN ('work','batch','raw_lot','requirement','load')"),
        CheckConstraint('octet_length(body) between 1 and 8388608'),
    )

