APEX GEN2 0124 AURORA - DIGITALOCEAN CLOUD-COMPATIBLE PACKAGE
==========================================================

USE THE SAME EXISTING DIGITALOCEAN APP AND POSTGRESQL DATABASE.
This is code/configuration, not your database or a replacement database.

Build number: 0124. Actual database migration head: 20261102_0122_requester.
There is no 0124 migration in the supplied application.
112 previous cloud migration files + 4 new original files = 116 revisions.

BEFORE A LIVE PUSH
1. Retain a successful full database backup and your previous Git commit.
2. Extract this ZIP into a NEW EMPTY temporary folder.
3. Copy the contents into the existing local APEX-GEN2 repository.
   Keep .git, your local .env, backups and uploads. Do not put a ZIP inside the repo.
4. Run APEX_CHECK_BEFORE_PUSH.bat FROM THE EXISTING REPOSITORY.
   If verified alternate migration files are listed, type ARCHIVE to move them
   to a dated folder outside the repository. Nothing is silently deleted.
   Unknown/modified/missing files cause a stop. Do not force the check.
5. Expected result:
   SOURCE CHECK PASSED: 116 migrations; head=20261102_0122_requester
6. Rehearse on an isolated restored PostgreSQL copy before a production push.
   See DIGITALOCEAN_DEPLOYMENT.md. Offline checks do not prove live data compatibility.
7. Arrange a maintenance window and stop writes for this schema-changing upgrade.
8. Review GitHub Desktop changes, including old migration-file removals, commit
   and push. Autodeploy should use your existing connected branch.
9. Review deploy logs. Successful migration target is 20261102_0122_requester.
   Verify login, permissions, Factory/Procurement, receiving, inventory, tasks,
   delivery requests and exports before normal work resumes.

DO NOT USE THE OLD V5 APEX_DEPLOY.bat FOR THIS PACKAGE.
It may omit the deploy/ directory or retain conflicting migration files.
Use APEX_CHECK_BEFORE_PUSH.bat and GitHub Desktop instead.

Automatic upgrade remains enabled by default through gunicorn.conf.py and the
transactional deploy.migrate runner. This is NOT a native DigitalOcean job unless
you configure that component once. The guide includes the optional PRE_DEPLOY setup.
Do not place migration commands in run.py or run two different migration runners.

Keep the existing DATABASE_URL, SECRET_KEY, email encryption key and provider
credentials in DigitalOcean. Do not regenerate secrets on a code update.

No production database was accessed. No PostgreSQL execution or end-to-end Flask
runtime test was possible here. Keep that limitation distinct from the passing
source/graph/template/control-flow checks. The package stops on unexpected data
or schema rather than stamping, resetting or bypassing safety checks.
