# APEX GEN2 - DigitalOcean App Platform Deployment

This package is based on **Company_ERP_APEX_GEN2_TRANSFER_REPLACEMENT_MOVEMENT_HISTORY(3)**.
It keeps the ERP workflow and all **71 Alembic migrations** intact.

## Architecture

- DigitalOcean **App Platform**: Flask/Gunicorn web app
- DigitalOcean **Managed PostgreSQL**: permanent ERP records
- DigitalOcean **Spaces**: persistent private Product Images
- App Platform local files: temporary import previews only

> Keep the web app at **1 instance** initially. Item/Inventory/Location Excel preview files are temporary local files between upload and confirmation. Horizontal scaling should wait until those preview tokens are moved to shared storage.

## 1. Put this source in a private GitHub repository

Do not commit `.env`. This package intentionally excludes it.

## 2. Create Managed PostgreSQL first

Create a production PostgreSQL cluster in the same region as App Platform. Create/use a database for APEX only. Do not share an Odoo database.

When adding the database to the App Platform app, name the database component `apex-db` and set the app environment variable:

```text
DATABASE_URL=${apex-db.DATABASE_URL}
```

The application automatically normalizes DigitalOcean's `postgresql://` URL to the project's psycopg v3 dialect.

## 3. Create App Platform app

DigitalOcean -> Create -> App Platform -> GitHub -> select the private APEX repository -> branch `main`.

Use Python buildpack with **Python 3.12.13** (`runtime.txt` is included).

Set the Run Command exactly to the contents of `DIGITALOCEAN_RUN_COMMAND.txt`:

```text
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-2} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```

Start with **1 app instance**.

## 4. Environment variables

Use `.env.digitalocean.example` as the checklist. Required for first boot:

- `SECRET_KEY` - long random value, encrypted
- `DATABASE_URL` - bind to `${apex-db.DATABASE_URL}`
- `APP_TIMEZONE=Asia/Riyadh`
- `SESSION_COOKIE_SECURE=true`

Recommended small-plan pool:

- `DB_POOL_SIZE=3`
- `DB_MAX_OVERFLOW=2`
- `DB_POOL_TIMEOUT=30`
- `DB_POOL_RECYCLE=1800`
- `DB_POOL_PRE_PING=true`

## 5. Run the fresh database migrations

After the first app deployment, open the App Platform component **Console** and run:

```bash
flask --app run.py db upgrade
flask --app run.py db current
```

Expected Alembic head: `20260921_0071`.

Then create the first administrator:

```bash
flask --app run.py create-admin
```

Do not put the production admin password in source code or environment files.

## 6. Persistent Product Images with Spaces

App Platform's filesystem is ephemeral. Before using Product Image uploads in production:

1. Create a private DigitalOcean Space.
2. Create a Spaces access key with access to that Space.
3. Add these encrypted/runtime variables to the app:
   - `SPACES_BUCKET`
   - `SPACES_REGION`
   - `SPACES_ACCESS_KEY_ID`
   - `SPACES_SECRET_ACCESS_KEY`
   - `SPACES_PREFIX=apex-gen2`
4. `SPACES_ENDPOINT_URL` is optional; if blank the ERP derives `https://<region>.digitaloceanspaces.com`.

Product Images stay private. The existing authenticated `/items/product-images/...` route reads the object and streams it to logged-in ERP users.

## 7. Email/OAuth

After the DigitalOcean URL is known, configure OAuth callback values, for example:

```text
MICROSOFT_OAUTH_REDIRECT_URI=https://YOUR-APP.ondigitalocean.app/email-settings/callback/microsoft
```

The exact URI must also be registered in Microsoft Entra.

## Future updates without losing data

Keep the same Managed PostgreSQL cluster/database. Deploy the new code, then run:

```bash
flask --app run.py db upgrade
flask --app run.py db current
```

Never recreate or reset the production database for a normal code update.

For an even safer later workflow, add a DigitalOcean **pre-deploy Job** whose command is `flask --app run.py db upgrade`, so a failed migration blocks the new deployment.
