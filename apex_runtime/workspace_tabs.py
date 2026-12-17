"""The first authorized document is also the first live tab. No second page request."""
from html import unescape
from pathlib import Path
import re
import json

from flask import g, request, url_for


def install(application):
    # Inline the same artwork and animation stylesheet in the outer document.
    # Read once per process. Rendering this shell runs no view context processors.
    css = (Path(application.static_folder) / 'css' / 'module_loading.css').read_text(encoding='utf-8')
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
        title = re.search(r'<title>(.*?)</title>', page, re.DOTALL | re.IGNORECASE)
        # Reuse the normalized theme in the rendered root element. Never
        # run the view/context processors a second time for the outer shell.
        root = re.match(r'\s*<!doctype html>\s*<html\b[^>]*>', page[:512], re.I)
        theme = 'dark' if root and 'data-theme="dark"' in root[0] else 'light'
        shell = application.jinja_env.get_template('components/workspace_host.html')
        response.set_data(shell.render(
            appearance_theme=theme, loading_css=css, first_page=payload, method=request.method,
            module_loading={'label': g.get('apex_loading_label', 'APEX')},
            page_title=unescape(title.group(1)) if title else 'APEX GEN2',
            home_url=url_for('home.dashboard'), host_script=url_for('static', filename='js/workspace_host.js'),
        ))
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
