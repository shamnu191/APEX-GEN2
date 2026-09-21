"""add per-user OAuth email connection and password reset requests

Revision ID: 20260919_0068
Revises: 20260919_0067
Create Date: 2026-09-19

Additive security/authentication migration only. Existing users, password hashes,
Supplier/PO history and operational data are preserved. No plaintext ERP,
temporary, mailbox password, access token, or refresh token is introduced.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260919_0068"
down_revision = "20260919_0067"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Preserve historical SIMULATED/SMTP attempts while accurately recording
    # new per-user OAuth provider sends. No existing attempt rows are rewritten.
    op.drop_constraint("ck_purchase_order_email_attempts_delivery_mode", "purchase_order_email_attempts", type_="check")
    op.create_check_constraint(
        "ck_purchase_order_email_attempts_delivery_mode",
        "purchase_order_email_attempts",
        "delivery_mode IN (\'SIMULATED\',\'SMTP\',\'USER_OAUTH\')",
    )
    # Existing login/reset lookups normalize whitespace/case. Non-unique
    # functional indexes accelerate those lookups without risking a destructive
    # migration failure on legacy rows that may differ only by case.
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_username_normalized ON users (lower(btrim(username)))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_email_normalized ON users (lower(btrim(email))) WHERE email IS NOT NULL")
    op.create_table(
        "user_email_connections",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("provider_account_id", sa.String(length=255), nullable=False),
        sa.Column("connected_email", sa.String(length=255), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("connection_status", sa.String(length=24), server_default="CONNECTED", nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", name="uq_user_email_connections_user"),
        sa.UniqueConstraint("provider", "provider_account_id", name="uq_user_email_connections_provider_account"),
        sa.CheckConstraint("provider IN ('GOOGLE','MICROSOFT')", name="ck_user_email_connections_provider"),
        sa.CheckConstraint("connection_status IN ('CONNECTED','NEEDS_RECONNECT')", name="ck_user_email_connections_status"),
    )
    op.create_index("ix_user_email_connections_status", "user_email_connections", ["connection_status", "updated_at"])

    op.create_table(
        "password_reset_requests",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="PENDING", nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("status IN ('PENDING','COMPLETED','CANCELLED','EXPIRED')", name="ck_password_reset_requests_status"),
    )
    op.create_index("ix_password_reset_requests_user_status", "password_reset_requests", ["user_id", "status", "requested_at"])
    op.create_index("ix_password_reset_requests_status_requested", "password_reset_requests", ["status", "requested_at"])
    op.create_index(
        "uq_password_reset_requests_pending_user",
        "password_reset_requests",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
    )


def downgrade() -> None:
    # A downgrade after OAuth sends would violate the legacy constraint. Keep
    # history truthful: downgrade is blocked until USER_OAUTH attempt rows are
    # intentionally handled by an operator rather than silently relabelled.
    bind = op.get_bind()
    oauth_count = bind.execute(sa.text("SELECT COUNT(*) FROM purchase_order_email_attempts WHERE delivery_mode = 'USER_OAUTH'" )).scalar()
    if int(oauth_count or 0) > 0:
        raise RuntimeError("Cannot downgrade while USER_OAUTH purchase-order email history exists.")
    op.drop_index("uq_password_reset_requests_pending_user", table_name="password_reset_requests")
    op.drop_index("ix_password_reset_requests_status_requested", table_name="password_reset_requests")
    op.drop_index("ix_password_reset_requests_user_status", table_name="password_reset_requests")
    op.drop_table("password_reset_requests")
    op.drop_index("ix_user_email_connections_status", table_name="user_email_connections")
    op.drop_table("user_email_connections")
    op.execute("DROP INDEX IF EXISTS ix_users_email_normalized")
    op.execute("DROP INDEX IF EXISTS ix_users_username_normalized")
    op.drop_constraint("ck_purchase_order_email_attempts_delivery_mode", "purchase_order_email_attempts", type_="check")
    op.create_check_constraint(
        "ck_purchase_order_email_attempts_delivery_mode",
        "purchase_order_email_attempts",
        "delivery_mode IN ('SIMULATED','SMTP')",
    )
