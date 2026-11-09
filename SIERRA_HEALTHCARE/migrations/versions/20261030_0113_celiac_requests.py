"""Connected Sales Areas and canonical Celiac Delivery Requests.

Revision ID: 20261030_0113_celiac
Revises: 20261028_0107_response

Additive only. Existing Sales Order area text, PO types, stock and histories
are retained. The trigger keeps every existing import/edit writer connected.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261030_0113_celiac"
down_revision = "20261028_0107_response"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sales_areas",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(180), nullable=False),
        sa.CheckConstraint("name = btrim(name) AND length(name) > 0", name="ck_sales_areas_name"),
    )
    op.create_index("uq_sales_areas_name_ci", "sales_areas", [sa.text("lower(name)")], unique=True)
    op.add_column("operations_order_lines", sa.Column("area_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_operations_order_lines_area_id", "operations_order_lines", "sales_areas", ["area_id"], ["id"], ondelete="RESTRICT")
    op.execute("""
        INSERT INTO sales_areas (name)
        SELECT min(btrim(area)) FROM operations_order_lines
        WHERE area IS NOT NULL AND length(btrim(area)) > 0
        GROUP BY lower(btrim(area))
    """)
    op.execute("""
        UPDATE operations_order_lines AS line SET area_id = area.id
        FROM sales_areas AS area WHERE lower(btrim(line.area)) = lower(area.name)
    """)
    op.execute("""
        CREATE FUNCTION apex_sync_sales_area() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.area IS NULL OR length(btrim(NEW.area)) = 0 THEN
                NEW.area_id := NULL;
            ELSE
                SELECT id INTO NEW.area_id FROM sales_areas WHERE lower(name) = lower(btrim(NEW.area));
                IF NOT FOUND THEN
                    INSERT INTO sales_areas (name) VALUES (btrim(NEW.area))
                    ON CONFLICT (lower(name)) DO UPDATE SET name = sales_areas.name
                    RETURNING id INTO NEW.area_id;
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_operations_sales_area
        BEFORE INSERT OR UPDATE OF area, area_id ON operations_order_lines
        FOR EACH ROW EXECUTE FUNCTION apex_sync_sales_area()
    """)
    op.create_index("ix_operations_lines_area_type_order", "operations_order_lines", ["area_id", "po_type_id", "is_active", "operations_order_id", "id"])
    op.add_column("delivery_requests", sa.Column("celiac_area_id", sa.BigInteger(), nullable=True))
    op.add_column("delivery_requests", sa.Column("hospital_name", sa.String(300), nullable=True))
    op.add_column("delivery_requests", sa.Column("number_of_meals", sa.BigInteger(), nullable=True))
    op.add_column("delivery_requests", sa.Column("replacement_allowed", sa.Boolean(), nullable=True))
    op.add_column("delivery_requests", sa.Column("celiac_submission_key", sa.String(36), nullable=True))
    op.create_foreign_key("fk_delivery_requests_celiac_area", "delivery_requests", "sales_areas", ["celiac_area_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_delivery_requests_celiac_area_created", "delivery_requests", ["celiac_area_id", "created_at", "id"])
    op.create_unique_constraint("uq_delivery_requests_celiac_submission", "delivery_requests", ["requested_by_user_id", "celiac_submission_key"])
    op.create_check_constraint("ck_delivery_requests_celiac_fields", "delivery_requests",
        "request_type <> 'CELIAC' OR (celiac_area_id IS NOT NULL AND hospital_name IS NOT NULL "
        "AND length(btrim(hospital_name)) > 0 AND number_of_meals IS NOT NULL AND number_of_meals > 0 "
        "AND replacement_allowed IS NOT NULL AND celiac_submission_key IS NOT NULL "
        "AND ((replacement_allowed AND request_mode = 'REPLACEMENT_ALLOWED') "
        "OR (NOT replacement_allowed AND request_mode = 'ORIGINAL_ONLY')))")


def downgrade():
    # Dropping these relationships would lose request identity and user data.
    raise RuntimeError("Celiac request migration is additive and non-destructive. Restore a verified database backup for rollback.")
