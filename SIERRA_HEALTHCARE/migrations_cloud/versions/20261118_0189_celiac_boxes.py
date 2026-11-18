"""Healthcare-only Celiac box denominations and applied request snapshots.

No historical box choice or business denomination is inferred. Old requests
remain readable; unresolved requests require requester correction and approval.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261118_0189_celiac_boxes"
down_revision = "20261115_0187_exclusion_lines"
branch_labels = None
depends_on = None


def upgrade():
    owner = op.get_bind().execute(sa.text("SELECT workspace FROM apex_database_identity WHERE id=1")).scalar_one_or_none()
    if owner != "healthcare":
        raise RuntimeError("0189 Celiac denomination migration is Healthcare-only.")
    op.create_table("celiac_item_denominations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("box_type", sa.String(16), nullable=False),
        sa.Column("denomination", sa.Numeric(25, 6), nullable=True),
        sa.Column("unit_of_measure", sa.String(24), nullable=False, server_default="PCS"),
        sa.Column("is_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_celiac_item_denominations"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], name="fk_celiac_denomination_item", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_celiac_denomination_created_by", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], name="fk_celiac_denomination_updated_by", ondelete="SET NULL"),
        sa.UniqueConstraint("item_id", "box_type", name="uq_celiac_denomination_item_box"),
        sa.CheckConstraint("box_type IN ('BIG_BOX','SMALL_BOX')", name="ck_celiac_denomination_box"),
        sa.CheckConstraint("unit_of_measure = 'PCS'", name="ck_celiac_denomination_uom"),
        sa.CheckConstraint("version > 0", name="ck_celiac_denomination_version"),
        sa.CheckConstraint("denomination IS NULL OR (denomination >= 0 AND denomination <= 9223372036854775807 "
                           "AND denomination = trunc(denomination))", name="ck_celiac_denomination_quantity"),
        sa.CheckConstraint("(is_required AND (denomination IS NULL OR denomination > 0)) OR "
                           "(NOT is_required AND denomination = 0)", name="ck_celiac_denomination_required"),
    )
    op.add_column("delivery_requests", sa.Column("box_size", sa.String(16), nullable=True))
    op.create_check_constraint("ck_delivery_requests_box_size", "delivery_requests",
        "box_size IS NULL OR (request_type = 'CELIAC' AND box_size IN ('BIG_BOX','SMALL_BOX'))")
    op.add_column("delivery_request_lines", sa.Column("celiac_denomination_id", sa.BigInteger(), nullable=True))
    op.add_column("delivery_request_lines", sa.Column("celiac_denomination", sa.Numeric(25, 6), nullable=True))
    op.add_column("delivery_request_lines", sa.Column("celiac_denomination_version", sa.Integer(), nullable=True))
    op.add_column("delivery_request_lines", sa.Column("celiac_uom", sa.String(24), nullable=True))
    op.create_foreign_key("fk_delivery_line_celiac_denomination", "delivery_request_lines", "celiac_item_denominations",
        ["celiac_denomination_id"], ["id"], ondelete="RESTRICT")
    # Existing NULL choices are preserved. No fabricated default is introduced.
    # New Celiac rows cannot bypass mandatory selection through direct SQL.
    op.execute("""
    CREATE FUNCTION apex_celiac_box_required() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.request_type = 'CELIAC' AND NEW.box_size IS NULL THEN
        IF TG_OP = 'INSERT' THEN
          RAISE EXCEPTION 'Please select Big Box or Small Box' USING ERRCODE='23514';
        ELSIF OLD.box_size IS NOT NULL OR OLD.request_type IS DISTINCT FROM 'CELIAC' THEN
          RAISE EXCEPTION 'A saved Celiac Box Size cannot be removed' USING ERRCODE='23514';
        END IF;
      END IF;
      RETURN NEW;
    END; $$;
    CREATE TRIGGER trg_celiac_box_required BEFORE INSERT OR UPDATE
      ON delivery_requests FOR EACH ROW EXECUTE FUNCTION apex_celiac_box_required();
    """)


def downgrade():
    raise RuntimeError("Forward-only migration; Celiac request choices and denomination audit history must not be deleted.")
