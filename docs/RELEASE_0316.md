# APEX GEN2 0316 — Pending Allocation load correction

The prior 0315 Factory stock visibility predicate accidentally compared `flow_batch.released_qty` with the unmapped Python `Batch.dispatched_qty` property. SQLAlchemy treats that property descriptor as a bound parameter and psycopg fails to adapt it, so the Sierra Life Pending Allocation list fails to load (generic 5xx error in the module loader).

Replace the invalid comparison with `Batch.released_qty > 0`, preserving `managed_quarantine`, `released_position_id` and the authoritative `unallocated_current` live stock-balance test. The latter already excludes zero-balance or removed physical receipts; no separate Python property is needed to decide whether stock is pending placement.

No database schema change, migration, receipt creation, inventory movement or account permission change is needed. Upgrade build 0315 with the complete 0316 ZIP using the existing pipeline, then check Sierra Life → Warehouse → Pending Allocation → Factory Quality Release and verify open/partial/fully placed batches.

Code syntax and emitted SQL predicate types were checked. No live production database was accessed.
