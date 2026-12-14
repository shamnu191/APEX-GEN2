"""Issued letters and exact provenance, never a stock or booking ledger."""
from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class GuaranteeLetter(db.Model):
    __tablename__ = 'healthcare_guarantee_letters'
    __table_args__ = (
        UniqueConstraint('reference', name='uq_hc_gl_reference'),
        CheckConstraint("document_status IN ('Issued','Void')", name='ck_hc_gl_status'),
        Index('ix_hc_gl_issued', 'issue_date', 'id'),
        Index('ix_hc_gl_po', 'operations_order_id', 'id'),
        Index('uq_hc_gl_active_scope', 'scope_digest', unique=True, postgresql_where=text("document_status = 'Issued'")),
    )
    id = db.Column(BigInteger, Identity(), primary_key=True)
    reference = db.Column(String(48), nullable=False)
    operations_order_id = db.Column(BigInteger, ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False)
    po_number = db.Column(String(120), nullable=False)
    issue_date = db.Column(Date, nullable=False)
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    creator_name = db.Column(String(200), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    recipient = db.Column(String(300), nullable=False)
    attention = db.Column(String(200), nullable=False)
    recipient_evidence = db.Column(JSONB, nullable=False)
    template_version = db.Column(String(48), nullable=False)
    wording = db.Column(Text, nullable=False)
    closing_wording = db.Column(Text, nullable=False)
    asset_digest = db.Column(String(64), nullable=False)
    scope_digest = db.Column(String(64), nullable=False)
    document_status = db.Column(String(8), nullable=False, default='Issued', server_default='Issued')
    proforma_number = db.Column(String(200))
    voided_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    voided_at = db.Column(DateTime(timezone=True))
    void_reason = db.Column(Text)
    lines = db.relationship('GuaranteeLetterLine', order_by='GuaranteeLetterLine.id', passive_deletes=True)
    asn_link = db.relationship('GuaranteeLetterASN', uselist=False, passive_deletes=True)


class GuaranteeLetterLine(db.Model):
    __tablename__ = 'healthcare_guarantee_letter_lines'
    __table_args__ = (
        UniqueConstraint('letter_id','operations_entry_id','item_id','batch','mfg_date','exp_date','uom', name='uq_hc_gl_print_group'),
        CheckConstraint('quantity > 0', name='ck_hc_gl_line_quantity'),
        CheckConstraint('exp_date > mfg_date', name='ck_hc_gl_line_dates'),
        Index('ix_hc_gl_line_letter', 'letter_id', 'id'),
        Index('ix_hc_gl_line_po', 'operations_entry_id', 'id'),
        Index('ix_hc_gl_line_item', 'item_id', 'id'),
        Index('ix_hc_gl_line_receipt', 'anchor_receipt_id'),
    )
    id = db.Column(BigInteger, Identity(), primary_key=True)
    letter_id = db.Column(BigInteger, ForeignKey('healthcare_guarantee_letters.id', ondelete='RESTRICT'), nullable=False)
    operations_entry_id = db.Column(BigInteger, ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False)
    item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), nullable=False)
    anchor_receipt_id = db.Column(BigInteger, ForeignKey('inventory_receipts.id', ondelete='RESTRICT'), nullable=False)
    line_number = db.Column(String(80), nullable=False)
    item_name = db.Column(String(500), nullable=False)
    item_code = db.Column(String(160), nullable=False)
    batch = db.Column(String(128), nullable=False)
    mfg_date = db.Column(Date, nullable=False)
    exp_date = db.Column(Date, nullable=False)
    uom = db.Column(String(40), nullable=False, default='units')
    quantity = db.Column(BigInteger, nullable=False)
    stock_evidence = db.relationship('GuaranteeLetterStockEvidence', order_by='GuaranteeLetterStockEvidence.id', passive_deletes=True)


class GuaranteeLetterStockEvidence(db.Model):
    __tablename__ = 'healthcare_guarantee_letter_stock'
    __table_args__ = (
        UniqueConstraint('letter_line_id','inventory_allocation_id', name='uq_hc_gl_stock_source'),
        CheckConstraint('quantity > 0 AND available_at_issue >= quantity', name='ck_hc_gl_stock_quantity'),
        Index('ix_hc_gl_stock_line','letter_line_id'),
        Index('ix_hc_gl_stock_receipt','inventory_receipt_id'),
        Index('ix_hc_gl_stock_source','inventory_allocation_id'),
        Index('ix_hc_gl_stock_location','location_id'),
        Index('ix_hc_gl_stock_warehouse','warehouse_id'),
    )
    id = db.Column(BigInteger, Identity(), primary_key=True)
    letter_line_id = db.Column(BigInteger, ForeignKey('healthcare_guarantee_letter_lines.id', ondelete='RESTRICT'), nullable=False)
    inventory_receipt_id = db.Column(BigInteger, ForeignKey('inventory_receipts.id', ondelete='RESTRICT'), nullable=False)
    inventory_allocation_id = db.Column(BigInteger, ForeignKey('inventory_receipt_locations.id', ondelete='RESTRICT'), nullable=False)
    location_id = db.Column(BigInteger, ForeignKey('locations.id', ondelete='RESTRICT'), nullable=False)
    warehouse_id = db.Column(BigInteger, ForeignKey('warehouses.id', ondelete='RESTRICT'), nullable=False)
    quantity = db.Column(BigInteger, nullable=False)
    available_at_issue = db.Column(BigInteger, nullable=False)


class GuaranteeLetterASN(db.Model):
    __tablename__ = 'healthcare_guarantee_letter_asns'
    __table_args__ = (UniqueConstraint('letter_id', name='uq_hc_gl_asn_once'), Index('ix_hc_gl_asn_header','asn_id','id'))
    id = db.Column(BigInteger, Identity(), primary_key=True)
    letter_id = db.Column(BigInteger, ForeignKey('healthcare_guarantee_letters.id', ondelete='RESTRICT'), nullable=False)
    asn_id = db.Column(BigInteger, ForeignKey('asn_booking_headers.id', ondelete='RESTRICT'), nullable=False)
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    reviewed_snapshot = db.Column(String(64))
    allocations = db.relationship('GuaranteeLetterASNAllocation', order_by='GuaranteeLetterASNAllocation.id', passive_deletes=True)


class GuaranteeLetterASNAllocation(db.Model):
    __tablename__ = 'healthcare_guarantee_letter_asn_allocations'
    __table_args__ = (
        UniqueConstraint('link_id','letter_line_id','allocation_line_id', name='uq_hc_gl_asn_allocation'),
        CheckConstraint('quantity > 0', name='ck_hc_gl_asn_quantity'),
        Index('ix_hc_gl_asn_alloc_link','link_id'), Index('ix_hc_gl_asn_alloc_line','letter_line_id'),
        Index('ix_hc_gl_asn_alloc_booking','booking_id'), Index('ix_hc_gl_asn_alloc_source','allocation_line_id'),
    )
    id = db.Column(BigInteger, Identity(), primary_key=True)
    link_id = db.Column(BigInteger, ForeignKey('healthcare_guarantee_letter_asns.id', ondelete='RESTRICT'), nullable=False)
    letter_line_id = db.Column(BigInteger, ForeignKey('healthcare_guarantee_letter_lines.id', ondelete='RESTRICT'), nullable=False)
    booking_id = db.Column(BigInteger, ForeignKey('operations_bookings.id', ondelete='RESTRICT'), nullable=False)
    allocation_line_id = db.Column(BigInteger, ForeignKey('operations_batch_allocation_lines.id', ondelete='RESTRICT'), nullable=False)
    quantity = db.Column(BigInteger, nullable=False)
