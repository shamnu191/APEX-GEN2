# APEX GEN2 - DigitalOcean deployment

## Run command

```text
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```

## Automatic database migration

`gunicorn.conf.py` runs `flask --app run.py db upgrade` in the Gunicorn master before workers start.
Gunicorn automatically loads `./gunicorn.conf.py`, so the existing DigitalOcean run command does not
need to change.

- No new migration: Alembic finishes without changing production data.
- New migration: Alembic upgrades the existing attached PostgreSQL database.
- Migration failure: Gunicorn startup fails instead of serving new code against an incompatible schema.
- No reset/drop/recreate command is included.

This build contains **87 Alembic migration files** with head
`20261018_0087` (`20261018_0087_shipment_comments.py`).

New migration(s) versus the previous DigitalOcean-ready package:
- `20261018_0087_shipment_comments.py`

This conversion keeps the Shipment View ETA/ETD/Comments production changes while removing local
verification/test/report clutter from the deployable package.

Take/verify a full production database backup before important pushes. Never reset or recreate the
production database for a normal code update.
