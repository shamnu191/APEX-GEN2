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
        if asset_version in ("5a5a66027fbc0455d6e6c59e", "2a76926d66a2a1f5a647bde2", "a49f67eacca71b6f93d45b9b", "3625bdde5f79febfd923247c", "a45dfe99da11099b1637d2d1", "c3824c4d33c3dd549a88f4ba", "34ecbb1eb2a7a4e2f80a62e8", "cba4f01157f08acbe0e83e46", "d194ffad6310f073308e20f4", "c05d2a4016f7bb7788306439", "2b0c7afe9730579c745e9770", "bce6c7d995c87f8e811901df", "8e2a3be9caf5e908aa232eea", "154e7caa3e36231d9beb297a", "82d2a17c0aa061a41f26e4e1", "d37b63999174d9dc93d4fa23", "8dbaac425b136d9a0886182d", "254c798e28bf341cfc99a9ea", "6192b12a6de21765af27be84", "7204d2e76263f8f3deecc64b", "3b6ea943507a34ea4c81da83", "dccd703b9eb4391da0eb8ceb", "05174376bc5d63958cf1a1e7", "92e3cc07f8fd7777b4073dbf", "b8821de78ae57838d5effd3b", "7f0a882e382daa7260e3a935", "00735d51579bd5b523665e0b", "c8415f8301372249f2fd0e74", "a504ac7a7dfe5ac60378ead6") and asset_version != manifest["version"] and filename in manifest["files"]:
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
