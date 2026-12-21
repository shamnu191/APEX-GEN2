"""Bounded option pages and selected labels for the authorized ASN register."""
from flask import jsonify, request
from sqlalchemy import String, cast, func, literal, select, union_all

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking as Booking, OperationsOrder as Order, OperationsOrderLine as Line,
)
from . import services
from .access import line_visibility_predicate
from .models import ASNBooking

FIELDS = ('facility_name', 'item_id')
PAGE_SIZE = 80


def _names(user, field):
    """Authorization must hold on the actual line, even in a mixed parent."""
    if field == 'item_id':
        value = cast(Booking.item_id, String)
        label = func.concat(Item.item_name, ' · ', Item.item_code)
    else:
        value = label = func.btrim(Line.facility_name)
    stmt = (select(value.label('value'), label.label('label')).select_from(Booking)
            .join(Line, Line.id == Booking.operations_entry_id))
    if field == 'item_id':
        stmt = stmt.join(Item, Item.id == Booking.item_id)
    else:
        stmt = stmt.where(value.is_not(None), value != '')
    scope = line_visibility_predicate(user)
    return stmt.where(scope) if scope is not None else stmt


def selected_labels(user, filters):
    """Resolve only requested identities, irrespective of the current page.

    Keep a selected name even if another filter narrows the list to zero.
    Never hydrate an unrelated master item, or expose a hidden sibling line.
    """
    selected = {key: {} for key in FIELDS}
    parts = []
    for key in FIELDS:
        values = filters[key]
        if not values:
            continue
        selected[key] = dict.fromkeys(map(str, values),
                                      'Unavailable item' if key == 'item_id' else 'Unavailable facility')
        stmt = (_names(user, key)
                .join(ASNBooking, ASNBooking.id == Booking.booking_header_id)
                .where(*services.line_terms(**{key: values}))
                .add_columns(literal(key).label('kind')).distinct())
        parts.append(stmt)
    if parts:
        statement = union_all(*parts) if len(parts) > 1 else parts[0]
        for value, label, key in db.session.execute(statement):
            selected[key][value] = label
    return selected


def option_statement(user, listing, field, args, needle=''):
    # Omit only the current dimension. The header subquery carries status,
    # reference, action and Quick Jump scope. Reapply the line restrictions
    # to the projection so a different sibling cannot qualify this choice.
    ids = listing(args).with_only_columns(ASNBooking.id).order_by(None)
    stmt = _names(user, field).where(Booking.booking_header_id.in_(ids))
    terms = services.line_terms(**services.line_filters(args))
    if terms:
        stmt = stmt.join(Order, Order.id == Line.operations_order_id).where(*terms)
    if needle:
        stmt = stmt.where(stmt.selected_columns.label.icontains(needle, autoescape=True))
    return stmt.distinct()


def page(user, listing, field):
    args = request.args.copy()
    args.poplist(field)
    needle = args.get('_find_' + field, '').strip()
    number = max(1, args.get('_choice_page', 1, type=int) or 1)
    choices = option_statement(user, listing, field, args, needle).subquery()
    stmt = (select(choices).order_by(func.lower(choices.c.label), choices.c.label, choices.c.value)
            .offset((number - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1))
    rows = db.session.execute(stmt).all()
    more = len(rows) > PAGE_SIZE
    return jsonify(ok=True, options={field: [dict(value=value, label=label)
                                             for value, label in rows[:PAGE_SIZE]]},
                   page=number, more=more, complete={field: not more}, truncated=more,
                   metadata_only=True, has_matches=None, fixed_fields=[])

