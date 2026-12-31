"""Ten requests per register page. Entry, bulk review and export retain their own scope."""
from flask import request, url_for
from sqlalchemy import func, select


def register_page(session, query):
    size = 10
    page = min(1000000, max(1, request.args.get('page', 1, type=int)))
    columns = query.selected_columns
    # The register has one row per request. Avoid loading the remarks, tokens,
    # digest, decisions or any lines into the page or the count window.
    page_query = query.with_only_columns(
        columns.id, columns.reference, columns.created_at, columns.batch, columns.receipt_id,
        columns.status, columns.item_name, columns.item_code, columns.username)

    def fetch(n):
        return session.execute(page_query.add_columns(func.count().over().label('matched'))
                               .limit(size).offset((n - 1) * size)).all()
    result = fetch(page)
    if not result and page > 1:
        # A decision or change of access removed the last page. Count and
        # choose the last valid offset from the same PostgreSQL snapshot.
        filtered = query.with_only_columns(columns.id).order_by(None).subquery()
        count = select(func.count()).select_from(filtered).scalar_subquery()
        offset = func.least((page-1)*size, func.greatest(count-1,0).op('/')(size)*size)
        result = session.execute(page_query.add_columns(func.count().over().label('matched'))
                                 .limit(size).offset(offset)).all()
    total = result[0].matched if result else 0
    pages = (total + size - 1) // size
    page = max(1, min(page, pages))
    first = max(1, min(page - 2, pages - 4))
    args = {k: request.args[k] for k in ('q','status','action_required') if request.args.get(k)}
    def link(n):
        return url_for('stock_adjustment.index', page=n, **args)
    return dict(rows=result, page=page, pages=pages, total=total,
                start=(page-1)*size+1 if total else 0, end=min(page*size,total),
                previous=link(page-1) if page>1 else None, more=link(page+1) if page<pages else None,
                links=[(i,link(i)) for i in range(first,min(first+5,pages+1))])
