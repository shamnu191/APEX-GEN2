"""Immutable source identities. Quantities are read from the fulfillment ledgers."""
from sqlalchemy import BigInteger, Column, DateTime, Identity, String, ForeignKey, Date
from sqlalchemy.dialects.postgresql import UUID
from ...extensions import db


def key(name, optional=False):
    return Column(BigInteger, ForeignKey(name+'.id'), nullable=optional)


class Note(db.Model):
    __tablename__ = 'celiac_notes'
    id = Column(BigInteger, Identity(), primary_key=True)
    hospital_id = key('celiac_hospitals')
    area_id = key('sales_areas')
    order_id = key('operations_orders')
    created_by = key('users')
    created_at = Column(DateTime(timezone=True),server_default=db.func.clock_timestamp())
    token = Column(UUID(as_uuid=False))
    digest = Column(String)
    hospital = Column(String)
    area = Column(String)
    po_number = Column(String)
    internal_po = Column(String)
    seq = Column(BigInteger)
    reference = Column(String)
    status = Column(String, default='ACTIVE')


class Attached(db.Model):
    __tablename__ = 'celiac_note_invoices'
    id = Column(BigInteger, Identity(), primary_key=True)
    note_id = key('celiac_notes')
    invoice_id = key('invoices')
    invoice_number = Column(String)
    active = Column(db.Boolean, default=True)


class Contribution(db.Model):
    __tablename__ = 'celiac_note_lines'
    id = Column(BigInteger, Identity(), primary_key=True)
    attachment_id = key('celiac_note_invoices')
    invoice_line_id = key('invoice_lines')
    po_line_id = key('operations_order_lines')
    item_id = key('items')
    uom = Column(String)
    qty = Column(BigInteger)


class Event(db.Model):
    __tablename__ = 'celiac_note_events'
    id = Column(BigInteger, Identity(), primary_key=True)
    note_id = key('celiac_notes')
    seq = Column(BigInteger)
    delivered_on = Column(Date)
    actor_id = key('users',True)
    created_at = Column(DateTime(timezone=True),server_default=db.func.clock_timestamp())
    event_group = Column(UUID(as_uuid=False))
    transfer_id = key('transfer_outs',True)
    reference = Column(String)
    token = Column(UUID(as_uuid=False))
    digest = Column(String)
    voided_by = key('users',True)
    voided_at = Column(DateTime(timezone=True))
    void_reason = Column(String)


class Quantity(db.Model):
    __tablename__ = 'celiac_note_quantities'
    id = Column(BigInteger, Identity(), primary_key=True)
    event_id = key('celiac_note_events')
    note_line_id = key('celiac_note_lines')
    qty = Column(BigInteger)
