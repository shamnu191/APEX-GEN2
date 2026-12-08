"""Permanent delivery documents with preserved issued item identities."""
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class DeliveryNote(db.Model):
    __tablename__ = 'delivery_notes'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    note_ref = db.Column(String(40), nullable=False, unique=True)
    note_date = db.Column(Date, nullable=False)
    po_mode = db.Column(String(16), nullable=False)
    operations_order_id = db.Column(BigInteger, ForeignKey('operations_orders.id', ondelete='RESTRICT'))
    source_booking_header_id = db.Column(BigInteger, ForeignKey('operations_booking_headers.id', ondelete='RESTRICT'))
    customer_name = db.Column(String(300), nullable=False)
    facility_name = db.Column(String(300))
    city = db.Column(String(180))
    customer_reference = db.Column(String(300))
    area = db.Column(String(180), nullable=False)
    destination = db.Column(String(500), nullable=False)
    remarks = db.Column(Text)
    status = db.Column(String(16), nullable=False, default='ACTIVE', server_default='ACTIVE')
    version = db.Column(Integer, nullable=False, default=1, server_default='1')
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    updated_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    cancelled_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    cancelled_at = db.Column(DateTime(timezone=True))
    cancellation_reason = db.Column(Text)
    order = db.relationship('OperationsOrder')
    creator = db.relationship('User', foreign_keys=[created_by])
    lines = db.relationship('DeliveryNoteLine', back_populates='note', order_by='DeliveryNoteLine.id', passive_deletes=True)
    __table_args__ = (
        CheckConstraint("po_mode IN ('WITH_PO','WITHOUT_PO')", name='ck_delivery_note_po_mode'),
        CheckConstraint("(po_mode='WITH_PO' AND operations_order_id IS NOT NULL) OR (po_mode='WITHOUT_PO' AND operations_order_id IS NULL)", name='ck_delivery_note_original_po'),
        CheckConstraint("status IN ('ACTIVE','CANCELLED')", name='ck_delivery_note_status'),
        CheckConstraint('version > 0', name='ck_delivery_note_version'),
        Index('ix_delivery_notes_created', 'created_at', 'id'),
        Index('ix_delivery_notes_order', 'operations_order_id', 'id'),
        Index('ix_delivery_notes_customer', 'customer_name', 'id'),
        Index('ix_delivery_notes_actor', 'created_by', 'id'),
        Index('ix_delivery_notes_status_date', 'status', 'note_date', 'id'),
        Index('ix_delivery_notes_number_norm', func.upper(func.btrim(note_ref))),
    )


class DeliveryNoteLine(db.Model):
    __tablename__ = 'delivery_note_lines'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    line_ref = db.Column(String(40), nullable=False, unique=True)
    delivery_note_id = db.Column(BigInteger, ForeignKey('delivery_notes.id', ondelete='RESTRICT'), nullable=False)
    item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), nullable=False)
    operations_order_line_id = db.Column(BigInteger, ForeignKey('operations_order_lines.id', ondelete='RESTRICT'))
    issued_qty = db.Column(BigInteger, nullable=False)
    amendment_qty_delta = db.Column(BigInteger, nullable=False, default=0, server_default='0')
    cancelled_qty = db.Column(BigInteger, nullable=False, default=0, server_default='0')
    item_code_snapshot = db.Column(String(160), nullable=False)
    item_name_snapshot = db.Column(String(500), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    note = db.relationship('DeliveryNote', back_populates='lines')
    item = db.relationship('Item')
    operations_line = db.relationship('OperationsOrderLine')
    __table_args__ = (
        CheckConstraint('issued_qty > 0', name='ck_delivery_note_line_issued'),
        CheckConstraint('cancelled_qty >= 0 AND cancelled_qty <= issued_qty + amendment_qty_delta', name='ck_delivery_note_line_effective'),
        UniqueConstraint('delivery_note_id', 'operations_order_line_id', name='uq_delivery_note_po_line'),
        Index('ix_delivery_note_lines_note', 'delivery_note_id', 'id'),
        Index('ix_delivery_note_lines_po', 'operations_order_line_id', 'id'),
        Index('ix_delivery_note_lines_item', 'item_id', 'id'),
    )

    @hybrid_property
    def effective_qty(self):
        return max(0, int(self.issued_qty or 0) + int(self.amendment_qty_delta or 0) - int(self.cancelled_qty or 0))

    @effective_qty.expression
    def effective_qty(cls):
        return func.greatest(0, cls.issued_qty + cls.amendment_qty_delta - cls.cancelled_qty)

    @property
    def operations_order_id(self):
        return self.note.operations_order_id


class DeliveryNoteHistory(db.Model):
    __tablename__ = 'delivery_note_history'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    history_ref = db.Column(String(40), nullable=False, unique=True)
    delivery_note_id = db.Column(BigInteger, ForeignKey('delivery_notes.id', ondelete='RESTRICT'), nullable=False)
    action = db.Column(String(64), nullable=False)
    previous_values = db.Column(JSONB, nullable=False, default=dict)
    new_values = db.Column(JSONB, nullable=False, default=dict)
    reason = db.Column(Text)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    actor_name = db.Column(String(200), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (Index('ix_delivery_note_history_note', 'delivery_note_id', 'id'),)


class DeliveryNotePOLink(db.Model):
    __tablename__ = 'delivery_note_po_links'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    link_ref = db.Column(String(40), nullable=False, unique=True)
    delivery_note_id = db.Column(BigInteger, ForeignKey('delivery_notes.id', ondelete='RESTRICT'), nullable=False)
    operations_order_id = db.Column(BigInteger, ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False)
    method = db.Column(String(16), nullable=False)
    planned = db.Column(Boolean, nullable=False, default=False, server_default='false')
    created_correction_id = db.Column(BigInteger, ForeignKey('customer_delivery_connection_corrections.id', ondelete='RESTRICT'))
    revoked_correction_id = db.Column(BigInteger, ForeignKey('customer_delivery_connection_corrections.id', ondelete='RESTRICT'))
    remarks = db.Column(Text, nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    order = db.relationship('OperationsOrder')
    __table_args__ = (CheckConstraint("method IN ('ORIGINAL','REPLACEMENT')", name='ck_delivery_note_po_method'),
        Index('ix_delivery_note_po_note', 'delivery_note_id', 'id'), Index('ix_delivery_note_po_order', 'operations_order_id', 'id'),
        Index('ix_delivery_note_po_active', 'delivery_note_id', 'revoked_correction_id', 'id'))


class DeliveryNotePOLinkCoverage(db.Model):
    __tablename__ = 'delivery_note_po_link_coverages'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    line_ref = db.Column(String(40), nullable=False, unique=True)
    link_id = db.Column(BigInteger, ForeignKey('delivery_note_po_links.id', ondelete='RESTRICT'), nullable=False)
    operations_order_line_id = db.Column(BigInteger, ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False)
    covered_qty = db.Column(BigInteger, nullable=False)
    __table_args__ = (CheckConstraint('covered_qty > 0', name='ck_delivery_note_po_covered'),
        UniqueConstraint('link_id', 'operations_order_line_id', name='uq_delivery_note_po_coverage'),
        Index('ix_delivery_note_po_coverage_line', 'operations_order_line_id', 'id'))


class DeliveryNotePOLinkPhysical(db.Model):
    __tablename__ = 'delivery_note_po_link_physical'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    line_ref = db.Column(String(40), nullable=False, unique=True)
    link_id = db.Column(BigInteger, ForeignKey('delivery_note_po_links.id', ondelete='RESTRICT'), nullable=False)
    delivery_physical_id = db.Column(BigInteger, ForeignKey('customer_delivery_physical.id', ondelete='RESTRICT'))
    physical_qty = db.Column(BigInteger)
    delivery_note_line_id = db.Column(BigInteger, ForeignKey('delivery_note_lines.id', ondelete='RESTRICT'))
    planned_qty = db.Column(BigInteger)
    __table_args__ = (CheckConstraint('physical_qty > 0', name='ck_delivery_note_po_physical_qty'),
        CheckConstraint('(delivery_physical_id IS NOT NULL AND physical_qty IS NOT NULL AND physical_qty > 0 AND delivery_note_line_id IS NULL AND planned_qty IS NULL) OR (delivery_physical_id IS NULL AND physical_qty IS NULL AND delivery_note_line_id IS NOT NULL AND planned_qty IS NOT NULL AND planned_qty > 0)', name='ck_delivery_note_po_source_shape'),
        UniqueConstraint('link_id', 'delivery_physical_id', name='uq_delivery_note_po_physical'),
        UniqueConstraint('link_id', 'delivery_note_line_id', name='uq_delivery_note_po_planned_source'),
        Index('ix_delivery_note_po_physical_source', 'delivery_physical_id', 'id'),
        Index('ix_delivery_note_po_planned_source', 'delivery_note_line_id', 'id'))
