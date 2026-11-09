from sqlalchemy import text
from sqlalchemy.engine.url import make_url

from SIERRA_HEALTHCARE.app.extensions import db


def database_status() -> dict:
    from SIERRA_HEALTHCARE.app.independent.database import engine, target
    bound_engine = engine(target())
    url = make_url(str(bound_engine.url))
    version = db.session.execute(text("SHOW server_version")).scalar_one()
    db_name = db.session.execute(text("SELECT current_database()")) .scalar_one()
    driver = bound_engine.dialect.driver
    return {
        "engine": bound_engine.dialect.name,
        "driver": driver,
        "database": db_name or url.database,
        "version": version,
        "connected": True,
    }


def alembic_revision() -> str:
    try:
        return db.session.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar_one()
    except Exception:
        db.session.rollback()
        return "not applied"
