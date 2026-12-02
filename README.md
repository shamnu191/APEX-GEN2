# APEX GEN2 0255

Run this complete application from the extracted root. Local setup is in START_HERE.md; existing DigitalOcean configuration is in DIGITALOCEAN_DEPLOY.md.

- Healthcare: DATABASE_URL → defaultdb.
- Sierra Life: SIERRA_LIFE_DATABASE_URL → apex_sierra_life.
- Entry points: launch_apex.py and run:app.
- Preserve existing database identities, independent migration histories, credentials, uploads and signed intercompany configuration.

Build 0255 uses the existing Notification bell for pending actions and activity
updates. Pending counts read indexed Notification state; completed business
transactions update that state in the owning workspace. The separate global
Action Required panel and its repeated operational scans are removed. Ordinary
operational pages refresh through deliberate user actions.

Apply the additive notification-state migrations and run the bounded existing
action reconciliation described in START_HERE.md before starting this build.
The existing authorized DigitalOcean pre-deploy command performs both steps.
