"""Deployment variables retain their existing names. Life has no database fallback."""
from pathlib import Path
import hashlib
import hmac
import os
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
_TRUE = frozenset({'1', 'true', 'yes', 'on'})
_FALSE = frozenset({'0', 'false', 'no', 'off'})


def production():
    return os.getenv('APEX_ENV', '').strip().lower() == 'production'


def boolean_setting(name, default=False):
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise RuntimeError(f'{name} must be true or false.')


def normalize_postgres_url(name, value):
    """Accept provider URL aliases while retaining credentials and SSL parameters.

    Target routing is explicit in the URL. libpq query overrides must not silently
    direct the two business engines to a different host/database from the reviewed
    authority/path. PostgreSQL URL parse failures never print the supplied secret.
    """
    raw = (value or '').strip()
    try:
        url = make_url(raw)
        if url.drivername not in {'postgres', 'postgresql', 'postgresql+psycopg'}:
            raise ValueError()
        if not url.database or not url.host or (url.port is not None and not 1 <= url.port <= 65535):
            raise ValueError()
        if any(key.lower() in {'host', 'hostaddr', 'port', 'dbname', 'database', 'service'} for key in url.query):
            raise ValueError()
    except Exception:
        raise RuntimeError(f'{name} must be a valid explicit PostgreSQL connection. Credentials were not printed.') from None
    # The package uses psycopg 3, including when App Platform supplies postgres://.
    return url.set(drivername='postgresql+psycopg')


def database_url(workspace):
    key = {'healthcare': 'DATABASE_URL', 'life': 'SIERRA_LIFE_DATABASE_URL'}[workspace]
    return normalize_postgres_url(key, os.getenv(key, ''))


def validate_targets():
    a, b = (database_url(name) for name in ('healthcare', 'life'))
    def identity(url):
        host = 'loopback' if url.host.lower() in {'localhost', '127.0.0.1', '::1'} else url.host.lower()
        return host, url.port or 5432, url.database
    if identity(a) == identity(b):
        raise RuntimeError('DATABASE_URL and SIERRA_LIFE_DATABASE_URL must target distinct PostgreSQL databases.')


def validate_production_configuration():
    """Reject incomplete production settings before any database connection."""
    if not production():
        return
    try:
        origin = urlsplit(os.getenv('APP_BASE_URL', '').strip())
        valid_origin = (origin.scheme == 'https' and bool(origin.hostname)
                        and not origin.username and not origin.password
                        and origin.path in ('', '/') and not origin.query and not origin.fragment)
        if origin.port is not None and not 1 <= origin.port <= 65535:
            valid_origin = False
    except ValueError:
        valid_origin = False
    if not valid_origin:
        raise RuntimeError('Production APP_BASE_URL must be the public HTTPS origin, without a path or credentials.')
    if not boolean_setting('APEX_TRUST_PROXY', False):
        raise RuntimeError('Set APEX_TRUST_PROXY=true behind the single trusted DigitalOcean ingress proxy.')
    for key in ('SESSION_COOKIE_SECURE', 'REMEMBER_COOKIE_SECURE'):
        if not boolean_setting(key, True):
            raise RuntimeError(f'{key} must remain enabled in production.')
    if boolean_setting('FLASK_DEBUG', False):
        raise RuntimeError('FLASK_DEBUG must be disabled in production.')
    for key, minimum in (('SECRET_KEY', 16), ('INTERCOMPANY_SIGNING_KEY', 32)):
        value = os.getenv(key, '')
        if len(value) < minimum or 'CHANGE_ME' in value.upper() or value.startswith('KEEP_YOUR_EXISTING_'):
            raise RuntimeError(f'Keep the existing {key}, at least {minimum} characters; replace example placeholders.')
    for workspace in ('healthcare', 'life'):
        url = database_url(workspace)
        if url.host.lower() not in {'localhost', '127.0.0.1', '::1'}:
            sslmode = url.query.get('sslmode', os.getenv('PGSSLMODE', ''))
            if sslmode not in {'require', 'verify-ca', 'verify-full'}:
                name = 'DATABASE_URL' if workspace == 'healthcare' else 'SIERRA_LIFE_DATABASE_URL'
                raise RuntimeError(f'{name} must require SSL for the remote production PostgreSQL connection.')


def workspace_config(workspace):
    from .storage import spaces_configuration
    validate_production_configuration()
    secret = os.getenv('SECRET_KEY', '')
    if len(secret) < 16:
        raise RuntimeError('Keep the existing application SECRET_KEY (at least 16 characters).')
    def derive(purpose):
        return hmac.new(secret.encode(), purpose.encode(), hashlib.sha256).hexdigest()
    own_secret = secret if workspace == 'healthcare' else (os.getenv('LIFE_SECRET_KEY') or derive('apex-life-session-v1'))
    if len(own_secret) < 16:
        raise RuntimeError('LIFE_SECRET_KEY, when supplied, must contain at least 16 characters.')
    federation_key = os.getenv('FEDERATION_SERVICE_KEY') or derive('apex-internal-transport-v1')
    if len(federation_key) < 32:
        raise RuntimeError('FEDERATION_SERVICE_KEY, when supplied, must contain at least 32 characters.')
    def bounded(key, default, maximum, minimum=0):
        try:
            value = int(os.getenv(f'{workspace.upper()}_{key}', os.getenv(key, default)))
            if not minimum <= value <= maximum:raise ValueError()
            return value
        except ValueError:
            raise RuntimeError(f'Invalid bounded connection pool setting: {key}.') from None
    from .request_observability import MeasuredPool
    pool_size = bounded('DB_POOL_SIZE', 2, 20)
    if pool_size == 0:raise RuntimeError('DB_POOL_SIZE must be at least 1.')
    return {
        **spaces_configuration(workspace),
        'SQLALCHEMY_DATABASE_URI': database_url(workspace),
        'SECRET_KEY': own_secret,
        'APPLICATION_WORKSPACE': workspace,
        'FEDERATION_SERVICE_KEY': federation_key,
        'SQLALCHEMY_ENGINE_OPTIONS': {
            'poolclass': MeasuredPool, 'pool_size': pool_size, 'max_overflow': bounded('DB_MAX_OVERFLOW', 1, 10),
            'pool_timeout': bounded('DB_POOL_TIMEOUT', 5, 120, minimum=1), 'pool_recycle': 1800, 'pool_pre_ping': True,
            'connect_args': {'connect_timeout': bounded('DB_CONNECT_TIMEOUT', 5, 30, minimum=1), 'application_name': f'apex_gen2_{workspace}:expand1'},
        },
        'APEX_COMBINED': True,
        'APPLICATION_ROOT': '/life' if workspace == 'life' else '/',
        'SESSION_COOKIE_PATH': '/life' if workspace == 'life' else '/',
        'REMEMBER_COOKIE_PATH': '/life' if workspace == 'life' else '/',
        'SESSION_COOKIE_SECURE': boolean_setting('SESSION_COOKIE_SECURE', production()),
        'REMEMBER_COOKIE_SECURE': boolean_setting('REMEMBER_COOKIE_SECURE', production()),
        'PREFERRED_URL_SCHEME': 'https' if production() else 'http',
        'PRODUCT_IMAGE_STORAGE_DIR': os.getenv(f'{workspace.upper()}_PRODUCT_IMAGE_STORAGE_DIR') or (os.getenv('PRODUCT_IMAGE_STORAGE_DIR') if workspace=='healthcare' else None) or str(ROOT / 'instance' / workspace / 'product_images'),
    }
