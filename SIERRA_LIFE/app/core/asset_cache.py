"""Content-versioned public interface assets; operational responses stay private.

The version is derived from bundled asset bytes at process startup, not a manual
query-string tag. No service worker intercepts ERP pages, API calls or writes.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from flask import Flask, abort, request, send_from_directory, redirect, url_for

PUBLIC_SUFFIXES = frozenset({".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".otf"})


class VersionedAssetFlask(Flask):
    def url_for(self, endpoint, *, _anchor=None, _method=None, _scheme=None,
                _external=None, **values):
        manifest = self.extensions.get("apex_asset_manifest", {})
        if endpoint == "static" and values.get("filename") in manifest.get("files", ()):
            endpoint = "versioned_static"
            values["asset_version"] = manifest["version"]
        return super().url_for(endpoint, _anchor=_anchor, _method=_method,
                               _scheme=_scheme, _external=_external, **values)


def install_asset_cache(app):
    root = Path(app.static_folder)
    digest = hashlib.sha256()
    files = set()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink() or path.suffix.lower() not in PUBLIC_SUFFIXES:
            continue
        name = path.relative_to(root).as_posix()
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        files.add(name)
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    app.extensions["apex_asset_manifest"] = {"version": digest.hexdigest()[:24], "files": frozenset(files)}

    @app.get("/static/revisions/<asset_version>/<path:filename>", endpoint="versioned_static")
    def versioned_static(asset_version, filename):
        manifest = app.extensions["apex_asset_manifest"]
        # Only the reviewed predecessors can resolve a prior tab's late
        # asset request. Keep old immutable cache keys free of new bytes.
        if asset_version in ("5ec59b5be5fa8678f7166bf2", "bd3a833b005a8a4c39ffb259", "62a44b1287e5db1b4a883d50", "70cc4486185a5583c6af93f9", "fe35b32415f063ccc348c1e1", "24883ebbde58b295f21973d6", "9b45e356a4b19f708a6c81b6", "29e72c7351a0c68a1e9283bf", "6fdd924ec22040d0e25d3f11", "66379cd509de99794770e54d", "30181640063d3644ae25c4d2", "97e5676e94562986fc8ec51c", "1036dd13b82855467a619671", "2f8f4739f817637d0a653a66", "64102ec8e903a8f2a59ec016", "1927ff25057f04875177b184", "002a726eb66ed78f2b149e71", "01022879525751f3ce2b598c", "65b99ba9825cc9510484b8e3", "36c2f0d6306c5ed993fedcf2", "f1a6901813c86f8e9810ebf2", "a569c4f5a809201248b66a3d", "e5e5567b4146c187c419f186", "7d0f4dbd010e27db78ae12af", "517e6cb18b8a916b535be32c", "a2abb275e2dccf1d3913b707", "12015819eb2b8e18e08f8442", "45fbb8b09468a9f52f5d9339") and asset_version != manifest["version"] and filename in manifest["files"]:
            response = redirect(url_for("versioned_static", asset_version=manifest["version"], filename=filename), code=307)
            response.headers["Cache-Control"] = "private, no-store"
            return response
        if asset_version != manifest["version"] or filename not in manifest["files"]:
            abort(404)
        response = send_from_directory(app.static_folder, filename, conditional=True, max_age=31536000)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.after_request
    def private_operational_responses(response):
        # Public build identity only; never database names, credentials or user data.
        from apex_runtime.release import BUILD
        response.headers["X-APEX-Release"] = BUILD
        response.headers["X-APEX-Asset-Revision"] = app.extensions["apex_asset_manifest"]["version"]
        # This includes login/redirect/error pages and downloads. Private data is
        # only persisted by the explicit, opt-in IndexedDB lookup allowlist.
        presentation = (request.endpoint in {'table_layouts.configuration','table_layouts.personal_configuration'}
                        and response.status_code in (200,304) and response.headers.get('ETag'))
        if request.endpoint not in {"static", "versioned_static"} and not presentation:
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        elif response.status_code >= 400:
            response.headers["Cache-Control"] = "no-store"
        if request.endpoint in {"auth.logout", "federation.signout"} and 200 <= response.status_code < 400:
            # Explicit signout clears both mounted profile cookies and private
            # browser storage. Failed central revocation remains retryable.
            response.headers["Clear-Site-Data"] = '"cache", "cookies", "storage"'
        return response
