# DigitalOcean Deployment Readiness Report

Baseline: `Company_ERP_APEX_GEN2_TRANSFER_REPLACEMENT_MOVEMENT_HISTORY(3).zip`

Deployment-only changes:

- Added Gunicorn 26.2.0.
- Added boto3 1.43.98 for DigitalOcean Spaces.
- Pinned Python 3.12.13, supported by DigitalOcean App Platform.
- Normalized DigitalOcean `postgresql://` bindable URLs to `postgresql+psycopg://`.
- Added one-hop `ProxyFix` for App Platform HTTPS proxy headers.
- Added optional private DigitalOcean Spaces persistence for Product Images.
- Added DigitalOcean environment template, run command, app-spec template and deployment guide.
- Removed the real `.env` from deployment/GitHub-ready source.
- No Alembic migration was added, removed, or edited.

Important runtime note:

- App Platform local storage is ephemeral. Item/Inventory/Location import preview files are temporary and are safe on a single instance for the current workflow, but they are not shared across horizontally scaled instances. Start with one app instance.
