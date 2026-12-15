"""Integration/control records. All IDs/FKs are local; peer IDs are external references."""
from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Identity, Integer, String, Text, UniqueConstraint, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.core.timezone import utcnow


class IntercompanyStream(db.Model):
    __tablename__ = 'intercompany_streams'
    key = db.Column(String(160), primary_key=True)
    revision = db.Column(BigInteger, nullable=False, default=0)


class IntercompanyOutbox(db.Model):
    __tablename__ = 'intercompany_outbox'
    __table_args__ = (UniqueConstraint('stream', 'revision'),
        Index('ix_intercompany_pending_delivery','attempts','id',postgresql_where=text('acknowledged_at IS NULL')))
    id = db.Column(BigInteger, Identity(), primary_key=True)
    event_id = db.Column(String(36), nullable=False, unique=True)
    stream = db.Column(String(160), nullable=False, index=True)
    revision = db.Column(BigInteger, nullable=False)
    destination = db.Column(String(16), nullable=False)
    payload = db.Column(JSONB, nullable=False)
    signature = db.Column(String(64), nullable=False)
    created_at = db.Column(DateTime(timezone=True), default=utcnow, nullable=False)
    acknowledged_at = db.Column(DateTime(timezone=True))
    attempts = db.Column(Integer, default=0, nullable=False)
    last_error = db.Column(Text)
    retry_after = db.Column(DateTime(timezone=True))
    review_required = db.Column(Boolean, server_default=text('false'), nullable=False)
    # Durable shipment command acknowledgement; ordinary order events stay NULL.
    result_payload = db.Column(JSONB)


class IntercompanyInbox(db.Model):
    __tablename__ = 'intercompany_inbox'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    source_instance = db.Column(String(36), nullable=False)
    event_id = db.Column(String(36), nullable=False, unique=True)
    stream = db.Column(String(160), nullable=False)
    revision = db.Column(BigInteger, nullable=False)
    payload_sha256 = db.Column(String(64), nullable=False)
    received_at = db.Column(DateTime(timezone=True), default=utcnow, nullable=False)
    result_payload = db.Column(JSONB)
    __table_args__ = (UniqueConstraint('source_instance', 'stream', 'revision'),)


class IntercompanyMapping(db.Model):
    __tablename__ = 'intercompany_mappings'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    origin_instance = db.Column(String(36), nullable=False)
    table_name = db.Column(String(96), nullable=False)
    external_id = db.Column(BigInteger, nullable=False)
    local_id = db.Column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint('origin_instance', 'table_name', 'external_id'),
                     UniqueConstraint('table_name', 'local_id'))


# Installed only in Life, never by Healthcare's Alembic revisions.
class LifeModule(db.Model):
    __tablename__ = 'life_modules'
    key = db.Column(String(160), primary_key=True)
    enabled = db.Column(Boolean, nullable=False, default=True)
    adapter_version = db.Column(Integer, nullable=False, default=1)
    installed_by_identity = db.Column(BigInteger, nullable=False)  # external login identity, NOT an FK
    installed_at = db.Column(DateTime(timezone=True), default=utcnow, nullable=False)


class LifeIdentity(db.Model):
    __tablename__ = 'life_identities'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    healthcare_identity_id = db.Column(BigInteger, nullable=False, unique=True)
    user_id = db.Column(BigInteger, ForeignKey('users.id'), nullable=False, unique=True)
    central_created_at = db.Column(String(40), nullable=True)


class LifeCustomer(db.Model):
    __tablename__ = 'life_customers'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    customer_code = db.Column(String(80), nullable=False, unique=True)
    name = db.Column(String(255), nullable=False)
    intercompany = db.Column(Boolean, nullable=False, default=False)
    active = db.Column(Boolean, nullable=False, default=True)
    created_at = db.Column(DateTime(timezone=True), default=utcnow, nullable=False)


class LifeCustomerOrder(db.Model):
    """Customer identity for the existing Factory order aggregate; local BIGINTs."""
    __tablename__ = 'life_customer_orders'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    customer_id = db.Column(BigInteger, ForeignKey('life_customers.id'), nullable=False)
    purchase_order_id = db.Column(BigInteger, ForeignKey('purchase_orders.id'), nullable=False, unique=True)
    customer_order_reference = db.Column(String(120), nullable=False)
    source_instance = db.Column(String(36), nullable=False)
    __table_args__ = (UniqueConstraint('customer_id', 'source_instance', 'customer_order_reference'),)
    customer = db.relationship('LifeCustomer', lazy='selectin')
    purchase_order = db.relationship('PurchaseOrder', back_populates='life_customer_order')


class LifeFactoryCutover(db.Model):
    __tablename__ = 'life_factory_cutover'
    id = db.Column(BigInteger, primary_key=True)
    source_instance = db.Column(String(36), nullable=False)
    plan_sha256 = db.Column(String(64), nullable=False)
    verified_counts = db.Column(JSONB, nullable=False)
    completed_at = db.Column(DateTime(timezone=True), default=utcnow, nullable=False)


class LifeFactoryScope(db.Model):
    __tablename__ = 'life_factory_scopes'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    user_id = db.Column(BigInteger, ForeignKey('users.id'), nullable=False)
    source_instance = db.Column(String(36), nullable=False)
    external_supplier_id = db.Column(BigInteger, nullable=False)
    active = db.Column(Boolean, nullable=False)
    __table_args__ = (UniqueConstraint('user_id','source_instance','external_supplier_id'),)


class LifeReceiptAcknowledgement(db.Model):
    """Customer delivery acknowledgement, never Life stock or a Life receipt."""
    __tablename__ = 'life_receipt_acknowledgements'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    source_receipt_id = db.Column(BigInteger, nullable=False, unique=True)
    source_receipt_reference = db.Column(String(32))
    batch_number = db.Column(String(128))
    mfg_date = db.Column(db.Date)
    exp_date = db.Column(db.Date)
    purchase_order_id = db.Column(BigInteger, ForeignKey('purchase_orders.id'), nullable=False, index=True)
    purchase_order_line_id = db.Column(BigInteger, ForeignKey('purchase_order_lines.id'), index=True)
    dispatch_id = db.Column(BigInteger, ForeignKey('purchase_order_dispatches.id'))
    dispatch_line_id = db.Column(BigInteger, ForeignKey('purchase_order_dispatch_lines.id'), index=True)
    source_shipment_id = db.Column(BigInteger)  # external Healthcare reference, not a cross-DB FK
    accounted = db.Column(BigInteger, nullable=False)
    received = db.Column(BigInteger, nullable=False)
    good = db.Column(BigInteger, nullable=False)
    damage = db.Column(BigInteger, nullable=False)
    occurred_at = db.Column(DateTime(timezone=True), nullable=False)


class IntercompanyPeer(db.Model):
    __tablename__ = 'intercompany_peers'
    workspace = db.Column(String(16), primary_key=True)
    instance_id = db.Column(String(36), nullable=False, unique=True)
    paired_at = db.Column(DateTime(timezone=True), default=utcnow, nullable=False)


class LifeSalesOrderCustomer(db.Model):
    """Optional customer identity for a Life Sales Order, independent of HC Sales.

    Future customer intake may assign its original reference here while keeping
    the existing local OperationsOrder identity and all line calculations.
    No customer or order is created automatically by Copy Module.
    """
    __tablename__ = 'life_sales_order_customers'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    customer_id = db.Column(BigInteger, ForeignKey('life_customers.id'), nullable=False, index=True)
    operations_order_id = db.Column(BigInteger, ForeignKey('operations_orders.id'), nullable=False, unique=True)
    customer_order_reference = db.Column(String(120), nullable=False)
    __table_args__ = (UniqueConstraint('customer_id', 'customer_order_reference'),)


class IntercompanyPairingOperation(db.Model):
    """Local durable review receipt; central identity is an external reference in Life."""
    __tablename__ = 'intercompany_pairing_operations'
    __table_args__ = (UniqueConstraint('operation_key', name='uq_intercompany_pairing_operation_key'),)
    id = db.Column(BigInteger, Identity(), primary_key=True)
    operation_key = db.Column(String(36), nullable=False)
    plan_sha256 = db.Column(String(64), nullable=False)
    admin_identity_id = db.Column(BigInteger, nullable=False)
    actor_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    local_instance_id = db.Column(String(36), nullable=False)
    peer_instance_id = db.Column(String(36), nullable=False)
    previous_instance_id = db.Column(String(36))
    plan = db.Column(JSONB, nullable=False)
    applied_at = db.Column(DateTime(timezone=True), default=utcnow, nullable=False)
