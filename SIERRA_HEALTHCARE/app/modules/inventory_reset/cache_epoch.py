"""Read-only reset generation for short-lived Healthcare import previews.

The PostgreSQL completed run is the authority. Files/cache refreshes cannot
reverse it. No reset or cleanup runs from importing this module or opening UI.
"""
from sqlalchemy import func, inspect, select
from SIERRA_HEALTHCARE.app.extensions import db


def inventory_preview_epoch():
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        return 0
    from .models import InventoryResetRun
    connection = db.session.connection()
    # Existing ordinary receiving remains usable while a reviewed migration is
    # pending; the destructive Admin service itself always fails closed there.
    if not inspect(connection).has_table(InventoryResetRun.__tablename__):
        return 0
    return int(db.session.scalar(select(func.max(InventoryResetRun.id)).where(
        InventoryResetRun.workspace == "healthcare", InventoryResetRun.status == "COMPLETED")) or 0)
