"""Sales PO navigation context only; no request or stock validation changes."""
from urllib.parse import urlsplit, parse_qsl, urlencode
from flask import request, url_for


def sales_return_url(po_id):
    fallback=url_for('operations.order_tracking',po_id=po_id)
    raw=request.form.get('return_to') if request.method=='POST' else request.args.get('return_to')
    if not raw or len(raw)>6000 or any(c in raw for c in ('\\','\r','\n')):return fallback
    try:parsed=urlsplit(raw)
    except ValueError:return fallback
    if parsed.scheme or parsed.netloc or parsed.path not in (url_for('operations.order_tracking'),url_for('operations.full_view')):return fallback
    try:pairs=[(key,value) for key,value in parse_qsl(parsed.query,keep_blank_values=True,max_num_fields=100) if key not in ('_facets','return_to','_preview')]
    except ValueError:return fallback
    return parsed.path+('?' + urlencode(pairs) if pairs else '')
