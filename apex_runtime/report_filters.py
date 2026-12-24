"""Request validation and ordering for unpaginated workbook queries.

Each workspace supplies its own authorized list query, models and preference
reader. No report values are cached or shared between requests.
"""
from datetime import date
from flask import abort, request
import re


def validate(*, ids=(), dates=(), choices=None, fields=None, repeated=()):
    """Reject unapplicable criteria before a parser can replace them by 'All'."""
    options = dict(choices or {})
    options['queue_order'] = ('newest', 'oldest')
    keys = set(ids) | set(dates) | set(options) | {'q'}
    if fields is not None:
        keys.update(fields)
    for key, entries in request.args.lists():
        values = [text.strip() for text in entries if text.strip()]
        if not values:
            continue
        if key not in keys:
            if fields is None or key in {'_erp_download_token', 'scope', 'format', 'page',
                    'per_page', 'action_required', 'workspace', 'queue_selected', '_workspace'}:
                continue
            abort(400, description="This filter is unavailable for this report. Reapply Search.")
        value = values[0]
        valid = len(set(entries)) == 1 or key in repeated
        if key in ids:
            valid = valid and bool(re.fullmatch(r'[1-9][0-9]{0,18}', value)) and int(value) <= 9223372036854775807
        elif key in dates:
            try:
                valid = valid and date.fromisoformat(value).isoformat() == value
            except ValueError:
                valid = False
        elif key in options:
            valid = valid and value in options[key]
        if not valid:
            abort(400, description=f"Invalid {key.replace('_', ' ')} filter. Reapply Search.")


def queue_order(preference, endpoint):
    value = request.args.get('queue_order') or request.args.get('sort')
    if value not in ('newest', 'oldest'):
        value = preference(endpoint).get('order', 'newest')
    return value


def ordered(statement, model, preference, endpoint, *, priority=(), suffix=()):
    old = queue_order(preference, endpoint) == 'oldest'
    return statement.order_by(None).order_by(
        *priority, (model.created_at.asc() if old else model.created_at.desc()).nullslast(),
        model.id.asc() if old else model.id.desc(), *suffix)
