"""Keep direct Warehouse rejection independent of all existing DRQ decisions.

Healthcare-only, forward-only; preserves every existing request, stock proposal,
booking, approval, PO, quantity, actor and migration revision.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261118_0192_warehouse_rejection"
down_revision = "20261118_0190_factory_terms"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    DO $$ BEGIN
        IF (SELECT workspace FROM apex_database_identity WHERE id=1) IS DISTINCT FROM 'healthcare' THEN
            RAISE EXCEPTION 'Warehouse rejection migration belongs to Sierra Healthcare only';
        END IF;
    END $$;
    """)
    # Alembic creates public.alembic_version.version_num as VARCHAR(32) by
    # default. This revision identifier is 33 characters. Unless the version
    # column is widened BEFORE Alembic records the new head, the upgrade can
    # roll back at its final version UPDATE with PostgreSQL SQLSTATE 22001.
    # Widening the migration METADATA column is safe and transactional. It does
    # not change any Healthcare business record, primary key or revision ID.
    # Keeping the existing revision ID also preserves released history links.
    op.execute("""
    DO $apex_0192_version_length$
    DECLARE
        current_kind text;
        current_max integer;
    BEGIN
        SELECT data_type, character_maximum_length
        INTO current_kind, current_max
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'alembic_version'
          AND column_name = 'version_num';
        IF NOT FOUND OR current_kind NOT IN ('character varying', 'text') THEN
            RAISE EXCEPTION 'Healthcare Alembic revision column is missing or incompatible';
        END IF;
        IF current_max IS NOT NULL AND current_max < 64 THEN
            ALTER TABLE public.alembic_version
                ALTER COLUMN version_num TYPE VARCHAR(64);
        END IF;
    END
    $apex_0192_version_length$;
    """)
    op.add_column("delivery_requests", sa.Column("warehouse_rejected_by_user_id", sa.BigInteger(), nullable=True))
    op.add_column("delivery_requests", sa.Column("warehouse_rejected_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("delivery_requests", sa.Column("warehouse_rejection_reason", sa.Text(), nullable=True))
    op.create_foreign_key("fk_delivery_requests_warehouse_rejected_by", "delivery_requests", "users",
                          ["warehouse_rejected_by_user_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_delivery_requests_warehouse_rejection", "delivery_requests",
        "(status = 'REJECTED_BY_WAREHOUSE' AND warehouse_rejected_by_user_id IS NOT NULL "
        "AND warehouse_rejected_at IS NOT NULL AND warehouse_rejection_reason IS NOT NULL "
        "AND length(btrim(warehouse_rejection_reason)) > 0) "
        "OR (status <> 'REJECTED_BY_WAREHOUSE' AND warehouse_rejected_by_user_id IS NULL "
        "AND warehouse_rejected_at IS NULL AND warehouse_rejection_reason IS NULL)")


def downgrade():
    raise RuntimeError("Forward-only: direct Warehouse rejection evidence must be preserved.")
