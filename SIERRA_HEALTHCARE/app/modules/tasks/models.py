from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

TASK_OPEN = "OPEN"
TASK_IN_PROGRESS = "IN_PROGRESS"
TASK_RESOLVED = "RESOLVED"
TASK_CLOSED = "CLOSED"
TASK_CANCELLED = "CANCELLED"
TASK_STATUSES = (TASK_OPEN, TASK_IN_PROGRESS, TASK_RESOLVED, TASK_CLOSED, TASK_CANCELLED)
# The single canonical action-state classification also drives PostgreSQL ordering.
TASK_ACTION_REQUIRED_STATUSES = (TASK_OPEN, TASK_IN_PROGRESS)
TASK_TERMINAL_STATUSES = (TASK_RESOLVED, TASK_CLOSED, TASK_CANCELLED)


def task_status_requires_action(status: str) -> bool:
    return status in TASK_ACTION_REQUIRED_STATUSES

TASK_PRIORITIES = ("LOW", "NORMAL", "HIGH", "URGENT")


class Task(db.Model):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("task_ref", name="uq_tasks_ref"),
        UniqueConstraint("creation_token", name="uq_tasks_creation_token"),
        CheckConstraint("priority IN ('LOW','NORMAL','HIGH','URGENT')", name="ck_tasks_priority"),
        CheckConstraint("status IN ('OPEN','IN_PROGRESS','RESOLVED','CLOSED','CANCELLED')", name="ck_tasks_status"),
        CheckConstraint("assignment_version > 0", name="ck_tasks_assignment_version"),
        Index("ix_tasks_assignee_status_activity", "assigned_to_user_id", "status", "updated_at", "id"),
        Index("ix_tasks_creator_status_activity", "created_by_user_id", "status", "updated_at", "id"),
        Index("ix_tasks_status_activity", "status", "updated_at", "id"),
        Index("ix_tasks_priority_activity", "priority", "updated_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    task_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    creation_token: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="NORMAL", server_default="NORMAL")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=TASK_OPEN, server_default=TASK_OPEN)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    assigned_to_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    # Read compatibility for legacy single-assignee integrations. Membership,
    # visibility and notifications use TaskAssignment exclusively; PostgreSQL
    # maintains this projection from the active normalized assignment set.
    assignment_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    due_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_by = relationship("User", foreign_keys=[created_by_user_id], lazy="joined")
    assigned_to = relationship("User", foreign_keys=[assigned_to_user_id], lazy="joined")
    messages = relationship("TaskMessage", back_populates="task", order_by="TaskMessage.id", cascade="all, delete-orphan")
    assignments = relationship("TaskAssignment", back_populates="task", order_by="TaskAssignment.id", passive_deletes="all")


class TaskAssignment(db.Model):
    __tablename__ = "task_assignments"
    __table_args__ = (
        UniqueConstraint("task_id", "user_id", name="uq_task_assignments_task_user"),
        CheckConstraint("(removed_at IS NULL) = (removed_by_user_id IS NULL)", name="ck_task_assignments_removal"),
        Index("ix_task_assignments_user_active_task", "user_id", "task_id", postgresql_where=text("removed_at IS NULL")),
        Index("ix_task_assignments_user_history", "user_id", "id"),
        Index("ix_task_assignments_assigned_by", "assigned_by_user_id"),
        Index("ix_task_assignments_removed_by", "removed_by_user_id", postgresql_where=text("removed_by_user_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    task_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    assigned_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    assigned_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("CURRENT_TIMESTAMP"))
    removed_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    removed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    task = relationship("Task", back_populates="assignments")
    user = relationship("User", foreign_keys=[user_id])


class TaskMessage(db.Model):
    __tablename__ = "task_messages"
    __table_args__ = (
        UniqueConstraint("client_token", name="uq_task_messages_client_token"),
        Index("ix_task_messages_task_created_id", "task_id", "created_at", "id"),
        Index("ix_task_messages_sender_created", "sender_user_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    task_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    sender_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    client_token: Mapped[str] = mapped_column(String(64), nullable=False)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    task = relationship("Task", back_populates="messages")
    sender = relationship("User", foreign_keys=[sender_user_id], lazy="joined")
