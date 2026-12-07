"""Batched, independent DOE/penalty legs; never multiply canonical PO rows."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from sqlalchemy import case, func, or_, select
from SIERRA_HEALTHCARE.app.extensions import db
from .fulfillment_models import SalesDOEEntry, SalesDOEReversal, SalesPOPenalty, SalesPOPenaltyCorrection
from .models import OperationsOrderLine


def effective_doe_qty_subquery(name="effective_doe_qty", *, line_ids=None):
    stmt = (select(SalesDOEEntry.operations_order_line_id.label("operations_order_line_id"),
                   func.sum(SalesDOEEntry.quantity).label("doe_qty"))
            .outerjoin(SalesDOEReversal, SalesDOEReversal.doe_entry_id == SalesDOEEntry.id)
            .where(SalesDOEReversal.id.is_(None)))
    if line_ids is not None:
        from sqlalchemy.sql.selectable import SelectBase
        ids = line_ids if isinstance(line_ids, SelectBase) else list(line_ids)
        stmt = stmt.where(SalesDOEEntry.operations_order_line_id.in_(ids))
    return stmt.group_by(SalesDOEEntry.operations_order_line_id).subquery(name)


@dataclass(frozen=True)
class FulfillmentSummary:
    doe_qty: int = 0
    doe_value: Decimal = Decimal("0.000")
    doe_unit_price_difference: Decimal | None = None
    penalty_descriptions: str = ""
    updated_at: object | None = None


def penalty_records_for_lines(line_ids, order_ids):
    """Original evidence plus correction rows, loaded in two bounded queries."""
    penalties = list(db.session.scalars(select(SalesPOPenalty).where(or_(
        SalesPOPenalty.operations_order_line_id.in_(line_ids),
        SalesPOPenalty.operations_order_id.in_(order_ids) & SalesPOPenalty.operations_order_line_id.is_(None),
    )).order_by(SalesPOPenalty.created_at, SalesPOPenalty.id)))
    corrections = {}
    if penalties:
        for row in db.session.scalars(select(SalesPOPenaltyCorrection).where(
                SalesPOPenaltyCorrection.penalty_id.in_([p.id for p in penalties]))
                .order_by(SalesPOPenaltyCorrection.penalty_id, SalesPOPenaltyCorrection.version)):
            corrections.setdefault(row.penalty_id, []).append(row)
    return penalties, corrections


def fulfillment_summaries_by_line_ids(line_ids):
    ids = sorted({int(value) for value in line_ids if value is not None and int(value) > 0})
    result = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        orders = dict(db.session.execute(select(OperationsOrderLine.id, OperationsOrderLine.operations_order_id)
            .where(OperationsOrderLine.id.in_(chunk))).all())
        totals = {int(row.line_id): row for row in db.session.execute(
            select(SalesDOEEntry.operations_order_line_id.label("line_id"),
                func.sum(case((SalesDOEReversal.id.is_(None), SalesDOEEntry.quantity), else_=0)).label("quantity"),
                func.sum(case((SalesDOEReversal.id.is_(None), SalesDOEEntry.doe_value), else_=0)).label("value"),
                func.max(func.greatest(SalesDOEEntry.created_at, SalesDOEReversal.created_at)).label("updated_at"))
            .outerjoin(SalesDOEReversal, SalesDOEReversal.doe_entry_id == SalesDOEEntry.id)
            .where(SalesDOEEntry.operations_order_line_id.in_(chunk))
            .group_by(SalesDOEEntry.operations_order_line_id))}
        penalties, corrections = penalty_records_for_lines(chunk, sorted(set(orders.values())))
        by_line, by_order = {}, {}
        for penalty in penalties:
            versions = corrections.get(penalty.id, [])
            effective = versions[-1] if versions else penalty
            record = (effective.description, effective.created_at)
            target = by_line if penalty.operations_order_line_id is not None else by_order
            key = penalty.operations_order_line_id if penalty.operations_order_line_id is not None else penalty.operations_order_id
            target.setdefault(key, []).append(record)
        for line_id, order_id in orders.items():
            total = totals.get(int(line_id))
            qty = int(total.quantity or 0) if total else 0
            value = Decimal(total.value or 0) if total else Decimal("0.000")
            applicable = by_order.get(order_id, []) + by_line.get(line_id, [])
            times = [stamp for _, stamp in applicable]
            if total and total.updated_at:
                times.append(total.updated_at)
            with localcontext() as context:
                context.prec = 50
                rate = (value / Decimal(qty)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP) if qty else None
            result[int(line_id)] = FulfillmentSummary(qty, value, rate,
                "\n".join(description for description, _ in applicable), max(times) if times else None)
    return result
