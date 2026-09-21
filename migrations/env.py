from logging.config import fileConfig
from pathlib import Path

from alembic import context
from flask import current_app

config = context.config

# Flask-Migrate normally supplies migrations/alembic.ini.  Logging configuration
# is optional for Alembic, so never make a missing logging file block migrations.
if config.config_file_name and Path(config.config_file_name).is_file():
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_db = current_app.extensions["migrate"].db
config.set_main_option("sqlalchemy.url", str(target_db.engine.url).replace("%", "%%"))
target_metadata = target_db.metadata


def run_migrations_offline():
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    with target_db.engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
