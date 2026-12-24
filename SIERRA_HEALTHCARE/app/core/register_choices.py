"""Bounded name choices over a register's existing authorized, filtered rows."""
from flask import abort, jsonify
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.extensions import db

FIELDS = ('facility_name', 'area')
PAGE_SIZE = 10


def selections(args, key):
    """Normalize GET lists, legacy links and JSON view state without splitting names."""
    raw = args.getlist(key) if hasattr(args, 'getlist') else args.get(key)
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    if any(not isinstance(value, str) or '\x00' in value for value in raw):
        abort(400, description='Invalid filter selection.')
    return list(dict.fromkeys(value.strip() for value in raw if value.strip()))


def multivalues(args, fields=FIELDS):
    return {key: selections(args, key) for key in fields}


def choice_data(stmt, column, field, args):
    """Project one column only. The extra row answers Load More without a count."""
    try:
        page = int(args.get('_choice_page') or '1')
        if not 1 <= page <= 2147483647:
            raise ValueError
    except (TypeError, ValueError):
        abort(400, description='Invalid choice page.')
    term = str(args.get('option_q') or '').strip()
    if '\x00' in term:
        abort(400, description='Invalid option search.')
    name = func.btrim(column)
    rows = stmt.order_by(None).with_only_columns(name.label('value'), maintain_column_froms=True)
    rows = rows.where(name != '')
    if term:
        rows = rows.where(name.icontains(term, autoescape=True))
    names = rows.distinct().subquery()
    query = (select(names.c.value).order_by(func.lower(names.c.value), names.c.value)
             .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1))
    results = list(db.session.scalars(query))
    return dict(ok=True, page=page, more=len(results) > PAGE_SIZE, options={
        field: [dict(value=value, label=value) for value in results[:PAGE_SIZE]]})


def choice_response(stmt, column, field, args):
    return jsonify(choice_data(stmt, column, field, args)), 200, {'Cache-Control': 'no-store, private'}
