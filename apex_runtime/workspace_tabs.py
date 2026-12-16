"""The first authorized document is also the first live tab. No second page request."""
from html import escape
import json

from flask import request, url_for


def install(application):
    def host(response):
        if (response.status_code != 200 or response.is_streamed or response.direct_passthrough
                or response.mimetype != "text/html" or "Content-Disposition" in response.headers
                or request.headers.get("Sec-Fetch-Dest") != "document"
                or request.headers.get("X-Requested-With")):
            return response
        page = response.get_data(as_text=True)
        if '<div id="apexWorkspaceTabs"' not in page:
            return response
        # Keep the original document inert until its own browsing context exists.
        # Never interpolate its markup, title, or query into the host DOM.
        payload = json.dumps(page, ensure_ascii=False).replace("<", "\\u003c")
        script = escape(url_for("static", filename="js/workspace_host.js"), quote=True)
        fallback = ("var h=JSON.parse(document.getElementById('apexFirstPage').textContent);"
                    "document.open();document.write(h);document.close()")
        response.set_data(
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>APEX GEN2</title><style>body{margin:0;overflow:hidden;background:#eff5f7}'
            'iframe{position:absolute;inset:0;width:100%;height:100%;border:none}'
            'iframe[inert]{visibility:hidden;opacity:0;pointer-events:none}</style></head><body>'
            f'<script id="apexFirstPage" type="application/json">{payload}</script>'
            f'<script src="{script}" onerror="{fallback}"></script></body></html>')
        return response

    application.after_request_funcs.setdefault(None, []).insert(0, host)


def validate(value, destinations):
    allowed = {row["key"] for row in destinations if not row.get("alias_for")}
    pinned = value.get("pinned") if isinstance(value, dict) else None
    if (not isinstance(pinned, list) or len(pinned) > len(allowed)
            or any(not isinstance(key, str) or key not in allowed for key in pinned)
            or value.get("layout") not in ("wrap", "single")
            or value.get("density") not in ("compact", "comfortable")):
        raise ValueError("Choose authorized modules and a valid tab layout.")
    return {"pinned": list(dict.fromkeys(pinned)), "layout": value["layout"], "density": value["density"]}
