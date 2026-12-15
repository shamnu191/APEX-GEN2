from flask import Blueprint, jsonify, make_response, request
from flask_login import current_user

from .services import DATASETS, LookupError, cache_context, lookup_window, normalized_params, reconcile_window, lookup_revision, unchanged_lookup

bp = Blueprint("browser_cache", __name__, url_prefix="/ui/browser-cache")


@bp.before_request
def require_current_session():
    if not current_user.is_authenticated:
        return jsonify(ok=False, error="Your session has ended. Sign in again.", purge=True), 401
    try:
        cache_context(current_user)
    except PermissionError as exc:
        return jsonify(ok=False, error=str(exc), purge=True), 403


@bp.get("/session")
def session_context():
    from apex_runtime.business_cache import session_response
    return session_response(cache_context(current_user))


@bp.get("/lookup/<dataset>")
def lookup(dataset):
    context = cache_context(current_user)
    if not context["enabled"]:
        return jsonify(ok=False, error="Browser lookup caching is disabled for this environment.", purge=True), 503
    if dataset not in DATASETS or dataset not in context["allowed_datasets"]:
        return jsonify(ok=False, error="This lookup is not authorized.", purge=True), 403
    try:
        params = normalized_params(dataset, request.args)
        cursor = request.args.get("cursor", "")
        revision = lookup_revision(dataset)
        unchanged = unchanged_lookup(dataset, params, context, cursor, revision, request.if_none_match)
        if unchanged:
            result, valid_cursor = {"etag": unchanged}, True
        else:
            records, metadata = lookup_window(dataset, params, user=current_user)
            # Do not certify a window with a clock that changed during its read.
            if revision and lookup_revision(dataset) != revision:
                revision = None
            result, valid_cursor = reconcile_window(dataset, params, context, records, metadata, cursor, revision=revision)
    except LookupError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    if unchanged:
        response = make_response("", 304)
    else:
        response = jsonify(result)
    response.set_etag(result["etag"])
    response.headers["X-APEX-Lookup-Scope"] = context["scope"]
    response.headers["X-APEX-Cache-Schema"] = context["schema"]
    response.headers["X-APEX-Workspace"] = context["workspace"]
    return response


@bp.get("/revisions")
def business_revisions():
    from apex_runtime.business_cache import revisions
    return revisions("SIERRA_HEALTHCARE", "healthcare")
