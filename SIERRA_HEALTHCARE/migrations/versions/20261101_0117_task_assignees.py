"""Normalized shared Task assignments, preserving every legacy Task and reply.

Revision ID: 20261101_0117_task_assignees
Revises: 20261030_0114_smart_import

The existing tasks.assigned_to_user_id becomes a compatibility projection of
the first active assignment. Task assignment rows are authoritative. A legacy
Task INSERT seeds its single assignment in the same PostgreSQL transaction.
Old scalar reassignment writes are rejected rather than silently discarding a
shared set; existing application routes adapt their legacy input explicitly.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261101_0117_task_assignees"
down_revision = "20261030_0114_smart_import"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tasks", sa.Column("assignment_version", sa.BigInteger(), nullable=False, server_default="1"))
    op.create_check_constraint("ck_tasks_assignment_version", "tasks", "assignment_version > 0")
    op.create_table(
        "task_assignments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("task_id", sa.BigInteger(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("assigned_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("removed_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("task_id", "user_id", name="uq_task_assignments_task_user"),
        sa.CheckConstraint("(removed_at IS NULL) = (removed_by_user_id IS NULL)", name="ck_task_assignments_removal"),
    )
    op.create_index("ix_task_assignments_user_active_task", "task_assignments", ["user_id", "task_id"], postgresql_where=sa.text("removed_at IS NULL"))
    op.create_index("ix_task_assignments_user_history", "task_assignments", ["user_id", "id"])
    op.create_index("ix_task_assignments_assigned_by", "task_assignments", ["assigned_by_user_id"])
    op.create_index("ix_task_assignments_removed_by", "task_assignments", ["removed_by_user_id"], postgresql_where=sa.text("removed_by_user_id IS NOT NULL"))
    # Preserve inactive/closed/historical assignees too. No task/message/audit/
    # notification row is rewritten, and no notification is emitted by backfill.
    op.execute("""
        INSERT INTO task_assignments (task_id, user_id, assigned_by_user_id, assigned_at)
        SELECT id, assigned_to_user_id, created_by_user_id, created_at FROM tasks
    """)
    op.execute("""
        CREATE FUNCTION apex_task_seed_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO task_assignments (task_id, user_id, assigned_by_user_id, assigned_at)
            VALUES (NEW.id, NEW.assigned_to_user_id, NEW.created_by_user_id, NEW.created_at);
            RETURN NEW;
        END $$
    """)
    op.execute("CREATE TRIGGER task_seed_assignment AFTER INSERT ON tasks FOR EACH ROW EXECUTE FUNCTION apex_task_seed_assignment()")
    op.execute("""
        CREATE FUNCTION apex_task_project_assignee() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE affected_task bigint; first_user bigint;
        BEGIN
            IF TG_OP = 'UPDATE' AND (NEW.task_id IS DISTINCT FROM OLD.task_id OR NEW.user_id IS DISTINCT FROM OLD.user_id) THEN
                RAISE EXCEPTION 'Task assignment identities are immutable; use assignment add/remove.' USING ERRCODE = '23514';
            END IF;
            affected_task := CASE WHEN TG_OP = 'DELETE' THEN OLD.task_id ELSE NEW.task_id END;
            -- Serialize every normalized writer, even if the projection UPDATE
            -- below would otherwise be skipped. Read the active set only after
            -- acquiring the canonical parent lock.
            PERFORM 1 FROM tasks WHERE id = affected_task FOR UPDATE;
            SELECT min(user_id) INTO first_user FROM task_assignments
            WHERE task_id = affected_task AND removed_at IS NULL;
            IF first_user IS NOT NULL THEN
                UPDATE tasks SET assigned_to_user_id = first_user
                WHERE id = affected_task AND assigned_to_user_id IS DISTINCT FROM first_user;
            END IF;
            RETURN NULL;
        END $$
    """)
    op.execute("CREATE TRIGGER task_project_assignee AFTER INSERT OR UPDATE OR DELETE ON task_assignments FOR EACH ROW EXECUTE FUNCTION apex_task_project_assignee()")
    op.execute("""
        CREATE FUNCTION apex_task_guard_projection() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE first_user bigint;
        BEGIN
            SELECT min(user_id) INTO first_user FROM task_assignments
            WHERE task_id = NEW.id AND removed_at IS NULL;
            IF NEW.assigned_to_user_id IS DISTINCT FROM first_user THEN
                RAISE EXCEPTION 'Change Task assignments through the assignment workflow.' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("CREATE TRIGGER task_guard_projection BEFORE UPDATE OF assigned_to_user_id ON tasks FOR EACH ROW EXECUTE FUNCTION apex_task_guard_projection()")
    op.execute("""
        CREATE FUNCTION apex_task_require_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE affected_task bigint;
        BEGIN
            affected_task := CASE WHEN TG_OP = 'DELETE' THEN OLD.task_id ELSE NEW.task_id END;
            IF EXISTS (SELECT 1 FROM tasks WHERE id = affected_task)
               AND NOT EXISTS (SELECT 1 FROM task_assignments WHERE task_id = affected_task AND removed_at IS NULL) THEN
                RAISE EXCEPTION 'A Task must retain at least one active assignment.' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$
    """)
    op.execute("""CREATE CONSTRAINT TRIGGER task_require_assignment AFTER INSERT OR UPDATE OR DELETE ON task_assignments
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION apex_task_require_assignment()""")


def downgrade():
    # A scalar schema cannot faithfully represent shared sets or removal history.
    # Do not silently discard assignment relationships on a populated database.
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM task_assignments WHERE removed_at IS NOT NULL) OR EXISTS (SELECT 1 FROM task_assignments GROUP BY task_id HAVING count(*) > 1)")).scalar():
        raise RuntimeError("Task assignment history or shared assignments exist. Restore a verified pre-upgrade backup instead of discarding them.")
    op.execute("DROP TRIGGER task_require_assignment ON task_assignments")
    op.execute("DROP FUNCTION apex_task_require_assignment()")
    op.execute("DROP TRIGGER task_guard_projection ON tasks")
    op.execute("DROP FUNCTION apex_task_guard_projection()")
    op.execute("DROP TRIGGER task_project_assignee ON task_assignments")
    op.execute("DROP FUNCTION apex_task_project_assignee()")
    op.execute("DROP TRIGGER task_seed_assignment ON tasks")
    op.execute("DROP FUNCTION apex_task_seed_assignment()")
    op.drop_table("task_assignments")
    op.drop_constraint("ck_tasks_assignment_version", "tasks", type_="check")
    op.drop_column("tasks", "assignment_version")
