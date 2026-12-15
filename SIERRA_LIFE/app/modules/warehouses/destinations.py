"""User-selected inventory destinations exclude system quarantine and its staging locations."""
from sqlalchemy import and_, func, select

from ...extensions import db
from .models import Warehouse


def protected_quarantine(warehouse):
    return (str(getattr(warehouse, 'warehouse_code', '')).strip().upper() == 'SL-QUARANTINE'
            or str(getattr(warehouse, 'description', '')).strip() == 'APEX_FACTORY_QUARANTINE_V1')


def destination_warehouse_clause(model=Warehouse):
    return and_(model.is_active, func.upper(func.trim(model.warehouse_code)) != 'SL-QUARANTINE',
                func.trim(func.coalesce(model.description, '')) != 'APEX_FACTORY_QUARANTINE_V1')


def allocation_warehouses():
    return list(db.session.scalars(select(Warehouse).where(destination_warehouse_clause())
                .order_by(Warehouse.warehouse_code, Warehouse.id)))
