import os
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = int(raw)
    if value < minimum:
        raise RuntimeError(f"{name} must be >= {minimum}")
    return value


def _validated_postgres_url(name: str, value: str | None) -> str:
    if not value:
        raise RuntimeError(
            f"{name} is required. PostgreSQL is the only supported runtime database. "
            "Copy .env.example to .env and configure a postgresql+psycopg:// URL."
        )
    parsed = urlparse(value)
    if parsed.scheme not in {"postgresql", "postgresql+psycopg"}:
        raise RuntimeError(f"{name} must use PostgreSQL; received scheme {parsed.scheme!r}.")
    if parsed.scheme == "postgresql":
        return "postgresql+psycopg://" + value.split("://", 1)[1]
    return value


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "")
    if len(SECRET_KEY) < 16:
        raise RuntimeError("SECRET_KEY is required and must be at least 16 characters.")

    SQLALCHEMY_DATABASE_URI = _validated_postgres_url("DATABASE_URL", os.getenv("DATABASE_URL"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_size": _int("DB_POOL_SIZE", 3, 1),
        "max_overflow": _int("DB_MAX_OVERFLOW", 2, 0),
        "pool_timeout": _int("DB_POOL_TIMEOUT", 30, 1),
        "pool_recycle": _int("DB_POOL_RECYCLE", 1800, 1),
        "pool_pre_ping": _bool("DB_POOL_PRE_PING", True),
    }
    APP_TIMEZONE = os.getenv("APP_TIMEZONE", "Asia/Riyadh")
    APP_BASE_URL = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
    # Feature availability only; private lookup persistence is OFF until each
    # user explicitly opts in on a trusted browser. PostgreSQL remains live.
    BROWSER_CACHE_ENABLED = _bool("BROWSER_CACHE_ENABLED", True)
    BROWSER_CACHE_DEPLOYMENT_ID = os.getenv("BROWSER_CACHE_DEPLOYMENT_ID", "").strip()
    BROWSER_CACHE_SCHEMA_VERSION = "0125.1"
    # Optional local storage root for optimized Item Product Images.  PostgreSQL
    # stores only a relative storage reference so this can later be replaced by
    # an object-storage adapter without changing the Item schema.
    PRODUCT_IMAGE_STORAGE_DIR = os.getenv("PRODUCT_IMAGE_STORAGE_DIR", "").strip()
    # Optional persistent product-image storage on DigitalOcean Spaces.
    SPACES_BUCKET = os.getenv("SPACES_BUCKET", "").strip()
    SPACES_REGION = os.getenv("SPACES_REGION", "").strip()
    SPACES_ENDPOINT_URL = os.getenv("SPACES_ENDPOINT_URL", "").strip()
    SPACES_ACCESS_KEY_ID = os.getenv("SPACES_ACCESS_KEY_ID", "").strip()
    SPACES_SECRET_ACCESS_KEY = os.getenv("SPACES_SECRET_ACCESS_KEY", "").strip()
    SPACES_PREFIX = os.getenv("SPACES_PREFIX", "apex-gen2").strip().strip("/")
    _spaces_required = (SPACES_BUCKET, SPACES_REGION, SPACES_ACCESS_KEY_ID, SPACES_SECRET_ACCESS_KEY)
    if any(_spaces_required) and not all(_spaces_required):
        raise RuntimeError("Incomplete Spaces configuration: configure bucket, region, key ID and secret together.")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    WTF_CSRF_TIME_LIMIT = None
    REFERENCE_PAD = _int("REFERENCE_PAD", 3, 2)

    # Central ERP application-only Microsoft identity. No personal token fallback.
    ERP_EMAIL_TENANT_ID = os.getenv("ERP_EMAIL_TENANT_ID", "").strip()
    ERP_EMAIL_CLIENT_ID = os.getenv("ERP_EMAIL_CLIENT_ID", "").strip()
    ERP_EMAIL_CLIENT_SECRET = os.getenv("ERP_EMAIL_CLIENT_SECRET", "")
    ERP_MAIL_USE_SSL = _bool("ERP_MAIL_USE_SSL", False)

    # Optional authorized service-mailbox SMTP. Enable/configure the actual
    # sender in Admin > Email Delivery. Credentials remain server-side.
    MAIL_SERVER = os.getenv("MAIL_SERVER", "").strip()
    MAIL_PORT = _int("MAIL_PORT", 587, 1)
    MAIL_USERNAME = os.getenv("MAIL_USERNAME", "").strip()
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD", "")
    MAIL_USE_TLS = _bool("MAIL_USE_TLS", True)
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER", "").strip()
    MAIL_TIMEOUT = _int("MAIL_TIMEOUT", 20, 1)

    # Per-user OAuth mailbox connections. These are application credentials,
    # never individual User mailbox passwords. Keep them in deployment secret
    # storage (for Azure: App Settings / Key Vault).
    EMAIL_TOKEN_ENCRYPTION_KEY = os.getenv("EMAIL_TOKEN_ENCRYPTION_KEY", "").strip()
    GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    GOOGLE_OAUTH_REDIRECT_URI = os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "").strip()
    MICROSOFT_OAUTH_CLIENT_ID = os.getenv("MICROSOFT_OAUTH_CLIENT_ID", "").strip()
    MICROSOFT_OAUTH_CLIENT_SECRET = os.getenv("MICROSOFT_OAUTH_CLIENT_SECRET", "").strip()
    MICROSOFT_OAUTH_TENANT = os.getenv("MICROSOFT_OAUTH_TENANT", "organizations").strip() or "organizations"
    MICROSOFT_OAUTH_REDIRECT_URI = os.getenv("MICROSOFT_OAUTH_REDIRECT_URI", "").strip()


class TestConfig(Config):
    TESTING = True
    # Do not require a test database during production import, and never fall back to production.
    SQLALCHEMY_DATABASE_URI = (
        _validated_postgres_url("TEST_DATABASE_URL", os.getenv("TEST_DATABASE_URL"))
        if os.getenv("TEST_DATABASE_URL") else None
    )
    WTF_CSRF_ENABLED = False
    SESSION_COOKIE_SECURE = False
