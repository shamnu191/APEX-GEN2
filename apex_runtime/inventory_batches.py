"""Bounded batch-first read projection over each workspace's canonical stock.

This module holds no business state and never writes stock. The caller supplies
its own workspace session and authorized statement. A batch row is a projection
anchored to a permanent source receipt, not a new stock entity.
"""
from math import ceil
from functools import wraps

from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError


def bounded_read(session):
    """Bound this display request without changing pooled connection defaults."""
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            from flask import jsonify
            try:
                if session.get_bind().dialect.name == 'postgresql':
                    session.execute(select(func.set_config('statement_timeout', '15000', True)))
                return view(*args, **kwargs)
            except DBAPIError as exc:
                if getattr(exc.orig, 'sqlstate', None) != '57014':
                    raise
                session.rollback()
                return jsonify(ok=False, message='Stock details took too long to calculate. Narrow the batch or warehouse filters and retry.'), 503
        return wrapped
    return decorate


def read_page(session, statement, args, *, location=False):
    """One grouped SQL query for a page plus full filtered commitment totals.

    Window aggregates avoid re-running the same stock calculation for count and
    rows. Out-of-range pages return the first page rather than an empty result.
    """
    page_key = '_location_page' if location else '_detail_page'
    try:
        size = min(100, max(1, int(args.get('_detail_size', 10))))
        page = max(1, int(args.get(page_key, 1)))
    except (ValueError, TypeError):
        size, page = 10, 1
    source = statement.order_by(None).subquery('summary_page')
    order = ((source.c.warehouse_code.asc().nullsfirst(), source.c.location_id,
              source.c.position_id) if location else
             (source.c.exp_date.asc().nullslast(), source.c.batch,
              source.c.mfg_date.asc().nullslast(), source.c.receipt_id))
    query = (select(source, func.count().over().label('_total'),
                    func.coalesce(func.sum(source.c.booked_qty).over(), 0).label('_booked'),
                    func.coalesce(func.sum(source.c.on_hold_qty).over(), 0).label('_hold'))
             .order_by(*order).limit(size))
    rows = list(session.execute(query.offset((page - 1) * size)).mappings())
    if not rows and page > 1:
        page = 1
        rows = list(session.execute(query).mappings())
    total = int(rows[0]['_total']) if rows else 0
    return rows, dict(page=page, per_page=size, total=total,
                      pages=max(1, ceil(total / size)),
                      booked=rows[0]['_booked'] if rows else 0,
                      hold=rows[0]['_hold'] if rows else 0)
