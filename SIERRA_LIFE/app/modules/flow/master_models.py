"""Sierra Life master extensions. Item remains the identity for every stock movement."""
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey,
                        Identity, Index, Integer, Numeric, String, UniqueConstraint, text)
from sqlalchemy.orm import relationship

from ...core.timezone import utcnow
from ...extensions import db


class ProductionLine(db.Model):
    __tablename__ = 'flow_line'
    __table_args__ = (
        Index('ix_flow_line_active_name', 'active', 'name'),
        CheckConstraint("length(trim(code)) > 0 AND length(trim(name)) > 0 AND length(trim(team)) > 0"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    code = Column(String(40), unique=True, nullable=False)
    name = Column(String(120), unique=True, nullable=False)
    team = Column(String(120), nullable=False)
    active = Column(Boolean, nullable=False, default=True, server_default='true')
    created_at = Column(DateTime(timezone=True), default=utcnow, server_default=db.func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, server_default=db.func.now(), onupdate=utcnow, nullable=False)


class FactoryItem(db.Model):
    """Absence means unclassified historical or signed, unresolved Item."""
    __tablename__ = 'flow_item'
    __table_args__ = (
        CheckConstraint("kind='FINISHED' OR (kind='RAW' AND line_id IS NULL AND content_qty IS NULL)", name='ck_flow_item_manufacturing'),
        CheckConstraint("(content_qty IS NULL AND content_uom_id IS NULL) OR (content_qty IS NOT NULL AND content_qty>0 AND content_uom_id IS NOT NULL)", name='ck_flow_item_content'),
        Index('ix_flow_item_kind_line', 'kind', 'line_id', 'item_id'),
    )
    item_id = Column(BigInteger, ForeignKey('items.id'), primary_key=True, autoincrement=False)
    kind = Column(String(12), nullable=False)
    line_id = Column(BigInteger, ForeignKey('flow_line.id'), index=True)
    content_qty = Column(Numeric(22,9))
    content_uom_id = Column(BigInteger, ForeignKey('item_measurement_units.id'))
    content_uom = relationship('MeasurementUnit', foreign_keys=[content_uom_id])
    item = relationship('Item')
    line = relationship('ProductionLine')
    classified_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    classified_by = Column(BigInteger, ForeignKey('users.id'))


class Bom(db.Model):
    """Entries are append-only. Approval changes which version new work may use."""
    __tablename__ = 'flow_bom'
    __table_args__ = (
        CheckConstraint("(content_qty IS NULL AND content_uom_id IS NULL) OR (content_qty IS NOT NULL AND content_qty>0 AND content_uom_id IS NOT NULL)", name='ck_flow_bom_content'),
        UniqueConstraint('item_id', 'version', name='uq_flow_bom_version'),
        CheckConstraint("status IN ('DRAFT','APPROVED','RETIRED') AND version > 0"),
        Index('uq_flow_bom_approved', 'item_id', unique=True, postgresql_where=text("status = 'APPROVED'")),
        Index('uq_flow_bom_draft', 'item_id', unique=True, postgresql_where=text("status = 'DRAFT'")),
        Index('ix_flow_bom_status_item', 'status', 'item_id'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    item_id = Column(BigInteger, ForeignKey('items.id'), nullable=False)
    version = Column(Integer, nullable=False)
    status = Column(String(12), nullable=False, default='DRAFT')
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_by = Column(BigInteger, ForeignKey('users.id'))
    approved_at = Column(DateTime(timezone=True))
    approved_by = Column(BigInteger, ForeignKey('users.id'))
    retired_at = Column(DateTime(timezone=True))
    content_qty = Column(Numeric(22,9))
    content_uom_id = Column(BigInteger, ForeignKey('item_measurement_units.id'))
    content_uom = relationship('MeasurementUnit', foreign_keys=[content_uom_id])
    entries = relationship('BomEntry', order_by='BomEntry.id')


class UnitConversion(db.Model):
    """An explicit, reviewed unit equivalence for one material, never a global guess."""
    __tablename__ = 'flow_conversion'
    __table_args__ = (
        CheckConstraint("factor > 0 AND factor < 10000000000000 AND source_id <> target_id"),
        Index('uq_flow_unit_pair', 'material_id', 'source_id', unique=True, postgresql_where=text("active")),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    material_id = Column(BigInteger, ForeignKey('items.id'), nullable=False)
    source_id = Column(BigInteger, ForeignKey('item_measurement_units.id'), nullable=False)
    target_id = Column(BigInteger, ForeignKey('item_measurement_units.id'), nullable=False)
    factor = Column(Numeric(22,9), nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    approved_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    approved_by = Column(BigInteger, ForeignKey('users.id'), nullable=False)
    retired_at = Column(DateTime(timezone=True))
    retired_by = Column(BigInteger, ForeignKey('users.id'))
    source = relationship('MeasurementUnit', foreign_keys=[source_id])
    target = relationship('MeasurementUnit', foreign_keys=[target_id])


class BomEntry(db.Model):
    __tablename__ = 'flow_bom_entry'
    __table_args__ = (
        CheckConstraint("qty > 0 AND qty < 10000000000000"),
        CheckConstraint("(measured_qty IS NULL AND measured_uom_id IS NULL AND conversion_id IS NULL) OR (measured_qty IS NOT NULL AND measured_qty>0 AND (measured_uom_id IS NOT NULL OR conversion_id IS NOT NULL))", name='ck_flow_bom_measurement'),
        UniqueConstraint('bom_id', 'material_id', name='uq_flow_bom_material'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    bom_id = Column(BigInteger, ForeignKey('flow_bom.id'), nullable=False)
    material_id = Column(BigInteger, ForeignKey('items.id'), nullable=False, index=True)
    qty = Column(Numeric(22, 9), nullable=False)
    uom_id = Column(BigInteger, ForeignKey('item_measurement_units.id'), nullable=False)
    customer_supplied = Column(Boolean, nullable=False, default=False, server_default='false')
    conversion_id = Column(BigInteger, ForeignKey('flow_conversion.id'))
    measured_qty = Column(Numeric(22,9))
    conversion = relationship('UnitConversion')
    material = relationship('Item')
    uom = relationship('MeasurementUnit', foreign_keys=[uom_id])
    measured_uom_id = Column(BigInteger, ForeignKey('item_measurement_units.id'))
    measured_uom = relationship('MeasurementUnit', foreign_keys=[measured_uom_id])


class AlternativeLine(db.Model):
    __tablename__ = 'flow_alternative_line'
    __table_args__ = (UniqueConstraint('item_id','line_id',name='uq_flow_item_alt_line'),)
    id = Column(BigInteger, Identity(), primary_key=True)
    item_id = Column(BigInteger, ForeignKey('items.id'), nullable=False)
    line_id = Column(BigInteger, ForeignKey('flow_line.id'), nullable=False, index=True)
    active = Column(Boolean, default=True, nullable=False)
