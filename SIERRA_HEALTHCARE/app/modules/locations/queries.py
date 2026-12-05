from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse


def location_list_statement(search: str = "", *, include_inactive: bool = True, status: str = "", warehouse_id: int | None = None):
    stmt = select(Location).options(joinedload(Location.warehouse)).outerjoin(Warehouse, Warehouse.id == Location.warehouse_id).where(Location.location_kind.in_(("PHYSICAL", "AISLE", "WAREHOUSE_HOLDING")))
    if not include_inactive: stmt = stmt.where(Location.is_active.is_(True))
    elif status == "ACTIVE": stmt = stmt.where(Location.is_active.is_(True))
    elif status == "INACTIVE": stmt = stmt.where(Location.is_active.is_(False))
    if warehouse_id: stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    q=(search or "").strip()
    if q:
        pattern=f"%{q}%"; stmt=stmt.where(or_(Location.location_ref.ilike(pattern),Warehouse.warehouse_code.ilike(pattern),Warehouse.warehouse_name.ilike(pattern),Location.main_location.ilike(pattern),Location.holding_name.ilike(pattern),Location.rack.ilike(pattern),Location.level.ilike(pattern),Location.aisle_name.ilike(pattern)))
    return stmt.order_by(Location.created_at.desc(),Location.id.desc())
