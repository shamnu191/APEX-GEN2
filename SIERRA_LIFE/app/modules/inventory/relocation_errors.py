"""Safe diagnostics for relocation failures; no SQL, binds or credentials logged."""
from __future__ import annotations

import logging
import re
from sqlalchemy.exc import IntegrityError

_LOG = logging.getLogger(__name__)


def relocation_database_message(error) -> str:
    """Classify PostgreSQL failure without weakening constraints or retrying stock.

    psycopg exposes SQLSTATE + diagnostic constraint names. Older psycopg2-style
    exceptions are supported too. Never stringify the underlying exception: it
    may contain business data, SQL parameters or connection details.
    """
    original = getattr(error, "orig", None)
    raw_code = str(getattr(original, "sqlstate", None) or getattr(original, "pgcode", None) or "")
    code = raw_code if re.fullmatch(r"[0-9A-Z]{5}", raw_code) else "UNKNOWN"
    raw_constraint = str(getattr(getattr(original, "diag", None), "constraint_name", None) or "")
    constraint = raw_constraint if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", raw_constraint) else "unknown"
    _LOG.warning("Relocation database failure: sqlstate=%s constraint=%s", code, constraint)
    if code in {"40001", "40P01", "55P03"}:
        return ("Stock was updated or locked by another transaction during confirmation. "
                "No changes were saved. Refresh Inventory and review the current stock before trying again.")
    if code == "23505" and constraint == "uq_inventory_receipt_location_once":
        return ("The source or destination stock position changed during confirmation. "
                "No changes were saved. Refresh Inventory and select the current stock position.")
    if isinstance(error, IntegrityError) or code.startswith("23"):
        return (f"Relocation failed a database integrity check ({code}). No changes were saved. "
                "Ask an administrator to review the relocation diagnostic; this is not necessarily a concurrent stock change.")
    # A lost acknowledgement at COMMIT is ambiguous. Do not falsely promise a
    # rollback; the existing request UUID makes reusing the same intent safe.
    return ("The database did not confirm the relocation result. Refresh Inventory before retrying. "
            "Reuse the same confirmation rather than submitting a new movement until its result is known.")
