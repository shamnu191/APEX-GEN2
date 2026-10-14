# APEX GEN2 - DigitalOcean deployment

## Run command

```text
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```

## Automatic database migration

`gunicorn.conf.py` runs `flask --app run.py db upgrade` once in the Gunicorn master before workers start. Gunicorn automatically loads `./gunicorn.conf.py`, so the existing DigitalOcean run command does not need to change.

- No new migration: Alembic finishes without changing data.
- New migration: Alembic upgrades the existing attached PostgreSQL database.
- Migration failure: Gunicorn startup fails; do not reset/drop the database. Inspect deployment logs and restore/rollback only if necessary.

This build contains Alembic migrations through `20261013_0083`.

Take/verify a full production DB backup before important pushes. Never reset or recreate the production database for a normal code update.
