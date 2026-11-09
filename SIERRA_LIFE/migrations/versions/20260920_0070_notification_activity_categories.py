"""notification activity categories and presentation metadata

Revision ID: 20260920_0070
Revises: 20260920_0069
Create Date: 2026-09-20
"""
from alembic import op
import sqlalchemy as sa

revision = "20260920_0070"
down_revision = "20260920_0069"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("notifications", sa.Column("category", sa.String(length=40), nullable=False, server_default="SYSTEM"))
    op.add_column("notifications", sa.Column("presentation_type", sa.String(length=24), nullable=False, server_default="ACTIVITY"))
    op.add_column("notifications", sa.Column("reference", sa.String(length=64), nullable=True))

    # Preserve every historical notification while giving existing rows useful
    # presentation metadata.  No business entities are duplicated.
    op.execute("""
        UPDATE notifications
        SET category = CASE
            WHEN notification_type IN ('TASK_ASSIGNMENT','TASK_REPLY','TASK_STATUS') THEN 'TASK'
            WHEN notification_type = 'WAREHOUSE_RECEIVING' THEN 'WAREHOUSE'
            WHEN notification_type = 'DELIVERY_REQUEST' THEN 'DELIVERY_REQUEST'
            WHEN source_type = 'PURCHASE_ORDER' THEN 'PROCUREMENT'
            WHEN source_type = 'SHIPMENT' THEN 'SHIPMENT'
            WHEN source_type = 'OPERATIONS' THEN 'OPERATIONS'
            ELSE 'SYSTEM'
        END,
        presentation_type = CASE notification_type
            WHEN 'TASK_ASSIGNMENT' THEN 'ACTION_REQUIRED'
            WHEN 'DELIVERY_REQUEST' THEN 'ACTION_REQUIRED'
            WHEN 'WAREHOUSE_RECEIVING' THEN 'ACTION_REQUIRED'
            ELSE 'ACTIVITY'
        END
    """)

    op.drop_constraint("ck_notifications_source_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_source_type",
        "notifications",
        "source_type IN ('TASK','DELIVERY_REQUEST','SHIPMENT','PURCHASE_ORDER','OPERATIONS','INVENTORY','BOOKING','TRANSFER','WAREHOUSE_RECEIPT','SYSTEM')",
    )
    op.create_check_constraint(
        "ck_notifications_category",
        "notifications",
        "category IN ('TASK','PROCUREMENT','SHIPMENT','WAREHOUSE','INVENTORY','DELIVERY_REQUEST','OPERATIONS','BOOKING','TRANSFER','SYSTEM')",
    )
    op.create_check_constraint(
        "ck_notifications_presentation_type",
        "notifications",
        "presentation_type IN ('ACTIVITY','ACTION_REQUIRED','WARNING','COMPLETED')",
    )
    op.create_index(
        "ix_notifications_recipient_category_created",
        "notifications",
        ["recipient_user_id", "category", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_recipient_presentation_created",
        "notifications",
        ["recipient_user_id", "presentation_type", "created_at", "id"],
        unique=False,
    )


def downgrade():
    bind = op.get_bind()
    unsupported = bind.execute(sa.text("""
        SELECT COUNT(*) FROM notifications
        WHERE source_type NOT IN ('TASK','DELIVERY_REQUEST','SHIPMENT','PURCHASE_ORDER','OPERATIONS','SYSTEM')
    """)).scalar_one()
    if unsupported:
        raise RuntimeError(
            "Cannot downgrade notification Phase 2 while notification rows use Phase 2 source types; "
            "preserve/reconcile those records before downgrading."
        )

    op.drop_index("ix_notifications_recipient_presentation_created", table_name="notifications")
    op.drop_index("ix_notifications_recipient_category_created", table_name="notifications")
    op.drop_constraint("ck_notifications_presentation_type", "notifications", type_="check")
    op.drop_constraint("ck_notifications_category", "notifications", type_="check")
    op.drop_constraint("ck_notifications_source_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_source_type",
        "notifications",
        "source_type IN ('TASK','DELIVERY_REQUEST','SHIPMENT','PURCHASE_ORDER','OPERATIONS','SYSTEM')",
    )
    op.drop_column("notifications", "reference")
    op.drop_column("notifications", "presentation_type")
    op.drop_column("notifications", "category")
