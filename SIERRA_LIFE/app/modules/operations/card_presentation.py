"""Authorized whole-PO card summaries, separate from filtered queue membership."""
from collections import defaultdict


def metadata_for_orders(order_ids,user,*,fields=None):
    from sqlalchemy import func
    from SIERRA_LIFE.app.extensions import db
    from .models import OperationsOrderLine as Line
    from .register_queries import line_statement
    ids=list(dict.fromkeys(order_ids))
    if not ids:return {}
    base,_=line_statement({},user=user,order_ids=ids,include_sort=False)
    stmt=base.with_only_columns(Line.operations_order_id.label('order_id'),func.count().label('count'),
        func.array_agg(func.distinct(Line.hospital)).label('hospital'),
        func.array_agg(func.distinct(Line.delivery_location)).label('location'),
        func.array_agg(func.distinct(Line.type)).label('delivery_type')).order_by(None).group_by(Line.operations_order_id)
    result={}
    for row in db.session.execute(stmt).mappings():
        values={'item_count':str(row['count'])+(' line' if row['count']==1 else ' lines')};titles={}
        for key,multiple in (('hospital','Multiple destinations'),('location','Multiple locations'),('delivery_type','Multiple delivery types')):
            actual=sorted({str(value).strip() for value in row[key] or () if str(value or '').strip()},key=str.casefold)
            values[key]=actual[0] if len(actual)==1 else multiple if actual else '—'
            titles[key]='; '.join(actual) or 'Not assigned'
        result[int(row['order_id'])]={'card_values':values,'card_titles':titles}
    return result
