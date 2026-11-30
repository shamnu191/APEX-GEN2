"""Open Orders presentation from the canonical read-only progress projection."""
from SIERRA_HEALTHCARE.app.extensions import db
from .open_progress import (QUANTITIES, progress_lines_statement, progress_totals,
                            line_payload)

# Retain public read entry points used by existing integrations.
open_line_statement = progress_lines_statement
open_order_totals = progress_totals


def operational_label(current):
    return current.get('status_label') or 'Open'


def open_order_detail(po, payload):
    values = {int(row['line_id']): row for row in
              db.session.execute(progress_lines_statement((po.id,))).mappings()}
    rows = []
    for line in payload.get('lines', ()):
        value = values.get(int(line['id']))
        if value is not None:
            rows.append({**{key: line.get(key) for key in
                ('item_name', 'item_code', 'nupco_code', 'comments_text', 'line_number')},
                **line_payload(value)})
    totals = progress_totals((po.id,)).get(int(po.id), {})
    affected = [row for row in rows if row['review']]
    return {'lines': rows, 'totals': {key: totals.get(key, '0') for key in QUANTITIES},
        'status': totals.get('status', po.status),
        'status_label': totals.get('status_label', po.status_label),
        'review': bool(affected), 'review_lines': [row['line_id'] for row in affected],
        'review_message': 'ETD reached — confirmed stock is not fully ready to ship.' if affected else '',
        'receipt_note': ''}
