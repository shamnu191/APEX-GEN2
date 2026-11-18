"""Canonical ERP workflow actionability for list ordering and filters.

These are *persisted status keys*, audited against the model status constraints.
An unfinished external wait is still unfinished even when no current-user action
button is available.  Pure master, invoice bookkeeping and movement history do
not use this registry. Do not infer state from mutable display labels.
"""
from __future__ import annotations

from sqlalchemy import case

# Terminal statuses are workflow-specific. Unlisted states are unfinished,
# preserving actionability for new intermediate states until explicitly finalized.
TERMINAL_STATUS_BY_WORKFLOW: dict[str, frozenset[str]] = {
    "tasks": frozenset({"RESOLVED", "CLOSED", "CANCELLED"}),
    "purchase_orders": frozenset({"CANCELLED", "SUPPLIER_NOT_CONFIRMED", "RECEIVED_IN_WAREHOUSE"}),
    "shipments": frozenset({"RECEIVED_IN_WAREHOUSE"}),
    "warehouse_receiving": frozenset({"ALLOCATED"}),
    "pending_allocation": frozenset({"ALLOCATED"}),
    "delivery_requests": frozenset({"COMPLETED", "REJECTED", "REJECTED_BY_WAREHOUSE", "CANCELLED", "RELEASED", "CLOSED", "EXPIRED", "UNABLE_TO_SUPPLY"}),
    "operations_bookings": frozenset({"DELIVERED", "CANCELLED"}),
    "purchase_order_shortfalls": frozenset({"REORDERED", "CLOSED"}),
}
ACTION_REQUIRED = "ACTION_REQUIRED"  # filter sentinel; NEVER a stored status


def terminal_statuses(workflow_key: str) -> frozenset[str]:
    return TERMINAL_STATUS_BY_WORKFLOW[workflow_key]


def is_terminal(workflow_key: str, status: str) -> bool:
    return str(status or "").upper() in terminal_statuses(workflow_key)


def is_action_required(workflow_key: str, status: str) -> bool:
    return not is_terminal(workflow_key, status)


def action_required_predicate(workflow_key: str, column):
    """SQL predicate applied before pagination; no client-side status sorting."""
    return ~column.in_(tuple(terminal_statuses(workflow_key)))


def action_group_expression(workflow_key: str, column):
    """Group 0 unfinished, group 1 terminal; no status-by-status priority."""
    return case((column.in_(tuple(terminal_statuses(workflow_key))), 1), else_=0)


def action_first_order(workflow_key: str, column, created_at, id_column):
    return (action_group_expression(workflow_key, column).asc(), created_at.desc(), id_column.desc())


def filter_workflow_status(stmt, workflow_key: str, column, status: str):
    if status == ACTION_REQUIRED:
        return stmt.where(action_required_predicate(workflow_key, column))
    if status:
        return stmt.where(column == status)
    return stmt
