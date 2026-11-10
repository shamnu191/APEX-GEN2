# APEX GEN2 0156 — Complete DigitalOcean Application

This is a **complete, production-oriented source package**, not a patch.
It contains both Sierra Healthcare and Sierra Life, their independent business
code and PostgreSQL histories, all necessary frontend assets, the combined
Flask/Gunicorn runtime, and the guarded DigitalOcean PRE_DEPLOY migration job.

**First read `DIGITALOCEAN_UPDATE_0156.md`** for the update from the already-working
0155 deployment; `DIGITALOCEAN_DEPLOY.md` documents the underlying setup.

0156 retains the 0155 approval and Factory functionality and adds readable
identity labels, the standardized compact Filtered/Full Excel export chooser,
and improved existing pagination in both workspaces. It does **not** create new
database migrations. The migration manifests and the local/cloud histories
are unchanged from the working 0155 DigitalOcean distribution.

The existing App Platform web service, PRE_DEPLOY job, environment secrets,
two PostgreSQL databases, verified Factory transition and DigitalOcean Spaces
configuration (if configured) should be reused — do not recreate or reset them.

The ZIP deliberately excludes synthetic tests, verification reports, release
inventory artifacts, downloaded dependencies, caches, database contents, and
real secrets. `START_HERE_0156.md` describes local use and the functional scope;
its references to development test artifacts refer to the uploaded development
archive, not this production-clean copy.

This package was generated and checked offline. It has **not** been pushed to
GitHub, deployed to DigitalOcean, or tested against the live PostgreSQL pair.
