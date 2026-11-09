# Inactive migration provenance

`20261027_controlled_workflows.py.disabled` is the unchanged migration from the earlier candidate. The user's database never applied it; its parent was 0101 while the actual database had already applied authentic 0102. Keeping both files in `migrations/versions` created two heads.

It is retained here for provenance, outside Alembic's script directory. Do not move it into `migrations/versions`. The active chain is 0101 → authentic 0102 → `20261027_0103_compat`.

The applied 0102 migration was recovered from its authentic release and preserved unchanged. The new forward revision reconciles the supported empty legacy workflow tables and one-current-offer state. Neither an empty merge revision nor a stamp would reconcile conflicting table definitions.

Original archived file SHA-256: `cd895ef93d3bef696583983488b3641329d414aa0f123c745e753941bda0df16`.
