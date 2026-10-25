# APEX GEN2 — Supervisor/MedRep — ORIGINAL PRODUCTION 0090 COMPATIBILITY BUILD

**Status: VALIDATED OFFLINE; NOT VERIFIED AGAINST LIVE DATABASE.**

Your production screenshot showed `20261020_0090 (head)` from the older DigitalOcean chain:
- 0088 = Legacy MW multi-batch recovery constraint
- 0089 = PO-Ready + legacy compatibility
- 0090 = Hospital Master and Hospital Item Codes

The incoming Variant B candidate is NOT compatible as-is: its 0088, 0089 and 0090
refer to different operations. Do not use the earlier Variant B ZIP on production.

This package retains original production migration files 0001–0090 byte-for-byte.
It uses the incoming Supervisor/MedRep code but appends its new changes AFTER the
existing production 0090 as distinct migration revisions:

- `20261025_0091` = Warehouse Stock Holdings (candidate's original 0090)
- `20261025_0092` = Warehouse Holding Actions (candidate's original 0091)
- `20261025_0093` = Planned ETD (candidate's original 0092)
- `20261025_0094` = Warehouse Aisle Locations (candidate's original 0093)
- `20261025_0095` = PO Type Master (candidate's original 0094)
- `20261025_0096` = Admin Action Reversals (candidate's original 0095)
- `20261025_0097` = Global Table Layouts (candidate's original 0096)

The existing PO-ready and Hospital Master tables are NOT created twice.
The old multi-batch unique constraint is kept and reflected in ORM metadata.
The old `0090` revision is NOT stamped, reset, deleted, or renamed.

## Safety and deployment

- Automatic `flask --app run.py db upgrade` is still enabled in Gunicorn startup,
  but a READ-ONLY preflight runs first and blocks unrecognized schema/history.
- `tools/predeploy_db_safety.py` requires EXACTLY 97 migration scripts and verifies
  historical 0088–0090 hashes, to prevent stale copies from manual file overlay.
- The preflight also checks presence of existing Hospital/PO-Ready/multi-batch
  objects, and requires absence of future tables at revision 0090.
- No destructive reset commands are included.
- Back up the full production DB and preserve the last good GitHub commit.
- **TEST ON A SEPARATELY RESTORED COPY OF YOUR PRODUCTION DB** before pushing.
  This package cannot guarantee live compatibility without such a test.
- During a controlled maintenance window, stop users making transactions,
  deploy the verified package, and check `flask --app run.py db current`
  reaches `20261025_0097 (head)`.
- If the migration preflight fails, stop. Do not override it with `stamp`.

The previous **temporary 12-receipt MW recovery admin UI** is NOT included in the
incoming Supervisor/MedRep source. This deployment will remove that temporary
UI. The underlying already-deployed multi-batch constraint remains preserved.
If recovery is still needed, do not deploy until the recovery feature is separately
ported and tested on this baseline.

## Existing App Platform run command

gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app

