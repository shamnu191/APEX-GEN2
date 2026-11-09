"""Fail closed on an unprepared workspace without blocking the other workspace."""
from flask import request
import os
from uuid import UUID
from sqlalchemy import text
from werkzeug.exceptions import ServiceUnavailable
from alembic.script import ScriptDirectory
from .database import migration_config

def install(app, workspace):
    expected=ScriptDirectory.from_config(migration_config(workspace)).get_current_head()
    version='alembic_version' if workspace=='healthcare' else 'alembic_version_life'
    app.extensions['apex_schema_head'] = expected
    def ready():
        if request.endpoint in {'static','versioned_static'}:return
        with app.extensions['sqlalchemy'].engine.connect() as c:
            if not c.scalar(text('SELECT to_regclass(:table)'),{'table':'public.'+version}):
                raise ServiceUnavailable('This workspace schema is not prepared. An Administrator must review and apply its database migrations.')
            revisions=list(c.scalars(text('SELECT version_num FROM '+version)))
            if revisions!=[expected]:
                raise ServiceUnavailable('This workspace has pending or incompatible migrations. Run its read-only database check and reviewed migration procedure.')
    app.before_request_funcs.setdefault(None,[]).insert(0,ready)


def databases_ready(applications):
    """Read-only load-balancer probe; schema metadata is verified at startup.

    Do not send readiness probes through Flask's business request hooks: those
    hooks may launch the outbox worker. No business row or integration state is
    created by this endpoint, and exception details never enter its response.
    """
    identities = set()
    try:
        for workspace, app in applications.items():
            version = 'alembic_version' if workspace == 'healthcare' else 'alembic_version_life'
            expected = app.extensions['apex_schema_head']
            expected_database = os.getenv('HEALTHCARE_EXPECTED_DATABASE' if workspace == 'healthcare' else 'LIFE_EXPECTED_DATABASE')
            with app.app_context():
                with app.extensions['sqlalchemy'].engine.connect() as connection:
                    connection.execute(text('SET TRANSACTION READ ONLY'))
                    connection.execute(text("SET LOCAL statement_timeout = '5s'"))
                    actual_database = connection.scalar(text('SELECT current_database()'))
                    if expected_database and actual_database != expected_database:
                        return False
                    if not connection.scalar(text('SELECT to_regclass(:table)'), {'table': 'public.' + version}):
                        return False
                    revisions = list(connection.scalars(text('SELECT version_num FROM public.' + version)))
                    if revisions != [expected]:
                        return False
                    identity = connection.execute(text(
                        'SELECT workspace, instance_id::text FROM public.apex_database_identity WHERE id=1'
                    )).one_or_none()
                    if not identity or identity.workspace != workspace:
                        return False
                    instance = str(UUID(identity.instance_id))
                    if instance in identities:
                        return False
                    identities.add(instance)
        return len(identities) == 2
    except Exception:
        # Provider/SQL exceptions can include credentials or server details.
        return False
