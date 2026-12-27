"""Destination-owned receiving identities for Life shipment handovers.

External IDs are qualified by source_instance and never foreign keys into Life.
All physical stock continues to use the established Warehouse/Inventory ledger.
"""
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class ReceivingUnit(db.Model):
    __tablename__ = 'intercompany_receiving_units'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    identity_key = db.Column(String(300), nullable=False, unique=True)
    kind = db.Column(String(16), nullable=False)
    code = db.Column(String(64))
    name = db.Column(Text, nullable=False)
    symbol = db.Column(String(160))
    source_standard = db.Column(String(32))
    source_revision = db.Column(String(64))
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (CheckConstraint("kind IN ('STANDARD','CUSTOM')", name='ck_receiving_unit_kind'),)


class ItemReceivingUnit(db.Model):
    __tablename__ = 'item_receiving_units'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), nullable=False, unique=True)
    unit_id = db.Column(BigInteger, ForeignKey('intercompany_receiving_units.id', ondelete='RESTRICT'), nullable=False, index=True)
    verified_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    verification_reason = db.Column(Text, nullable=False)
    verified_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    unit = db.relationship('ReceivingUnit')


class ShipmentItemMapping(db.Model):
    __tablename__ = 'shipment_item_mappings'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    source_instance = db.Column(String(36), nullable=False)
    source_item_id = db.Column(BigInteger, nullable=False)
    destination_item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), nullable=False, index=True)
    receiving_unit_id = db.Column(BigInteger, ForeignKey('intercompany_receiving_units.id', ondelete='RESTRICT'), nullable=False)
    source_uom_key = db.Column(String(300), nullable=False)
    source_item_snapshot = db.Column(JSONB, nullable=False)
    version = db.Column(BigInteger, nullable=False, default=1)
    verified_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (UniqueConstraint('source_instance','source_item_id',name='uq_shipment_item_mapping_source'),)
    item = db.relationship('Item')
    unit = db.relationship('ReceivingUnit')


class ShipmentItemMappingRevision(db.Model):
    __tablename__ = 'shipment_item_mapping_revisions'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    mapping_id = db.Column(BigInteger, ForeignKey('shipment_item_mappings.id', ondelete='RESTRICT'), nullable=False, index=True)
    version = db.Column(BigInteger, nullable=False)
    previous_item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'))
    destination_item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), nullable=False)
    receiving_unit_id = db.Column(BigInteger, ForeignKey('intercompany_receiving_units.id', ondelete='RESTRICT'), nullable=False)
    reason = db.Column(Text, nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (UniqueConstraint('mapping_id','version',name='uq_shipment_mapping_revision'),)


class IncomingShipment(db.Model):
    __tablename__ = 'incoming_shipment_handovers'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    source_instance = db.Column(String(36), nullable=False)
    source_shipment_id = db.Column(BigInteger, nullable=False)
    source_route_id = db.Column(BigInteger, nullable=False)
    route_version = db.Column(BigInteger, nullable=False)
    source_reference = db.Column(String(120), nullable=False)
    dispatch_reference = db.Column(String(120))
    bl_number = db.Column(String(100))
    container_number = db.Column(String(80))
    cleared_from_port_date = db.Column(Date, nullable=False)
    expected_arrival_date = db.Column(Date)
    sfda_status = db.Column(String(16))
    status = db.Column(String(16), nullable=False, default='ACTIVE')
    physical_status = db.Column(String(40), nullable=False, default='CLEARED_FROM_PORT')
    verification = db.Column(JSONB, nullable=False, default=dict)
    manifest = db.Column(JSONB, nullable=False)
    manifest_sha256 = db.Column(String(64), nullable=False)
    warehouse_id = db.Column(BigInteger, ForeignKey('warehouses.id', ondelete='RESTRICT'))
    arrival_date = db.Column(Date)
    arrived_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    arrival_operation_id = db.Column(String(80))
    arrival_request_event_id = db.Column(String(36))
    arrival_request_payload = db.Column(JSONB)
    arrival_authorization = db.Column(String(120))
    arrival_error = db.Column(Text)
    receiving_version = db.Column(BigInteger, nullable=False, default=0)
    last_sync_event_id = db.Column(String(36))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('source_instance','source_shipment_id','route_version',name='uq_incoming_shipment_route_version'),
        Index('ix_incoming_shipment_active_source','source_instance','source_shipment_id',unique=True,postgresql_where=text("status = 'ACTIVE'")),
        Index('ix_incoming_shipment_queue','status','physical_status','created_at','id'),
        CheckConstraint("status IN ('ACTIVE','WITHDRAWN')",name='ck_incoming_shipment_status'),
        CheckConstraint("physical_status IN ('CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')",name='ck_incoming_shipment_physical_status'),
        CheckConstraint('route_version > 0 AND receiving_version >= 0',name='ck_incoming_shipment_version'),
    )
    lines = db.relationship('IncomingShipmentLine',back_populates='handover',order_by='IncomingShipmentLine.id')
    warehouse = db.relationship('Warehouse')


class IncomingShipmentLine(db.Model):
    __tablename__ = 'incoming_shipment_lines'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    handover_id = db.Column(BigInteger, ForeignKey('incoming_shipment_handovers.id', ondelete='RESTRICT'), nullable=False, index=True)
    source_line_id = db.Column(BigInteger, nullable=False)
    source_purchase_order_id = db.Column(BigInteger, nullable=False)
    source_purchase_order_line_id = db.Column(BigInteger, nullable=False)
    source_item_id = db.Column(BigInteger, nullable=False)
    source_po_reference = db.Column(String(120), nullable=False)
    source_po_line = db.Column(String(100))
    destination_item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), index=True)
    mapping_id = db.Column(BigInteger, ForeignKey('shipment_item_mappings.id', ondelete='RESTRICT'))
    mapping_version = db.Column(BigInteger)
    quantity = db.Column(BigInteger, nullable=False)
    source_snapshot = db.Column(JSONB, nullable=False)
    __table_args__ = (
        UniqueConstraint('handover_id','source_line_id',name='uq_incoming_shipment_source_line'),
        CheckConstraint('quantity > 0',name='ck_incoming_shipment_line_qty'),
    )
    handover = db.relationship('IncomingShipment',back_populates='lines')
    item = db.relationship('Item')
    batches = db.relationship('IncomingShipmentBatch',back_populates='line',order_by='IncomingShipmentBatch.id')


class IncomingShipmentBatch(db.Model):
    __tablename__ = 'incoming_shipment_batches'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    line_id = db.Column(BigInteger, ForeignKey('incoming_shipment_lines.id', ondelete='RESTRICT'), nullable=False, index=True)
    source_batch_id = db.Column(BigInteger, nullable=True)
    source_batch_snapshot = db.Column(JSONB)
    batch_number = db.Column(String(128), nullable=False)
    mfg_date = db.Column(Date, nullable=False)
    exp_date = db.Column(Date, nullable=False)
    quantity = db.Column(BigInteger, nullable=False)
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('line_id','source_batch_id',name='uq_incoming_shipment_source_batch'),
        CheckConstraint('quantity > 0 AND exp_date > mfg_date',name='ck_incoming_shipment_batch_qty_dates'),
    )
    line = db.relationship('IncomingShipmentLine',back_populates='batches')


class IncomingReceiptOperation(db.Model):
    __tablename__ = 'incoming_receipt_operations'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    handover_id = db.Column(BigInteger, ForeignKey('incoming_shipment_handovers.id', ondelete='RESTRICT'), nullable=False, index=True)
    operation_id = db.Column(String(80), nullable=False)
    payload_sha256 = db.Column(String(64), nullable=False)
    receipt_ids = db.Column(JSONB, nullable=False)
    inbound_receipt_id = db.Column(BigInteger, ForeignKey('inbound_receipts.id', ondelete='RESTRICT'), nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (UniqueConstraint('handover_id','operation_id',name='uq_incoming_receipt_operation'),)


class ReceiptBatchRevision(db.Model):
    """One immutable link per correction output. Full snapshots live in the audit."""
    __tablename__ = 'incoming_batch_revisions'
    __table_args__ = (Index('ix_incoming_batch_revisions_batch', 'batch_id', 'id'),)
    id = db.Column(BigInteger, Identity(), primary_key=True)
    batch_id = db.Column(BigInteger, ForeignKey('incoming_shipment_batches.id'), nullable=False)
    parent_id = db.Column(BigInteger, ForeignKey('incoming_shipment_batches.id'), nullable=False)
    root_id = db.Column(BigInteger, ForeignKey('incoming_shipment_batches.id'), nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id'), nullable=False)
    corrected_at = db.Column(DateTime(timezone=True), nullable=False)
