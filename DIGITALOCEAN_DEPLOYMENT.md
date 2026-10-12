# APEX GEN2 - DigitalOcean deployment

Run command:

```text
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```

Use the existing DigitalOcean Managed PostgreSQL binding for `DATABASE_URL`. Do not reset or recreate the production database during a normal code update.

This build contains Alembic migrations through `20261007_0081`. After the new code is healthy, if production is below that revision, run:

```text
flask --app run.py db upgrade
flask --app run.py db current
```

Back up the production database before applying migrations.
