"""Source-owned shipment destinations and remote receiving acknowledgements.

Only Life owns these records. No historical quantity, financial value or stock
location is changed. Missing historical destinations remain unresolved.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "life_0017_shipment_arrival"
down_revision = "life_0016_item_units"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("shipment_arrival_routes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("shipment_id", sa.BigInteger(), sa.ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("destination", sa.String(16), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("selected_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reason", sa.Text()), sa.Column("source_snapshot", JSONB()),
        sa.Column("remote_handover_id", sa.BigInteger()),
        sa.Column("authorization_key", sa.String(64)),
        sa.Column("authorization_date", sa.Date()),
        sa.Column("authorized_at", sa.DateTime(timezone=True)),
        sa.Column("arrived_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("shipment_id", "version", name="uq_shipment_arrival_route_version"),
        sa.UniqueConstraint("authorization_key", name="uq_shipment_arrival_route_authorization"),
        sa.CheckConstraint("destination IN ('life','healthcare')", name="ck_shipment_arrival_route_destination"),
        sa.CheckConstraint("version > 0", name="ck_shipment_arrival_route_version"),
    )
    op.create_index("ix_shipment_arrival_routes_source", "shipment_arrival_routes", ["shipment_id", "id"])
    for column in (
        sa.Column("arrival_workspace", sa.String(16)),
        sa.Column("arrival_route_version", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("arrival_route_id", sa.BigInteger()),
        sa.Column("arrival_warehouse_id", sa.BigInteger()),
        sa.Column("arrival_locked_at", sa.DateTime(timezone=True)),
        sa.Column("arrival_verification_status", sa.String(40), nullable=False, server_default="DESTINATION_REQUIRED"),
        sa.Column("arrival_verification_summary", JSONB()),
        sa.Column("arrival_routing_status", sa.String(32), nullable=False, server_default="NOT_ROUTED"),
    ):
        op.add_column("shipments", column)
    op.create_foreign_key("fk_shipments_arrival_route_id", "shipments", "shipment_arrival_routes", ["arrival_route_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_shipments_arrival_destination", "shipments", ["arrival_workspace", "status", "id"])
    op.create_table("shipment_receipt_acknowledgements",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("route_id", sa.BigInteger(), sa.ForeignKey("shipment_arrival_routes.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), sa.ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("shipment_line_id", sa.BigInteger(), sa.ForeignKey("shipment_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("shipment_line_batch_id", sa.BigInteger(), sa.ForeignKey("shipment_line_batches.id", ondelete="RESTRICT")),
        sa.Column("purchase_order_id", sa.BigInteger(), sa.ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), sa.ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("destination_instance", sa.String(36), nullable=False),
        sa.Column("destination_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("destination_receipt_ref", sa.String(64)),
        sa.Column("destination_item_id", sa.BigInteger(), nullable=False),
        sa.Column("destination_batch_id", sa.BigInteger()),
        sa.Column("destination_inventory_receipt_id", sa.BigInteger()),
        sa.Column("batch_number", sa.String(128)),
        sa.Column("mfg_date", sa.Date()),
        sa.Column("exp_date", sa.Date()),
        sa.Column("destination_warehouse_id", sa.BigInteger()),
        sa.Column("accounted_qty", sa.BigInteger(), nullable=False),
        sa.Column("good_qty", sa.BigInteger(), nullable=False),
        sa.Column("damage_qty", sa.BigInteger(), nullable=False),
        sa.Column("missing_qty", sa.BigInteger(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("destination_instance", "destination_receipt_id", name="uq_shipment_remote_receipt"),
        sa.CheckConstraint("good_qty >= 0 AND damage_qty >= 0 AND missing_qty >= 0", name="ck_shipment_remote_receipt_nonnegative"),
        sa.CheckConstraint("accounted_qty > 0 AND accounted_qty = good_qty + damage_qty + missing_qty", name="ck_shipment_remote_receipt_accounted"),
    )
    op.create_index("ix_shipment_remote_receipt_shipment", "shipment_receipt_acknowledgements", ["shipment_id", "id"])
    op.create_index("ix_shipment_remote_receipt_line", "shipment_receipt_acknowledgements", ["shipment_line_id", "id"])
    op.create_index("ix_shipment_remote_receipt_po_line", "shipment_receipt_acknowledgements", ["purchase_order_line_id", "id"])
    op.add_column("intercompany_outbox", sa.Column("result_payload", JSONB()))
    op.add_column("intercompany_inbox", sa.Column("result_payload", JSONB()))
    # A pre-update local WarehouseReceipt or actual arrival is reliable Life
    # custody evidence. Merely appearing in a pending queue is not evidence.
    op.execute(sa.text("""
        INSERT INTO shipment_arrival_routes (shipment_id, version, destination, state, reason, source_snapshot)
        SELECT s.id, 1, 'life', 'ARRIVED', 'Historical Sierra Life warehouse arrival retained during shipment routing migration.',
               jsonb_build_object('migration', 'life_0017_shipment_arrival', 'historical_custody', true)
        FROM shipments s
        WHERE s.actual_warehouse_arrival_date IS NOT NULL
           OR s.status IN ('ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')
           OR EXISTS (SELECT 1 FROM warehouse_receipts r WHERE r.shipment_id=s.id)
    """))
    op.execute(sa.text("""
        UPDATE shipments s
        SET arrival_workspace='life', arrival_route_version=1, arrival_route_id=r.id,
            arrival_locked_at=now(), arrival_verification_status='NOT_REQUIRED',
            arrival_routing_status=CASE WHEN s.status='RECEIVED_IN_WAREHOUSE' THEN 'COMPLETE' ELSE 'ARRIVAL_LOCKED' END
        FROM shipment_arrival_routes r WHERE r.shipment_id=s.id AND r.version=1
    """))
    # Retain a physical warehouse ID only when existing allocation lineage
    # identifies exactly one warehouse; never invent one from a label.
    op.execute(sa.text("""
        UPDATE shipments s SET arrival_warehouse_id=x.warehouse_id
        FROM (
            SELECT r.shipment_id, min(l.warehouse_id) AS warehouse_id
            FROM warehouse_receipts r JOIN inventory_receipt_locations a ON a.receipt_id=r.inventory_receipt_id
            JOIN locations l ON l.id=a.location_id
            WHERE r.shipment_id IS NOT NULL AND l.warehouse_id IS NOT NULL
            GROUP BY r.shipment_id HAVING count(DISTINCT l.warehouse_id)=1
        ) x WHERE s.id=x.shipment_id AND s.arrival_workspace='life'
    """))


def downgrade():
    raise RuntimeError("Shipment routing and receiving history is retained. Use an authorized forward correction.")
