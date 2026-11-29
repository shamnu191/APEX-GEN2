"""Authorized whole-PO card summaries, separate from filtered queue membership."""
from collections import defaultdict


def metadata_for_orders(order_ids, user):
    from SIERRA_LIFE.app.extensions import db
    from .models import OperationsOrderLine as Line
    from .queries import operations_line_statement

    ids = tuple(set(order_ids))
    if not ids:
        return {}
    stmt = operations_line_statement({}, user=user).where(Line.operations_order_id.in_(ids)).with_only_columns(
        Line.operations_order_id, Line.hospital, Line.delivery_location, Line.type).order_by(None)
    grouped = defaultdict(list)
    for row in db.session.execute(stmt).mappings():
        grouped[row['operations_order_id']].append(row)
    result = {}
    for order_id in ids:
        rows = grouped.get(order_id, ())
        values = {'item_count': str(len(rows)) + (' line' if len(rows) == 1 else ' lines')}
        titles = {}
        for field, column, multiple in (
            ('hospital', 'hospital', 'Multiple destinations'),
            ('location', 'delivery_location', 'Multiple locations'),
            ('delivery_type', 'type', 'Multiple delivery types'),
        ):
            actual = sorted({str(row[column]).strip() for row in rows if row[column] is not None and str(row[column]).strip()}, key=str.casefold)
            values[field] = actual[0] if len(actual) == 1 else multiple if actual else '—'
            titles[field] = '; '.join(actual) or 'Not assigned'
        result[order_id] = {'card_values': values, 'card_titles': titles}
    return result
