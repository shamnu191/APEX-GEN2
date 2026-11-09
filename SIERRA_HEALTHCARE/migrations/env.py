from logging.config import fileConfig
from pathlib import Path
import sys

from alembic import context
from flask import current_app

from app.federation import WORKSPACE
if WORKSPACE != 'healthcare':
    raise RuntimeError('Healthcare migrations cannot run in the Sierra Life application.')

config = context.config

# Flask-Migrate normally supplies migrations/alembic.ini.  Logging configuration
# is optional for Alembic, so never make a missing logging file block migrations.
if config.config_file_name and Path(config.config_file_name).is_file():
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_db = current_app.extensions["migrate"].db
config.set_main_option("sqlalchemy.url", str(target_db.engine.url).replace("%", "%%"))
target_metadata = target_db.metadata


def healthcare_object(obj, name, type_, reflected, compare_to):
    # Life models share Python metadata, never Healthcare migration ownership.
    table_name = name if type_ == 'table' else getattr(getattr(obj, 'table', None), 'name', '')
    return not (table_name.startswith('life_') or table_name in {'apex_database_identity','alembic_version_life'})


def run_migrations_offline():
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=healthcare_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_on_connection(connection):
    from sqlalchemy import inspect, text
    already_in_transaction = connection.in_transaction()
    if "apex_database_identity" in inspect(connection).get_table_names():
        if connection.scalar(text("select workspace from apex_database_identity where id=1")) != "healthcare":
            raise RuntimeError("Refusing to apply Healthcare migrations to a Sierra Life database.")
    if not already_in_transaction:
        connection.commit()

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_object=healthcare_object,
    )
    # This is a scoped validation-policy extension, not a replacement revision.
    # Ordinary CLI upgrades retain the frozen guard. Only the guided updater
    # supplies the flag after backup/restore and while holding table locks.
    tools = str(Path(__file__).resolve().parents[1] / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    from compat_0102_task_history import CONFIG_FLAG, scoped_guided_review
    with context.begin_transaction():
        if config.attributes.get(CONFIG_FLAG) is True:
            with scoped_guided_review(context.script, connection, enabled=True):
                context.run_migrations()
        else:
            context.run_migrations()


def run_migrations_online():
    # The guided local updater supplies one already-locked transaction so its
    # existing-data checks and migration commit/rollback are atomic. Normal
    # Flask-Migrate commands continue to use the canonical application engine.
    supplied = config.attributes.get("connection")
    if supplied is not None:
        _run_on_connection(supplied)
    else:
        with target_db.engine.connect() as connection:
            _run_on_connection(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
