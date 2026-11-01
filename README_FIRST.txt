APEX GEN2 0118 - DIGITALOCEAN CLOUD-COMPATIBLE PACKAGE
===================================================

Prepared for the production lineage last confirmed as:
  20261026_0099 (Historical Openings)
Also preserves the prior compatible continuation:
  20261029_0108_response
New head:
  20261101_0118_delivery_location
There are 112 migration scripts. Do not mix with the alternate LOCAL history.

THIS PACKAGE HAS NOT BEEN EXECUTED AGAINST YOUR LIVE DATABASE OR A RESTORED COPY.
Source, revision graph, syntax and defensive tooling checks passed. Actual
PostgreSQL integration and full Flask runtime checks were not available here.
The candidate's own old verification reports are not proof for this cloud path.

BEFORE PUSHING
--------------
1. Take a fresh PostgreSQL backup and retain the current Git commit.
2. Extract this ZIP into a NEW EMPTY temporary folder.
3. Copy its CONTENTS into the existing local APEX-GEN2 GitHub repository.
   Keep .git, local .env, backups and runtime uploads. Do not run the old V5 BAT.
4. In APEX-GEN2 double-click APEX_CHECK_BEFORE_PUSH.bat.
   - It does not connect to PostgreSQL or push GitHub.
   - Known leftover alternate migrations are listed.
   - Type ARCHIVE only when prompted to move those known files into a backup
     folder OUTSIDE the repository. They are not permanently deleted.
   - Unknown/modified extra migrations stop the check for review.
5. Confirm: SOURCE CHECK PASSED: 112 migrations.
6. Rehearse the upgrade on a separately restored copy of your production backup.
   See DIGITALOCEAN_DEPLOYMENT.md for read-only checks and rehearsal steps.
7. Review GitHub changes, including the REMOVED obsolete files. Commit and push
   only after the rehearsal passes. A push to the connected main branch can
   start an automatic production deployment.

AUTOMATIC MIGRATION
-------------------
The existing Gunicorn command still works. Root gunicorn.conf.py runs the
checked migration runner automatically before starting workers. Keep the same
DATABASE_URL and existing secrets. No cloud settings are changed by this ZIP.
The guide also includes the preferred native Before every deploy job setup;
that requires a one-time change in DigitalOcean, not just a file copy.

During the upgrade ask users to stop saving transactions. The updated shared
Task assignments add database triggers and require compatible application code.
If migration fails, read the precise error. NEVER reset, truncate, stamp or
bypass the safety gate. A successful DB migration is not reversed by Git rollback.

AFTER DEPLOYMENT (READ ONLY)
---------------------------
In DigitalOcean Console:
  python -m flask --app run.py db current
Expected:
  20261101_0118_delivery_location (head)

Then test login, Sales PO compare/import, Tasks, Delivery Location, Inventory
and batch/PDF workflows before users resume normal writes.
