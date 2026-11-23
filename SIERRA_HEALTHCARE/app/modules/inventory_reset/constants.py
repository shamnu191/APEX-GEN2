"""Healthcare 0200: one explicit business-data reset; existing run modes retained in history."""
SCOPE_VERSION = "0200.1"
RESET_LOCK_KEY = 1972112026
INVENTORY_ONLY = "INVENTORY_ONLY"  # Historical records only; no longer executable from this module
COMPLETE_OPERATIONS = "COMPLETE_OPERATIONS"  # Existing guarded PostgreSQL mode identity
RESET_MODES = frozenset((COMPLETE_OPERATIONS,))
RESET_ACTIVITY = "ADMIN_INVENTORY_RESET"
CONFIRMATIONS = {COMPLETE_OPERATIONS: "RESET ALL HEALTHCARE DATA"}
