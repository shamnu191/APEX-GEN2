"""Immutable physical stock and source coverage are independent normalized ledgers.

Only final confirmed operations create these rows. No model stores preparation
state. Existing transfer, invoice, booking and historical records remain intact.
"""
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class DeliveryConnectionCorrection(db.Model):
    """Append-only document correction audit; never a physical stock movement."""
    __tablename__ = 'customer_delivery_connection_corrections'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    correction_ref = db.Column(String(40), nullable=False, unique=True)
    scope_kind = db.Column(String(16), nullable=False)
    invoice_id = db.Column(BigInteger, ForeignKey('invoices.id', ondelete='RESTRICT'))
    transfer_out_id = db.Column(BigInteger, ForeignKey('transfer_outs.id', ondelete='RESTRICT'))
    delivery_note_id = db.Column(BigInteger, ForeignKey('delivery_notes.id', ondelete='RESTRICT'))
    reason = db.Column(Text, nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'))
    actor_name = db.Column(String(200), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    previous_values = db.Column(JSONB, nullable=False)
    new_values = db.Column(JSONB, nullable=False)
    __table_args__ = (
        CheckConstraint("scope_kind IN ('INVOICE','TRANSFER_OUT','DELIVERY_NOTE')", name='ck_delivery_correction_scope'),
        CheckConstraint("(scope_kind = 'INVOICE' AND invoice_id IS NOT NULL AND transfer_out_id IS NULL AND delivery_note_id IS NULL) OR (scope_kind = 'TRANSFER_OUT' AND transfer_out_id IS NOT NULL AND invoice_id IS NULL AND delivery_note_id IS NULL) OR (scope_kind = 'DELIVERY_NOTE' AND delivery_note_id IS NOT NULL AND invoice_id IS NULL AND transfer_out_id IS NULL)", name='ck_delivery_correction_identity'),
        Index('ix_delivery_correction_invoice', 'invoice_id', 'id'),
        Index('ix_delivery_correction_transfer', 'transfer_out_id', 'id'),
        Index('ix_delivery_correction_note', 'delivery_note_id', 'id'),
        Index('ix_delivery_correction_actor', 'actor_id', 'id'))


class DeliveryArrangement(db.Model):
    __tablename__ = 'customer_delivery_arrangements'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    arrangement_ref = db.Column(String(40), nullable=False, unique=True)
    method = db.Column(String(16), nullable=False)
    customer_key = db.Column(String(300), nullable=False)
    reason = db.Column(Text)
    authorized_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (CheckConstraint("method IN ('ORIGINAL','REPLACEMENT')", name='ck_customer_arrangement_method'),
        Index('ix_customer_arrangement_customer', 'customer_key', 'id'))


class DeliveryShipment(db.Model):
    __tablename__ = 'customer_delivery_shipments'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    shipment_ref = db.Column(String(40), nullable=False, unique=True)
    transfer_out_id = db.Column(BigInteger, ForeignKey('transfer_outs.id', ondelete='RESTRICT'), nullable=False)
    arrangement_id = db.Column(BigInteger, ForeignKey('customer_delivery_arrangements.id', ondelete='RESTRICT'), nullable=False)
    operations_booking_id = db.Column(BigInteger, ForeignKey('operations_bookings.id', ondelete='RESTRICT'))
    delivery_request_offer_line_id = db.Column(BigInteger, ForeignKey('delivery_request_offer_lines.id', ondelete='RESTRICT'))
    delivery_request_id = db.Column(BigInteger, ForeignKey('delivery_requests.id', ondelete='RESTRICT'))
    remarks = db.Column(Text)
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    arrangement = db.relationship('DeliveryArrangement')
    transfer = db.relationship('TransferOut')
    __table_args__ = (UniqueConstraint('transfer_out_id', 'arrangement_id', name='uq_customer_delivery_transfer_arrangement'),
        Index('ix_customer_delivery_arrangement', 'arrangement_id', 'id'),
        Index('ix_customer_delivery_booking', 'operations_booking_id', 'id'),
        Index('ix_customer_delivery_offer_line', 'delivery_request_offer_line_id', 'id'),
        Index('ix_customer_delivery_request', 'delivery_request_id', 'id'))


class DeliveryCoverage(db.Model):
    __tablename__ = 'customer_delivery_coverages'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    coverage_ref = db.Column(String(40), nullable=False, unique=True)
    shipment_id = db.Column(BigInteger, ForeignKey('customer_delivery_shipments.id', ondelete='RESTRICT'), nullable=False)
    invoice_line_id = db.Column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'))
    delivery_note_line_id = db.Column(BigInteger, ForeignKey('delivery_note_lines.id', ondelete='RESTRICT'))
    covered_qty = db.Column(BigInteger, nullable=False)
    revoked_correction_id = db.Column(BigInteger, ForeignKey('customer_delivery_connection_corrections.id', ondelete='RESTRICT'), index=True)
    shipment = db.relationship('DeliveryShipment')
    __table_args__ = (CheckConstraint('(invoice_line_id IS NOT NULL) <> (delivery_note_line_id IS NOT NULL)', name='ck_customer_coverage_source'),
        CheckConstraint('covered_qty >= 0', name='ck_customer_coverage_quantity'),
        UniqueConstraint('shipment_id', 'invoice_line_id', name='uq_customer_coverage_invoice'),
        UniqueConstraint('shipment_id', 'delivery_note_line_id', name='uq_customer_coverage_note'),
        Index('ix_customer_coverage_invoice', 'invoice_line_id', 'id'),
        Index('ix_customer_coverage_note', 'delivery_note_line_id', 'id'))


class DeliveryPhysical(db.Model):
    __tablename__ = 'customer_delivery_physical'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    physical_ref = db.Column(String(40), nullable=False, unique=True)
    shipment_id = db.Column(BigInteger, ForeignKey('customer_delivery_shipments.id', ondelete='RESTRICT'), nullable=False)
    transfer_out_line_id = db.Column(BigInteger, ForeignKey('transfer_out_lines.id', ondelete='RESTRICT'), nullable=False)
    physical_qty = db.Column(BigInteger, nullable=False)
    # An ORIGINAL pool has exact one-to-one quantity lineage; a replacement
    # pool deliberately does not invent item-to-item conversions.
    original_coverage_id = db.Column(BigInteger, ForeignKey('customer_delivery_coverages.id', ondelete='RESTRICT'))
    delivery_note_id = db.Column(BigInteger, ForeignKey('delivery_notes.id', ondelete='RESTRICT'))
    shipment = db.relationship('DeliveryShipment')
    transfer_line = db.relationship('TransferOutLine')
    __table_args__ = (CheckConstraint('physical_qty > 0', name='ck_customer_physical_quantity'),
        UniqueConstraint('shipment_id','transfer_out_line_id','original_coverage_id', name='uq_customer_physical_original'),
        Index('uq_customer_physical_pool','shipment_id','transfer_out_line_id',unique=True,postgresql_where=text('original_coverage_id IS NULL')),
        Index('ix_customer_physical_transfer_line', 'transfer_out_line_id', 'id'),
        Index('ix_customer_physical_note', 'delivery_note_id', 'id'),
        Index('ix_customer_physical_coverage', 'original_coverage_id', 'id'))


class DeliveryReconciliation(db.Model):
    __tablename__ = 'customer_delivery_reconciliations'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    reconciliation_ref = db.Column(String(40), nullable=False, unique=True)
    method = db.Column(String(16), nullable=False)
    reason = db.Column(Text, nullable=False)
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_correction_id = db.Column(BigInteger, ForeignKey('customer_delivery_connection_corrections.id', ondelete='RESTRICT'), index=True)
    revoked_correction_id = db.Column(BigInteger, ForeignKey('customer_delivery_connection_corrections.id', ondelete='RESTRICT'), index=True)
    __table_args__ = (CheckConstraint("method IN ('ORIGINAL','REPLACEMENT')", name='ck_customer_reconciliation_method'),
        Index('ix_customer_reconciliation_actor', 'created_by', 'id'))


class DeliveryReconciliationPhysical(db.Model):
    __tablename__ = 'customer_delivery_reconciliation_physical'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    physical_ref = db.Column(String(40), nullable=False, unique=True)
    reconciliation_id = db.Column(BigInteger, ForeignKey('customer_delivery_reconciliations.id', ondelete='RESTRICT'), nullable=False)
    delivery_physical_id = db.Column(BigInteger, ForeignKey('customer_delivery_physical.id', ondelete='RESTRICT'), nullable=False)
    physical_qty = db.Column(BigInteger, nullable=False)
    __table_args__ = (CheckConstraint('physical_qty > 0', name='ck_customer_reconciliation_physical_qty'),
        UniqueConstraint('reconciliation_id','delivery_physical_id', name='uq_customer_reconciliation_physical'),
        Index('ix_customer_reconciliation_physical_source', 'delivery_physical_id', 'id'))


class DeliveryReconciliationCoverage(db.Model):
    __tablename__ = 'customer_delivery_reconciliation_coverages'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    coverage_ref = db.Column(String(40), nullable=False, unique=True)
    reconciliation_id = db.Column(BigInteger, ForeignKey('customer_delivery_reconciliations.id', ondelete='RESTRICT'), nullable=False)
    invoice_line_id = db.Column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False)
    covered_qty = db.Column(BigInteger, nullable=False)
    __table_args__ = (CheckConstraint('covered_qty >= 0', name='ck_customer_reconciliation_coverage_qty'),
        UniqueConstraint('reconciliation_id','invoice_line_id', name='uq_customer_reconciliation_invoice'),
        Index('ix_customer_reconciliation_invoice', 'invoice_line_id', 'id'))


class DeliveryCoverageAdjustment(db.Model):
    """Explicit original-coverage corrections for replacement return arrangements."""
    __tablename__ = 'customer_delivery_coverage_adjustments'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    adjustment_ref = db.Column(String(40), nullable=False, unique=True)
    coverage_id = db.Column(BigInteger, ForeignKey('customer_delivery_coverages.id', ondelete='RESTRICT'))
    reconciliation_coverage_id = db.Column(BigInteger, ForeignKey('customer_delivery_reconciliation_coverages.id', ondelete='RESTRICT'))
    transfer_return_id = db.Column(BigInteger, ForeignKey('transfer_out_returns.id', ondelete='RESTRICT'), nullable=False)
    released_qty = db.Column(BigInteger, nullable=False)
    reason = db.Column(Text, nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (CheckConstraint('(coverage_id IS NOT NULL) <> (reconciliation_coverage_id IS NOT NULL)', name='ck_customer_adjustment_source'),
        CheckConstraint('released_qty > 0', name='ck_customer_adjustment_quantity'),
        Index('ix_customer_adjustment_coverage', 'coverage_id', 'id'),
        Index('ix_customer_adjustment_reconciliation', 'reconciliation_coverage_id', 'id'),
        Index('ix_customer_adjustment_return', 'transfer_return_id', 'id'))


class BookingInvoiceAllocation(db.Model):
    """Exact explicit booking obligation invoiced without releasing physical stock."""
    __tablename__ = 'customer_booking_invoice_allocations'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    allocation_ref = db.Column(String(40), nullable=False, unique=True)
    booking_id = db.Column(BigInteger, ForeignKey('operations_bookings.id', ondelete='RESTRICT'))
    # Private / Cash bookings already have permanent approved offer lines.
    # Reuse that identity instead of inventing an Operations PO or booking.
    delivery_request_offer_line_id = db.Column(BigInteger, ForeignKey('delivery_request_offer_lines.id', ondelete='RESTRICT'))
    invoice_line_id = db.Column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False)
    quantity = db.Column(BigInteger, nullable=False)
    revoked_correction_id = db.Column(BigInteger, ForeignKey('customer_delivery_connection_corrections.id', ondelete='RESTRICT'))
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (CheckConstraint('quantity > 0', name='ck_customer_booking_invoice_qty'),
        CheckConstraint('(booking_id IS NOT NULL) <> (delivery_request_offer_line_id IS NOT NULL)', name='ck_customer_booking_invoice_source'),
        Index('uq_customer_booking_invoice_active', 'booking_id', 'invoice_line_id', unique=True,
              postgresql_where=text('revoked_correction_id IS NULL')),
        Index('uq_customer_request_invoice_active', 'delivery_request_offer_line_id', 'invoice_line_id', unique=True,
              postgresql_where=text('revoked_correction_id IS NULL')),
        Index('ix_customer_booking_invoice_line', 'invoice_line_id', 'id'),
        Index('ix_customer_booking_invoice_booking', 'booking_id', 'id'),
        Index('ix_customer_booking_invoice_offer_line', 'delivery_request_offer_line_id', 'id'),
        Index('ix_customer_booking_invoice_revoked', 'revoked_correction_id', 'id'))


class DeliveryReconciliationCommitment(db.Model):
    """Exact original PO obligation financially reconciled by an invoice.

    This is independent of replacement physical quantities. It never posts an
    invoice or changes the displayed PO balance.
    """
    __tablename__ = 'customer_delivery_reconciliation_commitments'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    commitment_ref = db.Column(String(40), nullable=False, unique=True)
    reconciliation_id = db.Column(BigInteger, ForeignKey('customer_delivery_reconciliations.id', ondelete='RESTRICT'), nullable=False)
    invoice_line_id = db.Column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False)
    delivery_note_line_id = db.Column(BigInteger, ForeignKey('delivery_note_lines.id', ondelete='RESTRICT'))
    po_link_coverage_id = db.Column(BigInteger, ForeignKey('delivery_note_po_link_coverages.id', ondelete='RESTRICT'))
    quantity = db.Column(BigInteger, nullable=False)
    __table_args__ = (
        CheckConstraint('(delivery_note_line_id IS NOT NULL) <> (po_link_coverage_id IS NOT NULL)', name='ck_customer_recon_commitment_source'),
        CheckConstraint('quantity > 0', name='ck_customer_recon_commitment_quantity'),
        Index('ix_customer_recon_commitment_note', 'delivery_note_line_id', 'id'),
        Index('ix_customer_recon_commitment_po', 'po_link_coverage_id', 'id'),
        Index('ix_customer_recon_commitment_invoice', 'invoice_line_id', 'id'))
