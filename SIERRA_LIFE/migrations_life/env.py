"""Independent Life Alembic lineage; rejects the other application and database."""
from alembic import context
from flask import current_app
from sqlalchemy import inspect,text
from app.federation import WORKSPACE
from app.extensions import db
if WORKSPACE!='life':raise RuntimeError('Run Life migrations from the SIERRA_LIFE application directory.')
if context.is_offline_mode():raise RuntimeError('Life migrations require live target identity validation.')
from contextlib import nullcontext
supplied = context.config.attributes.get('connection')
with (nullcontext(supplied) if supplied is not None else db.engine.connect()) as connection:
    existing = connection.in_transaction()
    names=set(inspect(connection).get_table_names())
    if 'apex_database_identity' in names:
        if connection.scalar(text('select workspace from apex_database_identity where id=1'))!='life':
            raise RuntimeError('Refusing Life migrations against a Healthcare database.')
    elif names-{'alembic_version_life'}:raise RuntimeError('Initial Life migration requires an empty database.')
    if not existing:
        connection.commit()
    context.configure(connection=connection,version_table='alembic_version_life')
    with context.begin_transaction():context.run_migrations()
