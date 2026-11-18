"""Structured Factory API errors without changing other module responses."""
from uuid import uuid4
from flask import current_app, jsonify, request
from flask_login import current_user
from sqlalchemy.exc import InterfaceError, OperationalError
from werkzeug.exceptions import HTTPException, InternalServerError
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.federation.transport import RemoteError


def is_factory_api_request():
    path = request.path
    return ((path.startswith('/factory/') or path.startswith('/procurement/factory-proposals/'))
        and (request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
             or request.accept_mimetypes.best == 'application/json'))


def json_payload():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationValidationError
        raise ConfirmationValidationError('Send a valid JSON object for this Factory action.')
    return value


def install_factory_http(app):
    """Install after the shell's handlers, retaining every non-Factory fallback."""
    original = {code: dict(values) for code, values in app.error_handler_spec.get(None, {}).items()}

    def fallback(exc):
        code = getattr(exc, 'code', None)
        for key in (code, None) if code is not None else (None,):
            for cls in type(exc).__mro__:
                handler = original.get(key, {}).get(cls)
                if handler:
                    return handler(exc)
        return exc if isinstance(exc, HTTPException) else InternalServerError()

    def safe_error(exc):
        if not is_factory_api_request():
            return fallback(exc)
        db.session.rollback()
        reference = uuid4().hex[:12]
        if isinstance(exc, RemoteError):
            status = int(exc.status)
            message = str(exc)
        elif isinstance(exc, (OperationalError, InterfaceError)):
            status = 503
            message = 'The Sierra Life database is unavailable. Retry the same action after the connection is restored.'
        else:
            status = int(getattr(exc, 'code', None) or 500)
            messages = {
                401: 'Sign in to Sierra Life again before saving this action.',
                403: 'You do not have permission to perform this action for this order or department.',
                404: 'The requested Factory order or action was not found.',
                405: 'This Factory action does not support the requested HTTP method.',
                400: 'The request is invalid. Refresh the order and check the entered information.',
                409: 'The order changed. Refresh and review its current status before trying again.',
                422: 'Check the entered Factory decision information.',
            }
            message = messages.get(status, 'The request could not be completed. Retry the same action or refresh to check its saved status.')
            from flask_wtf.csrf import CSRFError
            if isinstance(exc, CSRFError):
                message = 'The security token is missing or expired. Refresh this order and try again; keep a copy of any unsaved remarks.'
        if status >= 500:
            underlying = getattr(exc, 'original_exception', None) or exc
            current_app.logger.error('Factory action failed reference=%s path=%s method=%s',
                reference, request.path, request.method,
                exc_info=(type(underlying), underlying, underlying.__traceback__))
        response = jsonify(ok=False, message=message, error=message, code=status,
            reference=reference if status >= 500 else None)
        response.status_code = status
        response.headers['Cache-Control'] = 'no-store'
        return response

    for status in (400, 401, 403, 404, 405, 409, 422, 500, 502, 503, 504):
        app.register_error_handler(status, safe_error)
    for cls in (RemoteError, OperationalError, InterfaceError):
        app.register_error_handler(cls, safe_error)

    @app.before_request
    def require_factory_api_session():
        if is_factory_api_request() and not current_user.is_authenticated:
            from werkzeug.exceptions import Unauthorized
            return safe_error(Unauthorized())
