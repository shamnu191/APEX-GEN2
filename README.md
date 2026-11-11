# APEX GEN2 0157 — Complete Application

This is one complete application containing Sierra Healthcare, Sierra Life,
their separate business code and PostgreSQL migration histories, the shared
login, all required frontend assets, and the existing DigitalOcean configuration.

**Start with `START_HERE_0157.md`.** This release adds Healthcare New PO
notifications and numeric PO-line ordering, plus workspace selection after
login and durable, revocable sessions for both workspaces.

The database arrangement remains:

| Profile | Connection variable | Centralized business database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life (Factory) | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

0157 adds one forward Healthcare migration to each preserved Healthcare history.
The Life migration head is unchanged. Keep the existing database identities,
selected migration profile, credentials, signing/encryption keys and storage
configuration. Do not reset or recreate an existing database.

`IMPLEMENTATION_REPORT_0157.md` explains the twelve requested implementation
areas and the actual verification. `tests157/VERIFIED_RESULTS_0157.json` records
the current release results. `RELEASE_MANIFEST_0157.json` identifies the source
archive, retained files, changes and packaged file hashes. Older release guides
and test-result files are retained as historical material; the 0157 report and
start guide describe this release.

Development and verification were local. No GitHub push, DigitalOcean deployment,
or production database change was performed. The package excludes real secrets,
virtual environments, caches, logs, screenshots, database dumps and old ZIPs.
