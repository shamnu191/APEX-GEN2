"""Immutable workspace ownership for existing presentation identities.

Registered keys retain their existing ownership. Shared tables remain authorized
in both workspaces; personal_services isolates their saved user preferences.
Business table preferences are visible only in their owning workspace. Factory
PDF history is not a registered layout table, and its Healthcare document alias
retains its independent document authorization.
"""
from SIERRA_LIFE.app.core.workspaces import HEALTHCARE, LIFE, current_workspace, workspace_entitled

from .registry import TABLE_REGISTRY


SHARED_TABLE_KEYS = frozenset({
    "tasks.list",
    "notifications.list",
    "auth.notification_preferences.notificationpreferenceform",
    "admin.users.openadduser",
})


def table_workspace_keys(table_key):
    """Return code-owned scope; client payloads cannot change table ownership."""
    if table_key not in TABLE_REGISTRY:
        return frozenset()
    if table_key in SHARED_TABLE_KEYS:
        return frozenset((HEALTHCARE, LIFE))
    if table_key.startswith("factory."):
        return frozenset((LIFE,))
    # Local Factory receiving is a Warehouse operation in Healthcare. Central
    # email delivery, audit and stock activity also remain Healthcare-only.
    return frozenset((HEALTHCARE,))


def workspace_can_read_table(user, table_key):
    # All business components are independent local copies. Administrative tables stay central.
    return bool(table_key in TABLE_REGISTRY and not table_key.startswith(('admin.','admin_reversals.','factory_access.')) and workspace_entitled(user,LIFE))
